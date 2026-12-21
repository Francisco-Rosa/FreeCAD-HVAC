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

"""Draw and pick the penetration on the opening's own view object."""

import FreeCAD
import Part
from pivy import coin
from PySide import QtCore

from ..core.Opening import HVACOpening, host_solid, is_host, penetration, shape_in_world
from ..utils import hvaclib

_MODE = "Opening overlay"
_META_KEY = "HVACShowOpeningOverlays"
_pending = set()


def overlays_visible(doc):
    return doc.Meta.get(_META_KEY, "1") == "1"


def set_overlays_visible(doc, visible):
    meta = doc.Meta
    meta[_META_KEY] = "1" if visible else "0"
    doc.Meta = meta
    for obj in doc.Objects:
        if isinstance(getattr(obj, "Proxy", None), HVACOpening):
            ensure_view_provider(obj).refresh()


def _refresh(doc_name, obj_name):
    _pending.discard((doc_name, obj_name))
    doc = FreeCAD.listDocuments().get(doc_name)
    obj = doc.getObject(obj_name) if doc is not None else None
    if obj is not None and isinstance(getattr(obj, "Proxy", None), HVACOpening):
        ensure_view_provider(obj).refresh()


def _queue_refresh(obj):
    key = (obj.Document.Name, obj.Name)
    if key not in _pending:
        _pending.add(key)
        QtCore.QTimer.singleShot(0, lambda: _refresh(*key))


class _HostViewObserver:
    def slotChangedObject(self, obj, prop):
        if prop not in ("Shape", "Subtractions", "Placement") or not is_host(obj):
            return
        for opening in obj.Document.Objects:
            if isinstance(getattr(opening, "Proxy", None), HVACOpening) and opening.OpeningHost == obj:
                _queue_refresh(opening)


def ensure_view_provider(obj):
    proxy = obj.ViewObject.Proxy
    if not isinstance(proxy, OpeningViewProvider):
        proxy = OpeningViewProvider(obj.ViewObject)
    return proxy


class OpeningViewProvider:
    def __init__(self, vobj):
        vobj.Proxy = self

    def attach(self, vobj):
        self.view = vobj
        self.scene = coin.SoSeparator()
        vobj.addDisplayMode(self.scene, _MODE)
        _queue_refresh(vobj.Object)

    def getDisplayModes(self, vobj):
        return [_MODE]

    def getDefaultDisplayMode(self):
        return _MODE

    def setDisplayMode(self, mode):
        return _MODE

    def getElementPicked(self, point):
        # Coin triangles and lines do not identify subelements of the BIM cutter.
        return ""

    def getIcon(self):
        return hvaclib.get_icon_path("CreateOpening.svg")

    def dumps(self):
        return None

    def loads(self, state):
        pass

    def updateData(self, obj, prop):
        if prop in ("Shape", "OpeningHost", "Enabled"):
            _queue_refresh(obj)

    def refresh(self):
        vobj = self.view
        obj = vobj.Object
        self.scene.removeAllChildren()
        vobj.DisplayMode = _MODE
        vobj.Visibility = overlays_visible(obj.Document)
        if not vobj.Visibility or obj.OpeningHost is None:
            return

        # The scene uses the opening's local coordinates. Read the host here
        # so moving it never adds a host dependency to the cutter.
        try:
            shape = penetration(shape_in_world(obj, obj.Shape), host_solid(obj.OpeningHost))
            if shape.isNull() or not shape.Solids:
                return
            shape.Placement = obj.getGlobalPlacement().inverse().multiply(shape.Placement)
            self._draw(shape)
        except (Part.OCCError, ValueError, AttributeError, RuntimeError) as error:
            FreeCAD.Console.PrintWarning(f"{obj.Label}: could not draw opening overlay ({error})\n")

    def _draw(self, shape):
        # Fill the solid with triangles, then draw only its actual edges.
        points, triangles = shape.tessellate(0.5)
        fill = coin.SoSeparator()
        light = coin.SoLightModel()
        light.model = coin.SoLightModel.BASE_COLOR
        fill.addChild(light)
        material = coin.SoMaterial()
        material.diffuseColor.setValue(0.1, 0.85, 1.0)
        material.transparency.setValue(0.75)
        fill.addChild(material)
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), [tuple(point) for point in points])
        fill.addChild(coords)
        faces = coin.SoIndexedFaceSet()
        indices = [index for triangle in triangles for index in (*triangle, -1)]
        faces.coordIndex.setValues(0, len(indices), indices)
        fill.addChild(faces)
        self.scene.addChild(fill)

        outline = coin.SoSeparator()
        outline.addChild(light)
        # The host's cut edge shares this position. Bias the outline toward
        # the camera just enough to keep it bright over the native edge.
        depth = coin.SoDepthBuffer()
        depth.range.setValue(0.0, 0.9999)
        outline.addChild(depth)
        color = coin.SoBaseColor()
        color.rgb.setValue(0.1, 0.95, 1.0)
        outline.addChild(color)
        style = coin.SoDrawStyle()
        style.lineWidth = 3
        outline.addChild(style)
        lines = [edge.discretize(Deflection=0.5) for edge in shape.Edges]
        points = [tuple(point) for line in lines for point in line]
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), points)
        outline.addChild(coords)
        edges = coin.SoLineSet()
        edges.numVertices.setValues(0, len(lines), [len(line) for line in lines])
        outline.addChild(edges)
        self.scene.addChild(outline)


FreeCAD.addDocumentObserver(_HostViewObserver())
