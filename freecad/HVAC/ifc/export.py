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

"""
IFC export of duct networks, start to finish (ROADMAP design 6.8, A5).

1. Read the networks and work out the MEP plan (collect.py, plan.py).
2. Give every exported element a temporary Part::Feature stand-in holding
   its body shape and its IFC properties. The BIM exporter reads an object's
   `Shape`, and a duct's `Shape` is the compound of its *visible* layers,
   insulation included; the stand-in has exactly the body instead. The real
   objects are never touched, apart from the GUID copied back to them.
3. Export the stand-ins and optional building objects together through BIM (IFC4).
4. Copy the GUIDs the exporter gave the stand-ins back onto the real
   objects' IfcData, then delete the stand-ins.
5. Add ports, connections, systems, types, coverings and storeys to the file
   (writer.py).
"""

import importlib
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import FreeCAD

from . import collect as ifc_collect
from . import plan as ifc_plan

# Properties copied from an element onto its stand-in, with their types and groups.
_COPIED_PROPERTIES = (
    ("IfcType", "App::PropertyString", "IFC"),
    ("PredefinedType", "App::PropertyString", "IFC Attributes"),
    ("ObjectType", "App::PropertyString", "IFC Attributes"),
    ("Tag", "App::PropertyString", "IFC Attributes"),
    ("IfcProperties", "App::PropertyMap", "IFC"),
    ("IfcData", "App::PropertyMap", "IFC"),
)


class IfcExportError(Exception):
    """The export cannot run; the message says why and what to change."""


@dataclass
class ExportReport:
    path: str
    element_count: int = 0
    port_count: int = 0
    connection_count: int = 0
    covering_count: int = 0
    system_count: int = 0
    warnings: list = field(default_factory=list)


def _exporter():
    """The BIM workbench's exportIFC module, after checking ifcopenshell and the IFC version."""
    try:
        importlib.import_module("ifcopenshell")
    except ImportError:
        raise IfcExportError(
            "IFC export needs IfcOpenShell, which this FreeCAD does not have. See https://wiki.freecad.org/IfcOpenShell"
        ) from None
    module = None
    for name in ("importers.exportIFC", "exportIFC"):
        try:
            module = importlib.import_module(name)
            break
        except ImportError:
            continue
    if module is None:
        raise IfcExportError("The BIM workbench's IFC exporter (exportIFC) was not found")
    try:
        version = importlib.import_module("ArchIFCSchema").IfcVersion
    except Exception:
        version = "IFC4"
    if version != "IFC4":
        raise IfcExportError(
            "The BIM workbench is set to {}, which has no duct classes. Set Preferences > BIM > IFC export "
            "to IFC4 and restart FreeCAD".format(version)
        )
    return module


def _make_stand_in(doc, obj, body):
    stand_in = doc.addObject("Part::Feature", "HVACIfcExport")
    stand_in.Shape = body
    stand_in.Label = obj.Label
    for name, prop_type, group in _COPIED_PROPERTIES:
        value = getattr(obj, name, None)
        if value is None:
            continue
        stand_in.addProperty(prop_type, name, group, "")
        setattr(stand_in, name, dict(value) if prop_type == "App::PropertyMap" else value)
    if "IfcData" not in stand_in.PropertiesList:
        stand_in.addProperty("App::PropertyMap", "IfcData", "IFC", "")
    # Carry the element's colour over when there is a GUI.
    try:
        stand_in.ViewObject.ShapeColor = obj.ViewObject.ShapeColor
        stand_in.ViewObject.Visibility = False
    except Exception:
        pass
    return stand_in


def building_objects(objects):
    """Collect IFC products outside the network, including children of selected groups.

    BIM walks groups a second time. Pass a mixed group's building children individually
    so BIM never writes the visible HVAC shapes alongside their export bodies.
    """
    from ..core.Equipment import is_equipment
    from ..utils import hvaclib

    products = {}
    mixed = []
    visited = {}

    def visit(obj):
        if obj.Name in visited:
            return visited[obj.Name]
        visited[obj.Name] = False
        if (
            hvaclib.isDuctNetwork(obj)
            or hvaclib.isDuctManagedFolder(obj)
            or hvaclib.isDuctSegment(obj)
            or hvaclib.isDuctJunction(obj)
            or hvaclib.isDuctComponent(obj)
            or is_equipment(obj)
        ):
            return False

        # Visit every child even when the first one belongs to HVAC.
        children = [visit(child) for child in getattr(obj, "Group", [])]
        safe = all(children)
        if getattr(obj, "IfcType", ""):
            if safe:
                products[obj.Name] = obj
            else:
                mixed.append(obj.Label)
        visited[obj.Name] = safe
        return safe

    for obj in objects:
        visit(obj)
    return list(products.values()), mixed


def export_networks(networks, path, bim_objects=()):
    """Export networks and optional BIM products together, replacing the target only on success."""
    path = Path(path)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        temporary = Path(folder) / path.name
        report = _export_networks(networks, temporary, list(bim_objects))
        os.replace(temporary, path)
    report.path = str(path)
    return report


def _export_with_openings(exporter, objects, path, preferences):
    """Keep BIM's void relationships and refine the mesh of HVAC cutters."""
    from ..core.Opening import is_opening

    get_representation = exporter.getRepresentation

    def representation(ifc_file, context, obj, *args, **kwargs):
        if kwargs.get("subtraction") and is_opening(obj):
            # BIM meshes a scaled shape. Its default deflection is in file
            # units and can turn a circular clearance into a coarse polygon.
            kwargs["tessellation"] = 0.25 * preferences.get("SCALE_FACTOR", 0.001)
        return get_representation(ifc_file, context, obj, *args, **kwargs)

    exporter.getRepresentation = representation
    try:
        exporter.export(objects, str(path), preferences=preferences)
    finally:
        exporter.getRepresentation = get_representation


def _export_networks(networks, path, bim_objects):
    exporter = _exporter()
    networks = list(networks)
    if not networks:
        raise IfcExportError("No duct network to export")
    doc = networks[0].Document
    if any(obj.Document != doc for obj in networks + bim_objects):
        raise IfcExportError("Select networks and building objects in one document")
    products, mixed = building_objects(bim_objects)
    if bim_objects and not products:
        raise IfcExportError("Select at least one BIM object with an IFC type")
    FreeCAD.setActiveDocument(doc.Name)

    # Step 1: read the networks and plan the MEP part.
    collected = ifc_collect.collect(networks)
    plan = ifc_plan.build_plan(collected.networks, collected.equipment, collected.levels)
    report = ExportReport(path=str(path), warnings=list(collected.warnings) + list(plan.warnings))
    for label in mixed:
        report.warnings.append(f"Mixed group '{label}' was flattened to avoid duplicate HVAC geometry")
    exported = [e for e in plan.element_ids if e in collected.bodies]
    if not exported:
        raise IfcExportError("The networks have no ducts or fittings with a solid to export")

    # Steps 2 to 4: stand-ins, the BIM exporter, GUIDs back.
    preferences = exporter.getPreferences()
    preferences.update(
        {"SCHEMA": "IFC4", "STORE_UID": True, "EXPORT_2D": False, "FULL_PARAMETRIC": False, "CREATE_CLONES": False}
    )
    guids = {}
    stand_ins = {}
    try:
        for element_id in exported:
            stand_ins[element_id] = _make_stand_in(doc, collected.objects[element_id], collected.bodies[element_id])
        objects = [*products, *stand_ins.values()]
        if products:
            _export_with_openings(exporter, objects, path, preferences)
        else:
            exporter.export(objects, str(path), preferences=preferences)
        for element_id, stand_in in stand_ins.items():
            guid = dict(stand_in.IfcData).get("IfcUID", "")
            if not guid:
                continue
            guids[element_id] = guid
            obj = collected.objects[element_id]
            data = dict(getattr(obj, "IfcData", {}) or {})
            if data.get("IfcUID") != guid and hasattr(obj, "IfcData"):
                data["IfcUID"] = guid
                obj.IfcData = data
    finally:
        for stand_in in stand_ins.values():
            try:
                doc.removeObject(stand_in.Name)
            except Exception:
                pass

    # Step 5: the MEP part.
    from . import writer

    # Covering shapes in the file's length unit, as the exporter scales
    # bodies: the exact BREP plus a mesh for when ifcopenshell cannot use it.
    scale = float(preferences.get("SCALE_FACTOR", 0.001))
    coverings = {}
    for key, shape in collected.coverings.items():
        scaled = shape.copy()
        scaled.scale(scale)
        points, triangles = shape.tessellate(1.0)  # 1 mm deviation
        coverings[key] = {
            "brep": scaled.exportBrepToString(),
            "mesh": ([(p.x * scale, p.y * scale, p.z * scale) for p in points], [tuple(t) for t in triangles]),
        }
    # BIM assigns IDs during the first export. Read them after that call so
    # the first combined file also reuses the actual storey.
    levels = {
        level_id: {
            "label": info["label"],
            "elevation_mm": info["elevation_mm"],
            "guid": dict(getattr(info["object"], "IfcData", {}) or {}).get("IfcUID")
            or getattr(info["object"], "GlobalId", "")
            or info["guid"],
        }
        for level_id, info in collected.levels.items()
    }
    labels = {element_id: str(collected.objects[element_id].Label) for element_id in exported}
    report.warnings.extend(
        writer.enrich(str(path), plan, guids, coverings=coverings, levels=levels, labels=labels, salt=doc.Uid)
    )

    report.element_count = len(guids)
    report.port_count = len(plan.ports)
    report.connection_count = len(plan.connections)
    report.covering_count = len([c for c in plan.coverings if (c.element_id, c.layer_id) in coverings])
    report.system_count = len(plan.systems)
    return report
