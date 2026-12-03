"""HVAC equipment (ROADMAP 6.5): summary arithmetic and result collection."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import conftest  # noqa: F401 -- installs FreeCAD stubs
from freecad.HVAC.core import Equipment as eq


def _port(function, flow, worst, port="P", network="N"):
    return {"port": port, "function": function, "network": network, "flow_lps": flow, "worst_path_pa": worst}


def test_summary_adds_flows_and_fan_duties():
    ports = [
        _port("SupplyOutlet", 1000.0, 250.0),
        _port("SupplyOutlet", 500.0, 300.0),
        _port("ReturnInlet", 1200.0, 120.0),
        _port("OutdoorAirInlet", 300.0, 40.0),
    ]
    s = eq.equipment_summary(ports, internal_pressure_drop_pa=350.0)
    assert s["supply_lps"] == 1500.0 and s["return_lps"] == 1200.0
    assert s["outdoor_air_lps"] == 300.0 and not s["outdoor_air_is_estimate"]
    assert s["supply_fan_pa"] == pytest.approx(350.0 + 300.0 + 40.0)
    assert s["return_fan_pa"] == pytest.approx(120.0)


def test_outdoor_air_estimated_as_supply_minus_return():
    s = eq.equipment_summary([_port("SupplyOutlet", 1000.0, 200.0), _port("ReturnInlet", 800.0, 90.0)])
    assert s["outdoor_air_lps"] == pytest.approx(200.0) and s["outdoor_air_is_estimate"]


def test_uncalculated_networks_give_no_figures():
    s = eq.equipment_summary([_port("SupplyOutlet", None, None)])
    assert s["supply_lps"] is None and s["supply_fan_pa"] is None and s["return_fan_pa"] is None
    lines = eq.report_lines([_port("SupplyOutlet", None, None)], s)
    assert "-" in lines[0] and len(lines) == 3


class _Obj(SimpleNamespace):
    pass


def test_update_from_airflow_collects_this_network_and_keeps_the_others():
    doc = SimpleNamespace()
    supply_marker = _Obj(
        Name="PortS",
        Label="Supply",
        PropertiesList=["PortProfile", "EquipmentPortFunction"],
        EquipmentPortFunction="SupplyOutlet",
    )
    return_marker = _Obj(
        Name="PortR",
        Label="Return",
        PropertiesList=["PortProfile", "EquipmentPortFunction"],
        EquipmentPortFunction="ReturnInlet",
    )
    objects = {"PortS": supply_marker, "PortR": return_marker}
    doc.getObject = objects.get
    previous = {"PortR": _port("ReturnInlet", 900.0, 110.0, port="Return", network="RetNet")}
    equipment = _Obj(
        EquipmentType=eq.HVACEquipment.TYPE,
        Document=doc,
        Connections=["PortS|SupNet|node-1", "PortR|RetNet|node-9"],
        PortResultsJson=json.dumps(previous),
        InternalPressureDrop=300.0,
    )
    doc.Objects = [equipment]
    terminal = object()
    net = SimpleNamespace(
        Name="SupNet", Document=doc, Proxy=SimpleNamespace(collectJunctionObjects=lambda: {"node-1": terminal})
    )
    result = SimpleNamespace(
        components=[
            SimpleNamespace(
                junctions=[SimpleNamespace(obj=terminal, total_flow_lps=1000.0)], critical_pressure_pa=220.0
            )
        ]
    )
    eq.update_from_airflow(net, result)
    assert equipment.SupplyAirflow == 1000.0 and equipment.ReturnAirflow == 900.0
    assert equipment.OutdoorAirflow == pytest.approx(100.0)
    assert equipment.SupplyFanStatic == pytest.approx(520.0)
    assert equipment.ReturnFanStatic == pytest.approx(110.0)
    assert any("supply minus return" in line for line in equipment.Report)


def _marker(name, label):
    return _Obj(Name=name, Label=label, PropertiesList=["PortProfile"])


def test_equipment_ports_are_the_markers_inside_the_part_itself():
    # New equipment is the App::Part: its own members are its ports.
    port_b, port_a = _marker("P2", "B"), _marker("P1", "A")
    body = _Obj(Name="Body", Label="Body", PropertiesList=["Shape"])
    part = _Obj(Name="Part", Label="AHU", OutListRecursive=[body, port_b, port_a], EquipmentType=eq.HVACEquipment.TYPE)
    assert eq.model_of(part) is part
    assert eq.equipment_ports(part) == [port_a, port_b]


def test_an_older_equipment_object_reads_its_ports_through_model():
    port = _marker("P1", "A")
    model = _Obj(Name="Part", Label="AHU", OutListRecursive=[port])
    legacy = _Obj(Name="Equipment", Label="Equipment", Model=model, EquipmentType=eq.HVACEquipment.TYPE)
    assert eq.model_of(legacy) is model
    assert eq.equipment_ports(legacy) == [port]


def test_equipment_of_marker_finds_the_owning_equipment():
    port = _marker("P1", "A")
    stray = _marker("P9", "Z")
    part = _Obj(Name="Part", Label="AHU", OutListRecursive=[port], EquipmentType=eq.HVACEquipment.TYPE)
    other = _Obj(Name="Box", Label="Box", OutListRecursive=[stray])
    doc = SimpleNamespace(Objects=[other, part])
    port.Document = doc
    stray.Document = doc
    assert eq.equipment_of_marker(port) is part
    assert eq.equipment_of_marker(stray) is None


def test_attachment_rotation_is_read_relative_to_the_duct_frame(monkeypatch):
    vec = eq.FreeCAD.Vector
    junction = _Obj(AnalysisJson='{"connected_ports":[{"direction":[1,0,0]}]}')
    monkeypatch.setattr(eq, "_duct_frame", lambda end: (None, vec(0, 1, 0), vec(0, 0, 1), vec(1, 0, 0)))
    placement = _Obj(Rotation=_Obj(multVec=lambda _: vec(0, 1, -1)))
    marker = _Obj(getGlobalPlacement=lambda: placement)

    assert eq.attachment_rotation(junction, marker) == pytest.approx(-45.0)


def test_place_and_connect_uses_the_route_point_and_tangent(monkeypatch):
    doc = object()
    model = _Obj(Placement="original")
    equipment = _Obj(Document=doc, Model=model)
    marker = _marker("P1", "Discharge")
    end = {"direction": [0, 1, 0], "profile_x_axis": [0, 0, 1], "position": [500, 20, 0]}
    junction = _Obj(
        Document=doc, NodeKey="N1", CenterPoint=(500, 0, 0), AnalysisJson=json.dumps({"connected_ports": [end]})
    )
    net = _Obj(Name="Network", Proxy=_Obj(requestSync=Mock()))
    monkeypatch.setattr(eq, "_connection_network", lambda *_: net)
    monkeypatch.setattr(eq, "connected_port", lambda _: None)
    placement = Mock(return_value="aligned")
    monkeypatch.setattr(eq, "_placement_at_duct", placement)

    def connect(selected_equipment, selected_marker, selected_junction):
        assert (selected_equipment, selected_marker, selected_junction) == (equipment, marker, junction)
        assert model.Placement == "aligned"
        return ["System mismatch"]

    monkeypatch.setattr(eq, "connect", connect)
    assert eq.place_and_connect(equipment, marker, junction, rotation_degrees=30.0) == ["System mismatch"]
    placement.assert_called_once_with(end, junction.CenterPoint, model, marker, 30.0)
    net.Proxy.requestSync.assert_called_once_with(force_recompute=True)


@pytest.mark.parametrize(
    ("connections", "occupied", "message"),
    [(["P2|OtherNetwork|N2"], None, "would disturb"), ([], _marker("P3", "Other"), "already connected")],
)
def test_place_and_connect_protects_existing_connections(monkeypatch, connections, occupied, message):
    doc = object()
    original = _Obj(isSame=Mock(return_value=False))
    equipment = _Obj(Document=doc, Connections=connections, Placement=original)
    junction = _Obj(
        Document=doc, NodeKey="N1", CenterPoint=(500, 0, 0), AnalysisJson='{"connected_ports":[{"direction":[1,0,0]}]}'
    )
    monkeypatch.setattr(eq, "_connection_network", lambda *_: _Obj(Name="Network"))
    monkeypatch.setattr(eq, "connected_port", lambda _: occupied)
    monkeypatch.setattr(eq, "_placement_at_duct", lambda *_: object())

    with pytest.raises(ValueError, match=message):
        eq.place_and_connect(equipment, _marker("P1", "Discharge"), junction)

    assert equipment.Placement is original
    assert equipment.Connections == connections


def test_replacing_attachment_releases_the_old_terminal(monkeypatch):
    from freecad.HVAC.core.Network import DuctNetwork

    doc = object()
    equipment = _Obj(Document=doc, Connections=["P1|Network|N1"], Placement="old placement")
    primary = _Obj(TypeId=eq.CONNECTION_TYPE_ID)
    previous = _Obj(NodeKey="N1", FlowBoundary="Auto", Proxy=_Obj(getPrimaryComponent=lambda: primary))
    junction = _Obj(
        Document=doc, NodeKey="N2", CenterPoint=(500, 0, 0), AnalysisJson='{"connected_ports":[{"direction":[1,0,0]}]}'
    )
    net = _Obj(Name="Network", Proxy=_Obj(requestSync=Mock()))
    monkeypatch.setattr(eq, "_connection_network", lambda *_: net)
    monkeypatch.setattr(eq, "connection_terminal", lambda *_: previous)
    monkeypatch.setattr(eq, "connected_port", lambda _: None)
    monkeypatch.setattr(eq, "_placement_at_duct", lambda *_: "new placement")
    monkeypatch.setattr(DuctNetwork, "getOwnerNetwork", lambda _: net)

    def connect(equipment, port, junction):
        equipment.Connections.append(f"{port.Name}|Network|{junction.NodeKey}")
        return []

    monkeypatch.setattr(eq, "connect", connect)
    replacing = eq.connections_of(equipment)[0]
    assert eq.place_and_connect(equipment, _marker("P2", "New"), junction, replacing=replacing) == []
    assert equipment.Connections == ["P2|Network|N2"]
    assert equipment.Placement == "new placement"
    assert previous.FlowBoundary == "Fixed"
    assert primary.TypeId == ""
    net.Proxy.requestSync.assert_called_once_with(force_recompute=True)


def test_replacing_attachment_can_keep_another_attachment_if_placement_matches(monkeypatch):
    doc = object()
    original = _Obj(isSame=Mock(return_value=True))
    equipment = _Obj(Document=doc, Connections=["P1|Network|N1", "P2|Other|N2"], Placement=original)
    old_port = _marker("P1", "Old")
    junction = _Obj(
        Document=doc, NodeKey="N1", CenterPoint=(500, 0, 0), AnalysisJson='{"connected_ports":[{"direction":[1,0,0]}]}'
    )
    net = _Obj(Name="Network", Proxy=_Obj(requestSync=Mock()))
    monkeypatch.setattr(eq, "_connection_network", lambda *_: net)
    monkeypatch.setattr(eq, "connection_terminal", lambda *_: junction)
    monkeypatch.setattr(eq, "connected_port", lambda _: old_port)
    monkeypatch.setattr(eq, "_placement_at_duct", lambda *_: "candidate placement")

    def connect(equipment, port, junction):
        equipment.Connections = ["P2|Other|N2", f"{port.Name}|Network|{junction.NodeKey}"]
        return []

    monkeypatch.setattr(eq, "connect", connect)
    replacing = eq.connections_of(equipment)[0]
    assert eq.place_and_connect(equipment, _marker("P3", "New"), junction, replacing=replacing) == []
    assert equipment.Connections == ["P2|Other|N2", "P3|Network|N1"]
    assert equipment.Placement is original
    original.isSame.assert_called_once_with("candidate placement", 1e-6)


def test_rotating_an_existing_attachment_rebuilds_the_collar_without_reconnecting(monkeypatch):
    doc = object()
    equipment = _Obj(Document=doc, Connections=["P1|Network|N1"], Placement="original")
    marker = _marker("P1", "Discharge")
    primary = _Obj(touch=Mock())
    junction = _Obj(
        Document=doc,
        NodeKey="N1",
        CenterPoint=(500, 0, 0),
        AnalysisJson='{"connected_ports":[{"direction":[1,0,0]}]}',
        Proxy=_Obj(getPrimaryComponent=lambda: primary),
    )
    net = _Obj(Name="Network", Proxy=_Obj(requestSync=Mock()))
    monkeypatch.setattr(eq, "_connection_network", lambda *_: net)
    monkeypatch.setattr(eq, "connection_terminal", lambda *_: junction)
    monkeypatch.setattr(eq, "connected_port", lambda _: marker)
    placement = Mock(return_value="rotated")
    monkeypatch.setattr(eq, "_placement_at_duct", placement)
    monkeypatch.setattr(eq, "connect", Mock())
    existing = eq.connections_of(equipment)[0]

    assert eq.place_and_connect(equipment, marker, junction, replacing=existing) == []
    assert equipment.Placement == "original"
    placement.assert_not_called()
    assert eq.place_and_connect(equipment, marker, junction, replacing=existing, rotation_degrees=45.0) == []
    assert equipment.Placement == "rotated"
    assert equipment.Connections == ["P1|Network|N1"]
    eq.connect.assert_not_called()
    primary.touch.assert_called_once_with()
    net.Proxy.requestSync.assert_called_once_with(force_recompute=True)
