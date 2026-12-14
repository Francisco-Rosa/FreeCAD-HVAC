# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the HVAC addon.

"""Selection and file safety for combined BIM exports."""

from types import SimpleNamespace

import pytest

from freecad.HVAC.ifc import export
from freecad.HVAC.utils import hvaclib


def test_building_objects_preserve_bim_groups_without_duplicate_ducts(monkeypatch):
    wall = SimpleNamespace(Name="Wall", IfcType="Wall")
    level = SimpleNamespace(Name="Floor", IfcType="Building Storey", Group=[wall])
    duct = SimpleNamespace(Name="Duct", IfcType="Duct Segment")
    network = SimpleNamespace(Name="Supply", Group=[duct])
    monkeypatch.setattr(hvaclib, "isDuctNetwork", lambda obj: obj is network)
    monkeypatch.setattr(hvaclib, "isDuctSegment", lambda obj: obj is duct)
    mixed = SimpleNamespace(Name="Mixed", Label="Mixed", IfcType="Building", Group=[network, level])
    objects, warnings = export.building_objects([mixed, level, wall, duct])
    assert objects == [wall, level]
    assert warnings == ["Mixed"]


def test_failed_enrichment_preserves_previous_export(tmp_path, monkeypatch):
    target = tmp_path / "building.ifc"
    target.write_text("previous")

    def fail(networks, path, bim_objects):
        path.write_text("incomplete")
        raise RuntimeError("failed enrichment")

    monkeypatch.setattr(export, "_export_networks", fail)
    with pytest.raises(RuntimeError, match="failed enrichment"):
        export.export_networks([], target)
    assert target.read_text() == "previous"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("type_id", ["Part::FeaturePython", "Part::Part2DObjectPython"])
def test_draft_routes_supported_by_round_trip(type_id):
    route = SimpleNamespace(TypeId=type_id, Proxy=SimpleNamespace(Type="Wire"))
    assert hvaclib.isWire(route)
    route.Proxy.Type = "Other"
    assert not hvaclib.isWire(route)
