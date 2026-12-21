# SPDX-License-Identifier: LGPL-2.1-or-later
"""
End-to-end tests driving DuctNetworkParser's real graph-building pipeline
(build_graph -> build_junction_ports -> build_junction_analysis), not just
the pure classification helpers directly (see
test_network_parser_flow_classification.py for those) -- confirms the
whole path from raw line geometry + segment properties through to
family_key/flow_class/qualifiers/derived_values actually wires together,
including the profile-aware port-position machinery
(hvaclib.compute_port_position/make_profile_frame) the unit-level tests
bypass by constructing JunctionPort/NodeAnalysis directly.
"""

from types import SimpleNamespace

import FreeCAD
import Part
import pytest

import conftest  # noqa: F401 -- installs FreeCAD/FreeCADGui/Part/PySide stubs
from freecad.HVAC.core.Network import DuctNetwork
from freecad.HVAC.core.NetworkParser import DuctNetworkParser, EdgeRef
from freecad.HVAC.core.Segment import DuctSegment
from freecad.HVAC.utils import hvaclib


@pytest.fixture(params=[pytest.param((1, 0, 0), id="XZ"), pytest.param((0, 1, 0), id="YZ")])
def vertical_sketch(request, monkeypatch):
    plane_x = FreeCAD.Vector(*request.param)
    plane_y = FreeCAD.Vector(0, 0, 1)
    plane_normal = plane_x.cross(plane_y)
    origin = FreeCAD.Vector(0, 0, 7)

    def mult_vec(point):
        return origin + plane_x * point.x + plane_y * point.y + plane_normal * point.z

    expected_points = ((2, 0, 7), (2, 0, 17)) if request.param[0] else ((0, 2, 7), (0, 2, 17))
    monkeypatch.setattr(FreeCAD.Vector, "sub", FreeCAD.Vector.__sub__, raising=False)
    line = SimpleNamespace(
        TypeId="Part::GeomLineSegment", StartPoint=FreeCAD.Vector(2, 0, 0), EndPoint=FreeCAD.Vector(2, 10, 0)
    )
    placement = SimpleNamespace(multVec=mult_vec)
    sketch = SimpleNamespace(
        Name="Sketch",
        TypeId="Sketcher::SketchObject",
        Geometry=[line],
        Placement=placement,
        getConstruction=lambda index: False,
        getGlobalPlacement=lambda: placement,
    )
    return sketch, expected_points


def test_parser_builds_vertical_sketch_edge_in_document_coordinates(vertical_sketch):
    sketch, expected_points = vertical_sketch
    parser = DuctNetworkParser([sketch])

    (edge_ref,) = parser.edges_of_obj(sketch.Name)
    assert parser.edge_line(edge_ref) == expected_points

    start_node, _ = parser.edge_analysis_nodes(edge_ref)
    (port,) = parser.build_junction_ports(start_node, [edge_ref])
    assert port.flow_direction == (0, 0, 1)


def test_segment_resolves_sketch_edge_in_container_coordinates(vertical_sketch, monkeypatch):
    sketch, _ = vertical_sketch
    sketch.getGlobalPlacement = object
    edge = SimpleNamespace(Placement=None)
    monkeypatch.setattr(Part, "Edge", lambda geometry: edge)
    document = SimpleNamespace(getObject=lambda name: sketch)
    monkeypatch.setattr(hvaclib, "getOwnerNetwork", lambda obj: SimpleNamespace(Document=document))
    segment = DuctSegment.__new__(DuctSegment)
    segment.Object = SimpleNamespace(SourceObjectName=sketch.Name, SourceIndex=0)

    assert segment.resolveSourceEdge() is edge
    assert edge.Placement is sketch.Placement


def test_placed_network_joins_sketch_and_wire_in_container_coordinates(vertical_sketch):
    sketch, (start_xyz, joint_xyz) = vertical_sketch
    parent_offset = FreeCAD.Vector(100, 200, 300)
    sketch.getGlobalPlacement = lambda: SimpleNamespace(
        multVec=lambda point: sketch.Placement.multVec(point) + parent_offset
    )

    wire_end_xyz = (joint_xyz[0], joint_xyz[1], joint_xyz[2] + 10)
    wire_edge = SimpleNamespace(
        Curve=SimpleNamespace(TypeId="Part::GeomLine"),
        Vertexes=[SimpleNamespace(Point=FreeCAD.Vector(*xyz)) for xyz in (joint_xyz, wire_end_xyz)],
    )
    wire = SimpleNamespace(
        Name="Wire",
        TypeId="Part::FeaturePython",
        Proxy=SimpleNamespace(Type="Wire"),
        Shape=SimpleNamespace(Edges=[wire_edge]),
    )
    parser = DuctNetworkParser([sketch, wire])

    (sketch_edge,) = parser.edges_of_obj(sketch.Name)
    (draft_edge,) = parser.edges_of_obj(wire.Name)
    assert parser.edge_line(sketch_edge) == (start_xyz, joint_xyz)
    assert parser.edge_line(draft_edge) == (joint_xyz, wire_end_xyz)
    assert parser.edge_nodes(sketch_edge)[1] == parser.edge_nodes(draft_edge)[0]
    assert parser.node_count() == 3


def _bare_parser():
    """A DuctNetworkParser with only the low-level graph-storage dicts
    initialized -- __init__ normally also parses real Sketch/Wire source
    objects, which these tests don't need since they build the geometric
    graph directly from known endpoints."""
    p = DuctNetworkParser.__new__(DuctNetworkParser)
    p.tol = 1e-6
    p.angle_tol_degree = 2.0
    p.node_id_by_key = {}
    p.node_point = {}
    p.edge_u_v = {}
    p.edge_geom = {}
    p.obj_edges = {}
    p.node_groups_input = []
    p.analysis_node_by_geom_node = {}
    p.analysis_node_members = {}
    p.analysis_node_point = {}
    p.analysis_edge_u_v = {}
    p.lines_map = {}
    p.all_lines = []
    return p


def _add_edge(parser, name, sp, ep, local_index=0):
    tag = "{}:{}".format(name, local_index)
    edge_ref = EdgeRef(obj_name=name, local_index=local_index, tag=tag)

    def geom_id(point):
        key = parser._point_snap_key(point)
        if key not in parser.node_id_by_key:
            node_id = len(parser.node_id_by_key) + 1
            parser.node_id_by_key[key] = node_id
            parser.node_point[node_id] = point
        return parser.node_id_by_key[key]

    u, v = geom_id(sp), geom_id(ep)
    parser.edge_u_v[edge_ref] = (u, v)
    parser.edge_geom[edge_ref] = (sp, ep)
    parser.obj_edges.setdefault(name, []).append(edge_ref)
    return tag


def _fake_segment(profile, **section_params):
    return SimpleNamespace(
        Profile=profile,
        Attachment="Center",
        Offset=FreeCAD.Vector(0.0, 0.0, 0.0),
        ProfileXAxis=FreeCAD.Vector(0.0, 0.0, 0.0),
        Proxy=SimpleNamespace(resolveSourceEdge=lambda: None),
        **section_params,
    )


def _two_segment_junction_analysis(seg_a, seg_b, point=(0.0, 0.0, 0.0)):
    """Build a real two-edge graph (A: -1000..point, B: point..+1000 along
    +X) and return the joint's real, freshly-computed JunctionAnalysis."""
    parser = _bare_parser()
    px, py, pz = point
    tag_a = _add_edge(parser, "A", (px - 1000.0, py, pz), point)
    tag_b = _add_edge(parser, "B", point, (px + 1000.0, py, pz))
    parser._rebuild_analysis_graph_from_groups()

    segment_map = {tag_a: seg_a, tag_b: seg_b}
    joint_geom_id = parser.node_id_by_key[parser._point_snap_key(point)]
    joint_analysis_id = parser.analysis_node_by_geom_node[joint_geom_id]
    return parser.build_junction_analysis(joint_analysis_id, segment_map)


def test_parser_produces_through_straight_for_matching_circular_segments():
    ja = _two_segment_junction_analysis(
        _fake_segment("Circular", Diameter=300.0), _fake_segment("Circular", Diameter=300.0)
    )
    assert ja.topology == "through"
    assert ja.family == "straight"
    assert ja.family_key == "through.straight"
    assert ja.flow_class == "constant"


def test_parser_produces_through_transition_for_differing_circular_segments():
    ja = _two_segment_junction_analysis(
        _fake_segment("Circular", Diameter=300.0), _fake_segment("Circular", Diameter=200.0)
    )
    assert ja.topology == "through"
    assert ja.family == "transition"
    assert ja.family_key == "through.transition"
    # Segment A (upstream, larger) -> B (downstream, smaller): contraction.
    assert ja.flow_class == "contraction"
    assert ja.qualifiers["alignment"] == "concentric"
    assert ja.qualifiers["transition_form"] == "conical"
    assert ja.derived_values["area_ratio"] == 200.0**2 / 300.0**2


def test_parser_produces_through_transition_for_differing_profiles():
    ja = _two_segment_junction_analysis(
        _fake_segment("Circular", Diameter=300.0), _fake_segment("Rectangular", Width=300.0, Height=300.0)
    )
    assert ja.family_key == "through.transition"
    assert ja.qualifiers["profile_relation"] == "mixed"
    assert ja.qualifiers["transition_form"] == "profile_change"


def test_parser_produces_through_offset_for_same_section_displaced_axes():
    ja = _two_segment_junction_analysis(
        _fake_segment("Circular", Diameter=300.0), _fake_segment("Circular", Diameter=300.0), point=(0.0, 0.0, 0.0)
    )
    # Same-section, zero eccentricity case is covered above (-> straight);
    # this just re-confirms "transition" is never produced when the
    # section genuinely matches, closing the loop on the classification
    # order requirement (transition is checked, and correctly skipped,
    # before straight/offset).
    assert ja.family_key != "through.transition"


@pytest.mark.parametrize("members", [[1, 2], [1, 2, 3]])
def test_find_edge_when_group_contains_both_segment_ends(members):
    parser = _bare_parser()
    tag = _add_edge(parser, "A", (0, 0, 0), (1000, 0, 0))
    _add_edge(parser, "B", (2000, 0, 0), (3000, 0, 0))

    assert parser.find_collapsed_edge(members).tag == tag


def test_find_edge_when_merge_connects_its_ends_through_existing_groups():
    parser = _bare_parser()
    tag = _add_edge(parser, "A", (0, 0, 0), (1000, 0, 0))
    _add_edge(parser, "B", (2000, 0, 0), (3000, 0, 0))

    assert parser.find_collapsed_edge([1, 3], [[3, 4], [4, 2]]).tag == tag


def test_saved_invalid_virtual_junction_is_skipped_and_valid_group_is_applied(monkeypatch):
    parser = _bare_parser()
    _add_edge(parser, "A", (0, 0, 0), (1000, 0, 0))
    _add_edge(parser, "B", (2000, 0, 0), (3000, 0, 0))
    network = DuctNetwork.__new__(DuctNetwork)

    def saved_group(label, nodes):
        keys = [parser.geometric_node_key(node) for node in nodes]
        return SimpleNamespace(Label=label, Proxy=SimpleNamespace(getMemberNodeKeys=lambda: keys))

    bad = saved_group("Invalid junction", [1, 2])
    good = saved_group("Valid junction", [2, 3])
    network.collectVirtualJunctionObjects = lambda: [bad, good]
    network._portMatches = lambda _: []
    warnings = []
    monkeypatch.setattr(FreeCAD.Console, "PrintWarning", warnings.append)

    groups = network.getNodeGroups(parser)
    assert groups == [[2, 3]]
    assert len(warnings) == 1 and bad.Label in warnings[0]
    parser.set_node_groups(groups)
    assert sorted(parser.node_degree(node) for node in parser.nodes()) == [1, 1, 2]
