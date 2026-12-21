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

"""Run the opening commands directly against the current selection."""

from collections import Counter

import FreeCAD
import FreeCADGui as Gui

from ..core import Opening
from ..utils import hvaclib


def _tr(text):
    return FreeCAD.Qt.translate("HVAC_Opening", text)


def _selection():
    doc = FreeCAD.ActiveDocument
    objects = [obj for obj in Gui.Selection.getSelection() if obj.Document == doc]
    return doc, Opening.selection_groups(objects)


def has_opening_selection():
    return any(_selection()[1])


def _run(title, operation):
    doc, groups = _selection()
    if doc is None:
        return
    doc.openTransaction(title)
    try:
        created, removed, skipped = operation(doc, *groups)
        doc.commitTransaction()
    except Exception as error:
        doc.abortTransaction()
        doc.recompute()
        FreeCAD.Console.PrintError(_tr("{} failed: {}").format(title, error) + "\n")
        return

    summary = _tr("Openings: {} created, {} removed, {} skipped.").format(created, removed, len(skipped))
    if operation == Opening.create_selected and not created and not skipped:
        summary += " " + _tr("No HVAC crossings found for the selection.")
    Gui.getMainWindow().statusBar().showMessage(summary, 8000)
    FreeCAD.Console.PrintMessage(summary + "\n")
    for reason, count in Counter(skipped).items():
        FreeCAD.Console.PrintWarning(f"  {count} × {reason}\n")


class CommandCreateOpening:
    def GetResources(self):
        return {
            "Pixmap": hvaclib.get_icon_path("CreateOpening.svg"),
            "MenuText": _tr("Create Openings"),
            "ToolTip": _tr("Cut openings at crossings for the selected ducts, fittings, walls or slabs."),
        }

    def IsActive(self):
        doc, (sources, hosts, _) = _selection()
        return doc is not None and bool(sources or hosts)

    def Activated(self):
        if self.IsActive():
            _run(_tr("Create Openings"), Opening.create_selected)


class CommandRemoveOpening:
    def GetResources(self):
        return {
            "Pixmap": hvaclib.get_icon_path("RemoveOpening.svg"),
            "MenuText": _tr("Remove Openings"),
            "ToolTip": _tr(
                "Remove selected openings or openings linked to the selected ducts, fittings, walls or slabs."
            ),
        }

    def IsActive(self):
        doc, (sources, hosts, openings) = _selection()
        return doc is not None and bool(
            openings or (sources or hosts) and Opening.matching_openings(doc, sources, hosts, openings)
        )

    def Activated(self):
        if self.IsActive():
            _run(_tr("Remove Openings"), Opening.remove_selected)
