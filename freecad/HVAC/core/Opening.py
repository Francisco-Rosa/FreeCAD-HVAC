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

"""Parametric HVAC cutters and selection operations for BIM walls and slabs."""

import json
import math
from copy import copy

import FreeCAD
import Part

from ..library.construction import ROLE_THERMAL_INSULATION
from ..library.library_api import HVACLibraryAPI
from ..utils import hvaclib
from ._opening_envelope import fitting_envelope, outer_layer, with_clearance

SHAPES = ("Automatic", "Rectangular", "Circular")
_VOLUME_TOLERANCE = 1e-6


def section(source, shape, clearance, include_insulation):
    """Size the hole from the clear airway plus construction layers and clearance per side."""
    if source is None or source.PathKind != "straight":
        raise ValueError("Select a straight duct segment")
    if shape not in SHAPES or clearance < 0 or not math.isfinite(clearance):
        raise ValueError("Choose an opening shape and a non-negative clearance")
    profile = source.Profile
    if profile == "Circular":
        width = height = float(source.Diameter)
    elif profile in ("Rectangular", "Oval"):
        width, height = float(source.Width), float(source.Height)
    else:
        raise ValueError("Unsupported duct profile")
    if min(width, height) <= 0:
        raise ValueError("Duct dimensions must be positive")

    # Liner and sheet metal both sit outside the clear airway. Ignore flanges
    # and display visibility, which do not change the section through the wall.
    for layer in source.Proxy.getConstruction().layers():
        if include_insulation or not layer.has_role(ROLE_THERMAL_INSULATION):
            clearance += max(0, layer.thickness_mm or 0)
    width += 2 * clearance
    height += 2 * clearance
    result = profile if shape == "Automatic" else shape
    if result == "Circular":
        diameter = math.hypot(width, height) if profile == "Rectangular" else max(width, height)
        return result, {"Diameter": diameter}
    return result, {"Width": width, "Height": height}


def _cutter(source, shape, clearance, include_insulation):
    """Use a fitting envelope or sweep a straight duct's editable section."""
    if hvaclib.isDuctComponent(source):
        if shape != "Automatic":
            raise ValueError("Fitting openings use the fitting's own envelope")
        if not math.isfinite(clearance) or clearance < 0:
            raise ValueError("Choose a non-negative fitting clearance")
        envelope = fitting_envelope(source, include_insulation)
        axis = _fitting_axis(source) if clearance else None
        return with_clearance(envelope, clearance, axis), {}

    # Sweep between the actual trimmed and offset ends of the duct.
    profile, sizes = section(source, shape, clearance, include_insulation)
    start = source.EffectiveStartPoint
    axis = source.EffectiveEndPoint - start
    if axis.Length < 1e-6:
        raise ValueError("The duct has no usable length")
    wire = HVACLibraryAPI.make_profile(profile, sizes, center=start, direction=axis, profile_x_axis=source.ProfileXAxis)
    return HVACLibraryAPI.extrude(wire, axis, solid=True), sizes


def _fitting_axis(source):
    ports = json.loads(source.LocalPortsJson)
    if len(ports) == 2:
        a, b = map(HVACLibraryAPI.port_direction, ports)
        if a.dot(b) < -0.999999:
            return b
    return None


def _default_clearance(source):
    if hvaclib.isDuctComponent(source):
        return float(getattr(source, "InstallationClearance", 0))
    return 25.0


def is_source(obj):
    return hvaclib.isDuctSegment(obj) or hvaclib.isDuctComponent(obj)


def selection_groups(objects):
    """Classify the selected objects once for the menu, sidebar and commands."""
    sources, hosts, openings = [], [], []
    for obj in objects:
        if is_opening(obj):
            openings.append(obj)
        elif is_host(obj):
            hosts.append(obj)
        elif is_source(obj):
            if obj not in sources:
                sources.append(obj)
        elif hvaclib.isDuctJunction(obj):
            # The tree's junction owns the physical fittings shown in 3D.
            sources.extend(component for component in obj.Proxy.getComponents() if component not in sources)
    return sources, hosts, openings


def is_opening(obj):
    return isinstance(getattr(obj, "Proxy", None), HVACOpening)


def is_host(obj):
    """BIM walls and slabs expose a list of subtractive objects."""
    return hasattr(obj, "Subtractions") and getattr(obj, "IfcType", "") in ("Wall", "Slab", "Wall Standard Case")


class _UncutHost:
    """Let BIM build the uncut shape without writing to the document."""

    def __init__(self, host):
        self._host = host
        self.Proxy = copy(host.Proxy)
        self.Shape = None
        self.Subtractions = []
        # BIM also finds hosted windows and other subtractors through incoming links.
        self.InListRecursive = []

    def __getattr__(self, name):
        return getattr(self._host, name)


def host_solid(host):
    """Build the host before voids using BIM's own base and placement rules."""
    if not host.Subtractions and not any(
        getattr(link, "Host", None) == host or host in (getattr(link, "Hosts", None) or [])
        for link in host.InListRecursive
    ):
        return host.Shape

    snapshot = _UncutHost(host)
    snapshot.Proxy.execute(snapshot)
    shape = snapshot.Shape
    if shape is None or shape.isNull() or not shape.Solids or not shape.isValid():
        raise ValueError("Could not build the wall or slab before its subtractions")
    if "Placement" in vars(snapshot):
        shape.Placement = snapshot.Placement
    return shape


def penetration(cutter, host_shape):
    """Return the volume shared by a cutter and host, or an empty shape."""
    if cutter.isNull() or host_shape.isNull() or not cutter.BoundBox.intersect(host_shape.BoundBox):
        return Part.Shape()
    return cutter.common(host_shape)


def _volume(shape):
    return 0 if shape.isNull() else shape.Volume


def find_opening(source, host):
    """Find an existing opening even when temporarily disabled."""
    return next((o for o in source.InList if is_opening(o) and o.Source == source and o.OpeningHost == host), None)


class HVACOpening:
    """The BIM host depends on this solid, which in turn depends on the HVAC source."""

    def __init__(self, obj, source, host, clearance, shape, include_insulation):
        obj.addProperty("App::PropertyLink", "Source", "Opening", "Duct or fitting", 1)
        # A normal back-link to the host would form a cycle through Subtractions.
        obj.addProperty("App::PropertyLinkHidden", "OpeningHost", "Opening", "Wall or slab", 1)
        obj.addProperty("App::PropertyLength", "Clearance", "Opening", "Free space on each side")
        obj.addProperty("App::PropertyBool", "IncludeInsulation", "Opening", "Include thermal insulation")
        obj.addProperty("App::PropertyEnumeration", "OpeningShape", "Opening", "Profile of the cut")
        obj.addProperty("App::PropertyBool", "Enabled", "Opening", "Cut the host")
        for name in ("Width", "Height", "Diameter"):
            obj.addProperty("App::PropertyLength", name, "Dimensions", "Calculated opening dimension", 1)
        obj.Source = source
        obj.OpeningHost = host
        obj.Clearance = clearance
        obj.IncludeInsulation = include_insulation
        fitting = hvaclib.isDuctComponent(source)
        obj.OpeningShape = ["Automatic"] if fitting else list(SHAPES)
        obj.OpeningShape = shape
        if fitting:
            obj.setEditorMode("OpeningShape", 1)
            for name in ("Width", "Height", "Diameter"):
                obj.setEditorMode(name, 2)
        obj.Enabled = True
        obj.Proxy = self

    def onDocumentRestored(self, obj):
        # Older files have only the native Part view provider.
        if FreeCAD.GuiUp and obj.ViewObject:
            from ..ui.OpeningViewProvider import ensure_view_provider

            ensure_view_provider(obj)

    def onChanged(self, obj, prop):
        if prop != "Enabled" or obj.Document.Restoring:
            return
        host = obj.OpeningHost
        if host is None:
            return
        # Disabled holes must also disappear from BIM's exported void list.
        cuts = list(host.Subtractions)
        if obj.Enabled and obj not in cuts:
            host.Subtractions = cuts + [obj]
        elif not obj.Enabled and obj in cuts:
            host.Subtractions = [cut for cut in cuts if cut != obj]

    def execute(self, obj):
        """Sweep the section between the actual trimmed and offset ends of the run."""
        try:
            obj.Shape, sizes = _cutter(obj.Source, obj.OpeningShape, float(obj.Clearance), obj.IncludeInsulation)
            for name in ("Width", "Height", "Diameter"):
                setattr(obj, name, sizes.get(name, 0))
        except Exception:
            # Never leave a stale cut after a source disappears or becomes curved.
            obj.Shape = Part.Shape()
            raise


def _checked_host(host):
    solid = host_solid(host)
    if solid.isNull() or not solid.Solids or not solid.isValid():
        raise ValueError("Recompute or repair the wall or slab so it has a valid solid")
    return solid


def create_opening(source, host, clearance=None, shape="Automatic", include_insulation=True):
    """Create one opening, using the underlying host solid to check the crossing."""
    if not is_source(source) or not is_host(host) or source.Document != host.Document:
        raise ValueError("Select a duct or fitting and a BIM wall or slab in the same document")
    if find_opening(source, host):
        raise ValueError("This source already has an opening in this host")
    solid = _checked_host(host)
    actual, _ = _cutter(source, "Automatic", 0, include_insulation)
    if _volume(penetration(actual, solid)) <= _VOLUME_TOLERANCE:
        raise ValueError("The source does not intersect the wall or slab")
    clearance = _default_clearance(source) if clearance is None else clearance
    cutter, _ = _cutter(source, shape, clearance, include_insulation)
    _check_adjacent_openings(source, host, solid, cutter, source.Document.Objects)
    return _add_opening(source, host, clearance, shape, include_insulation, cutter)


def _adjacent_duct_and_fitting(source, other):
    if hvaclib.isDuctComponent(source):
        source, other = other, source
    if not hvaclib.isDuctSegment(source) or not hvaclib.isDuctComponent(other):
        return False
    if source.OwnerNetworkName != other.OwnerNetworkName:
        return False
    ports = json.loads(other.LocalPortsJson)
    return any(port.get("edge_key") == source.SegmentKey for port in ports)


def _check_adjacent_openings(source, host, solid, cutter, objects):
    """Treat adjacent duct and fitting footprints touching within the host as one penetration."""
    for other in objects:
        if not is_opening(other) or other.OpeningHost != host or not _adjacent_duct_and_fitting(source, other.Source):
            continue
        previous = penetration(other.Shape, solid)
        if _volume(previous) <= _VOLUME_TOLERANCE:
            continue
        current = penetration(cutter, solid)
        if _volume(current) > _VOLUME_TOLERANCE and current.distToShape(previous)[0] < 0.01:
            if hvaclib.isDuctComponent(source):
                raise ValueError(f"Overlaps {other.Label}. Remove that opening to use the fitting envelope")
            raise ValueError(f"The adjacent fitting already defines this penetration ({other.Label})")


def _add_opening(source, host, clearance, shape, include_insulation, cutter):
    """Add a verified crossing to BIM, rolling back this pair if the cut fails."""
    doc = source.Document
    cuts = list(host.Subtractions)
    before = _volume(host.Shape)
    material_to_cut = _volume(penetration(cutter, host.Shape))
    obj = doc.addObject("Part::FeaturePython", "HVACOpening")
    try:
        HVACOpening(obj, source, host, clearance, shape, include_insulation)
        obj.Label = f"Opening - {source.Label} - {host.Label}"
        host.Subtractions = cuts + [obj]
        doc.recompute()
        if (
            not obj.isValid()
            or obj.Shape.isNull()
            or not host.isValid()
            or host.Shape.isNull()
            or before - host.Shape.Volume < material_to_cut - max(material_to_cut * 1e-5, _VOLUME_TOLERANCE)
        ):
            raise ValueError("BIM could not cut the selected host. Check the host and cutter solids")
        if obj.ViewObject:
            from ..ui.OpeningViewProvider import ensure_view_provider

            ensure_view_provider(obj)
        return obj
    except Exception:
        if obj in host.Subtractions:
            host.Subtractions = cuts
        doc.removeObject(obj.Name)
        doc.recompute()
        raise


def _fitting_bounds(source):
    construction = source.Proxy.getConstruction()
    layer = outer_layer(construction, True)
    if layer and layer.shape is not None and not layer.shape.isNull():
        return layer.shape.BoundBox

    # A fitting with a missing outer layer may still have casing or marker
    # geometry that tells us whether its error is relevant to this host.
    bounds = None
    for layer in construction.layers():
        if layer.shape is None or layer.shape.isNull():
            continue
        if bounds is None:
            bounds = layer.shape.BoundBox
        else:
            bounds.add(layer.shape.BoundBox)
    return bounds


def create_selected(doc, sources, hosts, _openings):
    """Create each crossing once. The command owns the batch transaction."""
    if not sources and not hosts:
        return 0, 0, ["Select ducts, fittings, walls or slabs to create openings"]
    doc.recompute()
    explicit_sources = bool(sources)
    explicit_pairs = explicit_sources and bool(hosts)
    sources = sources or [obj for obj in doc.Objects if is_source(obj)]
    hosts = hosts or [obj for obj in doc.Objects if is_host(obj)]
    if not sources or not hosts:
        return 0, 0, ["Add an HVAC duct and a BIM wall or slab to the document"]

    # Read each underlying host and source solid once for this selection.
    skipped = []
    solids = []
    for host in hosts:
        try:
            solids.append((host, _checked_host(host)))
        except (ValueError, AttributeError, RuntimeError, Part.OCCError) as error:
            skipped.append(f"{host.Label} — {error}")

    # Try the fittings first so they own penetrations shared with their ducts.
    existing = [obj for obj in doc.Objects if is_opening(obj)]
    created = 0
    for source in sorted(sources, key=hvaclib.isDuctSegment):
        candidates = []
        try:
            # Reject distant fittings using their stored construction layer
            # before trying to close or offset the envelope.
            fitting = hvaclib.isDuctComponent(source)
            bounds = _fitting_bounds(source) if fitting else None
            for host, solid in solids:
                if find_opening(source, host):
                    skipped.append("An opening already exists for this source and host. Edit its properties")
                elif bounds is None:
                    if explicit_sources or not fitting:
                        candidates.append((host, solid))
                elif bounds.intersect(solid.BoundBox):
                    candidates.append((host, solid))
                elif explicit_pairs:
                    skipped.append("Source and host do not intersect. Check their placement")
            if not candidates:
                continue
            actual, _ = _cutter(source, "Automatic", 0, True)
        except (ValueError, AttributeError, RuntimeError, Part.OCCError) as error:
            skipped.append(f"{source.Label} — {error}")
            continue

        cutter = None
        for host, solid in candidates:
            try:
                if _volume(penetration(actual, solid)) <= _VOLUME_TOLERANCE:
                    if explicit_pairs:
                        skipped.append("Source and host do not intersect. Check their placement")
                    continue
                if cutter is None:
                    clearance = _default_clearance(source)
                    cutter = _cutter(source, "Automatic", clearance, True)[0] if clearance else actual
                _check_adjacent_openings(source, host, solid, cutter, existing)
                existing.append(_add_opening(source, host, clearance, "Automatic", True, cutter))
                created += 1
            except (ValueError, AttributeError, RuntimeError, Part.OCCError) as error:
                skipped.append(f"{source.Label} / {host.Label} — {error}")
    return created, 0, skipped


def matching_openings(doc, sources, hosts, openings):
    """Use stored links even when the cutter is disabled or no longer crosses."""
    return [
        obj
        for obj in doc.Objects
        if is_opening(obj)
        and (
            obj in openings
            or (
                (sources or hosts)
                and (not sources or obj.Source in sources)
                and (not hosts or obj.OpeningHost in hosts)
            )
        )
    ]


def _unlink_opening(obj):
    host = obj.OpeningHost
    if host is not None and obj in host.Subtractions:
        host.Subtractions = [cut for cut in host.Subtractions if cut != obj]
    obj.Document.removeObject(obj.Name)


def remove_opening(obj):
    """Remove just this subtraction and let BIM regenerate the host."""
    if not is_opening(obj):
        raise ValueError("Select an HVAC opening")
    doc = obj.Document
    _unlink_opening(obj)
    doc.recompute()


def remove_selected(doc, sources, hosts, openings):
    matches = matching_openings(doc, sources, hosts, openings)
    matched_sources = [opening.Source for opening in matches]
    matched_hosts = [opening.OpeningHost for opening in matches]
    skipped = [
        f"{obj.Label} — No linked openings in this selection"
        for selected, matched in ((sources, matched_sources), (hosts, matched_hosts))
        for obj in selected
        if obj not in matched
    ]
    for opening in matches:
        _unlink_opening(opening)
    doc.recompute()
    return 0, len(matches), skipped
