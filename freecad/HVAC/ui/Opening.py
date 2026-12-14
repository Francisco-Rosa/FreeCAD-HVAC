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

"""Create or remove one parametric BIM opening in an undo transaction."""

import FreeCAD
import FreeCADGui as Gui
from PySide import QtWidgets

from ..core import Opening
from ..utils import hvaclib


def _tr(text):
    return FreeCAD.Qt.translate("HVAC_Opening", text)


def _pair():
    """Accept either selection order and ignore subelement names."""
    objects = Gui.Selection.getSelection()
    if len(objects) == 2:
        duct, host = objects
        if Opening.is_host(duct):
            duct, host = host, duct
        if hvaclib.isDuctSegment(duct) and Opening.is_host(host) and duct.Document == host.Document:
            return duct, host
    return None


def _selected_opening():
    objects = Gui.Selection.getSelection()
    if len(objects) == 1 and isinstance(getattr(objects[0], "Proxy", None), Opening.HVACOpening):
        return objects[0]
    pair = _pair()
    return Opening.find_opening(*pair) if pair else None


def _apply(doc, title, operation, *args):
    doc.openTransaction(title)
    try:
        operation(*args)
        doc.commitTransaction()
    except Exception as error:
        doc.abortTransaction()
        doc.recompute()
        QtWidgets.QMessageBox.warning(Gui.getMainWindow(), title, str(error))


class CommandCreateOpening:
    def GetResources(self):
        return {
            "Pixmap": hvaclib.get_icon_path("CreateOpening.svg"),
            "MenuText": _tr("Create Opening"),
            "ToolTip": _tr("Select a straight duct and a BIM wall or slab to cut an opening."),
        }

    def IsActive(self):
        return Gui.ActiveDocument is not None and _pair() is not None

    def Activated(self):
        pair = _pair()
        if not pair:
            return
        source, host = pair
        dialog = QtWidgets.QDialog(Gui.getMainWindow())
        dialog.setWindowTitle(_tr("Create Opening"))
        form = QtWidgets.QFormLayout(dialog)
        profile = QtWidgets.QComboBox()
        profile.addItems([_tr(name) for name in Opening.SHAPES])
        form.addRow(_tr("Opening shape"), profile)
        clearance = QtWidgets.QDoubleSpinBox()
        clearance.setRange(0, 1000000)
        clearance.setValue(25)
        clearance.setSuffix(" mm")
        form.addRow(_tr("Clearance per side"), clearance)
        insulation = QtWidgets.QCheckBox(_tr("Include thermal insulation"))
        insulation.setChecked(True)
        form.addRow(insulation)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec_() == QtWidgets.QDialog.Accepted:
            _apply(
                source.Document,
                dialog.windowTitle(),
                Opening.create_opening,
                source,
                host,
                clearance.value(),
                Opening.SHAPES[profile.currentIndex()],
                insulation.isChecked(),
            )


class CommandRemoveOpening:
    def GetResources(self):
        return {
            "Pixmap": hvaclib.get_icon_path("RemoveOpening.svg"),
            "MenuText": _tr("Remove Opening"),
            "ToolTip": _tr("Select the opening or its duct and host to restore the wall or slab."),
        }

    def IsActive(self):
        return Gui.ActiveDocument is not None and _selected_opening() is not None

    def Activated(self):
        opening = _selected_opening()
        if opening is not None:
            _apply(opening.Document, _tr("Remove Opening"), Opening.remove_opening, opening)
