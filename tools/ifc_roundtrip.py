# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the HVAC addon.

"""
Headless IFC round trip (ROADMAP design 6.8, owner answer (f)).

Builds a small supply network in FreeCAD (an AHU-side source, a run with an
elbow, a tee, a damper and two diffusers, insulated SMACNA ducts), calculates
it, exports it twice alone and once with a BIM wall, then checks the IFC files:

- every duct and fitting is there with the right IFC class;
- GUIDs are the same in both exports;
- every element has its ports, and the ports are connected;
- one distribution system holds the elements;
- insulation layers are separate IfcCovering elements;
- parametric duct and fitting openings cut walls and slabs and survive as placed IFC voids.

Run inside freecadcmd (FreeCAD's own Python), from the repository root:

    freecadcmd tools/ifc_roundtrip.py [output folder]

Prints a JSON summary and exits non-zero when a check fails.
"""

import json
import os
import sys
import traceback

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


def _use_this_checkout():
    """Make `freecad.HVAC` mean this checkout, not an installed copy (see geometry_smoke.py)."""
    # Draft (used by the BIM exporter) crashes freecadcmd when it is first
    # imported after the HVAC modules have loaded Qt, so load it first.
    import Draft  # noqa: F401
    import FreeCAD  # noqa: F401

    import freecad

    checkout = os.path.join(REPO_ROOT, "freecad")
    freecad.__path__ = [checkout] + [path for path in freecad.__path__ if path != checkout]
    for name in [name for name in sys.modules if name == "freecad.HVAC" or name.startswith("freecad.HVAC.")]:
        del sys.modules[name]


_use_this_checkout()

# The network module pulls in the task panels, which import MatGui, a GUI-only
# module that freecadcmd refuses to load. Nothing here opens a panel, so an
# empty stand-in is enough.
if "MatGui" not in sys.modules:
    import types

    sys.modules["MatGui"] = types.ModuleType("MatGui")


def _headless_view_providers():
    """Without a GUI objects have no ViewObject: make every HVAC view provider skip a missing one."""
    import importlib
    import inspect as _inspect

    for name in (
        "freecad.HVAC.ui.NetworkViewProvider",
        "freecad.HVAC.core.Segment",
        "freecad.HVAC.core.Junction",
        "freecad.HVAC.core.Component",
        "freecad.HVAC.core.Equipment",
    ):
        module = importlib.import_module(name)
        for _attr, cls in vars(module).items():
            if not (_inspect.isclass(cls) and cls.__name__.endswith("ViewProvider")):
                continue
            original = cls.__init__

            def patched(self, vobj, *args, _original=original, **kwargs):
                if vobj is None:
                    return
                _original(self, vobj, *args, **kwargs)

            cls.__init__ = patched

    # A sync is normally scheduled on the Qt event loop, which freecadcmd
    # does not run (a QTimer there crashes it). This script syncs by calling
    # _runDeferredSync() itself, so a request only records its flags.
    from freecad.HVAC.core.Network import DuctNetwork

    def request_sync(self, initial_sync=None, force_recompute=False, rebuild_all=False):
        if initial_sync is not None:
            self._initial_sync = bool(initial_sync)
        if rebuild_all:
            self._rebuild_all = True

    DuctNetwork.requestSync = request_sync


_headless_view_providers()

import FreeCAD  # noqa: E402
import Part  # noqa: E402


def _wire(doc, name, points):
    """A Draft Wire through `points` (mm)."""
    import Draft

    wire = Draft.make_wire([FreeCAD.Vector(*p) for p in points], closed=False, face=False)
    wire.Label = name
    return wire


def build_network(doc):
    """A supply network: source -- run with an elbow -- tee -- two diffuser ends."""
    from freecad.HVAC.core.Network import DuctNetwork

    net = doc.addObject("App::DocumentObjectGroupPython", "Supply")
    DuctNetwork(net)
    net.Label = "Supply 1"
    net.DefaultLibraryId = "smacna"
    doc.recompute()

    # Main run: source at the origin, elbow at (3000, 0), tee at (3000, 3000), end at (3000, 6000).
    main = _wire(doc, "Main", [(0, 0, 3000), (3000, 0, 3000), (3000, 3000, 3000), (3000, 6000, 3000)])
    branch = _wire(doc, "Branch", [(3000, 3000, 3000), (6000, 3000, 3000)])
    doc.recompute()
    for wire in (main, branch):
        net.Proxy.addBaseObject(wire)
    net.Proxy._runDeferredSync(force_recompute=True)
    net.Proxy._runDeferredSync(force_recompute=True)
    return net


def configure(net):
    """Insulate the ducts, put a damper on the branch and set the terminal flows."""
    doc = net.Document
    for seg in net.Proxy.collectSegmentObjects().values():
        seg.Diameter = 315.0
        if hasattr(seg, "InsulationThickness"):
            seg.InsulationThickness = 25.0
    junctions = net.Proxy.collectJunctionObjects()
    ends = [j for j in junctions.values() if j.Topology == "end"]
    # The end at the origin is the source (Auto); the other two are diffusers at 150 L/s.
    for junction in ends:
        at_origin = abs(junction.CenterPoint.x) < 1.0 and abs(junction.CenterPoint.y) < 1.0
        junction.FlowBoundary = "Auto" if at_origin else "Fixed"
        if not at_origin:
            junction.DesignFlowRate = 150.0
    doc.recompute()
    net.Proxy._runDeferredSync(force_recompute=True)

    # A damper on the branch leg of the tee.
    from freecad.HVAC.core.Network import DuctNetwork

    tee = next(j for j in junctions.values() if j.Topology == "branch")
    branch_edge = None
    for key in tee.ConnectedEdgeKeys:
        seg = net.Proxy.collectSegmentObjects().get(key)
        if seg is not None and doc.getObject(seg.SourceObjectName).Label == "Branch":
            branch_edge = key
    if branch_edge:
        DuctNetwork.applyAddInlineComponent(tee, branch_edge, "smacna", "through_damper_generic")
    for junction in ends:
        if abs(junction.CenterPoint.x) >= 1.0 or abs(junction.CenterPoint.y) >= 1.0:
            DuctNetwork.applyTypeSelection([junction], library_id="smacna", type_id="end_diffuser_round")
    net.Proxy._runDeferredSync(force_recompute=True)
    net.Proxy._runDeferredSync(force_recompute=True)

    from freecad.HVAC.core.AirflowSolver import AirflowSolver

    return AirflowSolver(net).solve()


def inspect(path):
    import ifcopenshell

    f = ifcopenshell.open(path)
    elements = {}
    for cls in ("IfcDuctSegment", "IfcDuctFitting", "IfcAirTerminal", "IfcDamper"):
        for e in f.by_type(cls):
            elements[e.GlobalId] = (cls, e.Name, getattr(e, "PredefinedType", None))
    ports = f.by_type("IfcDistributionPort")
    nests = {}
    for rel in f.by_type("IfcRelNests"):
        nests[rel.RelatingObject.GlobalId] = len(rel.RelatedObjects)
    connections = f.by_type("IfcRelConnectsPorts")

    # Connected ports must sit at the same point and face each other.
    import ifcopenshell.util.placement
    import numpy

    gaps, facing = [], []
    for rel in connections:
        a = ifcopenshell.util.placement.get_local_placement(rel.RelatingPort.ObjectPlacement)
        b = ifcopenshell.util.placement.get_local_placement(rel.RelatedPort.ObjectPlacement)
        gaps.append(float(numpy.linalg.norm(a[:3, 3] - b[:3, 3])))
        facing.append(float(numpy.dot(a[:3, 2], b[:3, 2])))
    systems = [(s.Name, s.LongName, s.PredefinedType) for s in f.by_type("IfcDistributionSystem")]
    groups = [len(r.RelatedObjects) for r in f.by_type("IfcRelAssignsToGroup")]
    coverings = [(c.Name, c.PredefinedType, c.ObjectType) for c in f.by_type("IfcCovering")]
    covers = sum(len(r.RelatedCoverings) for r in f.by_type("IfcRelCoversBldgElements"))
    types = [(t.is_a(), t.Name, t.PredefinedType) for t in f.by_type("IfcTypeObject")]
    storeys = {}
    for rel in f.by_type("IfcRelContainedInSpatialStructure"):
        for e in rel.RelatedElements:
            storeys.setdefault(rel.RelatingStructure.Name, set()).add(e.is_a())
    proxies = len(f.by_type("IfcBuildingElementProxy"))
    return {
        "elements": elements,
        "ports": len(ports),
        "nests": nests,
        "connections": len(connections),
        "systems": systems,
        "groups": groups,
        "coverings": coverings,
        "covers": covers,
        "types": types,
        "proxies": proxies,
        "storeys": {k: sorted(v) for k, v in storeys.items()},
        "flow_directions": sorted({p.FlowDirection for p in ports}),
        "max_port_gap": max(gaps) if gaps else None,
        "max_axis_dot": max(facing) if facing else None,
    }


def check_fitting_and_slab_voids(out_dir):
    """Verify fitting priority, recess depth and placed IFC voids for two BIM hosts."""
    import Arch
    import ifcopenshell.geom

    from freecad.HVAC.core._opening_envelope import fitting_envelope
    from freecad.HVAC.core.Network import DuctNetwork
    from freecad.HVAC.core.Opening import create_selected, is_opening, penetration
    from freecad.HVAC.ifc.export import export_networks

    doc = FreeCAD.newDocument("IfcOpeningHosts")
    net = build_network(doc)
    # Step 1: add a fire damper on the branch and an inclined run through a slab.
    tee = next(j for j in net.Proxy.collectJunctionObjects().values() if j.Topology == "branch")
    branch_key, branch = next(
        (key, seg)
        for key, seg in net.Proxy.collectSegmentObjects().items()
        if doc.getObject(seg.SourceObjectName).Label == "Branch"
    )
    DuctNetwork.applyAddInlineComponent(tee, branch_key, "smacna", "through_fire_damper_generic")
    ramp = _wire(doc, "Inclined", [(1000, 1500, 1500), (1000, 2900, 3600)])
    net.Proxy.addBaseObject(ramp)
    net.Proxy._runDeferredSync(force_recompute=True)
    net.Proxy._runDeferredSync(force_recompute=True)
    inclined = next(seg for seg in net.Proxy.collectSegmentObjects().values() if seg.SourceObjectName == ramp.Name)
    damper = next(comp for comp in tee.Proxy.getComponents() if comp.TypeId == "through_fire_damper_generic")
    damper.InstallationClearance = 12
    damper.InsulationThickness = 20
    doc.recompute()

    # Step 2: put only 70 mm of the sleeve in the wall. The connected duct
    # continues through the rest of its thickness and must not get a second opening.
    envelope = fitting_envelope(damper, True)
    end = envelope.BoundBox.XMax
    vector = FreeCAD.Vector
    wall = Arch.makeWall(length=6000, width=220, height=4000)
    wall.Placement = FreeCAD.Placement(vector(end + 40, 3000, 0), FreeCAD.Rotation(vector(0, 0, 1), 90))
    slab = Arch.makeStructure(length=9000, width=9000, height=200)
    slab.IfcType = "Slab"
    slab.Placement.Base.z = 2000
    doc.recompute()
    uncut = wall.Shape.copy()
    created, _, skipped = create_selected(doc, [branch, damper, inclined], [wall, slab], [])
    openings = [obj for obj in doc.Objects if is_opening(obj)]
    if created != 2 or {obj.Source.Name for obj in openings} != {damper.Name, inclined.Name}:
        return [f"Expected a damper recess and an inclined duct opening ({skipped})"]

    failures = []
    hole = next(obj for obj in openings if obj.Source == damper)
    recess = penetration(hole.Shape, uncut)
    if (
        abs(recess.BoundBox.XLength - 70) > 0.01
        or abs(uncut.Volume - wall.Shape.Volume - recess.Volume) > 1
        or not wall.Shape.isInside(vector(end + 25, 3000, 3000), 0.01, False)
        or wall.Shape.isInside(vector(end - 25, 3000, 3000), 0.01, False)
    ):
        failures.append("Wall does not have the expected partial-depth recess")
    if (
        float(hole.Clearance) != 12
        or hole.Shape.BoundBox.YLength >= damper.Feature_fire_damper_frame_Shape.BoundBox.YLength
    ):
        failures.append("Fitting clearance or retaining-frame exclusion is wrong")

    # Step 3: check each void's position and end planes. BIM's default mesh
    # can approximate curved sections, so transverse extrema may differ.
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    inclined_opening = next(obj for obj in openings if obj.Source == inclined)
    inclined_axis = inclined.EffectiveEndPoint - inclined.EffectiveStartPoint
    inclined_axis.normalize()
    visible_meshes = {}
    for visible in (True, False) if FreeCAD.GuiUp else (None,):
        if visible is not None:
            from freecad.HVAC.ui.OpeningViewProvider import set_overlays_visible

            set_overlays_visible(doc, visible)
        path = os.path.join(out_dir, f"opening-hosts-{visible}.ifc")
        export_networks([net], path, [wall, slab])
        model = ifcopenshell.open(path)
        relations = model.by_type("IfcRelVoidsElement")
        if model.schema != "IFC4" or len(model.by_type("IfcOpeningElement")) != 2 or len(relations) != 2:
            failures.append(f"Expected two IFC4 openings and void links with overlays {visible}")
            continue
        by_host = {rel.RelatingBuildingElement.is_a(): rel.RelatedOpeningElement for rel in relations}
        for opening, host_type, axis in (
            (hole, "IfcWall", vector(1, 0, 0)),
            (inclined_opening, "IfcSlab", inclined_axis),
        ):
            if host_type not in by_host or not by_host[host_type].Representation:
                failures.append(f"Missing representation for the {host_type} opening")
                continue
            mesh = ifcopenshell.geom.create_shape(settings, by_host[host_type])
            coords = mesh.geometry.verts
            vertices = set(zip(coords[::3], coords[1::3], coords[2::3]))
            points = [vector(x * 1000, y * 1000, z * 1000) for x, y, z in vertices]
            shape = opening.Shape
            if not points or any(not shape.isInside(point, 0.1, True) for point in points):
                failures.append(f"{host_type} void mesh is outside its cutter with overlays {visible}")
                continue
            projected = [point.dot(axis) for point in points]
            ends = [vertex.Point.dot(axis) for vertex in shape.Vertexes]
            if abs(min(projected) - min(ends)) > 0.1 or abs(max(projected) - max(ends)) > 0.1:
                failures.append(f"{host_type} void does not reach both cutter ends with overlays {visible}")
            if visible is True:
                visible_meshes[host_type] = vertices
            elif visible is False and vertices != visible_meshes.get(host_type):
                failures.append(f"Overlay visibility changed the {host_type} void mesh")
    # A plenum's collars join through holes in the casing faces. Wall-only
    # discovery must keep those collars and ignore unrelated network objects.
    DuctNetwork.applyTypeSelection([tee], library_id="smacna", type_id="branch_plenum_generic")
    net.Proxy._runDeferredSync(force_recompute=True)
    plenum = tee.Proxy.getPrimaryComponent()
    plenum.InsulationThickness = 20
    doc.recompute()
    short_wall = Arch.makeWall(length=120, width=80, height=800)
    short_wall.Placement.Base = vector(3000, 3000, 2600)
    doc.recompute()
    uncut_volume = short_wall.Shape.Volume
    created, _, skipped = create_selected(doc, [], [short_wall], [])
    if (
        created != 1
        or skipped
        or len(short_wall.Subtractions) != 1
        or short_wall.Subtractions[0].Source != plenum
        or short_wall.Shape.Volume >= uncut_volume
    ):
        failures.append(f"Expected one clean plenum opening from wall-only selection ({skipped})")
    return failures


def check_opening_geometry(run):
    """Check a wall in a placed container and a casing made of separate panels."""
    from types import SimpleNamespace

    import Arch

    from freecad.HVAC.core._opening_envelope import fitting_envelope
    from freecad.HVAC.core.Opening import create_selected, host_solid, penetration, shape_in_world

    failures = []
    doc = run.Document
    vector = FreeCAD.Vector

    # A translated container must not create an opening at the wall's local position.
    container = doc.addObject("App::Part", "PlacedWalls")
    wall = Arch.makeWall(length=8000, width=200, height=4500)
    wall.Placement.Base.y = 1500
    container.addObject(wall)
    container.Placement.Base.y = 6000
    doc.recompute()
    created, _, skipped = create_selected(doc, [run], [wall], [])
    if created or not skipped or wall.Subtractions:
        failures.append("A translated wall was matched at its local position")

    # Bring the wall to the duct with both a translation and a rotation.
    container.Placement = FreeCAD.Placement(vector(300, 400, 0), FreeCAD.Rotation(vector(0, 0, 1), 3))
    doc.recompute()
    uncut = wall.Shape.Volume
    created, _, skipped = create_selected(doc, [run], [wall], [])
    if created != 1 or len(wall.Subtractions) != 1:
        failures.append(f"Expected one opening in the placed wall ({skipped})")
    else:
        hole = wall.Subtractions[0]
        clip = penetration(shape_in_world(hole, hole.Shape), host_solid(wall))
        if (
            hole.getParentGeoFeatureGroup() != container
            or clip.Volume <= 0
            or abs(uncut - wall.Shape.Volume - clip.Volume) > 1
        ):
            failures.append("The placed wall and its cutter disagree")
        container.Placement.Base.y = 6000
        doc.recompute()
        if abs(wall.Shape.Volume - uncut) > 1:
            failures.append("The cutter followed the container instead of the duct")
        other = doc.addObject("App::Part", "OtherWalls")
        other.addObject(wall)
        doc.recompute()
        if hole.getParentGeoFeatureGroup() != other or wall.Shape.Volume >= uncut:
            failures.append("The cut did not follow the wall to its new container")

    # The four panels of this layer share faces. Closing the joined shell
    # must fill its airway, which is empty in the input layer.
    panels = [
        Part.makeBox(10, 1, 20),
        Part.makeBox(10, 1, 20, vector(0, 9, 0)),
        Part.makeBox(1, 8, 20, vector(0, 1, 0)),
        Part.makeBox(1, 8, 20, vector(9, 1, 0)),
    ]
    layer = SimpleNamespace(id="shell", shape=Part.Compound(panels), thickness_mm=1)
    source = SimpleNamespace(Proxy=SimpleNamespace(getConstruction=lambda: SimpleNamespace(layers=lambda: [layer])))
    envelope = fitting_envelope(source, True)
    if abs(envelope.Volume - 2000) > 1e-6 or not envelope.isInside(vector(5, 5, 10), 1e-6, False):
        failures.append("Four-panel casing was accepted with a hollow envelope")
    return failures


def main(argv):
    out_dir = argv[1] if len(argv) > 1 else os.path.join(REPO_ROOT, "tools", ".smoke")
    os.makedirs(out_dir, exist_ok=True)
    doc = FreeCAD.newDocument("IfcRoundTrip")
    net = build_network(doc)
    result = configure(net)

    # A BIM storey for the network's Level.
    import Arch

    # What the BIM Level tool makes: a BuildingPart of IFC type Building Storey.
    level = Arch.makeBuildingPart()
    level.IfcType = "Building Storey"
    level.Label = "Level 2"
    level.Placement.Base.z = 3000.0
    doc.recompute()
    net.Level = level

    from freecad.HVAC.ifc.export import export_networks

    paths = [os.path.join(out_dir, "ifc_roundtrip_{}.ifc".format(i)) for i in (1, 2)]
    reports = [export_networks([net], path) for path in paths]
    first, second = inspect(paths[0]), inspect(paths[1])

    failures = []
    classes = sorted({v[0] for v in first["elements"].values()})
    for wanted in ("IfcDuctSegment", "IfcDuctFitting", "IfcAirTerminal", "IfcDamper"):
        if wanted not in classes:
            failures.append("no {} in the file".format(wanted))
    if first["proxies"]:
        failures.append("{} IfcBuildingElementProxy elements".format(first["proxies"]))
    if set(first["elements"]) != set(second["elements"]):
        failures.append("GUIDs differ between the two exports")
    for guid in first["elements"]:
        if first["nests"].get(guid, 0) == 0:
            failures.append("element {} has no ports".format(first["elements"][guid][1]))
    if first["connections"] < len(first["elements"]) - 1:
        failures.append("only {} port connections for {} elements".format(first["connections"], len(first["elements"])))
    if len(first["systems"]) != 1 or first["groups"] != [len(first["elements"])]:
        failures.append("system membership wrong: {} {}".format(first["systems"], first["groups"]))
    if not first["coverings"] or first["covers"] != len(first["coverings"]):
        failures.append("insulation coverings missing: {}".format(first["coverings"]))
    if first["max_port_gap"] is None or first["max_port_gap"] > 0.001:
        failures.append("connected ports more than 1 mm apart: {}".format(first["max_port_gap"]))
    if first["max_axis_dot"] is None or first["max_axis_dot"] > -0.99:
        failures.append("connected ports do not face each other: {}".format(first["max_axis_dot"]))
    if "IfcDuctSegment" not in first["storeys"].get("Level 2", []) or "IfcCovering" not in first["storeys"].get(
        "Level 2", []
    ):
        failures.append("elements not in the network's Level: {}".format(first["storeys"]))
    if "SOURCE" not in first["flow_directions"] or "SINK" not in first["flow_directions"]:
        failures.append("flow directions not set: {}".format(first["flow_directions"]))

    # Exercise the same network with an architectural host. Compare the two
    # files by GUID so duplicate visible layers or lost products are detected.
    import ifcopenshell

    wall = Arch.makeWall(length=8000, width=200, height=4500)
    wall.Placement.Base.y = 1500
    doc.recompute()
    from freecad.HVAC.core.Opening import create_opening, remove_opening

    run = next(
        segment
        for segment in net.Proxy.collectSegmentObjects().values()
        if segment.EffectiveStartPoint.y < 1500 < segment.EffectiveEndPoint.y
    )
    uncut = wall.Shape.Volume
    hole = create_opening(run, wall)
    original_volume = wall.Shape.Volume
    if original_volume >= uncut:
        failures.append("wall was not cut")
    # The opening must follow the actual segment without another command.
    old_offset = run.Offset
    old_diameter = float(run.Diameter)
    old_hole_diameter = float(hole.Diameter)
    run.Offset = FreeCAD.Vector(120, 0, 0)
    run.Diameter = old_diameter + 50
    doc.recompute()
    if abs(hole.Shape.BoundBox.Center.x - 3120) > 0.01 or abs(float(hole.Diameter) - old_hole_diameter - 50) > 0.01:
        failures.append("opening did not follow the duct edit")
    run.Diameter = old_diameter
    run.Offset = old_offset
    hole.Clearance = 45
    doc.recompute()
    if wall.Shape.Volume >= original_volume:
        failures.append("clearance did not enlarge the opening")
    hole.Enabled = False
    doc.recompute()
    if abs(wall.Shape.Volume - uncut) > 1e-3:
        failures.append("disabling the opening did not restore the wall")
    hole.Enabled = True
    hole.Clearance = 25
    doc.recompute()

    combined_path = os.path.join(out_dir, "combined.ifc")
    export_networks([net], combined_path, doc.Objects)
    combined = inspect(combined_path)
    model = ifcopenshell.open(combined_path)
    for key in ("elements", "connections", "ports", "systems", "covers", "nests"):
        if combined[key] != first[key]:
            failures.append(f"combined export changed {key}")
    if len(model.by_type("IfcWall")) != 1 or combined["proxies"]:
        failures.append("expected one wall and no proxies in the combined file")
    if len([s for s in model.by_type("IfcBuildingStorey") if s.Name == level.Label]) != 1:
        failures.append("expected one shared Level 2 storey")
    voids = model.by_type("IfcRelVoidsElement")
    if len(voids) != 1 or len(model.by_type("IfcOpeningElement")) != 1:
        failures.append("expected a single IFC opening and void relationship")
    elif not voids[0].RelatingBuildingElement.is_a("IfcWall") or not voids[0].RelatedOpeningElement.Representation:
        failures.append("missing host wall or opening geometry")
    else:
        # Check the opening's placement in metres, independent of IFC file units.
        import ifcopenshell.geom

        settings = ifcopenshell.geom.settings()
        settings.set(settings.USE_WORLD_COORDS, True)
        geometry = ifcopenshell.geom.create_shape(settings, voids[0].RelatedOpeningElement)
        vertices = geometry.geometry.verts
        if any(abs((max(vertices[i::3]) + min(vertices[i::3])) / 2 - 3.0) > 0.002 for i in (0, 2)):
            failures.append("exported opening is off the duct axis")
    cutter = hole.Shape.copy()
    remove_opening(hole)
    if abs(wall.Shape.Volume - uncut) > 1e-3:
        failures.append("removing the opening did not restore the wall")

    # An unrelated void can already cover the crossing. Eligibility still
    # comes from the wall's underlying solid, and that void must survive.
    unrelated = doc.addObject("Part::Feature", "UnrelatedSubtraction")
    unrelated.Shape = cutter
    wall.Subtractions = [unrelated]
    doc.recompute()
    pre_cut_volume = wall.Shape.Volume
    covered_opening = create_opening(run, wall)
    remove_opening(covered_opening)
    if wall.Subtractions != [unrelated] or abs(wall.Shape.Volume - pre_cut_volume) > 1e-3:
        failures.append("creating or removing an opening changed the unrelated void")

    if any(obj.Name.startswith("HVACIfcExport") for obj in doc.Objects):
        failures.append("temporary IFC bodies left in document")

    failures.extend(check_opening_geometry(run))
    failures.extend(check_fitting_and_slab_voids(out_dir))

    summary = {
        "airflow_warnings": result.warnings,
        "report": {k: v for k, v in vars(reports[0]).items()},
        "first": {k: (v if k != "elements" else sorted(set(map(str, v.values())))) for k, v in first.items()},
        "failures": failures,
    }
    print(json.dumps(summary, indent=1, default=str))
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        code = main(sys.argv)
    except Exception:
        traceback.print_exc()
        code = 2
    print("EXIT", code)
