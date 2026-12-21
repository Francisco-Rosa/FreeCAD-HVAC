# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the HVAC addon.

################################################################################
#                                                                              #
#   Copyright (c) 2026 Francisco Rosa                                          #
#                                                                              #
#   This addon is free software; you can redistribute it and/or modify it      #
#   under the terms of the GNU Lesser General Public License as published      #
#   by the Free Software Foundation; either version 2.1 of the License, or     #
#   (at your option) any later version.                                        #
#                                                                              #
#   This addon is distributed in the hope that it will be useful,              #
#   but WITHOUT ANY WARRANTY; without even the implied warranty of             #
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.                       #
#                                                                              #
#   See the GNU Lesser General Public License for more details.                #
#                                                                              #
#   You should have received a copy of the GNU Lesser General Public           #
#   License along with this addon. If not, see https://www.gnu.org/licenses    #
#                                                                              #
################################################################################

"""Recover a fitting's solid exterior from its physical construction layer."""

import json

import Part

from ..library.construction import ROLE_THERMAL_INSULATION
from ..library.library_api import HVACLibraryAPI


def outer_layer(construction, include_insulation):
    """Layers are declared from the airway outwards. Skip unbuilt zero layers."""
    for layer in reversed(construction.layers()):
        if not include_insulation and layer.has_role(ROLE_THERMAL_INSULATION):
            continue
        if layer.thickness_mm == 0 and (layer.shape is None or layer.shape.isNull()):
            continue
        return layer
    return None


def _solid_shell(shell):
    solid = Part.makeSolid(shell)
    if solid.Volume < 0:
        solid.reverse()
    if not solid.isValid() or solid.Volume <= 0:
        raise ValueError("Exterior shell did not form a valid solid")
    return solid


def _port_ends(source):
    trims = {
        (entry["edge_key"], entry["segment_end"]): entry["length"]
        for entry in json.loads(getattr(source, "ConnectionLengthsJson", "") or "[]")
    }
    for port in json.loads(getattr(source, "LocalPortsJson", "") or "[]"):
        key = (port.get("edge_key"), port.get("segment_end"))
        if key in trims:
            direction = HVACLibraryAPI.port_direction(port)
            yield HVACLibraryAPI.port_position(port) + direction * trims[key], direction


def _is_port_end(face, ends):
    if not isinstance(face.Surface, Part.Plane):
        return False
    normal = face.normalAt(0, 0)
    return any(
        abs(normal.dot(direction)) > 0.999999 and abs((face.CenterOfMass - point).dot(direction)) < 1e-4
        for point, direction in ends
    )


def _exterior(solid, ends):
    outer = solid.OuterShell
    holes = [face for face in outer.Faces if len(face.Wires) > 1]
    if not holes:
        # The outer shell already encloses any sealed airway.
        return _solid_shell(outer)

    # Cap the open ports, leaving holes where collars join the casing.
    # These joins must remain connected to keep the collars in the envelope.
    port_caps = [face for face in holes if _is_port_end(face, ends)]
    for caps in (port_caps, holes):
        if not caps or any(not isinstance(face.Surface, Part.Plane) for face in caps):
            continue
        faces = [Part.Face(face.OuterWire) if any(face.isSame(cap) for cap in caps) else face for face in outer.Faces]
        sewn = Part.Compound(faces)
        sewn.sewShape()
        closed = [shell for shell in sewn.Shells if shell.isClosed()]
        if len(closed) == 1:
            envelope = _solid_shell(closed[0])
            missing = solid.cut(envelope)
            if missing.isNull() or missing.Volume <= max(1e-6, solid.Volume * 1e-8):
                return envelope
    raise ValueError("Layer does not have one closed exterior")


def fitting_envelope(source, include_insulation):
    """Read the generated layer even if the network has hidden it in 3D."""
    if getattr(source, "GeometryError", ""):
        raise ValueError(f"Repair the fitting geometry ({source.GeometryError})")
    layer = outer_layer(source.Proxy.getConstruction(), include_insulation)
    if layer is None:
        raise ValueError("Fitting has no applicable construction layer")
    shape = layer.shape
    if shape is None or shape.isNull() or not shape.Solids or not shape.isValid():
        raise ValueError(f"Construction layer {layer.id} has no valid solid")
    try:
        # Join touching panels before closing the airway. Separately capping
        # each panel leaves the assembled casing hollow.
        solids = shape.Solids
        if len(solids) > 1:
            solids = solids[0].fuse(solids[1:]).removeSplitter().Solids
            if len(solids) != 1:
                raise ValueError("Layer panels do not form one connected casing")
        envelope = _exterior(solids[0], tuple(_port_ends(source)))
        if not envelope.isValid() or envelope.Volume < shape.Volume - 1e-6:
            raise ValueError("Envelope does not enclose the construction layer")
        return envelope
    except (ValueError, Part.OCCError) as error:
        raise ValueError(f"Cannot build an envelope from construction layer {layer.id}: {error}") from error


def _offset_prism(envelope, clearance, direction):
    # For a straight sleeve, use its actual end outline and extrude to the
    # other end. This gives exact lateral clearance with no change in depth.
    planar_faces = [
        face
        for face in envelope.Faces
        if isinstance(face.Surface, Part.Plane) and abs(face.normalAt(0, 0).dot(direction)) > 0.999999
    ]
    for start in planar_faces:
        for end in planar_faces:
            if start.normalAt(0, 0).dot(end.normalAt(0, 0)) > -0.999999:
                continue
            delta = end.CenterOfMass - start.CenterOfMass
            if delta.Length < 1e-6 or abs(direction.dot(delta)) < delta.Length - 1e-6:
                continue
            prism = start.extrude(delta)
            tolerance = max(envelope.Volume * 1e-8, 1e-6)
            if abs(prism.Volume - envelope.Volume) <= tolerance and (
                envelope.Volume - prism.common(envelope).Volume <= tolerance
            ):
                wire = HVACLibraryAPI.offset_wire(start.OuterWire, clearance)
                return HVACLibraryAPI.extrude(wire, delta, solid=True)
    return None


def with_clearance(envelope, clearance, direction):
    """Grow the fitting, keeping straight two-port fittings within their original depth."""
    if clearance == 0:
        return envelope
    try:
        grown = _offset_prism(envelope, clearance, direction) if direction is not None else None
        if grown is None:
            grown = envelope.makeOffsetShape(clearance, 0.01, join=2)
            if direction is not None:
                # A solid offset also extends the ends. Trim that extension
                # so a fitting entering partway into a wall leaves a recess.
                low, high = HVACLibraryAPI.profile_projection_bounds(envelope, direction)
                grown = HVACLibraryAPI.clip_plane(grown, (direction * low, direction))
                grown = HVACLibraryAPI.clip_plane(grown, (direction * high, direction), side="negative")
        if grown.isNull() or not grown.Solids or not grown.isValid() or grown.Volume <= envelope.Volume:
            raise ValueError("Offset did not produce a larger solid")
        return grown
    except (ValueError, Part.OCCError) as error:
        raise ValueError(f"Cannot apply fitting clearance; try a smaller value ({error})") from error
