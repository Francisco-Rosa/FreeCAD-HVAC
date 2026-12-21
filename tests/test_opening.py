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

"""Opening sizing, source validation and BIM references."""

from types import SimpleNamespace

import pytest

from freecad.HVAC.core import Opening
from freecad.HVAC.core._opening_envelope import outer_layer
from freecad.HVAC.core.Construction import ConstructionLayer
from freecad.HVAC.core.Opening import HVACOpening, find_opening, host_solid, matching_openings, section


def duct(profile):
    layers = [
        ConstructionLayer("liner", ["acoustic_liner"], thickness_mm=4),
        ConstructionLayer("shell", ["structural_shell"], thickness_mm=1),
        ConstructionLayer("insulation", ["thermal_insulation"], thickness_mm=25),
    ]
    construction = SimpleNamespace(layers=lambda: layers)
    return SimpleNamespace(
        Profile=profile,
        PathKind="straight",
        Width=400,
        Height=250,
        Diameter=300,
        Proxy=SimpleNamespace(getConstruction=lambda: construction),
    )


@pytest.mark.parametrize("profile", ["Rectangular", "Oval"])
def test_sizing_uses_full_construction_and_clearance_per_side(profile):
    assert section(duct(profile), "Automatic", 25, True) == (profile, {"Width": 510, "Height": 360})


def test_omitting_insulation_keeps_shell_and_liner():
    assert section(duct("Circular"), "Automatic", 0, False) == ("Circular", {"Diameter": 310})


def test_forced_profiles_enclose_source():
    assert section(duct("Circular"), "Rectangular", 10, True) == ("Rectangular", {"Width": 380, "Height": 380})
    assert section(duct("Oval"), "Circular", 10, True) == ("Circular", {"Diameter": 480})
    assert section(duct("Rectangular"), "Circular", 10, True)[1]["Diameter"] == pytest.approx((480**2 + 330**2) ** 0.5)


def test_invalid_or_missing_segment():
    source = duct("Circular")
    with pytest.raises(ValueError):
        section(source, "Automatic", -1, True)
    source.PathKind = "curved"
    for invalid in [source, None, duct("Unknown")]:
        with pytest.raises(ValueError):
            section(invalid, "Automatic", 5, True)


def test_enable_keeps_other_subtractions_and_prevents_duplicates():
    other = object()
    host = SimpleNamespace(Subtractions=[other])
    opening = SimpleNamespace(
        Proxy=HVACOpening.__new__(HVACOpening),
        OpeningHost=host,
        Document=SimpleNamespace(Restoring=False),
        Enabled=True,
    )
    source = SimpleNamespace(InList=[other, opening])
    opening.Source = source
    for _ in range(2):
        opening.Proxy.onChanged(opening, "Enabled")
    assert host.Subtractions == [other, opening]
    opening.Enabled = False
    opening.Proxy.onChanged(opening, "Enabled")
    assert host.Subtractions == [other]
    assert find_opening(source, host) is opening


def test_uncut_host_uses_bim_geometry_without_changing_live_subtractions():
    class Shape:
        Solids = [object()]

        def isNull(self):
            return False

        def isValid(self):
            return True

    class Wall:
        def execute(self, obj):
            assert obj.Subtractions == []
            assert obj.InListRecursive == []
            obj.Shape = Shape()
            obj.Placement = "computed placement"
            self.built = True

    cut = object()
    shape = object()
    host = SimpleNamespace(Proxy=Wall(), Shape=shape, Subtractions=[cut], InListRecursive=[])
    uncut = host_solid(host)
    assert uncut.Placement == "computed placement"
    assert host.Shape is shape
    assert host.Subtractions == [cut]
    assert not hasattr(host.Proxy, "built")


def test_selection_filters_stored_links_and_includes_explicit_openings():
    a, b = object(), object()
    wall, slab = object(), object()

    def opening(source, host, enabled=True):
        return SimpleNamespace(Proxy=HVACOpening.__new__(HVACOpening), Source=source, OpeningHost=host, Enabled=enabled)

    aw = opening(a, wall, False)
    aslab = opening(a, slab)
    bw = opening(b, wall)
    doc = SimpleNamespace(Objects=[aw, aslab, bw, object()])
    assert matching_openings(doc, [a], [], []) == [aw, aslab]
    assert matching_openings(doc, [], [wall], []) == [aw, bw]
    assert matching_openings(doc, [a], [wall], []) == [aw]
    assert matching_openings(doc, [a], [wall], [bw]) == [aw, bw]
    assert matching_openings(doc, [], [], [aslab]) == [aslab]
    assert not matching_openings(doc, [], [], [])


def test_fitting_layer_selection_uses_declared_order_and_insulation_setting():
    layers = [
        ConstructionLayer("casing", ["structural_shell"], shape=object(), thickness_mm=1),
        ConstructionLayer("wrap", ["thermal_insulation"], shape=object(), thickness_mm=20),
        ConstructionLayer("optional_skin", ["structural_shell"], thickness_mm=0),
    ]
    construction = SimpleNamespace(layers=lambda: layers)
    assert outer_layer(construction, True) is layers[1]
    assert outer_layer(construction, False) is layers[0]


def test_missing_outer_layer_is_reported_instead_of_using_a_smaller_layer():
    layers = [
        ConstructionLayer("casing", ["structural_shell"], shape=object(), thickness_mm=1),
        ConstructionLayer("wrap", ["thermal_insulation"], thickness_mm=20),
    ]
    assert outer_layer(SimpleNamespace(layers=lambda: layers), True) is layers[1]


@pytest.mark.parametrize("explicit_pair", [False, True])
@pytest.mark.parametrize("missing_outer_layer", [False, True])
def test_distant_fitting_is_filtered_before_building_cutter(monkeypatch, explicit_pair, missing_outer_layer):
    box = SimpleNamespace(intersect=lambda other: False)
    shape = SimpleNamespace(isNull=lambda: False, BoundBox=box)
    layers = [ConstructionLayer("casing", ["structural_shell"], shape=shape, thickness_mm=1)]
    if missing_outer_layer:
        layers.append(ConstructionLayer("wrap", ["thermal_insulation"], thickness_mm=20))
    source = SimpleNamespace(
        InList=[], Proxy=SimpleNamespace(getConstruction=lambda: SimpleNamespace(layers=lambda: layers))
    )
    host = object()
    doc = SimpleNamespace(Objects=[source, host], recompute=lambda: None)
    monkeypatch.setattr(Opening, "is_source", lambda obj: obj is source)
    monkeypatch.setattr(Opening.hvaclib, "isDuctSegment", lambda obj: False)
    monkeypatch.setattr(Opening.hvaclib, "isDuctComponent", lambda obj: obj is source)
    monkeypatch.setattr(Opening, "_checked_host", lambda obj: SimpleNamespace(BoundBox=object()))
    monkeypatch.setattr(Opening, "_cutter", lambda *args: pytest.fail("Distant fitting should not build a cutter"))

    created, removed, skipped = Opening.create_selected(doc, [source] if explicit_pair else [], [host], [])
    assert (created, removed) == (0, 0)
    assert bool(skipped) == explicit_pair


@pytest.mark.parametrize(
    "fitting_type, overlap, blocked",
    [("TRANSITION", 0, False), ("TRANSITION", 40, False), ("TRANSITION", 100, True), ("FIREDAMPER", 0, True)],
)
def test_adjacent_cuts_require_duplicate_volume_unless_preserving_damper_recess(
    monkeypatch, fitting_type, overlap, blocked
):
    fitting = SimpleNamespace(PredefinedType=fitting_type)
    duct = object()
    host, host_solid = object(), object()
    duct_cut = SimpleNamespace(Volume=100, isNull=lambda: False, distToShape=lambda other: (0,))
    fitting_cut = SimpleNamespace(Volume=150, isNull=lambda: False)
    opening = SimpleNamespace(
        Proxy=HVACOpening.__new__(HVACOpening),
        OpeningHost=host,
        Source=fitting,
        Shape=fitting_cut,
        Label="Fitting opening",
    )

    def penetration(first, second):
        if second is host_solid:
            return first
        return SimpleNamespace(Volume=overlap, isNull=lambda: not overlap)

    monkeypatch.setattr(Opening.hvaclib, "isDuctComponent", lambda obj: obj is fitting)
    monkeypatch.setattr(
        Opening, "_adjacent_duct_and_fitting", lambda source, other: source is duct and other is fitting
    )
    monkeypatch.setattr(Opening, "penetration", penetration)
    if blocked:
        with pytest.raises(ValueError, match="already defines|fire damper defines"):
            Opening._check_adjacent_openings(duct, host, host_solid, duct_cut, [opening])
    else:
        Opening._check_adjacent_openings(duct, host, host_solid, duct_cut, [opening])
