# -*- coding: utf-8 -*-
import copy
import glob
import hashlib
import json
import os
import re
import time

from PySide2 import QtCore, QtGui, QtWidgets

try:
    import hou
except Exception:
    hou = None

from ..core import abc_parser, config
from ..core.cloth_data import ClothAssetData
from ..core.node_manager import NodeManager
from ..core.preset_manager import PresetManager
from ..core.vellum_param_manager import VellumParamManager
from ..core.wedge_manager import WedgeManager
from .parm_editor import HoudiniParmEditor


_TOOL_WINDOW = None

try:
    string_types = (basestring,)
except NameError:
    string_types = (str,)


class CollapsiblePane(QtWidgets.QFrame):
    """Small Houdini-like pane wrapper that can collapse inside a splitter."""

    def __init__(self, title, content, parent=None, collapsible=True, fixed_width=None):
        super(CollapsiblePane, self).__init__(parent)
        self._title = title
        self._content = content
        self._collapsed = False
        self._collapsible = bool(collapsible)
        self._fixed_width = fixed_width
        self._expanded_minimum_width = 120
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        if fixed_width:
            self._expanded_minimum_width = int(fixed_width)
            self.setFixedWidth(int(fixed_width))
        else:
            self.setMinimumWidth(self._expanded_minimum_width)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)

        header = QtWidgets.QWidget()
        header_layout = QtWidgets.QHBoxLayout(header)
        header_layout.setContentsMargins(2, 0, 2, 0)
        header_layout.setSpacing(4)
        self.toggle_button = QtWidgets.QToolButton()
        self.toggle_button.setText("◀")
        self.toggle_button.setToolTip("Collapse / expand {}".format(title))
        self.toggle_button.clicked.connect(self.toggle_collapsed)
        if not self._collapsible:
            self.toggle_button.setVisible(False)
        self.title_label = QtWidgets.QLabel(title)
        self.title_label.setStyleSheet("QLabel { color: #cccccc; }")
        header_layout.addWidget(self.toggle_button)
        header_layout.addWidget(self.title_label, 1)
        layout.addWidget(header)

        if isinstance(content, QtWidgets.QGroupBox):
            content.setTitle("")
        layout.addWidget(content, 1)

    def toggle_collapsed(self):
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed):
        if not self._collapsible:
            self._collapsed = False
            self._content.show()
            self.title_label.show()
            if self._fixed_width:
                self.setFixedWidth(int(self._fixed_width))
            return
        collapsed = bool(collapsed)
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        if collapsed:
            self._expanded_minimum_width = max(self.minimumWidth(), 120)
            self._content.hide()
            self.title_label.hide()
            self.toggle_button.setText("▶")
            self.setMinimumWidth(30)
            self.setMaximumWidth(34)
            self.setToolTip(self._title)
        else:
            self.setMaximumWidth(16777215)
            if self._fixed_width:
                self.setFixedWidth(int(self._fixed_width))
            else:
                self.setMinimumWidth(self._expanded_minimum_width)
            self._content.show()
            self.title_label.show()
            self.toggle_button.setText("◀")
            self.setToolTip("")

    def is_collapsed(self):
        return self._collapsed

    def is_collapsible(self):
        return self._collapsible

    def preferred_width(self, collapsed=False):
        if self._fixed_width and (not collapsed or not self._collapsible):
            return int(self._fixed_width)
        return 32 if collapsed else self._expanded_minimum_width


def _resolve_graphic_image_path(image_path):
    """Resolve a layout image path without requiring a machine-specific path."""
    path = str(image_path or "").strip()
    if not path:
        return ""
    if os.path.isabs(path):
        return os.path.normpath(path)
    return os.path.normpath(os.path.join(config.PACKAGE_DIR, path))


def _portable_graphic_image_path(image_path):
    """Store package-owned graphic assets relative to the tool package."""
    resolved = _resolve_graphic_image_path(image_path)
    if not resolved:
        return ""
    try:
        relative = os.path.relpath(resolved, config.PACKAGE_DIR)
    except ValueError:
        return resolved.replace("\\", "/")
    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
        return resolved.replace("\\", "/")
    return relative.replace("\\", "/")


def _portable_graphic_zones(zones):
    """Copy zones and normalize only their serialised image references."""
    result = copy.deepcopy(zones or [])
    for zone in result:
        if zone.get("image_path"):
            zone["image_path"] = _portable_graphic_image_path(zone["image_path"])
    return result


class ClothPartMapWidget(QtWidgets.QWidget):
    partSelected = QtCore.Signal(str)
    zoneSelected = QtCore.Signal(str)
    layoutChanged = QtCore.Signal()

    def __init__(self, parent=None):
        super(ClothPartMapWidget, self).__init__(parent)
        self.setMinimumHeight(150)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        self.active_part = ""
        self.available_parts = []
        self._zones = []
        self._layout_zones = self.default_layout_zones()
        self._editable = False
        self._selected_zone_id = ""
        self._drag_zone_id = ""
        self._drag_start_pos = None
        self._drag_start_rect = None
        self._part_labels = {
            "coat": "Coat",
            "shirt": "Shirt",
            "sleeve": "Sleeve",
            "skirt": "Skirt",
            "pants": "Pants",
            "belt": "Belt",
            "scarf": "Scarf"
        }

    @staticmethod
    def default_layout_zones():
        return [
            {"id": "scarf", "part": "scarf", "label": "Scarf", "shape": "rounded", "rect": [0.35, 0.08, 0.30, 0.11], "color": "#4a6073"},
            {"id": "sleeve_l", "part": "sleeve", "label": "Sleeve", "shape": "rounded", "rect": [0.14, 0.26, 0.15, 0.39], "color": "#4a6073"},
            {"id": "sleeve_r", "part": "sleeve", "label": "Sleeve", "shape": "rounded", "rect": [0.71, 0.26, 0.15, 0.39], "color": "#4a6073"},
            {"id": "coat", "part": "coat", "label": "Coat", "shape": "rounded", "rect": [0.30, 0.24, 0.40, 0.37], "color": "#4a6073"},
            {"id": "belt", "part": "belt", "label": "Belt", "shape": "rect", "rect": [0.31, 0.63, 0.38, 0.11], "color": "#4a6073"},
            {"id": "skirt", "part": "skirt", "label": "Skirt", "shape": "rounded", "rect": [0.31, 0.76, 0.38, 0.22], "color": "#4a6073"},
            {"id": "pants_l", "part": "pants", "label": "Pants", "shape": "rounded", "rect": [0.32, 0.76, 0.17, 0.28], "color": "#4a6073"},
            {"id": "pants_r", "part": "pants", "label": "Pants", "shape": "rounded", "rect": [0.51, 0.76, 0.17, 0.28], "color": "#4a6073"},
        ]

    def set_layout_zones(self, zones):
        self._layout_zones = copy.deepcopy(
            self.default_layout_zones() if zones is None else zones
        )
        if self._selected_zone_id and not self._zone_data_by_id(self._selected_zone_id):
            self._selected_zone_id = ""
        self.update()

    def layout_zones(self):
        return copy.deepcopy(self._layout_zones)

    def set_editable(self, editable):
        self._editable = bool(editable)
        self.setCursor(QtCore.Qt.OpenHandCursor if self._editable else QtCore.Qt.ArrowCursor)
        self.update()

    def selected_zone_id(self):
        return self._selected_zone_id

    def set_selected_zone(self, zone_id):
        self._selected_zone_id = zone_id or ""
        self.update()

    def set_parts(self, part_names):
        self.available_parts = sorted(part_names)
        self.update()

    def set_active_part(self, part_name):
        self.active_part = part_name
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.fillRect(self.rect(), QtGui.QColor(42, 42, 42))

        self._zones = self._build_zones()
        for zone in self._zones:
            self._paint_zone(painter, zone)

    def mousePressEvent(self, event):
        for zone in reversed(self._zones):
            if self._zone_contains_point(zone, event.pos()):
                self._selected_zone_id = zone["id"]
                self.zoneSelected.emit(zone["id"])
                if self._editable:
                    self._drag_zone_id = zone["id"]
                    self._drag_start_pos = event.pos()
                    self._drag_start_rect = QtCore.QRect(zone["rect"])
                    self.setCursor(QtCore.Qt.ClosedHandCursor)
                    self.update()
                    return
                if self.available_parts and zone["part"] not in self.available_parts:
                    return
                self.partSelected.emit(zone["part"])
                return
        super(ClothPartMapWidget, self).mousePressEvent(event)

    def _zone_hit_rect(self, zone):
        if zone.get("shape") == "image" and zone.get("image_path"):
            pixmap = QtGui.QPixmap(_resolve_graphic_image_path(zone.get("image_path")))
            return self._image_target_rect(zone["rect"], pixmap, zone.get("image_aspect_ratio"))
        return zone["rect"]

    def _zone_contains_point(self, zone, point):
        if zone.get("shape") != "image" or not zone.get("image_path"):
            return zone["rect"].contains(point)
        pixmap = QtGui.QPixmap(_resolve_graphic_image_path(zone.get("image_path")))
        target_rect = self._image_target_rect(zone["rect"], pixmap, zone.get("image_aspect_ratio"))
        return not pixmap.isNull() and target_rect.contains(point)

    def _image_has_useful_alpha(self, image):
        if image.isNull() or not image.hasAlphaChannel():
            return False
        step_x = max(1, image.width() // 24)
        step_y = max(1, image.height() // 24)
        for y in range(0, image.height(), step_y):
            for x in range(0, image.width(), step_x):
                if QtGui.qAlpha(image.pixel(x, y)) < 250:
                    return True
        return False

    def mouseMoveEvent(self, event):
        if not self._editable or not self._drag_zone_id or self._drag_start_pos is None:
            return super(ClothPartMapWidget, self).mouseMoveEvent(event)
        zone_data = self._zone_data_by_id(self._drag_zone_id)
        if not zone_data:
            return
        delta = event.pos() - self._drag_start_pos
        rect = QtCore.QRect(self._drag_start_rect)
        rect.translate(delta)
        rect = rect.intersected(self.rect())
        zone_data["rect"] = self._rect_to_normalized(rect)
        self.layoutChanged.emit()
        self.update()

    def mouseReleaseEvent(self, event):
        if self._drag_zone_id:
            self._drag_zone_id = ""
            self._drag_start_pos = None
            self._drag_start_rect = None
            self.setCursor(QtCore.Qt.OpenHandCursor if self._editable else QtCore.Qt.ArrowCursor)
            self.layoutChanged.emit()
            return
        super(ClothPartMapWidget, self).mouseReleaseEvent(event)

    def _build_zones(self):
        zones = []
        for zone_data in self._layout_zones:
            zone = copy.deepcopy(zone_data)
            zone["rect"] = self._normalized_to_rect(zone_data.get("rect", [0.1, 0.1, 0.2, 0.2]))
            zones.append(zone)
        return zones

    def _paint_zone(self, painter, zone):
        zone_id = zone.get("id", "")
        part = zone["part"]
        rect = zone["rect"]
        active = part == self.active_part
        available = not self.available_parts or part in self.available_parts
        if not available:
            base = QtGui.QColor(55, 55, 55)
            border = QtGui.QColor(70, 70, 70)
            text_color = QtGui.QColor(120, 120, 120)
        else:
            base = QtGui.QColor(zone.get("color", "#4a6073")) if not active else QtGui.QColor(120, 166, 210)
            border = QtGui.QColor(150, 176, 198) if active else QtGui.QColor(92, 92, 92)
            text_color = QtGui.QColor(230, 230, 230)
        if self._editable and zone_id == self._selected_zone_id:
            border = QtGui.QColor(255, 210, 90)

        painter.setPen(QtGui.QPen(border, 2.2 if self._editable and zone_id == self._selected_zone_id else 1.4))
        shape = zone.get("shape", "rounded")
        image_path = zone.get("image_path", "")
        if shape == "image" and image_path:
            pixmap = QtGui.QPixmap(_resolve_graphic_image_path(image_path))
            if not pixmap.isNull():
                target_rect = self._image_target_rect(rect, pixmap, zone.get("image_aspect_ratio"))
                painter.drawPixmap(target_rect, pixmap)
                painter.setBrush(QtCore.Qt.NoBrush)
                painter.drawRect(target_rect)
            else:
                painter.setBrush(base)
                painter.drawRect(rect)
        elif shape == "rect":
            painter.setBrush(base)
            painter.drawRect(rect)
        else:
            painter.setBrush(base)
            painter.drawRoundedRect(rect, 5, 5)

        painter.setPen(text_color)
        font = painter.font()
        font.setPointSize(8)
        painter.setFont(font)
        painter.drawText(rect, QtCore.Qt.AlignCenter, zone.get("label") or self._part_labels.get(part, part))

    def _image_target_rect(self, rect, pixmap, aspect_ratio=None):
        if pixmap.isNull() and not aspect_ratio:
            return rect
        try:
            ratio = float(aspect_ratio)
        except (TypeError, ValueError):
            ratio = 0.0
        if ratio <= 0.0:
            ratio = float(pixmap.width()) / float(max(1, pixmap.height()))
        target_w = rect.width()
        target_h = int(float(target_w) / ratio)
        if target_h > rect.height():
            target_h = rect.height()
            target_w = int(float(target_h) * ratio)
        return QtCore.QRect(
            rect.x() + (rect.width() - target_w) // 2,
            rect.y() + (rect.height() - target_h) // 2,
            target_w,
            target_h
        )

    def _normalized_to_rect(self, values):
        x, y, w, h = list(values or [0.1, 0.1, 0.2, 0.2])[:4]
        return QtCore.QRect(
            int(float(x) * self.width()),
            int(float(y) * self.height()),
            max(8, int(float(w) * self.width())),
            max(8, int(float(h) * self.height()))
        )

    def _rect_to_normalized(self, rect):
        width = max(1, self.width())
        height = max(1, self.height())
        return [
            max(0.0, min(1.0, float(rect.x()) / width)),
            max(0.0, min(1.0, float(rect.y()) / height)),
            max(0.02, min(1.0, float(rect.width()) / width)),
            max(0.02, min(1.0, float(rect.height()) / height)),
        ]

    def _zone_data_by_id(self, zone_id):
        for zone in self._layout_zones:
            if zone.get("id") == zone_id:
                return zone
        return None


class NodeFlowMapWidget(QtWidgets.QWidget):
    nodeSelected = QtCore.Signal(str)

    def __init__(self, parent=None):
        super(NodeFlowMapWidget, self).__init__(parent)
        self.setMinimumHeight(185)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        self.node_status = {}
        self._zones = []
        self._steps = [
            ("attribute_wrangle", "1", "Attribute Wrangle", "disable collision"),
            ("attribute_paint", "2", "Attribute Paint", "paint glue"),
            ("constraint_group", "3", "Point Constraint Group", "pin source"),
        ]

    def set_node_status(self, node_status):
        self.node_status = dict(node_status or {})
        self.update()

    def set_steps(self, steps):
        self._steps = list(steps or [])
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.fillRect(self.rect(), QtGui.QColor(42, 42, 42))
        self._zones = self._build_zones()
        for index, zone in enumerate(self._zones):
            if index > 0:
                self._paint_link(painter, self._zones[index - 1]["rect"], zone["rect"])
            self._paint_zone(painter, zone)

    def mousePressEvent(self, event):
        for zone in self._zones:
            if zone["rect"].contains(event.pos()):
                if not zone.get("available", False):
                    return
                self.nodeSelected.emit(zone["key"])
                return
        super(NodeFlowMapWidget, self).mousePressEvent(event)

    def _build_zones(self):
        margin = 14
        gap = 16
        count = len(self._steps)
        usable_height = max(1, self.height() - margin * 2 - gap * (count - 1))
        node_height = max(42, min(56, usable_height // count))
        width = max(120, self.width() - margin * 2)
        zones = []
        y = margin
        for key, number, title, subtitle in self._steps:
            available = bool(self.node_status.get(key, {}).get("available", False))
            active = bool(self.node_status.get(key, {}).get("active", False))
            zones.append({
                "key": key,
                "number": number,
                "title": title,
                "subtitle": subtitle,
                "available": available,
                "active": active,
                "rect": QtCore.QRect(margin, y, width, node_height),
            })
            y += node_height + gap
        return zones

    def _paint_link(self, painter, previous_rect, rect):
        x = previous_rect.center().x()
        y1 = previous_rect.bottom()
        y2 = rect.top()
        painter.setPen(QtGui.QPen(QtGui.QColor(110, 110, 110), 1.4))
        painter.drawLine(x, y1 + 2, x, y2 - 2)
        painter.drawLine(x - 4, y2 - 7, x, y2 - 2)
        painter.drawLine(x + 4, y2 - 7, x, y2 - 2)

    def _paint_zone(self, painter, zone):
        rect = zone["rect"]
        if not zone["available"]:
            base = QtGui.QColor(55, 55, 55)
            border = QtGui.QColor(72, 72, 72)
            title_color = QtGui.QColor(130, 130, 130)
            subtitle_color = QtGui.QColor(95, 95, 95)
        else:
            base = QtGui.QColor(74, 96, 115) if not zone["active"] else QtGui.QColor(120, 166, 210)
            border = QtGui.QColor(145, 185, 215) if zone["active"] else QtGui.QColor(94, 112, 128)
            title_color = QtGui.QColor(235, 235, 235)
            subtitle_color = QtGui.QColor(190, 205, 215)

        painter.setPen(QtGui.QPen(border, 1.4))
        painter.setBrush(base)
        painter.drawRoundedRect(rect, 7, 7)

        number_rect = QtCore.QRect(rect.left() + 8, rect.top() + 8, 26, rect.height() - 16)
        painter.setPen(QtGui.QPen(border, 1.0))
        painter.setBrush(QtGui.QColor(38, 46, 54))
        painter.drawRoundedRect(number_rect, 5, 5)

        painter.setPen(title_color)
        font = painter.font()
        font.setBold(True)
        font.setPointSize(9)
        painter.setFont(font)
        painter.drawText(number_rect, QtCore.Qt.AlignCenter, zone["number"])
        painter.drawText(
            QtCore.QRect(rect.left() + 42, rect.top() + 7, rect.width() - 50, 20),
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            zone["title"]
        )

        painter.setPen(subtitle_color)
        font.setBold(False)
        font.setPointSize(8)
        painter.setFont(font)
        painter.drawText(
            QtCore.QRect(rect.left() + 42, rect.top() + 28, rect.width() - 50, 18),
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            zone["subtitle"]
        )


class ObjectPathPickerDialog(QtWidgets.QDialog):
    def __init__(self, object_paths, selected_paths=None, title="Pick Object Paths", parent=None):
        super(ObjectPathPickerDialog, self).__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(620, 460)
        self.selected_paths = []
        self._object_paths = object_paths or []
        selected_set = set(selected_paths or [])

        layout = QtWidgets.QVBoxLayout(self)
        self.search_edit = QtWidgets.QLineEdit()
        self.search_edit.setPlaceholderText("Filter object path...")
        self.search_edit.textChanged.connect(self._filter)
        layout.addWidget(self.search_edit)

        self.tree_widget = QtWidgets.QTreeWidget()
        self.tree_widget.setHeaderLabels(["Alembic Object", "Full Path"])
        self.tree_widget.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.tree_widget.setAlternatingRowColors(False)
        layout.addWidget(self.tree_widget)
        self._populate_tree(selected_set)

        btn_layout = QtWidgets.QHBoxLayout()
        btn_all = QtWidgets.QPushButton("All")
        btn_clear = QtWidgets.QPushButton("Clear")
        btn_ok = QtWidgets.QPushButton("OK")
        btn_cancel = QtWidgets.QPushButton("Cancel")
        btn_all.clicked.connect(self._select_all)
        btn_clear.clicked.connect(self.tree_widget.clearSelection)
        btn_ok.clicked.connect(self.accept)
        btn_cancel.clicked.connect(self.reject)
        btn_layout.addWidget(btn_all)
        btn_layout.addWidget(btn_clear)
        btn_layout.addStretch()
        btn_layout.addWidget(btn_ok)
        btn_layout.addWidget(btn_cancel)
        layout.addLayout(btn_layout)

    def _filter(self, text):
        lowered = text.lower()
        for index in range(self.tree_widget.topLevelItemCount()):
            self._filter_item(self.tree_widget.topLevelItem(index), lowered)

    def _select_all(self):
        iterator = QtWidgets.QTreeWidgetItemIterator(self.tree_widget)
        while iterator.value():
            item = iterator.value()
            if not item.isHidden():
                item.setSelected(True)
            iterator += 1

    def _populate_tree(self, selected_set):
        items_by_path = {}
        for object_path in sorted(set(self._object_paths)):
            normalized = object_path.replace("\\", "/").strip("/")
            if not normalized:
                continue
            parent = self.tree_widget.invisibleRootItem()
            current_parts = []
            for part in normalized.split("/"):
                current_parts.append(part)
                full_path = "/" + "/".join(current_parts)
                item = items_by_path.get(full_path)
                if item is None:
                    item = QtWidgets.QTreeWidgetItem([part, full_path])
                    item.setData(0, QtCore.Qt.UserRole, full_path)
                    parent.addChild(item)
                    items_by_path[full_path] = item
                parent = item
            items_by_path["/" + normalized].setSelected(object_path in selected_set)
        self.tree_widget.expandAll()
        self.tree_widget.resizeColumnToContents(0)

    def _filter_item(self, item, lowered, ancestor_matches=False):
        own_match = not lowered or lowered in item.text(0).lower() or lowered in item.text(1).lower()
        child_match = False
        for index in range(item.childCount()):
            if self._filter_item(item.child(index), lowered, ancestor_matches or own_match):
                child_match = True
        visible = ancestor_matches or own_match or child_match
        item.setHidden(not visible)
        return visible

    def accept(self):
        selected = []
        selected_items = [
            item.data(0, QtCore.Qt.UserRole)
            for item in self.tree_widget.selectedItems()
            if item.data(0, QtCore.Qt.UserRole)
        ]
        for object_path in self._object_paths:
            normalized = object_path.replace("\\", "/").rstrip("/")
            for selected_path in selected_items:
                selected_norm = str(selected_path).replace("\\", "/").rstrip("/")
                if normalized == selected_norm or normalized.startswith(selected_norm + "/"):
                    if object_path not in selected:
                        selected.append(object_path)
        self.selected_paths = selected
        super(ObjectPathPickerDialog, self).accept()


class NodePathConfigDialog(QtWidgets.QDialog):
    """Editor for fixed Houdini node and parameter mappings."""

    def __init__(self, node_config, node_manager, parent=None):
        super(NodePathConfigDialog, self).__init__(parent)
        self.setWindowTitle("Node Path Configuration")
        self.setMinimumSize(820, 620)
        self.setModal(False)
        self.setWindowModality(QtCore.Qt.NonModal)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self.node_config = copy.deepcopy(node_config or {})
        self.node_manager = node_manager
        self.fields = {}

        layout = QtWidgets.QVBoxLayout(self)
        tabs = QtWidgets.QTabWidget()
        tabs.addTab(self._build_abc_tab(), "ABC / Global")
        tabs.addTab(self._build_parts_tab(), "Cloth Parts")
        layout.addWidget(tabs)

        hint = QtWidgets.QLabel(
            "Pick uses the currently selected Houdini Network node. Pick and text edits "
            "immediately update node_paths.json and this scene's in-memory mapping. "
            "This window is non-modal, so you can leave it open while selecting nodes "
            "in Houdini's Network Editor. Save binds the configured entry nodes to "
            "the current HIP."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _build_abc_tab(self):
        content = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(content)
        global_group = QtWidgets.QGroupBox("Global Nodes")
        global_form = QtWidgets.QFormLayout(global_group)
        self._add_field(global_form, "Fallback Alembic", ("alembic_node",), True)
        self._add_field(global_form, "Full ABC Display", ("alembic_display",), True)
        self._add_field(global_form, "Role Info Null", ("role_info_node",), True)
        self._add_field(global_form, "Cloth Parts Root", ("cloth_parts_root",), True)
        self._add_field(global_form, "VLP Centriod Out", ("centriod_out",), True)
        self._add_field(global_form, "Collision VLP Trans", ("collision_vlp_trans",), True)
        self._add_field(global_form, "Collision File Cache", ("collision_filecache",), True)
        self._add_field(global_form, "Collision Out Null", ("collision_out",), True)
        self._add_field(global_form, "Vellum Solver", ("solver_node",), True)
        self._add_field(global_form, "Warp Output Source", ("warp_output_source",), True)
        self._add_field(global_form, "Warp Dynamic Source", ("warp_dynamic_source",), True)
        self._add_field(global_form, "Hair ABC Node", ("hair_abc_node",), True)
        self._add_field(global_form, "Hair Display Node", ("hair_display_node",), True)
        self._add_field(global_form, "Hair Root", ("hair_root",), True)
        self._add_field(global_form, "TOP Network", ("top_network",), True)
        layout.addWidget(global_group)

        for group_name in ("collision", "cloth", "output"):
            group = QtWidgets.QGroupBox("{} ABC".format(group_name.title()))
            form = QtWidgets.QFormLayout(group)
            base = ("abc_groups", group_name)
            self._add_field(form, "Alembic Node", base + ("alembic",), True)
            self._add_field(form, "Display Node", base + ("display",), True)
            layout.addWidget(group)
        layout.addStretch()
        return self._scroll_page(content)

    def _build_parts_tab(self):
        content = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(content)
        for part_name in sorted(self.node_config.get("parts", {})):
            group = QtWidgets.QGroupBox(part_name.title())
            form = QtWidgets.QFormLayout(group)
            base = ("parts", part_name)
            self._add_field(form, "Blast Node", base + ("blast",), True)
            self._add_field(form, "Display Null", base + ("display_null",), True)
            self._add_node_value_field(
                form, "Blast Group Value", base + ("blast",), base + ("blast_group_parm",), "group"
            )
            self._add_field(form, "Attribute Wrangle Node", base + ("attribute_wrangle",), True)
            self._add_node_value_field(
                form,
                "Wrangle Group Value",
                base + ("attribute_wrangle",),
                base + ("attribute_wrangle_group_parm",),
                "group"
            )
            self._add_field(form, "Attribute Paint Node", base + ("attribute_paint",), True)
            self._add_node_value_field(
                form,
                "Paint Attribute Value",
                base + ("attribute_paint",),
                base + ("attribute_paint_name_parm",),
                "attribname1"
            )
            self._add_field(form, "VLP Trans Node", base + ("vlp_trans",), True)
            self._add_field(form, "Cloth Out File Cache", base + ("cloth_cache",), True)
            self._add_field(form, "Retime Node", base + ("time_blend",), True)
            self._add_field(form, "Point Velocity Node", base + ("point_velocity",), True)
            self._add_field(form, "Primitive Group Node", base + ("primitive_group",), True)
            self._add_node_value_field(
                form,
                "Primitive Group Name",
                base + ("primitive_group",),
                base + ("primitive_group_parm",),
                "groupname"
            )
            self._add_node_value_field(
                form,
                "Primitive Base Value",
                base + ("primitive_group",),
                base + ("primitive_group_base_parm",),
                "basegroup"
            )
            self._add_field(form, "Constraint Group Node", base + ("constraint_group",), True)
            self._add_node_value_field(
                form,
                "Constraint Group Name",
                base + ("constraint_group",),
                base + ("constraint_group_parm",),
                "groupname"
            )
            self._add_node_value_field(
                form,
                "Constraint Base Value",
                base + ("constraint_group",),
                base + ("constraint_group_base_parm",),
                "basegroup"
            )
            self._add_field(form, "Vellum Cloth Node", base + ("vellumcloth",), True)
            self._add_field(form, "Attach Constraint Node", base + ("vellumconstraint_attach",), True)
            self._add_field(form, "Pin Constraint Node", base + ("vellumconstraint_pin",), True)
            self._add_field(form, "Vellum Pack Node", base + ("vellumpack",), True)
            self._add_field(form, "Output Blast Node", base + ("output_blast",), True)
            self._add_field(form, "VLP Warp Node", base + ("vlp_warp",), True)
            layout.addWidget(group)
        layout.addStretch()
        return self._scroll_page(content)

    def _scroll_page(self, content):
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        return scroll

    def _add_field(self, form, label, key_path, is_node_path=False):
        edit = QtWidgets.QLineEdit(self._value_at(key_path))
        self.fields[key_path] = edit
        edit.editingFinished.connect(
            lambda target=edit, path=key_path: self._commit_field(target, path)
        )
        if not is_node_path:
            form.addRow(label, edit)
            return
        row = QtWidgets.QWidget()
        row_layout = QtWidgets.QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        pick = QtWidgets.QPushButton("Pick")
        pick.setMaximumWidth(70)
        pick.clicked.connect(
            lambda checked=False, target=edit, path=key_path: self._pick_node(target, path)
        )
        row_layout.addWidget(edit, 1)
        row_layout.addWidget(pick)
        form.addRow(label, row)

    def _add_node_value_field(self, form, label, node_key_path, parm_key_path, default_parm):
        node_path = self._value_at(node_key_path)
        parm_name = self._value_at(parm_key_path) or default_parm
        value = ""
        if node_path and parm_name:
            value = self.node_manager.get_node_parm(node_path, parm_name, "")
        edit = QtWidgets.QLineEdit(str(value))
        edit.setReadOnly(True)
        edit.setPlaceholderText("{} on {}".format(parm_name, node_path or "<unconfigured>"))
        edit.setToolTip("Read-only value of parameter '{}' on node '{}'.".format(
            parm_name, node_path or "<unconfigured>"
        ))
        edit.setStyleSheet("QLineEdit { color: #bbbbbb; }")
        form.addRow(label, edit)

    def _value_at(self, key_path):
        value = self.node_config
        for key in key_path:
            if not isinstance(value, dict):
                return ""
            value = value.get(key, {})
        return value if isinstance(value, string_types) else ""

    def _pick_node(self, edit, key_path):
        try:
            picked = self.node_manager.pick_node_path(edit.text().strip() or "/obj")
        except Exception as error:
            QtWidgets.QMessageBox.warning(
                self,
                "Pick Node Failed",
                str(error)
            )
            return
        if picked:
            edit.setText(picked)
            self._commit_field(edit, key_path)
            return
        QtWidgets.QMessageBox.information(
            self,
            "No Selected Node",
            "Select a node in Houdini's Network Editor first, then click Pick."
        )

    def _commit_field(self, edit, key_path):
        self._set_value_at(key_path, edit.text().strip())
        self._publish_node_config(save=True)

    def _publish_node_config(self, save=False):
        self.node_manager.node_config = self.node_config
        parent = self.parent()
        if parent is None or not hasattr(parent, "_apply_node_config"):
            return
        parent._apply_node_config(self.node_config, save=save)
        if save and hasattr(parent, "node_manager") and hasattr(parent, "_current_scene_tool_state"):
            parent.node_manager.save_tool_state_to_scene(
                parent._current_scene_tool_state()
            )
            if hasattr(parent, "_refresh_scene_role_name_edit"):
                parent._refresh_scene_role_name_edit()

    def _set_value_at(self, key_path, value):
        target = self.node_config
        for key in key_path[:-1]:
            target = target.setdefault(key, {})
        target[key_path[-1]] = value

    def accept(self):
        for key_path, edit in self.fields.items():
            self._set_value_at(key_path, edit.text().strip())
        self._publish_node_config(save=True)
        super(NodePathConfigDialog, self).accept()


class OutputMatchRulesDialog(QtWidgets.QDialog):
    def __init__(self, rules, parent=None):
        super(OutputMatchRulesDialog, self).__init__(parent)
        self.setWindowTitle("Output Match Rules")
        self.resize(720, 520)
        layout = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel(
            "Edit project-specific output matching rules as JSON. Regex rules run after exact "
            "basename matching and before built-in suffix/relaxed matching."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.editor = QtWidgets.QPlainTextEdit()
        self.editor.setPlainText(json.dumps(rules or {}, indent=2, sort_keys=True))
        layout.addWidget(self.editor, 1)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.rules = rules or {}

    def accept(self):
        try:
            parsed = json.loads(self.editor.toPlainText() or "{}")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Invalid JSON", str(exc))
            return
        if not isinstance(parsed, dict):
            QtWidgets.QMessageBox.warning(self, "Invalid Rules", "Rules JSON must be an object.")
            return
        self.rules = parsed
        super(OutputMatchRulesDialog, self).accept()


class ImageCropWidget(QtWidgets.QWidget):
    selectionChanged = QtCore.Signal()

    def __init__(self, pixmap, parent=None):
        super(ImageCropWidget, self).__init__(parent)
        self.pixmap = pixmap
        self._scaled_rect = QtCore.QRect()
        self._selection = QtCore.QRect()
        self._dragging = False
        self._start_pos = None
        self.setMinimumSize(520, 320)

    def selected_pixmap(self):
        if self.pixmap.isNull() or self._selection.isNull():
            return QtGui.QPixmap()
        image_rect = self._widget_rect_to_image_rect(self._selection.normalized())
        if image_rect.isNull():
            return QtGui.QPixmap()
        return self.pixmap.copy(image_rect)

    def selected_aspect_ratio(self):
        if self._selection.isNull():
            return 1.0
        selection = self._selection.normalized().intersected(self._scaled_rect)
        if selection.width() <= 0 or selection.height() <= 0:
            return 1.0
        return float(selection.width()) / float(selection.height())

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor(30, 30, 30))
        if self.pixmap.isNull():
            painter.setPen(QtGui.QColor(220, 220, 220))
            painter.drawText(self.rect(), QtCore.Qt.AlignCenter, "No screenshot available")
            return
        scaled = self.pixmap.scaled(
            self.size(),
            QtCore.Qt.KeepAspectRatio,
            QtCore.Qt.SmoothTransformation
        )
        self._scaled_rect = QtCore.QRect(
            (self.width() - scaled.width()) // 2,
            (self.height() - scaled.height()) // 2,
            scaled.width(),
            scaled.height()
        )
        painter.drawPixmap(self._scaled_rect.topLeft(), scaled)
        if not self._selection.isNull():
            selection = self._selection.normalized()
            painter.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 90))
            painter.drawPixmap(self._scaled_rect.topLeft(), scaled)
            painter.setPen(QtGui.QPen(QtGui.QColor(255, 220, 90), 2))
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawRect(selection)

    def mousePressEvent(self, event):
        if not self._scaled_rect.contains(event.pos()):
            return
        self._dragging = True
        self._start_pos = event.pos()
        self._selection = QtCore.QRect(self._start_pos, self._start_pos)
        self.update()

    def mouseMoveEvent(self, event):
        if not self._dragging or self._start_pos is None:
            return
        pos = event.pos()
        pos.setX(max(self._scaled_rect.left(), min(self._scaled_rect.right(), pos.x())))
        pos.setY(max(self._scaled_rect.top(), min(self._scaled_rect.bottom(), pos.y())))
        self._selection = QtCore.QRect(self._start_pos, pos)
        self.selectionChanged.emit()
        self.update()

    def mouseReleaseEvent(self, event):
        if self._dragging:
            self._dragging = False
            self.selectionChanged.emit()
            self.update()

    def _widget_rect_to_image_rect(self, widget_rect):
        if self._scaled_rect.isNull() or self.pixmap.isNull():
            return QtCore.QRect()
        selection = widget_rect.intersected(self._scaled_rect)
        if selection.width() < 2 or selection.height() < 2:
            return QtCore.QRect()
        scale_x = float(self.pixmap.width()) / max(1, self._scaled_rect.width())
        scale_y = float(self.pixmap.height()) / max(1, self._scaled_rect.height())
        return QtCore.QRect(
            int((selection.x() - self._scaled_rect.x()) * scale_x),
            int((selection.y() - self._scaled_rect.y()) * scale_y),
            int(selection.width() * scale_x),
            int(selection.height() * scale_y)
        ).intersected(self.pixmap.rect())


class ImageCropDialog(QtWidgets.QDialog):
    def __init__(self, pixmap, parent=None):
        super(ImageCropDialog, self).__init__(parent)
        self.setWindowTitle("Crop Viewport Capture")
        self.resize(760, 540)
        layout = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel("Drag a rectangle over the captured viewport image, then click Save Crop.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.crop_widget = ImageCropWidget(pixmap)
        layout.addWidget(self.crop_widget, 1)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def cropped_pixmap(self):
        return self.crop_widget.selected_pixmap()

    def crop_aspect_ratio(self):
        return self.crop_widget.selected_aspect_ratio()

    def accept(self):
        if self.cropped_pixmap().isNull():
            QtWidgets.QMessageBox.information(self, "No Crop", "Drag a crop rectangle first.")
            return
        super(ImageCropDialog, self).accept()


class ClothGraphicEditorDialog(QtWidgets.QDialog):
    def __init__(self, zones, part_names, parent=None):
        super(ClothGraphicEditorDialog, self).__init__(parent)
        self.setWindowTitle("Customize Cloth Graphic")
        self.resize(720, 420)
        self.zones = copy.deepcopy(zones or ClothPartMapWidget.default_layout_zones())
        self.part_names = sorted(part_names or [])

        main_layout = QtWidgets.QHBoxLayout(self)
        self.map_widget = ClothPartMapWidget()
        self.map_widget.setMinimumSize(420, 300)
        self.map_widget.set_editable(True)
        self.map_widget.set_parts(self.part_names)
        self.map_widget.set_layout_zones(self.zones)
        self.map_widget.zoneSelected.connect(self._on_zone_selected)
        self.map_widget.layoutChanged.connect(self._sync_from_widget)
        main_layout.addWidget(self.map_widget, 2)

        side = QtWidgets.QVBoxLayout()
        main_layout.addLayout(side, 1)
        side.addWidget(QtWidgets.QLabel("Graphic Elements"))
        self.zone_list = QtWidgets.QListWidget()
        side.addWidget(self.zone_list, 1)

        form = QtWidgets.QFormLayout()
        self.label_edit = QtWidgets.QLineEdit()
        self.part_combo = QtWidgets.QComboBox()
        self.part_combo.addItem("(Unbound)", "")
        for part_name in self.part_names:
            self.part_combo.addItem(part_name, part_name)
        self.shape_combo = QtWidgets.QComboBox()
        self.shape_combo.addItem("Rounded Rect", "rounded")
        self.shape_combo.addItem("Rectangle", "rect")
        self.shape_combo.addItem("Image", "image")
        form.addRow("Label", self.label_edit)
        form.addRow("Cloth Part", self.part_combo)
        form.addRow("Shape", self.shape_combo)
        self.x_spin = self._make_percent_spin()
        self.y_spin = self._make_percent_spin()
        self.w_spin = self._make_percent_spin(2.0)
        self.h_spin = self._make_percent_spin(2.0)
        geometry_row_1 = QtWidgets.QHBoxLayout()
        geometry_row_1.addWidget(QtWidgets.QLabel("X"))
        geometry_row_1.addWidget(self.x_spin)
        geometry_row_1.addWidget(QtWidgets.QLabel("Y"))
        geometry_row_1.addWidget(self.y_spin)
        geometry_row_2 = QtWidgets.QHBoxLayout()
        geometry_row_2.addWidget(QtWidgets.QLabel("W"))
        geometry_row_2.addWidget(self.w_spin)
        geometry_row_2.addWidget(QtWidgets.QLabel("H"))
        geometry_row_2.addWidget(self.h_spin)
        form.addRow("Position %", geometry_row_1)
        form.addRow("Size %", geometry_row_2)
        side.addLayout(form)

        row = QtWidgets.QHBoxLayout()
        self.btn_add = QtWidgets.QPushButton("Add Rect")
        self.btn_capture = QtWidgets.QPushButton("Capture Viewport Image")
        self.btn_delete = QtWidgets.QPushButton("Delete")
        row.addWidget(self.btn_add)
        row.addWidget(self.btn_capture)
        row.addWidget(self.btn_delete)
        side.addLayout(row)
        self.btn_reset = QtWidgets.QPushButton("Reset Default")
        side.addWidget(self.btn_reset)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel
        )
        side.addWidget(buttons)

        self.zone_list.currentItemChanged.connect(self._on_list_selection_changed)
        self.label_edit.editingFinished.connect(self._apply_form_to_zone)
        self.part_combo.currentIndexChanged.connect(self._apply_form_to_zone)
        self.shape_combo.currentIndexChanged.connect(self._apply_form_to_zone)
        for spin in (self.x_spin, self.y_spin, self.w_spin, self.h_spin):
            spin.valueChanged.connect(self._apply_form_to_zone)
        self.btn_add.clicked.connect(self._add_zone)
        self.btn_capture.clicked.connect(self._capture_viewport_image_zone)
        self.btn_delete.clicked.connect(self._delete_zone)
        self.btn_reset.clicked.connect(self._reset_default)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self._refresh_zone_list()

    def _make_percent_spin(self, minimum=0.0):
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(minimum, 100.0)
        spin.setDecimals(1)
        spin.setSingleStep(1.0)
        spin.setSuffix("%")
        return spin

    def result_zones(self):
        self._sync_from_widget()
        return copy.deepcopy(self.zones)

    def _sync_from_widget(self):
        self.zones = self.map_widget.layout_zones()
        self._load_selected_zone_to_form()

    def _refresh_zone_list(self):
        selected_id = self.map_widget.selected_zone_id()
        self.zone_list.blockSignals(True)
        self.zone_list.clear()
        for zone in self.zones:
            text = "{}  [{}]".format(zone.get("label") or zone.get("id"), zone.get("part") or "unbound")
            item = QtWidgets.QListWidgetItem(text)
            item.setData(QtCore.Qt.UserRole, zone.get("id"))
            self.zone_list.addItem(item)
            if zone.get("id") == selected_id:
                self.zone_list.setCurrentItem(item)
        self.zone_list.blockSignals(False)
        self._load_selected_zone_to_form()

    def _on_zone_selected(self, zone_id):
        for index in range(self.zone_list.count()):
            item = self.zone_list.item(index)
            if item.data(QtCore.Qt.UserRole) == zone_id:
                self.zone_list.setCurrentItem(item)
                break
        self._load_selected_zone_to_form()

    def _on_list_selection_changed(self, current, previous):
        zone_id = current.data(QtCore.Qt.UserRole) if current is not None else ""
        self.map_widget.set_selected_zone(zone_id)
        self._load_selected_zone_to_form()

    def _selected_zone(self):
        zone_id = self.map_widget.selected_zone_id()
        for zone in self.zones:
            if zone.get("id") == zone_id:
                return zone
        return None

    def _load_selected_zone_to_form(self):
        zone = self._selected_zone()
        self.label_edit.blockSignals(True)
        self.part_combo.blockSignals(True)
        self.shape_combo.blockSignals(True)
        for spin in (self.x_spin, self.y_spin, self.w_spin, self.h_spin):
            spin.blockSignals(True)
        if zone is None:
            self.label_edit.setText("")
            self.part_combo.setCurrentIndex(0)
            self.shape_combo.setCurrentIndex(0)
            for spin in (self.x_spin, self.y_spin, self.w_spin, self.h_spin):
                spin.setValue(0.0)
        else:
            self.label_edit.setText(zone.get("label", ""))
            index = self.part_combo.findData(zone.get("part", ""))
            self.part_combo.setCurrentIndex(index if index >= 0 else 0)
            shape_index = self.shape_combo.findData(zone.get("shape", "rounded"))
            self.shape_combo.setCurrentIndex(shape_index if shape_index >= 0 else 0)
            rect = list(zone.get("rect", [0.0, 0.0, 0.2, 0.2]))[:4]
            self.x_spin.setValue(float(rect[0]) * 100.0)
            self.y_spin.setValue(float(rect[1]) * 100.0)
            self.w_spin.setValue(float(rect[2]) * 100.0)
            self.h_spin.setValue(float(rect[3]) * 100.0)
        self.label_edit.blockSignals(False)
        self.part_combo.blockSignals(False)
        self.shape_combo.blockSignals(False)
        for spin in (self.x_spin, self.y_spin, self.w_spin, self.h_spin):
            spin.blockSignals(False)

    def _apply_form_to_zone(self):
        zone = self._selected_zone()
        if zone is None:
            return
        zone["label"] = self.label_edit.text().strip() or zone.get("id", "Part")
        zone["part"] = self.part_combo.currentData() or ""
        zone["shape"] = self.shape_combo.currentData() or "rounded"
        zone["rect"] = [
            self.x_spin.value() / 100.0,
            self.y_spin.value() / 100.0,
            self.w_spin.value() / 100.0,
            self.h_spin.value() / 100.0,
        ]
        selected = zone.get("id")
        self.map_widget.set_layout_zones(self.zones)
        self.map_widget.set_selected_zone(selected)
        self._refresh_zone_list()

    def _add_zone(self):
        zone_id = self._next_zone_id("zone")
        self.zones.append({
            "id": zone_id,
            "part": "",
            "label": "New Part",
            "shape": "rounded",
            "rect": [0.38, 0.34, 0.24, 0.18],
            "color": "#4a6073",
        })
        self.map_widget.set_layout_zones(self.zones)
        self.map_widget.set_selected_zone(zone_id)
        self._refresh_zone_list()

    def _capture_viewport_image_zone(self):
        pixmap = self._capture_screen_pixmap()
        if pixmap.isNull():
            QtWidgets.QMessageBox.warning(
                self,
                "Capture Failed",
                "Unable to capture the current screen. Make sure Houdini's viewport is visible."
            )
            return
        crop_dialog = ImageCropDialog(pixmap, self)
        if crop_dialog.exec_() != QtWidgets.QDialog.Accepted:
            return
        cropped = crop_dialog.cropped_pixmap()
        aspect_ratio = crop_dialog.crop_aspect_ratio()
        image_path = self._save_graphic_pixmap(cropped)
        if not image_path:
            return
        zone_id = self._next_zone_id("image")
        rect = self._default_image_rect(cropped, aspect_ratio)
        self.zones.append({
            "id": zone_id,
            "part": "",
            "label": "Image Part",
            "shape": "image",
            "image_path": image_path,
            "image_aspect_ratio": aspect_ratio,
            "rect": rect,
            "color": "#4a6073",
        })
        self.map_widget.set_layout_zones(self.zones)
        self.map_widget.set_selected_zone(zone_id)
        self._refresh_zone_list()

    def _default_image_rect(self, pixmap, aspect_ratio=None):
        try:
            ratio = float(aspect_ratio)
        except (TypeError, ValueError):
            ratio = 0.0
        if ratio <= 0.0:
            if pixmap.isNull() or pixmap.width() <= 0 or pixmap.height() <= 0:
                return [0.36, 0.28, 0.28, 0.28]
            ratio = float(pixmap.width()) / float(pixmap.height())
        width = 0.30
        height = width / ratio
        if height > 0.45:
            height = 0.45
            width = height * ratio
        width = max(0.05, min(0.80, width))
        height = max(0.05, min(0.80, height))
        return [
            max(0.0, min(1.0 - width, 0.5 - width / 2.0)),
            max(0.0, min(1.0 - height, 0.35 - height / 2.0)),
            width,
            height,
        ]

    def _capture_screen_pixmap(self):
        viewport_pixmap = self._capture_houdini_viewport_pixmap()
        if not viewport_pixmap.isNull():
            return viewport_pixmap
        self.hide()
        QtWidgets.QApplication.processEvents()
        time.sleep(0.2)
        QtWidgets.QApplication.processEvents()
        screen = QtWidgets.QApplication.screenAt(QtGui.QCursor.pos())
        if screen is None:
            screen = QtWidgets.QApplication.primaryScreen()
        pixmap = QtGui.QPixmap()
        if screen is not None:
            pixmap = screen.grabWindow(0)
        self.show()
        self.raise_()
        self.activateWindow()
        return pixmap

    def _capture_houdini_viewport_pixmap(self):
        if hou is None:
            return QtGui.QPixmap()
        try:
            scene_viewer = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
        except Exception:
            scene_viewer = None
        if scene_viewer is None:
            return QtGui.QPixmap()
        try:
            viewport = scene_viewer.curViewport()
        except Exception:
            viewport = None
        if viewport is None:
            return QtGui.QPixmap()
        folder = os.path.join(config.PACKAGE_DIR, "assets", "cloth_graphics")
        if not os.path.exists(folder):
            os.makedirs(folder)
        base = os.path.join(folder, "_viewport_capture_{}".format(int(time.time() * 1000)))
        output_path = base + ".png"
        try:
            settings = scene_viewer.flipbookSettings().stash()
        except Exception:
            return QtGui.QPixmap()
        try:
            frame = hou.frame()
        except Exception:
            frame = 1
        try:
            settings.output(output_path)
            settings.outputToMPlay(False)
            settings.frameRange((frame, frame))
            settings.useResolution(False)
            settings.appendFramesToCurrent(False)
        except Exception:
            return QtGui.QPixmap()
        try:
            scene_viewer.flipbook(viewport, settings)
        except Exception:
            return QtGui.QPixmap()
        candidate_paths = [output_path]
        candidate_paths.extend(sorted(glob.glob(base + "*.png")))
        try:
            for path in candidate_paths:
                if os.path.exists(path):
                    pixmap = QtGui.QPixmap(path)
                    if not pixmap.isNull():
                        # Detach from the on-disk file before deleting the
                        # single-use flipbook capture below.
                        return pixmap.copy()
            return QtGui.QPixmap()
        finally:
            for path in set(candidate_paths):
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except OSError:
                    pass

    def _save_graphic_pixmap(self, pixmap):
        if pixmap.isNull():
            return ""
        folder = os.path.join(config.PACKAGE_DIR, "assets", "cloth_graphics")
        if not os.path.exists(folder):
            os.makedirs(folder)
        filename = "graphic_{}.png".format(int(time.time() * 1000))
        path = os.path.join(folder, filename)
        if not pixmap.save(path, "PNG"):
            QtWidgets.QMessageBox.warning(self, "Save Failed", "Unable to save: {}".format(path))
            return ""
        return path.replace("\\", "/")

    def _next_zone_id(self, prefix):
        existing = set(zone.get("id") for zone in self.zones)
        index = 1
        while "{}_{}".format(prefix, index) in existing:
            index += 1
        return "{}_{}".format(prefix, index)

    def _delete_zone(self):
        zone_id = self.map_widget.selected_zone_id()
        if not zone_id:
            return
        self.zones = [zone for zone in self.zones if zone.get("id") != zone_id]
        self.map_widget.set_layout_zones(self.zones)
        self.map_widget.set_selected_zone("")
        self._refresh_zone_list()

    def _reset_default(self):
        self.zones = ClothPartMapWidget.default_layout_zones()
        self.map_widget.set_layout_zones(self.zones)
        self.map_widget.set_selected_zone("")
        self._refresh_zone_list()


class ClothGraphicPanelDialog(QtWidgets.QDialog):
    def __init__(self, owner, parent=None):
        super(ClothGraphicPanelDialog, self).__init__(parent)
        self.owner = owner
        self.setWindowTitle("Cloth Graphic Selector")
        self.setWindowFlags(
            self.windowFlags()
            | QtCore.Qt.Tool
            | QtCore.Qt.WindowMinMaxButtonsHint
        )
        self.resize(760, 820)

        layout = QtWidgets.QVBoxLayout(self)
        toolbar = QtWidgets.QHBoxLayout()
        self.btn_customize = QtWidgets.QPushButton("Customize Graphic...")
        self.btn_generate = QtWidgets.QPushButton("Generate From Cloth Parts")
        toolbar.addWidget(self.btn_customize)
        toolbar.addWidget(self.btn_generate)
        toolbar.addStretch()
        layout.addLayout(toolbar)

        self.map_widget = ClothPartMapWidget()
        self.map_widget.setMinimumSize(620, 680)
        layout.addWidget(self.map_widget, 1)

        self.btn_customize.clicked.connect(owner._on_customize_cloth_graphic)
        self.btn_generate.clicked.connect(owner._on_generate_graphics_from_cloth_parts)
        self.map_widget.partSelected.connect(
            lambda part_name: owner._on_select_part(part_name, focus="vellum")
        )
        self.sync_from_owner()

    def sync_from_owner(self):
        self.map_widget.set_layout_zones(self.owner.cloth_graphic_zones)
        self.map_widget.set_parts(self.owner.data.cloth_parts.keys())
        self.map_widget.set_active_part(self.owner.data.active_part)

    def closeEvent(self, event):
        self.owner.cloth_graphic_panel = None
        super(ClothGraphicPanelDialog, self).closeEvent(event)


class HoudiniClothToolPanel(QtWidgets.QWidget):
    """Main Qt panel orchestrating assignment, node generation and versioning.

    The panel owns user interaction and transient UI caches.  Durable scene
    mutations are delegated to NodeManager, while serializable assignment state
    is mirrored to Houdini userData so a reopened HIP can restore the tool UI.
    """
    def __init__(self, parent=None):
        super(HoudiniClothToolPanel, self).__init__(parent)
        if parent is not None:
            self.setWindowFlags(self.windowFlags() | QtCore.Qt.Tool)
        self.setWindowTitle("Houdini Cloth Simulation Tool")
        self.setMinimumSize(760, 540)
        self.resize(1000, 720)

        self.rules = config.load_json(config.config_path("cloth_part_rules.json"), {})
        self.node_config = config.load_json(config.config_path("node_paths.json"), {})
        self._apply_layout_window_defaults()
        self.vellum_config = config.load_json(config.config_path("vellum_params.json"), {})
        self.node_manager = NodeManager(self.node_config)
        self.cloth_graphic_config = self._load_graphic_layout_config("cloth")
        self.cloth_graphic_zones = self.cloth_graphic_config.get(
            "zones",
            ClothPartMapWidget.default_layout_zones()
        )
        self.cloth_graphic_zones = _portable_graphic_zones(self.cloth_graphic_zones)
        self.hair_graphic_config = self._load_graphic_layout_config("hair")
        self.hair_graphic_zones = self.hair_graphic_config.get("zones", [])
        self.hair_graphic_zones = _portable_graphic_zones(self.hair_graphic_zones)
        self.cloth_graphic_panel = None
        self.hair_graphic_panel = None
        self.active_hair_group = self.node_config.get("active_hair_group", "")
        self._refreshing_hair_group_combo = False

        self.data = ClothAssetData()
        self.data.cloth_parts = {
            part_name: []
            for part_name in self.rules.get("cloth_parts", {})
        }
        self.data.output_match_mode = self.rules.get("output_match_mode", "exact_suffix")
        self.data.output_match_cardinality = "one_to_one"
        self.data.output_match_overrides = dict(self.rules.get("output_match_overrides", {}) or {})
        self.data.output_match_exclusions = list(self.rules.get("output_match_exclusions", []) or [])
        self.data.output_match_auto_disabled_parts = list(
            self.rules.get("output_match_auto_disabled_parts", []) or []
        )
        for record in self.data.output_match_exclusions:
            part_path = record.get("part", "") if isinstance(record, dict) else ""
            if part_path and part_path not in self.data.output_match_auto_disabled_parts:
                self.data.output_match_auto_disabled_parts.append(part_path)

        self.node_manager.set_output_match_rules(self.rules.get("output_match_rules", {}))
        self.node_manager.set_output_match_manual(
            self.data.output_match_overrides,
            self.data.output_match_exclusions,
            self.data.output_match_cardinality,
            self.data.output_match_auto_disabled_parts
        )
        self.preset_manager = PresetManager(config.config_path("vellum_presets.json"))
        self.param_manager = VellumParamManager(
            self.node_manager,
            self.vellum_config.get("parm_map", {}),
            self.vellum_config.get("exponent_map", {})
        )
        self.wedge_manager = WedgeManager()
        self.param_widgets = {}
        self.param_adjust_multiplier_widgets = {}
        self.param_version_enabled_widgets = {}
        self.param_version_multiplier_widgets = {}
        self.version_data = []
        self.version_base_state = None
        self.version_multipliers = {}
        self.version_signature = ""
        self.reused_version_records = {}
        self._refreshing_parameter_part_combo = False
        self.preview_frames = []
        self.preview_tile_frames = [[], [], []]
        self.current_preview_frame_index = 0
        self.preview_play_timer = QtCore.QTimer(self)
        self.preview_play_timer.timeout.connect(self._advance_preview_playback)
        self.current_cook_node_path = ""
        self.current_cook_poll_count = 0
        self._last_param_state = None
        self._output_match_cache = {}
        self._output_match_preview_dirty = True
        self._last_matched_output_status = []
        self.node_config_dialog = None
        self._restore_state_scheduled = False

        self._build_ui()
        self._connect_signals()
        self._refresh_part_buttons()
        self._refresh_parameter_part_combo()
        self._refresh_preset_combo()
        self._sync_cloth_graphic_widgets()
        self._refresh_node_flow_table()
        self._last_houdini_groups = None
        self._schedule_assignment_restore()
        self._update_assignment_status()
        self.group_sync_timer = None
        self.cook_monitor_timer = QtCore.QTimer(self)
        self.cook_monitor_timer.setInterval(2000)
        self.cook_monitor_timer.timeout.connect(self._poll_version_cook)

    def showEvent(self, event):
        super(HoudiniClothToolPanel, self).showEvent(event)
        self._schedule_assignment_restore()

    def _schedule_assignment_restore(self):
        """Defer one scene restore without scheduling a duplicate on first show."""
        if self._restore_state_scheduled:
            return
        self._restore_state_scheduled = True
        QtCore.QTimer.singleShot(250, self._run_scheduled_assignment_restore)

    def _run_scheduled_assignment_restore(self):
        self._restore_state_scheduled = False
        self._restore_assignment_state_from_houdini()

    def _build_ui(self):
        main_layout = QtWidgets.QVBoxLayout(self)

        self.workflow_tabs = QtWidgets.QTabWidget()
        self.workflow_tabs.setDocumentMode(True)

        assignment_page = QtWidgets.QWidget()
        assignment_layout = QtWidgets.QVBoxLayout(assignment_page)
        assignment_layout.addWidget(self._build_abc_group())
        assignment_layout.addWidget(self._build_classification_layout(), 1)
        self.workflow_tabs.addTab(assignment_page, "1. ABC / Assignment")

        parameter_page = QtWidgets.QWidget()
        parameter_layout = QtWidgets.QVBoxLayout(parameter_page)
        parameter_layout.addWidget(self._build_cloth_map_group())
        parameter_layout.addWidget(self._build_native_param_group(), 1)
        self.workflow_tabs.addTab(parameter_page, "2. Cloth Parameters")

        hair_page = QtWidgets.QWidget()
        hair_layout = QtWidgets.QVBoxLayout(hair_page)
        hair_layout.addWidget(self._build_hair_setup_group())
        hair_layout.addWidget(self._build_hair_export_group())
        hair_layout.addWidget(self._build_hair_control_group(), 1)
        self.workflow_tabs.addTab(hair_page, "3. Hair")

        version_page = QtWidgets.QWidget()
        version_layout = QtWidgets.QVBoxLayout(version_page)
        version_splitter = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        version_splitter.setChildrenCollapsible(False)
        version_splitter.addWidget(self._build_version_group())
        version_splitter.addWidget(self._build_preview_group())
        version_splitter.setSizes([480, 300])
        version_layout.addWidget(version_splitter)
        self.workflow_tabs.addTab(version_page, "4. Versions / Preview")

        main_layout.addWidget(self.workflow_tabs, 1)

        self.log_edit = QtWidgets.QTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumHeight(100)
        main_layout.addWidget(self.log_edit)

    def _build_abc_group(self):
        group = QtWidgets.QGroupBox("ABC Load")
        layout = QtWidgets.QGridLayout(group)

        self.scene_role_edit = QtWidgets.QLineEdit(
            self.node_manager.current_scene_role_name()
        )
        self.scene_role_edit.setPlaceholderText("Role root name, e.g. xuezu")
        self.scene_role_edit.setToolTip(
            "Updates standard nodes under /obj/<role>, /obj/<role>_cloth and /obj/<role>_hair."
        )
        self.btn_apply_scene_role = QtWidgets.QPushButton("Apply Role")
        self.btn_apply_scene_role.setToolTip(
            "Rename/create fixed project entry nodes from the role name and bind them to this HIP."
        )
        self.abc_path_edit = QtWidgets.QLineEdit()
        self.abc_path_edit.setPlaceholderText("Alembic file path or leave empty to parse configured Houdini node")
        self.btn_browse_abc = QtWidgets.QPushButton("Browse")
        self.btn_load_abc = QtWidgets.QPushButton("Load / Parse")
        self.btn_refresh_groups = QtWidgets.QPushButton("Refresh Groups")
        self.auto_classify_chk = QtWidgets.QCheckBox("Auto Classify")
        self.auto_classify_chk.setChecked(False)
        self.btn_bind_scene_nodes = QtWidgets.QPushButton("Bind Scene")
        self.btn_bind_scene_nodes.setToolTip(
            "Write stable Cloth Tool role markers to the configured entry nodes in this HIP."
        )
        self.btn_adopt_existing_scene = QtWidgets.QPushButton("Adopt Existing")
        self.btn_adopt_existing_scene.setToolTip(
            "Use existing /obj/<old_role> scene nodes as the current tool entry paths without creating nodes."
        )
        self.btn_auto_locate_scene_nodes = QtWidgets.QPushButton("Auto Locate")
        self.btn_auto_locate_scene_nodes.setToolTip(
            "Restore configured entry-node paths from Cloth Tool role markers in this HIP."
        )
        self.btn_config_nodes = QtWidgets.QPushButton("Configure Nodes")
        self.btn_validate_nodes = QtWidgets.QPushButton("Validate Nodes")
        self.abc_status_label = QtWidgets.QLabel("No ABC parsed yet.")
        self.abc_status_label.setWordWrap(True)
        self.abc_status_label.setStyleSheet("QLabel { color: #bbbbbb; }")

        layout.addWidget(QtWidgets.QLabel("Role"), 0, 0)
        layout.addWidget(self.scene_role_edit, 0, 1, 1, 2)
        layout.addWidget(self.btn_apply_scene_role, 0, 3)
        layout.setColumnStretch(4, 1)
        layout.addWidget(self.abc_path_edit, 1, 0, 1, 5)
        layout.addWidget(self.btn_browse_abc, 1, 5)
        layout.addWidget(self.btn_load_abc, 1, 6)
        layout.addWidget(self.btn_refresh_groups, 2, 0)
        layout.addWidget(self.auto_classify_chk, 2, 1)
        layout.addWidget(self.btn_adopt_existing_scene, 2, 3)
        layout.addWidget(self.btn_bind_scene_nodes, 2, 4)
        layout.addWidget(self.btn_auto_locate_scene_nodes, 2, 5)
        layout.addWidget(self.btn_config_nodes, 2, 6)
        layout.addWidget(self.btn_validate_nodes, 2, 7)
        layout.addWidget(self.abc_status_label, 3, 0, 1, 8)
        return group

    def _build_hair_setup_group(self):
        group = QtWidgets.QGroupBox("Hair ABC / Groups")
        layout = QtWidgets.QGridLayout(group)
        self.btn_build_hair_groups = QtWidgets.QPushButton("Build Hair Groups")
        self.hair_separate_abc_chk = QtWidgets.QCheckBox("Separate Hair ABC")
        self.hair_separate_abc_chk.setChecked(
            bool(self.node_config.get("hair_use_separate_abc", False))
        )
        self.hair_abc_path_edit = QtWidgets.QLineEdit()
        self.hair_abc_path_edit.setPlaceholderText("Hair Alembic file path")
        self.hair_abc_path_edit.setText(self.node_config.get("hair_abc_path", ""))
        self.btn_browse_hair_abc = QtWidgets.QPushButton("Browse Hair")
        self.btn_pick_hair_paths = QtWidgets.QPushButton("Tree Pick Hair Paths")
        self.hair_group_level_combo = QtWidgets.QComboBox()
        self.hair_group_level_combo.addItem("Parent Group", "parent")
        self.hair_group_level_combo.addItem("Grandparent Group", "grandparent")
        hair_level = self.node_config.get("hair_group_level", "parent")
        hair_level_index = self.hair_group_level_combo.findData(hair_level)
        self.hair_group_level_combo.setCurrentIndex(hair_level_index if hair_level_index >= 0 else 0)
        self.hair_status_label = QtWidgets.QLabel("No hair groups built yet.")
        self.hair_status_label.setWordWrap(True)
        self.hair_status_label.setStyleSheet("QLabel { color: #bbbbbb; }")

        layout.addWidget(self.hair_separate_abc_chk, 0, 0)
        layout.addWidget(self.hair_abc_path_edit, 0, 1, 1, 3)
        layout.addWidget(self.btn_browse_hair_abc, 0, 4)
        layout.addWidget(self.btn_pick_hair_paths, 0, 5)
        layout.addWidget(QtWidgets.QLabel("Group Rule"), 1, 0)
        layout.addWidget(self.hair_group_level_combo, 1, 1)
        layout.addWidget(self.btn_build_hair_groups, 1, 2)
        layout.addWidget(self.hair_status_label, 2, 0, 1, 6)
        self._update_hair_abc_controls()
        return group

    def _build_hair_export_group(self):
        group = QtWidgets.QGroupBox("Hair ABC Export")
        layout = QtWidgets.QGridLayout(group)
        hair_cfg = self.node_config.get("hair", {}) or {}

        self.hair_export_mode_combo = QtWidgets.QComboBox()
        self.hair_export_mode_combo.addItem("Split By Hair Group", "split")
        self.hair_export_mode_combo.addItem("Direct Sim Output", "direct")
        mode = hair_cfg.get("abc_export_mode", "split")
        mode_index = self.hair_export_mode_combo.findData(mode)
        self.hair_export_mode_combo.setCurrentIndex(mode_index if mode_index >= 0 else 0)

        self.hair_export_dir_edit = QtWidgets.QLineEdit()
        self.hair_export_dir_edit.setText(hair_cfg.get("abc_output_dir", "$HIP/hair_abc"))
        self.btn_browse_hair_export_dir = QtWidgets.QPushButton("Browse Dir")

        frame_cfg = hair_cfg.get("abc_frame_range", {}) or {}
        default_start, default_end = self._scene_frame_range()
        self.hair_export_frame_start_spin = QtWidgets.QSpinBox()
        self.hair_export_frame_start_spin.setRange(-100000, 100000)
        self.hair_export_frame_start_spin.setValue(int(frame_cfg.get("frame_start", default_start)))
        self.hair_export_frame_end_spin = QtWidgets.QSpinBox()
        self.hair_export_frame_end_spin.setRange(-100000, 100000)
        self.hair_export_frame_end_spin.setValue(int(frame_cfg.get("frame_end", default_end)))
        self.hair_export_frame_step_spin = QtWidgets.QSpinBox()
        self.hair_export_frame_step_spin.setRange(1, 1000)
        self.hair_export_frame_step_spin.setValue(int(frame_cfg.get("frame_step", 1)))

        frame_layout = QtWidgets.QHBoxLayout()
        frame_layout.addWidget(self.hair_export_frame_start_spin)
        frame_layout.addWidget(QtWidgets.QLabel("to"))
        frame_layout.addWidget(self.hair_export_frame_end_spin)
        frame_layout.addWidget(QtWidgets.QLabel("step"))
        frame_layout.addWidget(self.hair_export_frame_step_spin)

        self.btn_build_hair_abc_export = QtWidgets.QPushButton("Build ABC Export Nodes")
        self.btn_build_hair_abc_top = QtWidgets.QPushButton("Build ABC TOP Fetches")
        self.hair_export_status_label = QtWidgets.QLabel("Build export nodes after sim_out_hair is available.")
        self.hair_export_status_label.setWordWrap(True)
        self.hair_export_status_label.setStyleSheet("QLabel { color: #bbbbbb; }")

        layout.addWidget(QtWidgets.QLabel("Mode"), 0, 0)
        layout.addWidget(self.hair_export_mode_combo, 0, 1)
        layout.addWidget(QtWidgets.QLabel("Output Dir"), 0, 2)
        layout.addWidget(self.hair_export_dir_edit, 0, 3, 1, 2)
        layout.addWidget(self.btn_browse_hair_export_dir, 0, 5)
        layout.addWidget(QtWidgets.QLabel("Frames"), 1, 0)
        layout.addLayout(frame_layout, 1, 1, 1, 3)
        layout.addWidget(self.btn_build_hair_abc_export, 1, 4)
        layout.addWidget(self.btn_build_hair_abc_top, 1, 5)
        layout.addWidget(self.hair_export_status_label, 2, 0, 1, 6)
        return group

    def _build_classification_layout(self):
        if self._classification_layout_mode() == "legacy":
            return self._build_classification_layout_legacy()
        return self._build_classification_layout_panes()

    def _classification_layout_mode(self):
        mode = os.environ.get(
            "HOUDINI_CLOTH_TOOL_ABC_LAYOUT",
            self.node_config.get("abc_layout_mode", "panes")
        )
        mode = str(mode or "panes").strip().lower()
        if mode in ("legacy", "old", "wide"):
            return "legacy"
        return "panes"

    def _apply_layout_window_defaults(self):
        if self._classification_layout_mode() == "legacy":
            self.setMinimumSize(820, 600)
            self.resize(1200, 820)
            return
        self.setMinimumSize(760, 540)
        self.resize(1000, 720)

    def _build_classification_layout_panes(self):
        container = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        self.abc_list = self._make_path_tree("Parsed ABC")
        self.collision_list = self._make_list("Collision")
        self.cloth_list = self._make_list("Cloth")
        self.output_list = self._make_list("Output")
        self.btn_remove_collision = QtWidgets.QPushButton("Remove Selected")
        self.btn_remove_cloth = QtWidgets.QPushButton("Remove Selected")
        self.btn_remove_output = QtWidgets.QPushButton("Remove Selected")
        self.btn_show_unassigned_cloth = QtWidgets.QPushButton("Show Unassigned")
        self.btn_show_unassigned_cloth.setCheckable(True)
        self.btn_show_unassigned_cloth.setToolTip(
            "Filter the Cloth list to objects that are not assigned to any cloth part."
        )
        self.btn_display_full_abc = QtWidgets.QPushButton("Display Full ABC")
        self.btn_display_collision = QtWidgets.QPushButton("Display Collision")
        self.btn_display_cloth = QtWidgets.QPushButton("Display Cloth")
        self.btn_display_output = QtWidgets.QPushButton("Display Output")
        self.btn_display_part = QtWidgets.QPushButton("Display Active Part")
        self.btn_iso_collision = QtWidgets.QPushButton("Iso Selected")
        self.btn_iso_cloth = QtWidgets.QPushButton("Iso Selected")
        self.btn_iso_output = QtWidgets.QPushButton("Iso Selected")
        self.btn_iso_part = QtWidgets.QPushButton("Iso Selected")
        self.abc_list.layout().addWidget(self.btn_display_full_abc)
        self.collision_list.layout().addWidget(self.btn_remove_collision)
        self.collision_list.layout().addWidget(self.btn_display_collision)
        self.collision_list.layout().addWidget(self.btn_iso_collision)
        self.cloth_list.layout().addWidget(self.btn_show_unassigned_cloth)
        self.cloth_list.layout().addWidget(self.btn_remove_cloth)
        self.cloth_list.layout().addWidget(self.btn_display_cloth)
        self.cloth_list.layout().addWidget(self.btn_iso_cloth)
        self.output_list.layout().addWidget(self.btn_remove_output)
        self.output_list.layout().addWidget(self.btn_display_output)
        self.output_list.layout().addWidget(self.btn_iso_output)

        self.part_list = self._make_list("Selected Part")
        self.matched_output_list = self._make_list("Matched Output")
        self.btn_show_unmatched_only = QtWidgets.QPushButton("Show Unmatched Only")
        self.btn_show_unmatched_only.setCheckable(True)
        self.btn_refresh_output_matches = QtWidgets.QPushButton("Refresh Output Matches")
        self.btn_exclude_matched_output = QtWidgets.QPushButton("Exclude Selected Match")
        self.btn_assign_matched_output = QtWidgets.QPushButton("Assign Selected Output")
        self.btn_viewport_assign_output_match = QtWidgets.QPushButton("Viewport Assign Output")
        self.btn_run_auto_match = QtWidgets.QPushButton("Run Auto Match For Selected")
        self.btn_clear_manual_match = QtWidgets.QPushButton("Clear Manual Rule")
        self.btn_build_vlp_warp = QtWidgets.QPushButton("Build VLP Warp")
        self.matched_output_list.layout().addWidget(self.btn_show_unmatched_only)
        self.matched_output_list.layout().addWidget(self.btn_refresh_output_matches)
        self.matched_output_list.layout().addWidget(self.btn_exclude_matched_output)
        self.matched_output_list.layout().addWidget(self.btn_assign_matched_output)
        self.matched_output_list.layout().addWidget(self.btn_viewport_assign_output_match)
        self.matched_output_list.layout().addWidget(self.btn_run_auto_match)
        self.matched_output_list.layout().addWidget(self.btn_clear_manual_match)
        self.matched_output_list.layout().addWidget(self.btn_build_vlp_warp)
        self.part_summary_label = QtWidgets.QLabel("No active cloth part.")
        self.part_summary_label.setWordWrap(True)
        self.part_summary_label.setStyleSheet("QLabel { color: #bbbbbb; }")
        self.output_match_mode_combo = QtWidgets.QComboBox()
        self.output_match_mode_combo.addItem("Exact basename only", "exact")
        self.output_match_mode_combo.addItem("Exact, then strip suffix", "exact_suffix")
        self.output_match_mode_combo.addItem("Relaxed best match", "relaxed")
        match_index = self.output_match_mode_combo.findData(self.data.output_match_mode)
        self.output_match_mode_combo.setCurrentIndex(match_index if match_index >= 0 else 1)
        self.btn_edit_output_match_rules = QtWidgets.QPushButton("Edit Rules...")
        match_layout = QtWidgets.QHBoxLayout()
        match_layout.addWidget(QtWidgets.QLabel("Output Match"))
        match_layout.addWidget(self.output_match_mode_combo, 1)
        match_layout.addWidget(self.btn_edit_output_match_rules)
        self.btn_remove_from_part = QtWidgets.QPushButton("Remove Selected")
        self.btn_build_active_part_nodes = QtWidgets.QPushButton("Build Active Part Nodes")
        self.btn_build_all_part_nodes = QtWidgets.QPushButton("Build All Part Nodes")
        self.part_list.layout().addLayout(match_layout)
        self.part_list.layout().addWidget(self.part_summary_label)
        self.part_list.layout().addWidget(self.btn_remove_from_part)
        self.part_list.layout().addWidget(self.btn_display_part)
        self.part_list.layout().addWidget(self.btn_iso_part)
        self.part_list.layout().addWidget(self.btn_build_active_part_nodes)
        self.part_list.layout().addWidget(self.btn_build_all_part_nodes)

        part_button_widget = QtWidgets.QWidget()
        self.part_button_layout = QtWidgets.QVBoxLayout(part_button_widget)
        self.part_button_layout.setContentsMargins(4, 4, 4, 4)
        part_button_widget.setMinimumWidth(280)
        action_scroll = QtWidgets.QScrollArea()
        action_scroll.setWidgetResizable(True)
        action_scroll.setWidget(part_button_widget)
        action_scroll.setMinimumWidth(230)
        action_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        action_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        action_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)

        preset_bar = QtWidgets.QHBoxLayout()
        preset_bar.setContentsMargins(0, 0, 0, 0)
        self.btn_layout_step_classify = QtWidgets.QPushButton("1 Classify")
        self.btn_layout_step_parts = QtWidgets.QPushButton("2 Cloth → Part")
        self.btn_layout_step_match = QtWidgets.QPushButton("3 Output Match")
        self.btn_layout_step_all = QtWidgets.QPushButton("All Panes")
        preset_bar.addWidget(QtWidgets.QLabel("Pane Preset"))
        preset_bar.addWidget(self.btn_layout_step_classify)
        preset_bar.addWidget(self.btn_layout_step_parts)
        preset_bar.addWidget(self.btn_layout_step_match)
        preset_bar.addWidget(self.btn_layout_step_all)
        preset_bar.addStretch()
        outer.addLayout(preset_bar)

        self.classification_splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.classification_splitter.setChildrenCollapsible(False)
        self.assignment_panes = {
            "parsed": CollapsiblePane("Parsed ABC", self.abc_list),
            "collision": CollapsiblePane("Collision", self.collision_list),
            "cloth": CollapsiblePane("Cloth", self.cloth_list),
            "actions": CollapsiblePane(
                "Parts / Operations",
                action_scroll,
                collapsible=False,
                fixed_width=240
            ),
            "selected": CollapsiblePane("Selected Part", self.part_list, fixed_width=230),
            "matched": CollapsiblePane("Matched Output", self.matched_output_list),
            "output": CollapsiblePane("Output", self.output_list),
        }
        self.assignment_pane_sizes = {
            "parsed": 360,
            "collision": 180,
            "cloth": 260,
            "actions": 240,
            "selected": 230,
            "matched": 300,
            "output": 260,
        }
        self.assignment_pane_order = [
            "parsed",
            "collision",
            "cloth",
            "actions",
            "selected",
            "matched",
            "output",
        ]
        for key in self.assignment_pane_order:
            self.classification_splitter.addWidget(self.assignment_panes[key])
        outer.addWidget(self.classification_splitter, 1)

        self.btn_layout_step_classify.clicked.connect(
            lambda: self._apply_assignment_pane_preset("classify")
        )
        self.btn_layout_step_parts.clicked.connect(
            lambda: self._apply_assignment_pane_preset("parts")
        )
        self.btn_layout_step_match.clicked.connect(
            lambda: self._apply_assignment_pane_preset("match")
        )
        self.btn_layout_step_all.clicked.connect(
            lambda: self._apply_assignment_pane_preset("all")
        )
        self._apply_assignment_pane_preset("classify")
        return container

    def _apply_assignment_pane_preset(self, preset_name):
        panes = getattr(self, "assignment_panes", {})
        if not panes:
            return
        presets = {
            "classify": ("parsed", "collision", "cloth", "output"),
            "parts": ("parsed", "cloth", "actions", "selected"),
            "match": ("actions", "selected", "matched", "output"),
            "all": tuple(getattr(self, "assignment_pane_order", ())),
        }
        visible = set(presets.get(preset_name, presets["classify"]))
        sizes = []
        for key in self.assignment_pane_order:
            pane = panes.get(key)
            if pane is None:
                continue
            collapsed = key not in visible and pane.is_collapsible()
            pane.set_collapsed(collapsed)
            if collapsed:
                sizes.append(pane.preferred_width(True))
            else:
                sizes.append(
                    self.assignment_pane_sizes.get(key, pane.preferred_width(False))
                )
        splitter = getattr(self, "classification_splitter", None)
        if splitter is not None and sizes:
            splitter.setSizes(sizes)

    def _build_classification_layout_legacy(self):
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        splitter.setChildrenCollapsible(False)

        self.abc_list = self._make_path_tree("Parsed ABC")
        self.collision_list = self._make_list("Collision")
        self.cloth_list = self._make_list("Cloth")
        self.output_list = self._make_list("Output")
        self.btn_remove_collision = QtWidgets.QPushButton("Remove Selected")
        self.btn_remove_cloth = QtWidgets.QPushButton("Remove Selected")
        self.btn_remove_output = QtWidgets.QPushButton("Remove Selected")
        self.btn_show_unassigned_cloth = QtWidgets.QPushButton("Show Unassigned")
        self.btn_show_unassigned_cloth.setCheckable(True)
        self.btn_show_unassigned_cloth.setToolTip(
            "Filter the Cloth list to objects that are not assigned to any cloth part."
        )
        self.btn_display_full_abc = QtWidgets.QPushButton("Display Full ABC")
        self.btn_display_collision = QtWidgets.QPushButton("Display Collision")
        self.btn_display_cloth = QtWidgets.QPushButton("Display Cloth")
        self.btn_display_output = QtWidgets.QPushButton("Display Output")
        self.btn_display_part = QtWidgets.QPushButton("Display Active Part")
        self.btn_iso_collision = QtWidgets.QPushButton("Iso Selected")
        self.btn_iso_cloth = QtWidgets.QPushButton("Iso Selected")
        self.btn_iso_output = QtWidgets.QPushButton("Iso Selected")
        self.btn_iso_part = QtWidgets.QPushButton("Iso Selected")
        self.abc_list.layout().addWidget(self.btn_display_full_abc)
        self.collision_list.layout().addWidget(self.btn_remove_collision)
        self.collision_list.layout().addWidget(self.btn_display_collision)
        self.collision_list.layout().addWidget(self.btn_iso_collision)
        self.cloth_list.layout().addWidget(self.btn_show_unassigned_cloth)
        self.cloth_list.layout().addWidget(self.btn_remove_cloth)
        self.cloth_list.layout().addWidget(self.btn_display_cloth)
        self.cloth_list.layout().addWidget(self.btn_iso_cloth)
        self.output_list.layout().addWidget(self.btn_remove_output)
        self.output_list.layout().addWidget(self.btn_display_output)
        self.output_list.layout().addWidget(self.btn_iso_output)

        cloth_group = QtWidgets.QGroupBox("Cloth Parts")
        cloth_layout = QtWidgets.QVBoxLayout(cloth_group)
        cloth_splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        cloth_splitter.setChildrenCollapsible(False)

        part_button_widget = QtWidgets.QWidget()
        self.part_button_layout = QtWidgets.QVBoxLayout(part_button_widget)
        self.part_button_layout.setContentsMargins(4, 4, 4, 4)
        self.part_list = self._make_list("Selected Part")
        self.matched_output_list = self._make_list("Matched Output")
        self.btn_show_unmatched_only = QtWidgets.QPushButton("Show Unmatched Only")
        self.btn_show_unmatched_only.setCheckable(True)
        self.btn_refresh_output_matches = QtWidgets.QPushButton("Refresh Output Matches")
        self.btn_exclude_matched_output = QtWidgets.QPushButton("Exclude Selected Match")
        self.btn_assign_matched_output = QtWidgets.QPushButton("Assign Selected Output")
        self.btn_viewport_assign_output_match = QtWidgets.QPushButton("Viewport Assign Output")
        self.btn_run_auto_match = QtWidgets.QPushButton("Run Auto Match For Selected")
        self.btn_clear_manual_match = QtWidgets.QPushButton("Clear Manual Rule")
        self.btn_build_vlp_warp = QtWidgets.QPushButton("Build VLP Warp")
        self.matched_output_list.layout().addWidget(self.btn_show_unmatched_only)
        self.matched_output_list.layout().addWidget(self.btn_refresh_output_matches)
        self.matched_output_list.layout().addWidget(self.btn_exclude_matched_output)
        self.matched_output_list.layout().addWidget(self.btn_assign_matched_output)
        self.matched_output_list.layout().addWidget(self.btn_viewport_assign_output_match)
        self.matched_output_list.layout().addWidget(self.btn_run_auto_match)
        self.matched_output_list.layout().addWidget(self.btn_clear_manual_match)
        self.matched_output_list.layout().addWidget(self.btn_build_vlp_warp)
        self.part_summary_label = QtWidgets.QLabel("No active cloth part.")
        self.part_summary_label.setWordWrap(True)
        self.part_summary_label.setStyleSheet("QLabel { color: #bbbbbb; }")
        self.output_match_mode_combo = QtWidgets.QComboBox()
        self.output_match_mode_combo.addItem("Exact basename only", "exact")
        self.output_match_mode_combo.addItem("Exact, then strip suffix", "exact_suffix")
        self.output_match_mode_combo.addItem("Relaxed best match", "relaxed")
        match_index = self.output_match_mode_combo.findData(self.data.output_match_mode)
        self.output_match_mode_combo.setCurrentIndex(match_index if match_index >= 0 else 1)
        self.btn_edit_output_match_rules = QtWidgets.QPushButton("Edit Rules...")
        match_layout = QtWidgets.QHBoxLayout()
        match_layout.addWidget(QtWidgets.QLabel("Output Match"))
        match_layout.addWidget(self.output_match_mode_combo, 1)
        match_layout.addWidget(self.btn_edit_output_match_rules)
        self.btn_remove_from_part = QtWidgets.QPushButton("Remove Selected")
        self.btn_build_active_part_nodes = QtWidgets.QPushButton("Build Active Part Nodes")
        self.btn_build_all_part_nodes = QtWidgets.QPushButton("Build All Part Nodes")
        self.part_list.layout().addLayout(match_layout)
        self.part_list.layout().addWidget(self.part_summary_label)
        self.part_list.layout().addWidget(self.btn_remove_from_part)
        self.part_list.layout().addWidget(self.btn_display_part)
        self.part_list.layout().addWidget(self.btn_iso_part)
        self.part_list.layout().addWidget(self.btn_build_active_part_nodes)
        self.part_list.layout().addWidget(self.btn_build_all_part_nodes)

        cloth_splitter.addWidget(part_button_widget)
        cloth_splitter.addWidget(self.cloth_list)
        cloth_splitter.addWidget(self.part_list)
        cloth_splitter.addWidget(self.matched_output_list)
        cloth_splitter.setStretchFactor(0, 1)
        cloth_splitter.setStretchFactor(1, 2)
        cloth_splitter.setStretchFactor(2, 2)
        cloth_splitter.setStretchFactor(3, 2)
        cloth_splitter.setSizes([220, 280, 300, 300])
        cloth_layout.addWidget(cloth_splitter)

        assignment_splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        assignment_splitter.setChildrenCollapsible(False)
        assignment_splitter.addWidget(self.collision_list)
        assignment_splitter.addWidget(cloth_group)
        assignment_splitter.addWidget(self.output_list)
        assignment_splitter.setStretchFactor(0, 1)
        assignment_splitter.setStretchFactor(1, 3)
        assignment_splitter.setStretchFactor(2, 1)
        assignment_splitter.setSizes([220, 680, 220])

        splitter.addWidget(self.abc_list)
        splitter.addWidget(assignment_splitter)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([420, 780])
        return splitter

    def _build_cloth_map_group(self):
        group = QtWidgets.QGroupBox("Cloth Graphic Selector / Node Flow")
        outer = QtWidgets.QVBoxLayout(group)
        selector_layout = QtWidgets.QHBoxLayout()
        selector_layout.addWidget(QtWidgets.QLabel("Active Cloth Part"))
        self.parameter_part_combo = QtWidgets.QComboBox()
        selector_layout.addWidget(self.parameter_part_combo, 1)
        self.btn_customize_cloth_graphic = QtWidgets.QPushButton("Customize Graphic...")
        self.btn_customize_cloth_graphic.setToolTip(
            "Planned as a separate feature: configurable cloth graphic layout and zones."
        )
        self.btn_generate_part_graphics = QtWidgets.QPushButton("Generate From Cloth Parts")
        self.btn_generate_part_graphics.setToolTip(
            "Manually capture each cloth part display node and generate image graphic elements."
        )
        self.btn_open_cloth_graphic_panel = QtWidgets.QPushButton("Open Graphic Panel")
        self.btn_open_cloth_graphic_panel.setToolTip(
            "Open a larger independent cloth graphic selector panel."
        )
        selector_layout.addWidget(self.btn_customize_cloth_graphic)
        selector_layout.addWidget(self.btn_generate_part_graphics)
        selector_layout.addWidget(self.btn_open_cloth_graphic_panel)
        outer.addLayout(selector_layout)

        layout = QtWidgets.QHBoxLayout()
        self.cloth_map = ClothPartMapWidget()
        self.cloth_map.setMinimumWidth(300)
        self.cloth_map.set_layout_zones(self.cloth_graphic_zones)
        layout.addWidget(self.cloth_map, 2)
        layout.addWidget(self._build_node_flow_group(), 3)
        outer.addLayout(layout)
        return group

    def _build_native_param_group(self):
        group = QtWidgets.QGroupBox("Houdini Vellum Cloth Parameters")
        layout = QtWidgets.QVBoxLayout(group)

        toolbar = QtWidgets.QHBoxLayout()
        self.preset_combo = QtWidgets.QComboBox()
        self.btn_apply_preset = QtWidgets.QPushButton("Apply Preset To Active Part")
        self.btn_save_preset = QtWidgets.QPushButton("Save Active Node As Preset")
        self.btn_apply_all_params = QtWidgets.QPushButton("Copy Mapped Parameters To All Parts")
        self.btn_refresh_native_parameters = QtWidgets.QPushButton("Refresh Vellum Values")
        toolbar.addWidget(self.preset_combo, 1)
        toolbar.addWidget(self.btn_apply_preset)
        toolbar.addWidget(self.btn_save_preset)
        toolbar.addWidget(self.btn_refresh_native_parameters)
        toolbar.addStretch()
        toolbar.addWidget(self.btn_apply_all_params)
        layout.addLayout(toolbar)

        self.native_parm_dialog = None
        self.native_parm_layout = layout
        self.dynamic_parm_editor = HoudiniParmEditor(
            self.vellum_config.get("parameter_groups", []), self
        )
        layout.addWidget(self.dynamic_parm_editor, 1)
        self.native_parm_status = QtWidgets.QLabel("No active Vellum node")
        layout.addWidget(self.native_parm_status)
        self.btn_open_native_parameters = QtWidgets.QPushButton(
            "Open Houdini Parameter Editor"
        )
        self.btn_open_native_parameters.setEnabled(False)
        self.btn_open_native_parameters.clicked.connect(
            self._open_native_parameter_editor
        )
        layout.addWidget(self.btn_open_native_parameters)
        self.native_parm_node = None
        return group

    def _build_node_flow_group(self):
        group = QtWidgets.QGroupBox("Node Flow Control")
        layout = QtWidgets.QVBoxLayout(group)

        toolbar = QtWidgets.QHBoxLayout()
        self.node_flow_part_label = QtWidgets.QLabel("Active Part: —")
        self.btn_ensure_node_flow = QtWidgets.QPushButton("Build / Update Active Flow")
        self.btn_refresh_node_flow = QtWidgets.QPushButton("Refresh")
        toolbar.addWidget(self.node_flow_part_label, 1)
        toolbar.addWidget(self.btn_ensure_node_flow)
        toolbar.addWidget(self.btn_refresh_node_flow)
        layout.addLayout(toolbar)

        self.node_flow_map = NodeFlowMapWidget()
        layout.addWidget(self.node_flow_map)

        controls = QtWidgets.QHBoxLayout()
        self.attach_constraint_chk = QtWidgets.QCheckBox("Use Attach To Geometry")
        self.vlp_mult_spin = QtWidgets.QDoubleSpinBox()
        self.vlp_mult_spin.setRange(-1000000.0, 1000000.0)
        self.vlp_mult_spin.setDecimals(4)
        self.vlp_mult_spin.setSingleStep(0.1)
        self.vlp_mult_spin.setValue(0.1)
        self.btn_apply_flow_controls_all = QtWidgets.QPushButton("Apply Flow Controls To All Parts")
        controls.addWidget(self.attach_constraint_chk)
        controls.addSpacing(16)
        controls.addWidget(QtWidgets.QLabel("VLP Trans Mult"))
        controls.addWidget(self.vlp_mult_spin)
        controls.addSpacing(16)
        controls.addWidget(self.btn_apply_flow_controls_all)
        controls.addStretch()
        layout.addLayout(controls)

        wrangle_controls = QtWidgets.QHBoxLayout()
        wrangle_controls.addWidget(QtWidgets.QLabel("Attrib Wrangle"))
        self.disable_external_chk = QtWidgets.QCheckBox("disableexternal")
        self.disable_self_chk = QtWidgets.QCheckBox("disableself")
        wrangle_controls.addWidget(self.disable_external_chk)
        wrangle_controls.addWidget(self.disable_self_chk)
        wrangle_controls.addSpacing(16)
        self.cloth_cache_enabled_chk = QtWidgets.QCheckBox("Enable Cloth Out File Cache")
        wrangle_controls.addWidget(self.cloth_cache_enabled_chk)
        wrangle_controls.addSpacing(16)
        self.pin_match_animation_chk = QtWidgets.QCheckBox("Pin To Animation")
        wrangle_controls.addWidget(self.pin_match_animation_chk)
        wrangle_controls.addStretch()
        layout.addLayout(wrangle_controls)

        solver_controls = QtWidgets.QHBoxLayout()
        solver_controls.addWidget(QtWidgets.QLabel("Solver Input"))
        self.solver_input_mode_combo = QtWidgets.QComboBox()
        self.solver_input_mode_combo.addItem("Active Part", "active_part")
        self.solver_input_mode_combo.addItem("Selected Parts", "selected_parts")
        self.solver_input_mode_combo.addItem("All Parts", "all_parts")
        solver_mode = self.node_manager.get_solver_input_mode()
        solver_index = self.solver_input_mode_combo.findData(solver_mode)
        self.solver_input_mode_combo.setCurrentIndex(solver_index if solver_index >= 0 else 0)
        self.btn_choose_solver_input_parts = QtWidgets.QPushButton("Choose Parts")
        self.solver_input_parts_label = QtWidgets.QLabel("Parts: —")
        self.solver_input_parts_label.setMinimumWidth(140)
        self.solver_input_parts_label.setStyleSheet("QLabel { color: #bbbbbb; }")
        self.btn_update_solver_input = QtWidgets.QPushButton("Update Solver Input")
        solver_controls.addWidget(self.solver_input_mode_combo)
        solver_controls.addWidget(self.btn_choose_solver_input_parts)
        solver_controls.addWidget(self.solver_input_parts_label, 1)
        solver_controls.addWidget(self.btn_update_solver_input)
        solver_controls.addStretch()
        layout.addLayout(solver_controls)

        self.node_flow_status_label = QtWidgets.QLabel("Build the active flow to create/update nodes.")
        self.node_flow_status_label.setWordWrap(True)
        self.node_flow_status_label.setStyleSheet("QLabel { color: #bbbbbb; }")
        layout.addWidget(self.node_flow_status_label)

        hint = QtWidgets.QLabel(
            "Artist-facing controls only. Hidden nodes are fixed by the tool: "
            "groups, wrangle group, Time Blend frame expressions, Point Velocity, Vellum Cloth, "
            "Pin to Target, and Vellum Pack."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("QLabel { color: #bbbbbb; }")
        layout.addWidget(hint)
        return group

    def _build_hair_control_group(self):
        group = QtWidgets.QGroupBox("Hair Graphic Selector / Node Flow")
        outer = QtWidgets.QVBoxLayout(group)

        toolbar = QtWidgets.QHBoxLayout()
        toolbar.addWidget(QtWidgets.QLabel("Active Hair Part"))
        self.hair_group_combo = QtWidgets.QComboBox()
        toolbar.addWidget(self.hair_group_combo, 1)
        self.btn_refresh_hair_groups = QtWidgets.QPushButton("Refresh")
        self.btn_generate_hair_graphics = QtWidgets.QPushButton("Generate Hair Graphics")
        self.btn_customize_hair_graphic = QtWidgets.QPushButton("Customize Graphic...")
        toolbar.addWidget(self.btn_refresh_hair_groups)
        toolbar.addWidget(self.btn_generate_hair_graphics)
        toolbar.addWidget(self.btn_customize_hair_graphic)
        outer.addLayout(toolbar)

        content = QtWidgets.QHBoxLayout()
        self.hair_map = ClothPartMapWidget()
        self.hair_map.setMinimumWidth(300)
        self.hair_map.set_layout_zones(self.hair_graphic_zones)
        content.addWidget(self.hair_map, 2)

        flow_group = QtWidgets.QGroupBox("Hair Node Flow")
        flow_layout = QtWidgets.QVBoxLayout(flow_group)
        flow_toolbar = QtWidgets.QHBoxLayout()
        self.hair_flow_part_label = QtWidgets.QLabel("Active Hair: —")
        self.btn_ensure_hair_flow = QtWidgets.QPushButton("Build / Update Hair Flow")
        flow_toolbar.addWidget(self.hair_flow_part_label, 1)
        flow_toolbar.addWidget(self.btn_ensure_hair_flow)
        flow_layout.addLayout(flow_toolbar)
        self.hair_flow_map = NodeFlowMapWidget()
        self.hair_flow_map.set_steps([
            ("attribute_wrangle", "1", "Glue Wrangle", "curve glue ramp"),
            ("vellum_hair", "2", "Vellum Hair", "hair constraints"),
            ("vellum_pin", "3", "Vellum Pin", "soft pin by glue"),
            ("vellumpack", "4", "Vellum Pack", "pack for solver"),
        ])
        flow_layout.addWidget(self.hair_flow_map)
        self.hair_flow_status_label = QtWidgets.QLabel("Build hair groups to create/update nodes.")
        self.hair_flow_status_label.setWordWrap(True)
        self.hair_flow_status_label.setStyleSheet("QLabel { color: #bbbbbb; }")
        flow_layout.addWidget(self.hair_flow_status_label)
        content.addWidget(flow_group, 2)

        parm_group = QtWidgets.QGroupBox("Vellum Hair Parameters")
        parm_layout = QtWidgets.QFormLayout(parm_group)
        self.hair_solve_enabled_chk = QtWidgets.QCheckBox("Create / Use Solve Nodes")
        self.hair_solve_enabled_chk.setChecked(True)
        self.hair_density_spin = self._make_scientific_spin(0.000003, 0.000001)
        self.hair_thickness_spin = self._make_scientific_spin(0.0003, 0.0001)
        self.hair_stretch_stiffness_spin = self._make_scientific_spin(1.0, 0.1)
        self.hair_stretch_exp_spin = QtWidgets.QSpinBox()
        self.hair_stretch_exp_spin.setRange(-10, 10)
        self.hair_stretch_exp_spin.setValue(3)
        self.hair_bend_stiffness_spin = self._make_scientific_spin(5.0, 0.1)
        self.hair_bend_exp_spin = QtWidgets.QSpinBox()
        self.hair_bend_exp_spin.setRange(-10, 10)
        self.hair_bend_exp_spin.setValue(-7)
        self.hair_bend_damping_spin = self._make_scientific_spin(0.03, 0.01)
        self.hair_pin_stretch_spin = self._make_scientific_spin(5.0, 0.1)
        self.hair_pin_exp_spin = QtWidgets.QSpinBox()
        self.hair_pin_exp_spin.setRange(-10, 10)
        self.hair_pin_exp_spin.setValue(-3)
        self.btn_apply_hair_params_all = QtWidgets.QPushButton("Apply Hair Params To All")
        parm_layout.addRow(self.hair_solve_enabled_chk)
        parm_layout.addRow("Density", self.hair_density_spin)
        parm_layout.addRow("Thickness", self.hair_thickness_spin)
        parm_layout.addRow("Stretch Stiffness", self.hair_stretch_stiffness_spin)
        parm_layout.addRow("Stretch Exp", self.hair_stretch_exp_spin)
        parm_layout.addRow("Bend Stiffness", self.hair_bend_stiffness_spin)
        parm_layout.addRow("Bend Exp", self.hair_bend_exp_spin)
        parm_layout.addRow("Bend Damping", self.hair_bend_damping_spin)
        parm_layout.addRow("Pin Stretch", self.hair_pin_stretch_spin)
        parm_layout.addRow("Pin Exp", self.hair_pin_exp_spin)
        parm_layout.addRow(self.btn_apply_hair_params_all)
        content.addWidget(parm_group, 2)
        outer.addLayout(content, 1)

        self._refresh_hair_group_combo()
        self._refresh_hair_flow_controls()
        return group

    def _make_scientific_spin(self, value, step):
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(-1000000000.0, 1000000000.0)
        spin.setDecimals(8)
        spin.setSingleStep(step)
        spin.setValue(value)
        return spin

    def _set_native_parm_node(self, node):
        """Track the active node without embedding Houdini's crash-prone widget."""
        node = self._validated_houdini_node(node)
        self.native_parm_node = node
        self._refresh_native_parm_nodes()
        if node is None:
            self.native_parm_status.setText("No active Vellum node")
            self.btn_open_native_parameters.setEnabled(False)
            return
        self.native_parm_status.setText("Active Vellum node: {}".format(node.path()))
        self.btn_open_native_parameters.setEnabled(True)

    def _refresh_native_parm_nodes(self):
        if not hasattr(self, "dynamic_parm_editor"):
            return
        node_items = []
        part_names = sorted(self.data.cloth_parts)
        if self.data.active_part in part_names:
            part_names.remove(self.data.active_part)
            part_names.insert(0, self.data.active_part)
        for part_name in part_names:
            vellum_path = self.node_manager.get_vellum_node_path(part_name)
            node = self.node_manager.get_node(vellum_path)
            if node is not None:
                node_items.append((part_name, node))
        if node_items:
            self.dynamic_parm_editor.set_nodes(node_items)
        else:
            self.dynamic_parm_editor.set_node(None)

    def _on_refresh_native_parameters(self):
        """Refresh values after manual edits in Houdini without background polling."""
        self._refresh_native_parm_nodes()
        if hasattr(self, "dynamic_parm_editor"):
            self.dynamic_parm_editor.refresh_values()
        self._log("Refreshed visible Vellum parameter values.")

    def _validated_houdini_node(self, node):
        if node is None:
            return None
        try:
            node.path()
            return node
        except Exception:
            return None

    def _open_native_parameter_editor(self):
        node = self._validated_houdini_node(self.native_parm_node)
        self.native_parm_node = node
        if hou is None or node is None:
            self._set_native_parm_node(None)
            return
        try:
            hou.ui.showFloatingParameterEditor(node=node)
        except Exception as error:
            try:
                pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
                if pane is not None:
                    pane.openFloatingParameterEditor(node)
                    return
            except Exception:
                pass
            self._log("Unable to open Houdini Parameter Editor: {}".format(error))

    def _build_param_group(self):
        group = QtWidgets.QGroupBox("Vellum Cloth Parameters")
        layout = QtWidgets.QVBoxLayout(group)

        param_splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        param_splitter.setChildrenCollapsible(False)
        param_splitter.addWidget(self._build_param_section("Base", ["thickness", "density", "damping_ratio"]))
        param_splitter.addWidget(self._build_param_section("Stretch / Compression", ["stretch_stiffness", "compression_stiffness"]))
        param_splitter.addWidget(self._build_param_section("Bend", ["bend_stiffness"]))
        param_splitter.setSizes([400, 400, 300])
        layout.addWidget(param_splitter)

        preset_layout = QtWidgets.QHBoxLayout()
        self.preset_combo = QtWidgets.QComboBox()
        self.btn_apply_preset = QtWidgets.QPushButton("Apply Preset")
        self.btn_save_preset = QtWidgets.QPushButton("Save Current As Preset")
        self.btn_apply_params = QtWidgets.QPushButton("Apply To Active Part")
        self.btn_apply_all_params = QtWidgets.QPushButton("Apply To All Parts")

        preset_layout.addWidget(self.preset_combo, 1)
        preset_layout.addWidget(self.btn_apply_preset)
        preset_layout.addWidget(self.btn_save_preset)
        preset_layout.addStretch()
        preset_layout.addWidget(self.btn_apply_params)
        preset_layout.addWidget(self.btn_apply_all_params)
        layout.addLayout(preset_layout)

        return group

    def _build_version_group(self):
        version_group = QtWidgets.QGroupBox("Parameter Versions")
        version_layout = QtWidgets.QVBoxLayout(version_group)
        version_top = QtWidgets.QHBoxLayout()
        self.wedge_enabled_chk = QtWidgets.QCheckBox("Enable versions from row multipliers")
        self.btn_generate_versions = QtWidgets.QPushButton("Generate Versions")
        self.btn_cook_versions = QtWidgets.QPushButton("Cook Versions")
        self.btn_cook_versions.setEnabled(False)
        version_top.addWidget(self.wedge_enabled_chk)
        version_top.addStretch()
        version_top.addWidget(self.btn_generate_versions)
        version_top.addWidget(self.btn_cook_versions)
        version_grid = QtWidgets.QGridLayout()
        version_grid.setColumnStretch(0, 1)
        version_grid.addWidget(QtWidgets.QLabel("Parameter"), 0, 0)
        version_grid.addWidget(QtWidgets.QLabel("Enable"), 0, 1)
        version_grid.addWidget(QtWidgets.QLabel("Multipliers"), 0, 2)
        ordered_names = self.vellum_config.get("fixed", []) + self.vellum_config.get("editable", [])
        for row, name in enumerate(ordered_names, 1):
            if name not in self.vellum_config.get("parm_map", {}):
                continue
            version_enabled = QtWidgets.QCheckBox()
            version_multiplier = QtWidgets.QComboBox()
            version_multiplier.addItems([
                "x0.5/x1/x2", "x0.75/x1/x1.25", "x0.5/x1/x1.5/x2",
                "x1/x2/x3", "x1"
            ])
            version_multiplier.setEnabled(False)
            version_enabled.toggled.connect(version_multiplier.setEnabled)
            self.param_version_enabled_widgets[name] = version_enabled
            self.param_version_multiplier_widgets[name] = version_multiplier
            version_grid.addWidget(QtWidgets.QLabel(name), row, 0)
            version_grid.addWidget(version_enabled, row, 1, QtCore.Qt.AlignCenter)
            version_grid.addWidget(version_multiplier, row, 2)
        self.version_list = QtWidgets.QListWidget()
        version_layout.addLayout(version_top)
        version_layout.addLayout(version_grid)
        version_layout.addWidget(self.version_list)
        return version_group

    def _build_param_section(self, title, param_names):
        group = QtWidgets.QGroupBox(title)
        grid = QtWidgets.QGridLayout(group)
        grid.setColumnStretch(1, 1)
        grid.addWidget(QtWidgets.QLabel("Parameter"), 0, 0)
        grid.addWidget(QtWidgets.QLabel("Value"), 0, 1)
        grid.addWidget(QtWidgets.QLabel("×"), 0, 2)

        all_params = set(self.vellum_config.get("fixed", []) + self.vellum_config.get("editable", []))
        row = 1
        for name in param_names:
            if name not in all_params:
                continue
            label = QtWidgets.QLabel(
                self.vellum_config.get("labels", {}).get(name, name)
            )
            spin = QtWidgets.QDoubleSpinBox()
            spin.setRange(0.0, 100000000.0)
            spin.setDecimals(5)
            spin.setSingleStep(0.1)
            exponent_parm = self.vellum_config.get("exponent_map", {}).get(name)
            if exponent_parm:
                adjust_multiplier = QtWidgets.QComboBox()
                for exponent in range(10, -11, -1):
                    adjust_multiplier.addItem(self._exponent_label(exponent), exponent)
                adjust_multiplier.setCurrentIndex(adjust_multiplier.findData(0))
                self.param_adjust_multiplier_widgets[name] = adjust_multiplier
            else:
                adjust_multiplier = QtWidgets.QLabel("—")
                adjust_multiplier.setAlignment(QtCore.Qt.AlignCenter)
            self.param_widgets[name] = spin
            grid.addWidget(label, row, 0)
            grid.addWidget(spin, row, 1)
            grid.addWidget(adjust_multiplier, row, 2)
            row += 1

        return group

    def _exponent_label(self, exponent):
        if exponent == 0:
            return "1"
        if exponent > 0 and exponent <= 6:
            return "{:,.0f}".format(10.0 ** exponent).replace(",", " ")
        if exponent < 0 and exponent >= -6:
            return ("{:.{}f}".format(10.0 ** exponent, -exponent)).rstrip("0")
        return "1e{:+d}".format(exponent)

    def _build_preview_group(self):
        preview_group = QtWidgets.QGroupBox("Simulation Preview")
        preview_layout = QtWidgets.QVBoxLayout(preview_group)
        preview_options = QtWidgets.QGridLayout()
        self.preview_render_chk = QtWidgets.QCheckBox("Render JPG preview sequence")
        self.preview_render_chk.setChecked(True)
        self.preview_width_spin = QtWidgets.QSpinBox()
        self.preview_width_spin.setRange(64, 8192)
        self.preview_width_spin.setValue(960)
        self.preview_height_spin = QtWidgets.QSpinBox()
        self.preview_height_spin.setRange(64, 8192)
        self.preview_height_spin.setValue(540)
        default_frame_start, default_frame_end = self._scene_frame_range()
        self.preview_frame_start_spin = QtWidgets.QSpinBox()
        self.preview_frame_start_spin.setRange(-100000, 100000)
        self.preview_frame_start_spin.setValue(default_frame_start)
        self.preview_frame_end_spin = QtWidgets.QSpinBox()
        self.preview_frame_end_spin.setRange(-100000, 100000)
        self.preview_frame_end_spin.setValue(default_frame_end)
        self.preview_frame_step_spin = QtWidgets.QSpinBox()
        self.preview_frame_step_spin.setRange(1, 1000)
        self.preview_frame_step_spin.setValue(1)
        preview_options.addWidget(self.preview_render_chk, 0, 0, 1, 2)
        preview_options.addWidget(QtWidgets.QLabel("Resolution"), 1, 0)
        resolution_layout = QtWidgets.QHBoxLayout()
        resolution_layout.addWidget(self.preview_width_spin)
        resolution_layout.addWidget(QtWidgets.QLabel("×"))
        resolution_layout.addWidget(self.preview_height_spin)
        preview_options.addLayout(resolution_layout, 1, 1)
        preview_options.addWidget(QtWidgets.QLabel("Frames"), 2, 0)
        frame_layout = QtWidgets.QHBoxLayout()
        frame_layout.addWidget(self.preview_frame_start_spin)
        frame_layout.addWidget(QtWidgets.QLabel("to"))
        frame_layout.addWidget(self.preview_frame_end_spin)
        frame_layout.addWidget(QtWidgets.QLabel("step"))
        frame_layout.addWidget(self.preview_frame_step_spin)
        preview_options.addLayout(frame_layout, 2, 1)
        self.preview_list = QtWidgets.QListWidget()
        self.preview_list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.preview_tile_title_labels = []
        self.preview_tile_image_labels = []
        preview_tile_layout = QtWidgets.QHBoxLayout()
        for tile_index in range(3):
            tile_layout = QtWidgets.QVBoxLayout()
            title = QtWidgets.QLabel("Preview {}".format(tile_index + 1))
            title.setWordWrap(True)
            title.setStyleSheet("QLabel { color: #dddddd; }")
            image = QtWidgets.QLabel("No frame")
            image.setAlignment(QtCore.Qt.AlignCenter)
            image.setMinimumHeight(140)
            image.setStyleSheet(
                "QLabel { background: #181818; color: #888888; border: 1px solid #444; }"
            )
            tile_layout.addWidget(title)
            tile_layout.addWidget(image, 1)
            preview_tile_layout.addLayout(tile_layout, 1)
            self.preview_tile_title_labels.append(title)
            self.preview_tile_image_labels.append(image)
        self.preview_frame_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.preview_frame_slider.setEnabled(False)
        self.preview_frame_label = QtWidgets.QLabel("Frame: —")
        preview_frame_controls = QtWidgets.QHBoxLayout()
        self.btn_preview_play = QtWidgets.QPushButton("Play")
        self.btn_preview_play.setCheckable(True)
        self.btn_preview_play.setEnabled(False)
        self.preview_loop_chk = QtWidgets.QCheckBox("Loop")
        self.preview_loop_chk.setChecked(True)
        self.btn_refresh_preview_frames = QtWidgets.QPushButton("Refresh Preview Frames")
        self.btn_open_preview_folder = QtWidgets.QPushButton("Open Preview Folder")
        preview_frame_controls.addWidget(self.btn_preview_play)
        preview_frame_controls.addWidget(self.preview_loop_chk)
        preview_frame_controls.addWidget(self.btn_refresh_preview_frames)
        preview_frame_controls.addWidget(self.btn_open_preview_folder)
        preview_frame_controls.addStretch()
        preview_frame_controls.addWidget(self.preview_frame_label)
        preview_buttons = QtWidgets.QHBoxLayout()
        self.btn_open_preview = QtWidgets.QPushButton("Apply Selected Version")
        self.btn_open_solver = QtWidgets.QPushButton("Open Solver")
        self.btn_restore_version_base = QtWidgets.QPushButton("Restore Base Parameters")
        preview_layout.addLayout(preview_options)
        preview_layout.addWidget(self.preview_list)
        preview_layout.addLayout(preview_tile_layout)
        preview_layout.addWidget(self.preview_frame_slider)
        preview_layout.addLayout(preview_frame_controls)
        preview_buttons.addWidget(self.btn_open_preview)
        preview_buttons.addWidget(self.btn_open_solver)
        preview_buttons.addWidget(self.btn_restore_version_base)
        preview_layout.addLayout(preview_buttons)
        return preview_group

    def _make_list(self, title):
        group = QtWidgets.QGroupBox(title)
        layout = QtWidgets.QVBoxLayout(group)
        list_widget = QtWidgets.QListWidget()
        list_widget.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        layout.addWidget(list_widget)
        group.list_widget = list_widget
        return group

    def _make_path_tree(self, title):
        group = QtWidgets.QGroupBox(title)
        layout = QtWidgets.QVBoxLayout(group)
        tree_widget = QtWidgets.QTreeWidget()
        tree_widget.setHeaderLabels(["Object", "Full Path"])
        tree_widget.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        tree_widget.setAlternatingRowColors(False)
        layout.addWidget(tree_widget)
        group.tree_widget = tree_widget
        return group

    def _connect_signals(self):
        self.btn_browse_abc.clicked.connect(self._on_browse_abc)
        self.btn_load_abc.clicked.connect(self._on_load_abc)
        self.btn_refresh_groups.clicked.connect(self._on_refresh_groups)
        self.btn_apply_scene_role.clicked.connect(self._on_apply_scene_role)
        self.scene_role_edit.editingFinished.connect(self._on_scene_role_edit_finished)
        self.btn_adopt_existing_scene.clicked.connect(self._on_adopt_existing_scene)
        self.btn_bind_scene_nodes.clicked.connect(self._on_bind_scene_nodes)
        self.btn_auto_locate_scene_nodes.clicked.connect(self._on_auto_locate_scene_nodes)
        self.btn_config_nodes.clicked.connect(self._on_config_nodes)
        self.btn_validate_nodes.clicked.connect(self._on_validate_nodes)
        self.btn_build_hair_groups.clicked.connect(self._on_build_hair_groups)
        self.hair_separate_abc_chk.toggled.connect(self._on_hair_separate_abc_toggled)
        self.btn_browse_hair_abc.clicked.connect(self._on_browse_hair_abc)
        self.btn_pick_hair_paths.clicked.connect(self._on_pick_hair_paths)
        self.hair_group_level_combo.currentIndexChanged.connect(self._on_hair_group_level_changed)
        self.btn_browse_hair_export_dir.clicked.connect(self._on_browse_hair_export_dir)
        self.btn_build_hair_abc_export.clicked.connect(self._on_build_hair_abc_export)
        self.btn_build_hair_abc_top.clicked.connect(self._on_build_hair_abc_top)
        self.btn_refresh_hair_groups.clicked.connect(self._refresh_hair_group_combo)
        self.hair_group_combo.currentIndexChanged.connect(self._on_hair_group_combo_changed)
        self.btn_ensure_hair_flow.clicked.connect(self._on_ensure_hair_flow)
        self.hair_flow_map.nodeSelected.connect(self._on_hair_flow_graphic_selected)
        self.hair_map.partSelected.connect(self._on_select_hair_group)
        self.btn_generate_hair_graphics.clicked.connect(self._on_generate_graphics_from_hair_groups)
        self.btn_customize_hair_graphic.clicked.connect(self._on_customize_hair_graphic)
        self.hair_solve_enabled_chk.toggled.connect(self._on_hair_solve_enabled_toggled)
        for widget in (
                self.hair_density_spin,
                self.hair_thickness_spin,
                self.hair_stretch_stiffness_spin,
                self.hair_stretch_exp_spin,
                self.hair_bend_stiffness_spin,
                self.hair_bend_exp_spin,
                self.hair_bend_damping_spin,
                self.hair_pin_stretch_spin,
                self.hair_pin_exp_spin):
            widget.valueChanged.connect(self._on_hair_parameter_changed)
        self.btn_apply_hair_params_all.clicked.connect(self._on_apply_hair_params_to_all)
        self.abc_list.tree_widget.itemDoubleClicked.connect(self._on_abc_item_double_clicked)
        self.abc_list.tree_widget.itemSelectionChanged.connect(self._update_assignment_status)
        self.collision_list.list_widget.itemSelectionChanged.connect(self._update_assignment_status)
        self.cloth_list.list_widget.itemSelectionChanged.connect(self._update_assignment_status)
        self.cloth_list.list_widget.itemSelectionChanged.connect(
            lambda: self._refresh_status_item_selection(self.cloth_list.list_widget)
        )
        self.output_list.list_widget.itemSelectionChanged.connect(self._update_assignment_status)
        self.output_list.list_widget.itemSelectionChanged.connect(
            lambda: self._refresh_status_item_selection(self.output_list.list_widget)
        )
        self.part_list.list_widget.itemSelectionChanged.connect(self._update_assignment_status)
        self.matched_output_list.list_widget.itemSelectionChanged.connect(
            self._on_matched_output_selection_changed
        )
        self.output_match_mode_combo.currentIndexChanged.connect(self._on_output_match_mode_changed)
        self.btn_edit_output_match_rules.clicked.connect(self._on_edit_output_match_rules)
        self.btn_show_unmatched_only.toggled.connect(lambda checked: self._refresh_part_list())
        self.btn_refresh_output_matches.clicked.connect(self._on_refresh_output_matches)
        self.btn_exclude_matched_output.clicked.connect(self._on_exclude_selected_output_match)
        self.btn_assign_matched_output.clicked.connect(self._on_assign_selected_output_match)
        self.btn_viewport_assign_output_match.clicked.connect(
            self._on_viewport_assign_output_match
        )
        self.btn_run_auto_match.clicked.connect(self._on_run_auto_match_for_selected)
        self.btn_clear_manual_match.clicked.connect(self._on_clear_selected_manual_match)
        self.btn_build_vlp_warp.clicked.connect(self._on_build_vlp_warp)
        self.btn_apply_preset.clicked.connect(self._on_apply_preset)
        self.btn_save_preset.clicked.connect(self._on_save_preset)
        self.btn_apply_all_params.clicked.connect(self._on_apply_all_params)
        self.btn_refresh_native_parameters.clicked.connect(self._on_refresh_native_parameters)
        self.btn_ensure_node_flow.clicked.connect(self._on_ensure_node_flow)
        self.btn_refresh_node_flow.clicked.connect(self._refresh_node_flow_table)
        self.attach_constraint_chk.toggled.connect(self._on_attach_constraint_toggled)
        self.vlp_mult_spin.valueChanged.connect(self._on_vlp_mult_changed)
        self.btn_apply_flow_controls_all.clicked.connect(
            self._on_apply_flow_controls_to_all_parts
        )
        self.disable_external_chk.toggled.connect(
            lambda checked: self._on_wrangle_disable_toggle_changed(
                "discol_external",
                checked
            )
        )
        self.disable_self_chk.toggled.connect(
            lambda checked: self._on_wrangle_disable_toggle_changed(
                "discol_self",
                checked
            )
        )
        self.cloth_cache_enabled_chk.toggled.connect(
            self._on_cloth_cache_enabled_toggled
        )
        self.pin_match_animation_chk.toggled.connect(
            self._on_pin_match_animation_toggled
        )
        self.solver_input_mode_combo.currentIndexChanged.connect(
            self._on_solver_input_mode_changed
        )
        self.btn_choose_solver_input_parts.clicked.connect(
            self._on_choose_solver_input_parts
        )
        self.btn_update_solver_input.clicked.connect(self._on_update_solver_input)
        self.node_flow_map.nodeSelected.connect(self._on_node_flow_graphic_selected)
        self.parameter_part_combo.currentIndexChanged.connect(self._on_parameter_part_combo_changed)
        self.btn_customize_cloth_graphic.clicked.connect(self._on_customize_cloth_graphic)
        self.btn_generate_part_graphics.clicked.connect(self._on_generate_graphics_from_cloth_parts)
        self.btn_open_cloth_graphic_panel.clicked.connect(self._on_open_cloth_graphic_panel)
        self.btn_generate_versions.clicked.connect(self._on_generate_versions)
        self.btn_cook_versions.clicked.connect(self._on_cook_versions)
        self.btn_open_preview.clicked.connect(self._on_open_preview)
        self.btn_open_solver.clicked.connect(self._on_open_solver)
        self.btn_restore_version_base.clicked.connect(self._on_restore_version_base)
        self.preview_list.itemDoubleClicked.connect(self._on_open_preview)
        self.preview_list.currentRowChanged.connect(self._on_preview_row_changed)
        self.preview_list.itemSelectionChanged.connect(self._on_preview_selection_changed)
        self.btn_refresh_preview_frames.clicked.connect(self._refresh_selected_preview_frames)
        self.btn_open_preview_folder.clicked.connect(self._on_open_preview_folder)
        self.preview_frame_slider.valueChanged.connect(self._on_preview_frame_changed)
        self.btn_preview_play.toggled.connect(self._on_preview_play_toggled)
        self.btn_remove_collision.clicked.connect(self._on_remove_from_collision)
        self.btn_remove_cloth.clicked.connect(self._on_remove_from_cloth)
        self.btn_remove_output.clicked.connect(self._on_remove_from_output)
        self.btn_show_unassigned_cloth.toggled.connect(
            lambda checked: self._refresh_cloth_assignment_view()
        )
        self.btn_remove_from_part.clicked.connect(self._on_remove_from_part)
        self.btn_display_full_abc.clicked.connect(self._on_display_full_abc)
        self.btn_display_collision.clicked.connect(self._on_display_collision)
        self.btn_display_cloth.clicked.connect(self._on_display_cloth)
        self.btn_display_output.clicked.connect(self._on_display_output)
        self.btn_display_part.clicked.connect(self._on_display_active_part)
        self.btn_iso_collision.clicked.connect(lambda: self._on_isolate_selected("collision"))
        self.btn_iso_cloth.clicked.connect(lambda: self._on_isolate_selected("cloth"))
        self.btn_iso_output.clicked.connect(lambda: self._on_isolate_selected("output"))
        self.btn_iso_part.clicked.connect(lambda: self._on_isolate_selected("part"))
        self.btn_build_active_part_nodes.clicked.connect(self._on_build_active_part_nodes)
        self.btn_build_all_part_nodes.clicked.connect(self._on_build_all_part_nodes)
        self.cloth_map.partSelected.connect(
            lambda part_name: self._on_select_part(part_name, focus="vellum")
        )

    def _refresh_part_buttons(self):
        while self.part_button_layout.count():
            item = self.part_button_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        old_group = getattr(self, "part_button_group", None)
        if old_group is not None:
            old_group.deleteLater()
        self.part_button_group = QtWidgets.QButtonGroup(self)
        self.part_button_group.setExclusive(True)
        self.part_buttons = {}

        self.btn_add_cloth_part = QtWidgets.QPushButton("Add Part")
        self.btn_rename_cloth_part = QtWidgets.QPushButton("Rename Active")
        self.btn_delete_cloth_part = QtWidgets.QPushButton("Delete Active")
        self.btn_add_cloth_part.clicked.connect(self._on_add_cloth_part)
        self.btn_rename_cloth_part.clicked.connect(self._on_rename_cloth_part)
        self.btn_delete_cloth_part.clicked.connect(self._on_delete_cloth_part)

        self.part_button_layout.addWidget(self._operation_section_label("Cloth Part"))
        part_edit_layout = QtWidgets.QHBoxLayout()
        part_edit_layout.addWidget(self.btn_add_cloth_part)
        part_edit_layout.addWidget(self.btn_rename_cloth_part)
        part_edit_layout.addWidget(self.btn_delete_cloth_part)
        self.part_button_layout.addLayout(part_edit_layout)
        for part_name in sorted(self.data.cloth_parts):
            button = QtWidgets.QPushButton(part_name)
            button.setCheckable(True)
            button.setStyleSheet(
                "QPushButton:checked {"
                " background-color: rgb(70, 125, 175);"
                " border: 2px solid rgb(145, 195, 235);"
                " color: white; font-weight: bold;"
                "}"
            )
            button.clicked.connect(
                lambda checked=False, name=part_name: self._on_select_part(name, focus="display")
            )
            self.part_button_group.addButton(button)
            self.part_buttons[part_name] = button
            self.part_button_layout.addWidget(button)

        self.btn_add_to_collision = QtWidgets.QPushButton("Add Selection -> Collision")
        self.btn_add_to_cloth = QtWidgets.QPushButton("Add Selection -> Cloth")
        self.btn_add_to_output = QtWidgets.QPushButton("Add Selection -> Output")
        self.btn_add_to_part = QtWidgets.QPushButton("Add Cloth Selection -> Active Part")
        self.btn_pick_collision = QtWidgets.QPushButton("Tree Pick Collision")
        self.btn_pick_cloth = QtWidgets.QPushButton("Tree Pick Cloth")
        self.btn_pick_output = QtWidgets.QPushButton("Tree Pick Output")
        self.btn_pick_part = QtWidgets.QPushButton("Tree Pick Active Part")
        self.btn_viewport_collision = QtWidgets.QPushButton("Viewport Pick Collision")
        self.btn_viewport_cloth = QtWidgets.QPushButton("Viewport Pick Cloth")
        self.btn_viewport_output = QtWidgets.QPushButton("Viewport Pick Output")
        self.btn_viewport_part = QtWidgets.QPushButton("Viewport Pick Active Part")
        self.viewport_pick_mode_group = QtWidgets.QButtonGroup(self)
        self.viewport_pick_mode_group.setExclusive(True)
        self.viewport_pick_mode_buttons = {}
        mode_tooltip = (
            "Replace sets the target list to the picked objects. "
            "Add appends picked objects. Remove subtracts picked objects."
        )
        for mode, label in (("replace", "Replace"), ("add", "Add"), ("remove", "Remove")):
            radio = QtWidgets.QRadioButton(label)
            radio.setToolTip(mode_tooltip)
            radio.setProperty("mode", mode)
            self.viewport_pick_mode_group.addButton(radio)
            self.viewport_pick_mode_buttons[mode] = radio
        self.viewport_pick_mode_buttons["replace"].setChecked(True)
        self.btn_add_to_collision.clicked.connect(self._on_add_to_collision)
        self.btn_add_to_cloth.clicked.connect(self._on_add_to_cloth)
        self.btn_add_to_output.clicked.connect(self._on_add_to_output)
        self.btn_add_to_part.clicked.connect(self._on_add_to_part)
        self.btn_pick_collision.clicked.connect(self._on_pick_collision_paths)
        self.btn_pick_cloth.clicked.connect(self._on_pick_cloth_paths)
        self.btn_pick_output.clicked.connect(self._on_pick_output_paths)
        self.btn_pick_part.clicked.connect(self._on_pick_part_paths)
        self.btn_viewport_collision.clicked.connect(self._on_viewport_pick_collision)
        self.btn_viewport_cloth.clicked.connect(self._on_viewport_pick_cloth)
        self.btn_viewport_output.clicked.connect(self._on_viewport_pick_output)
        self.btn_viewport_part.clicked.connect(self._on_viewport_pick_part)

        self.part_button_layout.addWidget(self._horizontal_separator())
        self.part_button_layout.addWidget(self._operation_section_label("Add Selected Parsed ABC"))
        self.part_button_layout.addWidget(self.btn_add_to_collision)
        self.part_button_layout.addWidget(self.btn_add_to_cloth)
        self.part_button_layout.addWidget(self.btn_add_to_output)
        self.part_button_layout.addWidget(self._operation_section_label("Assign Selected Cloth"))
        self.part_button_layout.addWidget(self.btn_add_to_part)
        self.part_button_layout.addWidget(self._horizontal_separator())
        self.part_button_layout.addWidget(self._operation_section_label("Tree Pick"))
        self.part_button_layout.addWidget(self.btn_pick_collision)
        self.part_button_layout.addWidget(self.btn_pick_cloth)
        self.part_button_layout.addWidget(self.btn_pick_output)
        self.part_button_layout.addWidget(self.btn_pick_part)
        self.part_button_layout.addWidget(self._horizontal_separator())
        self.part_button_layout.addWidget(self._operation_section_label("Viewport Pick"))
        viewport_mode_layout = QtWidgets.QHBoxLayout()
        viewport_mode_layout.addWidget(QtWidgets.QLabel("Mode"))
        viewport_mode_layout.addWidget(self.viewport_pick_mode_buttons["replace"])
        viewport_mode_layout.addWidget(self.viewport_pick_mode_buttons["add"])
        viewport_mode_layout.addWidget(self.viewport_pick_mode_buttons["remove"])
        viewport_mode_layout.addStretch()
        self.part_button_layout.addLayout(viewport_mode_layout)
        self.part_button_layout.addWidget(self.btn_viewport_collision)
        self.part_button_layout.addWidget(self.btn_viewport_cloth)
        self.part_button_layout.addWidget(self.btn_viewport_output)
        self.part_button_layout.addWidget(self.btn_viewport_part)
        self.part_button_layout.addStretch()
        self._refresh_parameter_part_combo()

    def _refresh_parameter_part_combo(self):
        if not hasattr(self, "parameter_part_combo"):
            return
        self._refreshing_parameter_part_combo = True
        current = self.data.active_part
        self.parameter_part_combo.clear()
        for part_name in sorted(self.data.cloth_parts):
            self.parameter_part_combo.addItem(part_name)
        if current:
            index = self.parameter_part_combo.findText(current)
            if index >= 0:
                self.parameter_part_combo.setCurrentIndex(index)
        self._refreshing_parameter_part_combo = False

    def _on_parameter_part_combo_changed(self, index):
        if self._refreshing_parameter_part_combo or index < 0:
            return
        part_name = self.parameter_part_combo.itemText(index)
        if part_name:
            self._on_select_part(part_name, focus="vellum")

    def _on_customize_cloth_graphic(self):
        dialog = ClothGraphicEditorDialog(
            self.cloth_graphic_zones,
            self.data.cloth_parts.keys(),
            self
        )
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return
        self.cloth_graphic_zones = dialog.result_zones()
        self._save_cloth_graphic_layout()
        self._log("Saved cloth graphic layout.")

    def _on_open_cloth_graphic_panel(self):
        if self.cloth_graphic_panel is None:
            self.cloth_graphic_panel = ClothGraphicPanelDialog(self, self)
        self.cloth_graphic_panel.sync_from_owner()
        self.cloth_graphic_panel.show()
        self.cloth_graphic_panel.raise_()
        self.cloth_graphic_panel.activateWindow()

    def _on_generate_graphics_from_cloth_parts(self):
        """Capture viewport thumbnails for cloth parts as graphic selector zones."""
        if not self.data.cloth_parts:
            self._log("No cloth parts are available for graphic generation.")
            return
        reply = QtWidgets.QMessageBox.question(
            self,
            "Generate Cloth Graphics",
            "Capture viewport images for all cloth parts and replace the current graphic layout?\n\n"
            "Default rectangle elements will be removed; only the generated image elements will remain.",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )
        if reply != QtWidgets.QMessageBox.Yes:
            return
        generated = []
        part_names = sorted(self.data.cloth_parts)
        self.cloth_graphic_zones = []
        for index, part_name in enumerate(part_names):
            display_path = self.node_manager.get_part_display_node_path(part_name)
            if not display_path or self.node_manager.get_node(display_path) is None:
                self._log("Skipped graphic capture for {}: no display null.".format(part_name))
                continue
            self._frame_viewport_for_graphic_capture(display_path)
            QtWidgets.QApplication.processEvents()
            time.sleep(0.25)
            pixmap = self._capture_houdini_viewport_pixmap_for_graphic()
            if pixmap.isNull():
                self._log("Skipped graphic capture for {}: viewport capture failed.".format(part_name))
                continue
            pixmap = self._remove_graphic_capture_hud(pixmap)
            pixmap = self._trim_graphic_capture_pixmap(pixmap)
            image_path = self._save_graphic_pixmap_for_layout(pixmap, "part_{}".format(part_name))
            if not image_path:
                continue
            aspect_ratio = float(pixmap.width()) / float(max(1, pixmap.height()))
            rect = self._graphic_grid_rect(index, len(part_names), aspect_ratio)
            self.cloth_graphic_zones.append({
                "id": "auto_{}".format(part_name),
                "part": part_name,
                "label": part_name,
                "shape": "image",
                "image_path": image_path,
                "image_aspect_ratio": aspect_ratio,
                "rect": rect,
                "color": "#4a6073",
                "auto_generated": True,
            })
            generated.append(part_name)
        self._save_cloth_graphic_layout()
        self._sync_cloth_graphic_widgets()
        self._log("Generated cloth graphic elements for {} part(s).".format(len(generated)))

    def _on_generate_graphics_from_hair_groups(self):
        groups = self.node_manager.hair_group_names()
        if not groups:
            self._log("No hair groups are available for graphic generation.")
            return
        reply = QtWidgets.QMessageBox.question(
            self,
            "Generate Hair Graphics",
            "Capture viewport images for all hair groups and replace the current hair graphic layout?\n\n"
            "Only generated image elements will remain.",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )
        if reply != QtWidgets.QMessageBox.Yes:
            return
        generated = []
        self.hair_graphic_zones = []
        for index, group_name in enumerate(groups):
            display_path = self.node_manager.get_hair_flow_node_path(group_name, "null")
            if not display_path or self.node_manager.get_node(display_path) is None:
                self._log("Skipped hair graphic capture for {}: no null node.".format(group_name))
                continue
            self._frame_viewport_for_graphic_capture(display_path)
            QtWidgets.QApplication.processEvents()
            time.sleep(0.25)
            pixmap = self._capture_houdini_viewport_pixmap_for_graphic()
            if pixmap.isNull():
                self._log("Skipped hair graphic capture for {}: viewport capture failed.".format(group_name))
                continue
            pixmap = self._remove_graphic_capture_hud(pixmap)
            pixmap = self._trim_graphic_capture_pixmap(pixmap)
            image_path = self._save_graphic_pixmap_for_layout(pixmap, "hair_{}".format(group_name))
            if not image_path:
                continue
            aspect_ratio = float(pixmap.width()) / float(max(1, pixmap.height()))
            rect = self._graphic_grid_rect(index, len(groups), aspect_ratio)
            self.hair_graphic_zones.append({
                "id": "auto_hair_{}".format(group_name),
                "part": group_name,
                "label": group_name,
                "shape": "image",
                "image_path": image_path,
                "image_aspect_ratio": aspect_ratio,
                "rect": rect,
                "color": "#4a6073",
                "auto_generated": True,
            })
            generated.append(group_name)
        self._save_hair_graphic_layout()
        self._sync_hair_graphic_widgets()
        self._log("Generated hair graphic elements for {} group(s).".format(len(generated)))

    def _on_browse_hair_export_dir(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Select Hair ABC Output Directory",
            ""
        )
        if path:
            self.hair_export_dir_edit.setText(path.replace("\\", "/"))

    def _on_build_hair_abc_export(self):
        self._sync_role_before_hair_operation()
        options = self._current_hair_export_options()
        try:
            result = self.node_manager.ensure_hair_abc_export_nodes(
                mode=options["mode"],
                options=options
            )
        except Exception as error:
            self._log("Unable to build Hair ABC export nodes: {}".format(error))
            if hasattr(self, "hair_export_status_label"):
                self.hair_export_status_label.setText("Hair ABC export build failed: {}".format(error))
            return
        self._sync_node_config_from_manager(save=True)
        count = len(result.get("exports", {}))
        if hasattr(self, "hair_export_status_label"):
            self.hair_export_status_label.setText(
                "Built Hair ABC export nodes: {} item(s), mode={}.".format(
                    count,
                    options["mode"]
                )
            )
        self._log("Built Hair ABC export nodes for {} item(s).".format(count))

    def _on_build_hair_abc_top(self):
        self._sync_role_before_hair_operation()
        options = self._current_hair_export_options()
        try:
            result = self.node_manager.ensure_hair_abc_top_nodes(
                mode=options["mode"],
                options=options
            )
        except Exception as error:
            self._log("Unable to build Hair ABC TOP fetches: {}".format(error))
            if hasattr(self, "hair_export_status_label"):
                self.hair_export_status_label.setText("Hair ABC TOP build failed: {}".format(error))
            return
        self._sync_node_config_from_manager(save=True)
        count = len(result.get("fetches", {}))
        if hasattr(self, "hair_export_status_label"):
            self.hair_export_status_label.setText(
                "Built Hair ABC TOP fetches: {} item(s). TOP: {}".format(
                    count,
                    result.get("top_network", "")
                )
            )
        self._log("Built Hair ABC TOP fetches for {} item(s).".format(count))

    def _capture_houdini_viewport_pixmap_for_graphic(self):
        dialog_helper = ClothGraphicEditorDialog([], [], self)
        try:
            return dialog_helper._capture_houdini_viewport_pixmap()
        finally:
            dialog_helper.deleteLater()

    def _frame_viewport_for_graphic_capture(self, node_path):
        if hou is None or not node_path:
            return False
        node = self.node_manager.get_node(node_path)
        if node is None:
            return False
        self._clear_other_graphic_capture_template_flags(node)
        try:
            node.setDisplayFlag(True)
        except Exception:
            pass
        try:
            node.setRenderFlag(True)
        except Exception:
            pass
        try:
            node.setTemplateFlag(True)
        except Exception:
            pass
        try:
            node.setCurrent(True, clear_all_selected=True)
        except Exception:
            pass
        try:
            node.setSelected(True, clear_all_selected=True)
        except Exception:
            pass
        try:
            scene_viewer = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
        except Exception:
            scene_viewer = None
        if scene_viewer is None:
            return False
        try:
            scene_viewer.setPwd(node.parent())
        except Exception:
            pass
        viewport = None
        try:
            viewport = scene_viewer.curViewport()
        except Exception:
            viewport = None
        framed = False
        for target in (scene_viewer, viewport):
            if target is None:
                continue
            for method_name in ("frameSelected", "homeSelected", "homeAll", "viewAll"):
                method = getattr(target, method_name, None)
                if method is None:
                    continue
                try:
                    method()
                    framed = True
                    break
                except Exception:
                    continue
            if framed:
                break
        if viewport is not None and not framed:
            try:
                geometry = node.geometry()
                bbox = geometry.boundingBox()
                method = getattr(viewport, "frameBoundingBox", None)
                if method is not None:
                    method(bbox)
                    framed = True
            except Exception:
                pass
        return framed

    def _clear_other_graphic_capture_template_flags(self, active_node):
        if active_node is None:
            return
        try:
            active_path = active_node.path()
        except Exception:
            active_path = ""
        for node in self._graphic_capture_template_nodes_in_current_geo(active_node):
            try:
                if node.path() == active_path:
                    continue
            except Exception:
                pass
            try:
                node.setTemplateFlag(False)
            except Exception:
                pass

    def _graphic_capture_template_nodes_in_current_geo(self, active_node):
        try:
            parent = active_node.parent()
        except Exception:
            parent = None
        if parent is None:
            return []
        nodes = []
        seen = set()
        stack = []
        try:
            stack.extend(parent.children())
        except Exception:
            return nodes
        while stack:
            node = stack.pop(0)
            self._append_unique_houdini_node(nodes, seen, node)
            try:
                stack.extend(node.children())
            except Exception:
                pass
        return nodes

    def _append_unique_houdini_node(self, result, seen, node):
        if node is None:
            return
        try:
            path = node.path()
        except Exception:
            return
        if path in seen:
            return
        seen.add(path)
        result.append(node)

    def _remove_graphic_capture_hud(self, pixmap):
        """Crop the common Houdini viewport camera/HUD text area before fitting art."""
        if pixmap.isNull():
            return pixmap
        width = pixmap.width()
        height = pixmap.height()
        if width < 64 or height < 64:
            return pixmap
        # Houdini's camera/viewport label is usually in the upper-right corner,
        # while the viewport axis/coordinate HUD is commonly near the bottom
        # right. Remove these strips first so the later content crop is driven
        # by the cloth silhouette, not HUD text.
        top_crop = int(height * 0.055)
        right_crop = int(width * 0.18)
        bottom_crop = int(height * 0.075)
        rect = QtCore.QRect(
            0,
            min(top_crop, height - 1),
            max(1, width - right_crop),
            max(1, height - top_crop - bottom_crop),
        )
        return pixmap.copy(rect)

    def _trim_graphic_capture_pixmap(self, pixmap):
        if pixmap.isNull():
            return pixmap
        image = pixmap.toImage().convertToFormat(QtGui.QImage.Format_ARGB32)
        width = image.width()
        height = image.height()
        if width < 32 or height < 32:
            return pixmap
        samples = [
            QtGui.QColor(image.pixel(0, 0)),
            QtGui.QColor(image.pixel(width - 1, 0)),
            QtGui.QColor(image.pixel(0, height - 1)),
            QtGui.QColor(image.pixel(width - 1, height - 1)),
        ]
        background = QtGui.QColor(
            sum(color.red() for color in samples) // len(samples),
            sum(color.green() for color in samples) // len(samples),
            sum(color.blue() for color in samples) // len(samples),
        )
        threshold = 34
        left, top = width, height
        right, bottom = -1, -1
        step = 2 if width * height > 900000 else 1
        for y in range(0, height, step):
            for x in range(0, width, step):
                color = QtGui.QColor(image.pixel(x, y))
                delta = (
                    abs(color.red() - background.red()) +
                    abs(color.green() - background.green()) +
                    abs(color.blue() - background.blue())
                )
                if delta <= threshold:
                    continue
                left = min(left, x)
                top = min(top, y)
                right = max(right, x)
                bottom = max(bottom, y)
        if right <= left or bottom <= top:
            return pixmap
        crop_w = right - left + 1
        crop_h = bottom - top + 1
        if crop_w > width * 0.92 and crop_h > height * 0.92:
            return pixmap
        margin = max(12, int(max(crop_w, crop_h) * 0.08))
        left = max(0, left - margin)
        top = max(0, top - margin)
        right = min(width - 1, right + margin)
        bottom = min(height - 1, bottom + margin)
        return pixmap.copy(QtCore.QRect(left, top, right - left + 1, bottom - top + 1))

    def _save_graphic_pixmap_for_layout(self, pixmap, prefix):
        dialog_helper = ClothGraphicEditorDialog([], [], self)
        try:
            path = dialog_helper._save_graphic_pixmap(pixmap)
            if not path:
                return ""
            resolved_path = _resolve_graphic_image_path(path)
            folder = os.path.dirname(resolved_path)
            ext = os.path.splitext(resolved_path)[1] or ".png"
            role = self.node_manager.current_scene_role_name() if hasattr(self, "node_manager") else ""
            role_prefix = re.sub(r"[^0-9a-zA-Z_]+", "_", role).strip("_")
            safe_prefix = re.sub(r"[^0-9a-zA-Z_]+", "_", prefix).strip("_") or "part"
            if role_prefix and not safe_prefix.startswith(role_prefix + "_"):
                safe_prefix = "{}_{}".format(role_prefix, safe_prefix)
            target = os.path.join(
                folder,
                "{}_{}.png".format(
                    safe_prefix,
                    int(time.time() * 1000)
                )
            ).replace("\\", "/")
            try:
                os.replace(resolved_path, target)
                return target
            except Exception:
                return resolved_path
        finally:
            dialog_helper.deleteLater()

    def _graphic_grid_rect(self, index, total, aspect_ratio):
        columns = max(1, int(total ** 0.5 + 0.999))
        rows = max(1, int((total + columns - 1) / columns))
        cell_w = 0.92 / columns
        cell_h = 0.86 / rows
        width = min(cell_w * 0.82, cell_h * 0.82 * aspect_ratio)
        height = width / max(0.01, aspect_ratio)
        if height > cell_h * 0.82:
            height = cell_h * 0.82
            width = height * max(0.01, aspect_ratio)
        col = index % columns
        row = index // columns
        x = 0.04 + col * cell_w + (cell_w - width) / 2.0
        y = 0.08 + row * cell_h + (cell_h - height) / 2.0
        return [x, y, width, height]

    def _operation_section_label(self, text):
        label = QtWidgets.QLabel(text)
        label.setStyleSheet("QLabel { color: #cccccc; font-weight: bold; }")
        return label

    def _on_output_match_mode_changed(self, index):
        if index < 0:
            return
        mode = self.output_match_mode_combo.itemData(index)
        if not mode:
            return
        self.data.output_match_mode = mode
        self.rules["output_match_mode"] = mode
        self._mark_output_matches_dirty()
        self._save_part_configs()
        self._refresh_lists()
        self._log("Output match mode: {}".format(self.output_match_mode_combo.currentText()))

    def _on_edit_output_match_rules(self):
        rules = self.rules.get("output_match_rules", {})
        dialog = OutputMatchRulesDialog(rules, self)
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return
        self.rules["output_match_rules"] = dialog.rules
        self.node_manager.set_output_match_rules(dialog.rules)
        self._mark_output_matches_dirty()
        self._save_part_configs()
        self._refresh_lists()
        self._log("Updated project output match rules.")

    def _on_exclude_selected_output_match(self):
        row = self._selected_matched_output_row()
        if not row:
            self._log("Select a Matched Output row before excluding a match.")
            return
        part_path, output_path, rule = row
        if not output_path:
            self._log("Selected row has no output match to exclude.")
            return
        self.data.add_output_match_exclusion(part_path, output_path)
        self._save_output_match_manual()
        self._refresh_lists()
        self._log("Excluded output match: {} -> {}".format(part_path, output_path))

    def _on_assign_selected_output_match(self):
        row = self._selected_matched_output_row()
        if not row:
            self._log("Select a Matched Output row before assigning output.")
            return
        selected_outputs = self._selected_names(self.output_list.list_widget)
        if not selected_outputs:
            self._log("Select one Output list element to assign.")
            return
        part_path = row[0]
        output_value = selected_outputs if len(selected_outputs) > 1 else selected_outputs[0]
        self.data.set_output_match_override(part_path, output_value)
        self._save_output_match_manual()
        self._refresh_lists()
        self._log("Assigned manual output match: {} -> {}".format(part_path, output_value))

    def _on_viewport_assign_output_match(self):
        row = self._selected_matched_output_row()
        if not row:
            self._log("Select a Matched Output row before viewport assigning output.")
            return
        part_path = row[0]
        picked_outputs = self._viewport_pick_candidates(
            "output",
            self.data.output_objects,
            "Select output geometry for {}".format(
                abc_parser.object_basename(part_path) or part_path
            )
        )
        if picked_outputs is None:
            return
        if not picked_outputs:
            self._log("Viewport pick did not match any Output list elements.")
            return
        output_value = picked_outputs if len(picked_outputs) > 1 else picked_outputs[0]
        self.data.set_output_match_override(part_path, output_value)
        self._save_output_match_manual()
        self._refresh_lists()
        self._log("Viewport assigned output match: {} -> {}".format(part_path, output_value))

    def _on_clear_selected_manual_match(self):
        row = self._selected_matched_output_row()
        if not row:
            self._log("Select a Matched Output row before clearing manual rules.")
            return
        part_path, output_path, rule = row
        if output_path:
            self.data.remove_output_match_exclusion(part_path, output_path)
        else:
            self.data.remove_output_match_exclusions_for_part(part_path)
        self.data.remove_output_match_override(part_path)
        self._save_output_match_manual()
        self._refresh_lists()
        self._log("Cleared manual output rule for: {}".format(part_path))

    def _on_run_auto_match_for_selected(self):
        row = self._selected_matched_output_row()
        if not row:
            self._log("Select a Matched Output row before running auto match.")
            return
        part_path = row[0]
        self.data.remove_output_match_override(part_path)
        self.data.remove_output_match_exclusions_for_part(part_path)
        self._save_output_match_manual()
        self._refresh_lists()
        self._log("Re-enabled auto match for: {}".format(part_path))

    def _on_build_vlp_warp(self):
        if not self.data.active_part:
            self._log("Select a cloth part before building VLP Warp nodes.")
            return
        if not self.data.output_objects:
            self._log("Add Output elements before building VLP Warp nodes.")
            return
        self.node_manager.set_output_match_manual(
            self.data.output_match_overrides,
            self.data.output_match_exclusions,
            self.data.output_match_cardinality,
            self.data.output_match_auto_disabled_parts
        )
        result = self.node_manager.ensure_part_pointdeform(
            self.data.active_part,
            self.data.cloth_parts.get(self.data.active_part, []),
            self.data.output_objects,
            match_mode=self.data.output_match_mode,
            cardinality=self.data.output_match_cardinality
        )
        self._sync_node_config_from_manager(save=True)
        self._refresh_part_list()
        if result.get("created"):
            self._log(
                "Built VLP Warp for {}: {} output match(es).".format(
                    self.data.active_part,
                    len(result.get("pairs", []))
                )
            )
        else:
            self._log(
                "No VLP Warp nodes built for {}. Check matched output and dynamic source.".format(
                    self.data.active_part
                )
            )

    def _on_build_active_part_nodes(self):
        if not self.data.active_part:
            self._log("Select a cloth part before building nodes.")
            return
        self._build_part_nodes(self.data.active_part)

    def _on_build_all_part_nodes(self):
        if not self.data.cloth_parts:
            self._log("No cloth parts to build.")
            return
        built = 0
        for part_name in sorted(self.data.cloth_parts):
            if self._build_part_nodes(part_name, log=False, update_solver_input=False):
                built += 1
        self._update_solver_input_from_ui(log=False)
        self._log("Built cloth nodes for {} part(s).".format(built))

    def _build_part_nodes(self, part_name, log=True, update_solver_input=True):
        if not part_name:
            return False
        object_paths = self.data.cloth_parts.get(part_name, [])
        result = self.node_manager.sync_part_nodes(part_name, object_paths)
        flow_nodes = self.node_manager.ensure_part_flow_nodes(part_name)
        self.node_manager.ensure_part_network_box(part_name)
        if update_solver_input:
            self.node_manager.ensure_solver_input_nodes(self.data.active_part)
        self._sync_node_config_from_manager(save=True)
        self._refresh_part_list()
        self._refresh_node_flow_table()
        self._refresh_native_parm_nodes()
        created_count = sum(1 for node in flow_nodes.values() if node is not None)
        ok = bool(result.get("blast") or created_count)
        if log:
            if ok:
                self._log(
                    "Built cloth nodes for {} ({} flow nodes available).".format(
                        part_name,
                        created_count
                    )
                )
            else:
                self._log(
                    "Unable to build cloth nodes for {}. Check Cloth Parts Root.".format(
                        part_name
                    )
                )
        return ok

    def _selected_matched_output_row(self):
        if not hasattr(self, "matched_output_list"):
            return None
        selected = self.matched_output_list.list_widget.selectedItems()
        if not selected:
            return None
        item = selected[0]
        return (
            item.data(QtCore.Qt.UserRole) or "",
            item.data(QtCore.Qt.UserRole + 1) or "",
            item.data(QtCore.Qt.UserRole + 3) or "",
        )

    def _on_matched_output_selection_changed(self):
        if not hasattr(self, "output_list") or not hasattr(self, "matched_output_list"):
            return
        outputs = [
            item.data(QtCore.Qt.UserRole + 1)
            for item in self.matched_output_list.list_widget.selectedItems()
            if item.data(QtCore.Qt.UserRole + 1)
        ]
        blocker = QtCore.QSignalBlocker(self.output_list.list_widget)
        self.output_list.list_widget.clearSelection()
        if not outputs:
            del blocker
            self._refresh_status_item_selection(self.output_list.list_widget)
            return
        first_item = None
        output_set = set(outputs)
        for index in range(self.output_list.list_widget.count()):
            item = self.output_list.list_widget.item(index)
            value = item.data(QtCore.Qt.UserRole) or item.text()
            if value in output_set:
                item.setSelected(True)
                if first_item is None:
                    first_item = item
        del blocker
        if first_item is not None:
            self.output_list.list_widget.scrollToItem(
                first_item,
                QtWidgets.QAbstractItemView.PositionAtCenter
            )
            self._refresh_status_item_selection(self.output_list.list_widget)

    def _save_output_match_manual(self):
        self.rules["output_match_overrides"] = dict(self.data.output_match_overrides)
        self.rules["output_match_exclusions"] = list(self.data.output_match_exclusions)
        self.rules["output_match_auto_disabled_parts"] = list(
            self.data.output_match_auto_disabled_parts
        )
        self.node_manager.set_output_match_manual(
            self.data.output_match_overrides,
            self.data.output_match_exclusions,
            self.data.output_match_cardinality,
            self.data.output_match_auto_disabled_parts
        )
        self._save_part_configs()

    def _horizontal_separator(self):
        line = QtWidgets.QFrame()
        line.setFrameShape(QtWidgets.QFrame.HLine)
        line.setFrameShadow(QtWidgets.QFrame.Sunken)
        return line

    def _refresh_preset_combo(self):
        self.preset_combo.clear()
        self.preset_combo.addItems(self.preset_manager.names())

    def _on_browse_abc(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select Alembic", "", "Alembic (*.abc);;All Files (*.*)"
        )
        if path:
            self.abc_path_edit.setText(path)

    def _on_load_abc(self):
        """Load/parse the Alembic source and refresh classification state.

        With auto-classify enabled this is a fresh forward classification.
        Without it, existing UI/Houdini assignments are preserved as much as
        possible so a user does not lose manual grouping by reloading the ABC.
        """
        abc_path = self.abc_path_edit.text().strip()
        objects = []
        try:
            if abc_path:
                objects = abc_parser.parse_abc_file(abc_path)
                self.data.abc_path = abc_path
                self.node_manager.set_abc_file_for_all_groups(abc_path)
            else:
                scene_abc_path = self.node_manager.get_abc_file_path()
                if scene_abc_path:
                    self.data.abc_path = scene_abc_path
                    self.abc_path_edit.setText(scene_abc_path)
                    objects = abc_parser.parse_abc_file(scene_abc_path)
                else:
                    self.data.abc_path = ""
                    objects = []
        except Exception as error:
            self._log("Unable to parse ABC: {}".format(error))
            self._update_assignment_status()
            return

        if not objects:
            self.data.all_objects = []
            self._refresh_lists()
            self._update_assignment_status()
            self._log("No ABC file path found. Set Alembic fileName or choose an ABC file before Load / Parse.")
            return

        self.data.all_objects = objects

        if self.auto_classify_chk.isChecked():
            self.data.collision_objects = []
            self.data.cloth_objects = []
            self.data.output_objects = []
            for part_name in self.data.cloth_parts:
                self.data.cloth_parts[part_name] = []
            classified = abc_parser.classify_objects_by_name(objects, self.rules)
            self.data.collision_objects = classified["collision"]
            self.data.output_objects = classified["output"]
            self.data.cloth_parts.update(classified["cloth_parts"])
            self.data.cloth_objects = self._all_cloth_part_objects()
            self._refresh_lists()
        else:
            self._normalize_assignment_data()
            values = self.node_manager.read_classification_nodes(objects)
            if self._has_houdini_assignment_values(values):
                self._apply_houdini_groups(values)
            else:
                self._refresh_lists()
        self._sync_cloth_graphic_widgets()
        self._last_houdini_groups = self.node_manager.read_classification_nodes(objects)
        if self.auto_classify_chk.isChecked():
            self._sync_classification_nodes()
            self._log("Parsed and classified {} Alembic paths.".format(len(objects)))
        else:
            self.node_manager.save_tool_state_to_scene(self._current_scene_tool_state())
            self._log("Parsed {} Alembic paths. Existing assignment lists were preserved/refreshed.".format(len(objects)))

    def _has_houdini_assignment_values(self, values):
        if not values:
            return False
        for key in ("collision", "cloth", "output"):
            if values.get(key):
                return True
        return any(paths for paths in values.get("parts", {}).values())

    def _restore_assignment_state_from_houdini(self):
        """Restore UI state from the current HIP without fallback display parsing."""
        try:
            if not self.isVisible():
                return
        except RuntimeError:
            return
        located = self.node_manager.auto_locate_scene_nodes()
        self.node_config = self.node_manager.node_config
        self._refresh_scene_role_name_edit()
        if located.get("updated"):
            self._log("Auto-located {} scene node role(s).".format(
                len(located["updated"])
            ))
        if located.get("ambiguous"):
            self._log("Ambiguous scene roles need Bind Scene: {}".format(
                ", ".join(sorted(located["ambiguous"]))
            ))
        scene_state = self.node_manager.load_tool_state_from_scene()
        if scene_state:
            self._apply_scene_tool_state(scene_state)
            self.node_manager.sync_existing_part_nodes_from_scene(
                allowed_parts=self.data.cloth_parts.keys(),
                import_unknown=False
            )
            self.node_config = self.node_manager.node_config
            self._last_houdini_groups = self.node_manager.read_classification_nodes(
                self.data.all_objects
            )
            self._refresh_assignment_widgets_after_restore()
            self._log("Restored tool state from current Houdini scene.")
            return
        self.node_manager.sync_existing_part_nodes_from_scene()
        self.node_config = self.node_manager.node_config
        objects = []
        source_path = self.abc_path_edit.text().strip()
        try:
            if source_path:
                objects = abc_parser.parse_abc_file(source_path)
                self.data.abc_path = source_path
            else:
                abc_path = self.node_manager.get_abc_file_path()
                if abc_path:
                    self.data.abc_path = abc_path
                    self.abc_path_edit.setText(abc_path)
                    objects = abc_parser.parse_abc_file(abc_path)
        except Exception as error:
            self._log("Unable to restore ABC assignment state: {}".format(error))
            return
        if not objects:
            self._refresh_lists()
            self._log("No ABC file path found; Parsed ABC was not restored from converted display geometry.")
            return

        self.data.all_objects = objects
        values = self.node_manager.read_classification_nodes(objects)
        self._apply_houdini_groups(values, allow_new_parts=True)
        self._last_houdini_groups = values
        self._refresh_assignment_widgets_after_restore()
        self._log("Restored assignment state from current Houdini nodes.")

    def _apply_scene_tool_state(self, state):
        state_has_cloth_parts = "cloth_parts" in state
        scene_role_name = state.get("scene_role_name", "")
        if scene_role_name:
            self.node_config["scene_role_name"] = scene_role_name
            if state.get("role_info_node"):
                self.node_config["role_info_node"] = state.get("role_info_node")
            self.node_manager.node_config = self.node_config
        self.data.abc_path = state.get("abc_path", "")
        self.abc_path_edit.setText(self.data.abc_path)
        self.data.all_objects = list(state.get("all_objects", []))
        self.data.collision_objects = list(state.get("collision_objects", []))
        self.data.cloth_objects = list(state.get("cloth_objects", []))
        self.data.output_objects = list(state.get("output_objects", []))
        self.data.cloth_parts = {
            str(part): list(paths or [])
            for part, paths in (state.get("cloth_parts", {}) or {}).items()
        }
        self.data.active_part = state.get("active_part", "") or self.data.active_part
        self.active_hair_group = state.get("active_hair_group", "") or self.active_hair_group
        self.node_config["active_hair_group"] = self.active_hair_group
        self.data.output_match_mode = state.get(
            "output_match_mode",
            self.data.output_match_mode
        )
        self.data.output_match_overrides = dict(state.get("output_match_overrides", {}) or {})
        self.data.output_match_exclusions = list(state.get("output_match_exclusions", []) or [])
        self.data.output_match_auto_disabled_parts = list(
            state.get("output_match_auto_disabled_parts", []) or []
        )
        self.version_data = list(state.get("version_data", []) or [])
        self.version_base_state = state.get("version_base_state")
        self.version_signature = state.get("version_signature", "")
        solver_input_state = state.get("solver_input", {}) or {}
        if solver_input_state:
            self.node_config.setdefault("solver_input", {}).update(solver_input_state)
            self.node_manager.node_config = self.node_config
        if not self.data.abc_path:
            abc_path = self.node_manager.get_abc_file_path()
            if abc_path:
                self.data.abc_path = abc_path
                self.abc_path_edit.setText(abc_path)
        if not self.data.all_objects:
            self._restore_assignment_objects_from_houdini()
        self._normalize_assignment_data()
        values = self.node_manager.read_classification_nodes(self.data.all_objects)
        if values:
            if not self.data.collision_objects and "collision" in values:
                self.data.collision_objects = self._normalized_object_paths(values["collision"])
            if not self.data.cloth_objects and "cloth" in values:
                self.data.cloth_objects = self._normalized_object_paths(values["cloth"])
            if not self.data.output_objects and "output" in values:
                self.data.output_objects = self._normalized_object_paths(values["output"])
            for part_name, object_paths in values.get("parts", {}).items():
                if state_has_cloth_parts and part_name not in self.data.cloth_parts:
                    continue
                if not self.data.cloth_parts.get(part_name):
                    self.data.cloth_parts[part_name] = self._normalized_object_paths(object_paths)
        self.node_manager.set_output_match_manual(
            self.data.output_match_overrides,
            self.data.output_match_exclusions,
            self.data.output_match_cardinality,
            self.data.output_match_auto_disabled_parts
        )

    def _restore_assignment_objects_from_houdini(self):
        abc_path = self.node_manager.get_abc_file_path()
        if abc_path:
            self.data.abc_path = abc_path
            self.abc_path_edit.setText(abc_path)
            objects = abc_parser.parse_abc_file(abc_path)
            if objects:
                self.data.all_objects = objects
                return

    def _refresh_assignment_widgets_after_restore(self):
        if not self.data.active_part or self.data.active_part not in self.data.cloth_parts:
            non_empty = [
                part for part, paths in sorted(self.data.cloth_parts.items())
                if paths
            ]
            self.data.active_part = (
                non_empty[0] if non_empty
                else (sorted(self.data.cloth_parts)[0] if self.data.cloth_parts else "")
            )
        self._sync_cloth_graphic_widgets()
        self._refresh_hair_group_combo()
        self._sync_hair_graphic_widgets()
        self._refresh_part_buttons()
        self._refresh_parameter_part_combo()
        if hasattr(self, "output_match_mode_combo"):
            index = self.output_match_mode_combo.findData(self.data.output_match_mode)
            if index >= 0:
                self.output_match_mode_combo.blockSignals(True)
                self.output_match_mode_combo.setCurrentIndex(index)
                self.output_match_mode_combo.blockSignals(False)
        self._refresh_lists()
        self._refresh_node_flow_table()
        self._refresh_hair_flow_controls()
        if self.data.active_part:
            self._on_select_part(self.data.active_part, focus="")

    def _on_validate_nodes(self):
        missing = self.node_manager.validate_required_nodes()
        if not missing:
            self._log("Node validation passed.")
            return
        for key, path in missing:
            self._log("Missing node: {} -> {}".format(key, path))

    def _refresh_scene_role_name_edit(self):
        if not hasattr(self, "scene_role_edit"):
            return
        role_name = self.node_manager.current_scene_role_name()
        self.scene_role_edit.blockSignals(True)
        self.scene_role_edit.setText(role_name)
        self.scene_role_edit.blockSignals(False)

    def _sync_scene_role_name_from_edit(self, sync_role_info=False, save_scene_state=False):
        if not hasattr(self, "scene_role_edit"):
            return self.node_manager.current_scene_role_name()
        raw_role_name = self.scene_role_edit.text().strip()
        role_name = self.node_manager._safe_optional_name(raw_role_name)
        if role_name:
            if raw_role_name != role_name:
                self.scene_role_edit.blockSignals(True)
                self.scene_role_edit.setText(role_name)
                self.scene_role_edit.blockSignals(False)
            self.node_config["scene_role_name"] = role_name
            self.node_manager.node_config = self.node_config
            if sync_role_info:
                self.node_manager.sync_scene_role_info_node(role_name)
                self.node_config = self.node_manager.node_config
            if save_scene_state:
                self.node_manager.save_tool_state_to_scene(
                    self._current_scene_tool_state()
                )
        return role_name

    def _sync_role_before_hair_operation(self):
        """Make the visible Role field authoritative before generated hair work."""
        return self._sync_scene_role_name_from_edit(
            sync_role_info=True,
            save_scene_state=False
        )

    def _on_scene_role_edit_finished(self):
        self._sync_scene_role_name_from_edit(
            sync_role_info=True,
            save_scene_state=True
        )

    def _on_apply_scene_role(self):
        role_name = self.scene_role_edit.text().strip()
        if not role_name:
            self._log("Set a role name before applying the role template.")
            return
        result = self.node_manager.apply_scene_role_template(
            role_name,
            rename_scene_nodes=True,
            create_missing=True,
            bind_roles=True
        )
        self.node_config = self.node_manager.node_config
        self._sync_node_config_from_manager(save=True)
        self._refresh_scene_role_name_edit()
        self._reload_graphic_layouts_for_current_scene()
        renamed = len(result.get("renamed", {}))
        created = len(result.get("created", {}))
        bound = len(result.get("bound", {}))
        self._log(
            "Applied role '{}' (renamed {} root node(s), created {} fixed node(s), bound {} role(s)).".format(
                result.get("role_name", role_name),
                renamed,
                created,
                bound
            )
        )
        if result.get("rename_skipped"):
            self._log("Role root rename skipped: {}".format(
                ", ".join(
                    "{} ({})".format(name, reason)
                    for name, reason in sorted(result["rename_skipped"].items())
                )
            ))
        if result.get("missing"):
            self._log("Role template could not create: {}".format(
                ", ".join(result["missing"])
            ))
        if result.get("bind_missing"):
            self._log("Role binding skipped missing roles: {}".format(
                ", ".join(result["bind_missing"])
            ))
        self._on_validate_nodes()

    def _on_adopt_existing_scene(self):
        role_name = self._sync_scene_role_name_from_edit(
            sync_role_info=False,
            save_scene_state=False
        )
        result = self.node_manager.adopt_existing_scene(target_role_name=role_name)
        self.node_config = self.node_manager.node_config
        self.node_manager.sync_existing_part_nodes_from_scene(
            allowed_parts=self.data.cloth_parts.keys(),
            import_unknown=False
        )
        saved_state = self.node_manager.save_tool_state_to_scene(
            self._current_scene_tool_state()
        )
        self._refresh_scene_role_name_edit()
        self._reload_graphic_layouts_for_current_scene()
        self._refresh_assignment_widgets_after_restore()
        adopted = result.get("adopted", {})
        missing = result.get("missing", [])
        self._log(
            "Adopted existing scene: source='{}', target='{}', {} entry node(s){}.".format(
                result.get("source_role", ""),
                result.get("target_role", ""),
                len(adopted),
                " and saved HIP state" if saved_state else ""
            )
        )
        if missing:
            self._log("Adopt skipped missing entry nodes: {}".format(
                ", ".join(missing)
            ))
        if result.get("cleared"):
            self._log("Rebound stale role marker(s): {}".format(
                ", ".join(sorted(set(result["cleared"])))
            ))

    def _on_bind_scene_nodes(self):
        self._sync_scene_role_name_from_edit(sync_role_info=True)
        result = self.node_manager.bind_scene_node_roles()
        self.node_config = self.node_manager.node_config
        self.node_manager.sync_existing_part_nodes_from_scene(
            allowed_parts=self.data.cloth_parts.keys(),
            import_unknown=False
        )
        saved_state = self.node_manager.save_tool_state_to_scene(
            self._current_scene_tool_state()
        )
        self._refresh_scene_role_name_edit()
        bound = result.get("bound", {})
        missing = result.get("missing", [])
        self._log("Bound {} scene node role(s) into this HIP{}.".format(
            len(bound),
            " and saved tool state" if saved_state else ""
        ))
        if missing:
            self._log("Bind skipped missing configured roles: {}".format(
                ", ".join(missing)
            ))
        if result.get("cleared"):
            self._log("Rebound stale role marker(s): {}".format(
                ", ".join(sorted(set(result["cleared"])))
            ))

    def _on_auto_locate_scene_nodes(self):
        self._sync_scene_role_name_from_edit()
        result = self.node_manager.auto_locate_scene_nodes()
        self.node_config = self.node_manager.node_config
        self._refresh_scene_role_name_edit()
        updated = result.get("updated", {})
        if updated:
            self._log("Auto-located {} scene node role(s).".format(len(updated)))
        else:
            self._log("No scene node paths needed updating from role markers.")
        if result.get("ambiguous"):
            self._log("Ambiguous roles require Bind Scene: {}".format(
                ", ".join(sorted(result["ambiguous"]))
            ))
        self._restore_assignment_state_from_houdini()
        self._on_validate_nodes()

    def _update_hair_abc_controls(self):
        separate = bool(getattr(self, "hair_separate_abc_chk", None)
                        and self.hair_separate_abc_chk.isChecked())
        if hasattr(self, "hair_abc_path_edit"):
            self.hair_abc_path_edit.setEnabled(separate)
        if hasattr(self, "btn_browse_hair_abc"):
            self.btn_browse_hair_abc.setEnabled(separate)

    def _on_hair_separate_abc_toggled(self, checked):
        self.node_config["hair_use_separate_abc"] = bool(checked)
        self.node_manager.node_config = self.node_config
        self._update_hair_abc_controls()
        self._save_part_configs()

    def _on_browse_hair_abc(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select Hair Alembic", "", "Alembic (*.abc);;All Files (*.*)"
        )
        if not path:
            return
        self.hair_abc_path_edit.setText(path)
        self.node_config["hair_abc_path"] = path
        self.node_manager.node_config = self.node_config
        self.node_manager.set_hair_abc_file_path(path)
        self._save_part_configs()

    def _on_hair_group_level_changed(self, index):
        level = self.hair_group_level_combo.itemData(index) if index >= 0 else "parent"
        self.node_config["hair_group_level"] = level or "parent"
        self.node_manager.node_config = self.node_config
        self._save_part_configs()

    def _current_hair_abc_path(self):
        if self.hair_separate_abc_chk.isChecked():
            return self.hair_abc_path_edit.text().strip()
        return self.abc_path_edit.text().strip() or self.node_manager.get_abc_file_path()

    def _current_hair_group_level(self):
        index = self.hair_group_level_combo.currentIndex()
        return self.hair_group_level_combo.itemData(index) or "parent"

    def _current_hair_export_options(self):
        frame_start = self.hair_export_frame_start_spin.value()
        frame_end = self.hair_export_frame_end_spin.value()
        if frame_end < frame_start:
            frame_start, frame_end = frame_end, frame_start
        return {
            "mode": self.hair_export_mode_combo.currentData() or "split",
            "output_dir": self.hair_export_dir_edit.text().strip() or "$HIP/hair_abc",
            "frame_start": frame_start,
            "frame_end": frame_end,
            "frame_step": self.hair_export_frame_step_spin.value(),
        }

    def _hair_paths_from_current_source(self):
        abc_path = self._current_hair_abc_path()
        if not abc_path:
            return []
        return abc_parser.parse_abc_file(abc_path)

    def _on_pick_hair_paths(self):
        self._sync_role_before_hair_operation()
        paths = self._hair_paths_from_current_source()
        if not paths:
            self._log("Set a valid Hair ABC source before picking hair paths.")
            return
        selected = self.node_config.get("hair_selected_paths", [])
        dialog = ObjectPathPickerDialog(
            paths,
            selected_paths=selected,
            title="Pick Hair Curve Paths",
            parent=self
        )
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return
        self.node_config["hair_selected_paths"] = dialog.selected_paths
        self.node_manager.node_config = self.node_config
        self._save_part_configs()
        self._log("Picked {} hair path(s).".format(len(dialog.selected_paths)))

    def _on_build_hair_groups(self):
        self._sync_role_before_hair_operation()
        hair_abc_path = self._current_hair_abc_path()
        if not hair_abc_path:
            self._log("Set a Hair ABC source before building hair groups.")
            return
        self.node_config["hair_use_separate_abc"] = self.hair_separate_abc_chk.isChecked()
        self.node_config["hair_abc_path"] = hair_abc_path if self.hair_separate_abc_chk.isChecked() else ""
        self.node_config["hair_group_level"] = self._current_hair_group_level()
        self.node_manager.node_config = self.node_config
        if self.hair_separate_abc_chk.isChecked():
            self.node_manager.set_hair_abc_file_path(hair_abc_path)
        all_paths = abc_parser.parse_abc_file(hair_abc_path)
        selected_paths = self.node_config.get("hair_selected_paths", []) or []
        build_paths = selected_paths or all_paths
        result = self.node_manager.build_hair_groups(
            paths=build_paths,
            group_level=self.node_config["hair_group_level"]
        )
        self._sync_node_config_from_manager(save=True)
        self._sync_hair_graphic_widgets()
        groups = result.get("groups", {})
        if result.get("created") and groups:
            if hasattr(self, "hair_status_label"):
                self.hair_status_label.setText(
                    "Built {} hair group(s), rule={}.".format(
                        len(groups),
                        self.node_config["hair_group_level"]
                    )
                )
            self._log(
                "Built hair groups: {} group(s), rule={}.".format(
                    len(groups),
                    self.node_config["hair_group_level"]
                )
            )
        else:
            if hasattr(self, "hair_status_label"):
                self.hair_status_label.setText("No hair groups built.")
            self._log(
                "No hair groups built. Check hair ABC fileName and root: {} -> {}".format(
                    self.node_manager.get_hair_abc_node_path(),
                    self.node_manager.get_hair_root_path()
                )
            )

    def _on_ensure_node_flow(self):
        if not self.data.active_part:
            self._log("Select a cloth part before building the node flow.")
            return
        flow_nodes = self.node_manager.ensure_part_flow_nodes(self.data.active_part)
        self._update_solver_input_from_ui(log=False)
        self._sync_node_config_from_manager()
        self._refresh_node_flow_table()
        self._refresh_native_parm_nodes()
        created = sum(1 for node in flow_nodes.values() if node is not None)
        self._log("Updated node flow for {} ({} nodes available).".format(
            self.data.active_part,
            created
        ))

    def _on_solver_input_mode_changed(self, index):
        mode = self.solver_input_mode_combo.itemData(index) if index >= 0 else "active_part"
        self.node_manager.set_solver_input_mode(mode)
        if (
                mode == "selected_parts"
                and not self.node_manager.get_solver_input_selected_parts()
                and self.data.active_part):
            self.node_manager.set_solver_input_selected_parts([self.data.active_part])
        self.node_config = self.node_manager.node_config
        self._save_part_configs()
        self._refresh_node_flow_table()

    def _on_choose_solver_input_parts(self):
        part_names = sorted(self.data.cloth_parts)
        if not part_names:
            self._log("No cloth parts available for solver input.")
            return
        selected = set(self.node_manager.get_solver_input_selected_parts())
        if not selected and self.data.active_part:
            selected.add(self.data.active_part)

        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Choose Solver Input Parts")
        layout = QtWidgets.QVBoxLayout(dialog)
        hint = QtWidgets.QLabel(
            "Checked parts will be connected to merge_solver_input in the listed order."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        list_widget = QtWidgets.QListWidget()
        list_widget.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        for part_name in part_names:
            item = QtWidgets.QListWidgetItem(part_name)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(
                QtCore.Qt.Checked if part_name in selected else QtCore.Qt.Unchecked
            )
            item.setData(QtCore.Qt.UserRole, part_name)
            list_widget.addItem(item)
        layout.addWidget(list_widget)

        quick_row = QtWidgets.QHBoxLayout()
        btn_active = QtWidgets.QPushButton("Active Only")
        btn_all = QtWidgets.QPushButton("All")
        btn_clear = QtWidgets.QPushButton("Clear")
        quick_row.addWidget(btn_active)
        quick_row.addWidget(btn_all)
        quick_row.addWidget(btn_clear)
        quick_row.addStretch()
        layout.addLayout(quick_row)

        def set_checked(names):
            checked = set(names or [])
            for index in range(list_widget.count()):
                item = list_widget.item(index)
                item.setCheckState(
                    QtCore.Qt.Checked
                    if item.data(QtCore.Qt.UserRole) in checked
                    else QtCore.Qt.Unchecked
                )

        btn_active.clicked.connect(
            lambda: set_checked([self.data.active_part] if self.data.active_part else [])
        )
        btn_all.clicked.connect(lambda: set_checked(part_names))
        btn_clear.clicked.connect(lambda: set_checked([]))

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return

        selected_parts = []
        for index in range(list_widget.count()):
            item = list_widget.item(index)
            if item.checkState() == QtCore.Qt.Checked:
                selected_parts.append(item.data(QtCore.Qt.UserRole))
        self.node_manager.set_solver_input_mode("selected_parts")
        self.node_manager.set_solver_input_selected_parts(selected_parts)
        self.node_config = self.node_manager.node_config
        self._save_part_configs()
        self._refresh_node_flow_table()
        self._log(
            "Selected {} part(s) for solver input. Click Update Solver Input to reconnect merge_solver_input.".format(
                len(selected_parts)
            )
        )

    def _on_update_solver_input(self):
        self._update_solver_input_from_ui(log=True)

    def _update_solver_input_from_ui(self, log=True):
        result = self.node_manager.ensure_solver_input_nodes(self.data.active_part)
        top_result = self._sync_part_cache_top_nodes_from_ui(log=False)
        self._sync_node_config_from_manager(save=True)
        if not log:
            return result
        if result.get("created"):
            self._log(
                "Updated solver input: {} part(s), mode={}, null={}.".format(
                    len(result.get("parts", [])),
                    result.get("mode", ""),
                    result.get("null", "")
                )
            )
            if top_result:
                self._log(
                    "Synced {} part File Cache TOP fetch node(s); enabled: {}.".format(
                        len(top_result.get("part_cache_fetches", {})),
                        ", ".join(top_result.get("enabled_parts", [])) or "none"
                    )
                )
        else:
            self._log(
                "Solver input was not updated. Check active/selected/all parts, solver node, and part pack nodes."
            )
        return result

    def _sync_part_cache_top_nodes_from_ui(self, log=True):
        top_network_path = self.node_config.get("top_network", "")
        if not top_network_path:
            return {}
        try:
            top_network = self.node_manager.get_node(top_network_path)
            wedge = None
            downstream_fetch = None
            if top_network is not None:
                wedge_node = top_network.node("cloth_tool_wedge")
                if wedge_node is not None and wedge_node.type().name() == "wedge":
                    wedge = wedge_node
                fetch_node = top_network.node("cloth_tool_ropfetch")
                if fetch_node is not None and fetch_node.type().name() == "ropfetch":
                    downstream_fetch = fetch_node
            result = self.node_manager.sync_part_cloth_cache_top_nodes(
                self.data.active_part,
                top_network=top_network,
                wedge=wedge,
                downstream_fetch=downstream_fetch
            )
        except Exception as error:
            if log:
                self._log("Unable to sync part File Cache TOP fetch nodes: {}".format(error))
            return {}
        if log:
            self._log(
                "Synced {} part File Cache TOP fetch node(s); enabled: {}.".format(
                    len(result.get("part_cache_fetches", {})),
                    ", ".join(result.get("enabled_parts", [])) or "none"
                )
            )
        return result

    def _refresh_node_flow_table(self):
        if not hasattr(self, "node_flow_status_label"):
            return
        active_part = self.data.active_part
        self.node_flow_part_label.setText(
            "Active Part: {}".format(active_part or "—")
        )
        self.attach_constraint_chk.blockSignals(True)
        self.vlp_mult_spin.blockSignals(True)
        self.disable_external_chk.blockSignals(True)
        self.disable_self_chk.blockSignals(True)
        self.cloth_cache_enabled_chk.blockSignals(True)
        self.pin_match_animation_chk.blockSignals(True)
        self.solver_input_mode_combo.blockSignals(True)
        solver_index = self.solver_input_mode_combo.findData(
            self.node_manager.get_solver_input_mode()
        )
        self.solver_input_mode_combo.setCurrentIndex(solver_index if solver_index >= 0 else 0)
        self.solver_input_mode_combo.blockSignals(False)
        self._refresh_solver_input_part_controls()
        if not active_part:
            self.attach_constraint_chk.setChecked(False)
            self.vlp_mult_spin.setValue(0.1)
            self.disable_external_chk.setChecked(False)
            self.disable_self_chk.setChecked(False)
            self.cloth_cache_enabled_chk.setChecked(False)
            self.pin_match_animation_chk.setChecked(True)
            self.node_flow_status_label.setText("Select a cloth part to control its node flow.")
            self.node_flow_map.set_node_status({})
            self.attach_constraint_chk.blockSignals(False)
            self.vlp_mult_spin.blockSignals(False)
            self.disable_external_chk.blockSignals(False)
            self.disable_self_chk.blockSignals(False)
            self.cloth_cache_enabled_chk.blockSignals(False)
            self.pin_match_animation_chk.blockSignals(False)
            return
        part_data = self.node_config.get("parts", {}).get(active_part, {})
        self.attach_constraint_chk.setChecked(
            self.node_manager.part_flow_node_enabled(active_part, "vellumconstraint_attach")
        )
        self.vlp_mult_spin.setValue(self.node_manager.get_part_flow_vlp_mult(active_part))
        wrangle_path = part_data.get("attribute_wrangle", "")
        paint_path = part_data.get("attribute_paint", "")
        vlp_path = part_data.get("vlp_trans", "")
        cloth_cache_path = part_data.get("cloth_cache", "")
        attach_path = part_data.get("vellumconstraint_attach", "")
        constraint_group_path = part_data.get("constraint_group", "")
        wrangle_flow = (
            part_data.get("flow", {})
            .get("attribute_wrangle", {})
        )
        self.disable_external_chk.setChecked(bool(
            self.node_manager.get_node_parm(
                wrangle_path,
                "discol_external",
                wrangle_flow.get("discol_external", 0)
            )
        ))
        self.disable_self_chk.setChecked(bool(
            self.node_manager.get_node_parm(
                wrangle_path,
                "discol_self",
                wrangle_flow.get("discol_self", 0)
            )
        ))
        self.cloth_cache_enabled_chk.setChecked(
            self.node_manager.part_flow_node_enabled(active_part, "cloth_cache")
        )
        self.pin_match_animation_chk.setChecked(
            self.node_manager.part_flow_node_enabled(active_part, "vellumconstraint_pin")
        )
        self.node_flow_map.set_node_status({
            "attribute_wrangle": {
                "available": bool(
                    wrangle_path and self.node_manager.get_node(wrangle_path) is not None
                ),
            },
            "attribute_paint": {
                "available": bool(paint_path and self.node_manager.get_node(paint_path) is not None),
            },
            "constraint_group": {
                "available": bool(
                    constraint_group_path
                    and self.node_manager.get_node(constraint_group_path) is not None
                ),
            },
        })
        missing = [
            label for label, path in (
                ("Attribute Wrangle", wrangle_path),
                ("Attribute Paint", paint_path),
                ("Point Constraint Group", constraint_group_path),
            )
            if not path or self.node_manager.get_node(path) is None
        ]
        status = "Ready"
        if missing:
            status = "Missing: {}. Click Build / Update Active Flow.".format(", ".join(missing))
        else:
            status = (
                "Paint: {paint}; Pin Group: {pin}; VLP mult: {mult:g}; Attach: {attach}"
            ).format(
                paint=self.node_manager.get_node_parm(paint_path, "attribname1", ""),
                pin=self.node_manager.get_node_parm(constraint_group_path, "groupname", ""),
                mult=self.vlp_mult_spin.value(),
                attach="On" if self.attach_constraint_chk.isChecked() else "Off"
            )
        self.node_flow_status_label.setText(status)
        self.attach_constraint_chk.blockSignals(False)
        self.vlp_mult_spin.blockSignals(False)
        self.disable_external_chk.blockSignals(False)
        self.disable_self_chk.blockSignals(False)
        self.cloth_cache_enabled_chk.blockSignals(False)
        self.pin_match_animation_chk.blockSignals(False)

    def _refresh_solver_input_part_controls(self):
        if not hasattr(self, "solver_input_parts_label"):
            return
        mode = self.node_manager.get_solver_input_mode()
        selected_parts = self.node_manager.get_solver_input_selected_parts()
        if hasattr(self, "btn_choose_solver_input_parts"):
            self.btn_choose_solver_input_parts.setEnabled(mode == "selected_parts")
        if mode == "active_part":
            parts = [self.data.active_part] if self.data.active_part else []
            label = "Parts: {}".format(", ".join(parts) if parts else "—")
        elif mode == "all_parts":
            label = "Parts: All ({})".format(len(self.data.cloth_parts))
        else:
            valid_parts = [part for part in selected_parts if part in self.data.cloth_parts]
            missing_parts = [part for part in selected_parts if part not in self.data.cloth_parts]
            if valid_parts:
                names = ", ".join(valid_parts[:3])
                if len(valid_parts) > 3:
                    names += " +{}".format(len(valid_parts) - 3)
            else:
                names = "—"
            label = "Parts: {}".format(names)
            if missing_parts:
                label += " (missing: {})".format(", ".join(missing_parts[:2]))
        self.solver_input_parts_label.setText(label)
        self.solver_input_parts_label.setToolTip(label)

    def _on_node_flow_graphic_selected(self, key):
        if key == "attribute_wrangle":
            self._on_display_flow_node_key(key)
            return
        if key == "attribute_paint":
            self._on_open_attribute_paint()
            return
        if key == "constraint_group":
            self._on_select_constraint_group_base_from_viewport()
            return
        self._on_display_flow_node_key(key)

    def _on_select_constraint_group_base_from_viewport(self):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        part_data = self.node_config.get("parts", {}).get(self.data.active_part, {})
        node_path = part_data.get("constraint_group", "")
        if not node_path or self.node_manager.get_node(node_path) is None:
            self._log("Build the active node flow before selecting pin points.")
            return
        if self.node_manager.select_group_parm_from_viewport(node_path, "basegroup"):
            self._log(
                "Viewport selection started for {} point constraint basegroup.".format(
                    self.data.active_part
                )
            )
        else:
            self._log("Unable to start viewport selection for point constraint group.")

    def _on_display_flow_node_key(self, key):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        part_data = self.node_config.get("parts", {}).get(self.data.active_part, {})
        node_path = part_data.get(key, "")
        if not node_path or self.node_manager.get_node(node_path) is None:
            self._log("Build the active node flow before displaying '{}'.".format(key))
            return
        self._display_group_node(node_path, key)

    def _on_attach_constraint_toggled(self, enabled):
        if not self.data.active_part:
            return
        self.node_manager.set_part_flow_node_enabled(
            self.data.active_part,
            "vellumconstraint_attach",
            enabled
        )
        self._sync_node_config_from_manager()
        self._refresh_node_flow_table()
        self._log("{} Attach To Geometry for {}.".format(
            "Enabled" if enabled else "Disabled",
            self.data.active_part
        ))

    def _on_vlp_mult_changed(self, value):
        if not self.data.active_part:
            return
        self.node_manager.set_part_flow_vlp_mult(self.data.active_part, value)
        self._sync_node_config_from_manager()
        self._refresh_node_flow_table()

    def _on_wrangle_disable_toggle_changed(self, parm_name, checked):
        if not self.data.active_part:
            return
        part_data = self.node_config.get("parts", {}).get(self.data.active_part, {})
        node_path = part_data.get("attribute_wrangle", "")
        if not node_path or self.node_manager.get_node(node_path) is None:
            self._log("Build the active node flow before editing Attribute Wrangle toggles.")
            return
        self.node_manager.set_part_wrangle_collision_disable(
            self.data.active_part,
            parm_name,
            checked
        )
        self._sync_node_config_from_manager()
        self._log(
            "Set {} {} to {}.".format(
                self.data.active_part,
                parm_name,
                "On" if checked else "Off"
            )
        )

    def _on_cloth_cache_enabled_toggled(self, enabled):
        if not self.data.active_part:
            return
        self.node_manager.set_part_flow_node_enabled(
            self.data.active_part,
            "cloth_cache",
            enabled
        )
        self._sync_node_config_from_manager()
        self._refresh_node_flow_table()
        self._log("{} Cloth Out File Cache for {}.".format(
            "Enabled" if enabled else "Disabled",
            self.data.active_part
        ))

    def _on_pin_match_animation_toggled(self, enabled):
        if not self.data.active_part:
            return
        self.node_manager.set_part_flow_node_enabled(
            self.data.active_part,
            "vellumconstraint_pin",
            enabled
        )
        self._sync_node_config_from_manager()
        self._refresh_node_flow_table()
        self._log("{} Pin To Animation for {}.".format(
            "Enabled" if enabled else "Disabled",
            self.data.active_part
        ))

    def _on_apply_flow_controls_to_all_parts(self):
        if not self.data.cloth_parts:
            self._log("No cloth parts to update.")
            return
        attach_enabled = self.attach_constraint_chk.isChecked()
        mult_value = self.vlp_mult_spin.value()
        cloth_cache_enabled = self.cloth_cache_enabled_chk.isChecked()
        pin_match_animation = self.pin_match_animation_chk.isChecked()
        discol_external = int(self.disable_external_chk.isChecked())
        discol_self = int(self.disable_self_chk.isChecked())
        self.node_manager.set_global_vlp_trans_mult(mult_value)
        self.node_manager.set_all_part_flow_node_enabled(
            "vellumconstraint_attach",
            attach_enabled
        )
        self.node_manager.set_all_part_flow_node_enabled(
            "cloth_cache",
            cloth_cache_enabled
        )
        self.node_manager.set_all_part_wrangle_collision_disable(
            "discol_external",
            discol_external
        )
        self.node_manager.set_all_part_wrangle_collision_disable(
            "discol_self",
            discol_self
        )
        self.node_manager.set_all_part_flow_node_enabled(
            "vellumconstraint_pin",
            pin_match_animation
        )
        self._sync_node_config_from_manager()
        self._refresh_node_flow_table()
        self._log(
            "Applied flow controls to all parts: VLP mult {mult:g}, Attach {attach}, "
            "Cloth Cache {cache}, Pin To Animation {pinanim}, "
            "disableexternal {external}, disableself {selfcol}.".format(
                mult=mult_value,
                attach="On" if attach_enabled else "Off",
                cache="On" if cloth_cache_enabled else "Off",
                pinanim="On" if pin_match_animation else "Off",
                external="On" if discol_external else "Off",
                selfcol="On" if discol_self else "Off"
            )
        )

    def _on_open_attribute_paint(self):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        part_data = self.node_config.get("parts", {}).get(self.data.active_part, {})
        node_path = part_data.get("attribute_paint", "")
        node = self.node_manager.get_node(node_path)
        if node is None:
            self._log("Build the active node flow before opening Attribute Paint.")
            return
        self._display_group_node(node_path, "attribute paint")

    def _on_config_nodes(self):
        if self.node_config_dialog is not None:
            try:
                if self.node_config_dialog.isVisible():
                    self.node_config_dialog.raise_()
                    self.node_config_dialog.activateWindow()
                    return
            except Exception:
                self.node_config_dialog = None
        dialog = NodePathConfigDialog(self.node_config, self.node_manager, self)
        self.node_config_dialog = dialog
        dialog.accepted.connect(lambda dlg=dialog: self._on_node_config_dialog_saved(dlg))
        dialog.destroyed.connect(lambda *args: self._clear_node_config_dialog())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._log("Opened node path configuration. Select nodes in Houdini, then click Pick.")

    def _on_node_config_dialog_saved(self, dialog):
        # Configure Nodes is the explicit template-editing surface: keep the
        # dialog state and node_paths.json in lockstep, then bind the same
        # paths into the current HIP.
        self._apply_node_config(dialog.node_config, save=True)
        self._on_bind_scene_nodes()
        self._log("Saved Configure Nodes to node_paths.json and bound this HIP.")
        self._on_validate_nodes()

    def _apply_node_config(self, node_config, save=False):
        self.node_config = copy.deepcopy(node_config or {})
        self.node_manager.node_config = self.node_config
        if save:
            config.save_json(config.config_path("node_paths.json"), self.node_config)

    def _clear_node_config_dialog(self):
        self.node_config_dialog = None

    def _on_select_part(self, part_name, focus="vellum"):
        self.data.active_part = part_name
        self._mark_output_matches_dirty()
        button = self.part_buttons.get(part_name)
        if button is not None:
            button.setChecked(True)
        self._refresh_parameter_part_combo()
        self._sync_cloth_graphic_widgets()
        self._refresh_part_list()
        self._refresh_node_flow_table()
        vellum_path = self.node_manager.get_vellum_node_path(part_name)
        vellum_node = self.node_manager.get_node(vellum_path)
        if vellum_path and vellum_node is not None:
            try:
                state = self.param_manager.get_state(vellum_path)
            except Exception:
                state = None
                vellum_node = None
            self._last_param_state = state
            self._set_native_parm_node(vellum_node)
        else:
            self._last_param_state = None
            self._set_native_parm_node(None)
        if focus == "display":
            display_path = self.node_manager.get_part_display_node_path(part_name)
            if display_path:
                self.node_manager.display_node(display_path)
                self._sync_node_config_from_manager()
        elif focus == "vellum" and vellum_path and vellum_node is not None:
            self.node_manager.jump_to_node(vellum_path)
        self._log("Active part: {}".format(part_name))

    def _on_add_cloth_part(self):
        name, accepted = QtWidgets.QInputDialog.getText(
            self, "Add Cloth Part", "Part name:"
        )
        if not accepted:
            return
        part_name = self._normalize_part_name(name)
        if not part_name:
            self._log("Part name cannot be empty.")
            return
        if part_name in self.data.cloth_parts:
            self._log("Cloth part already exists: {}".format(part_name))
            return
        self.data.cloth_parts[part_name] = []
        self.rules.setdefault("cloth_parts", {})[part_name] = [part_name]
        self.node_config.setdefault("parts", {})[part_name] = self._default_part_node_config()
        self._save_part_configs()
        self._refresh_part_buttons()
        self._sync_cloth_graphic_widgets()
        self._on_select_part(part_name)
        self._refresh_lists()
        self._log("Added cloth part: {}".format(part_name))

    def _on_rename_cloth_part(self):
        old_name = self.data.active_part
        if not old_name:
            self._log("Select a cloth part first.")
            return
        name, accepted = QtWidgets.QInputDialog.getText(
            self, "Rename Cloth Part", "New part name:", text=old_name
        )
        if not accepted:
            return
        new_name = self._normalize_part_name(name)
        if not new_name:
            self._log("Part name cannot be empty.")
            return
        if new_name != old_name and new_name in self.data.cloth_parts:
            self._log("Cloth part already exists: {}".format(new_name))
            return
        if new_name == old_name:
            return
        if not self.data.rename_part(old_name, new_name):
            self._log("Unable to rename cloth part: {}".format(old_name))
            return
        self._rename_cloth_graphic_part(old_name, new_name)
        rules_parts = self.rules.setdefault("cloth_parts", {})
        rules_parts[new_name] = rules_parts.pop(old_name, [new_name])
        node_parts = self.node_config.setdefault("parts", {})
        node_parts[new_name] = node_parts.pop(old_name, self._default_part_node_config())
        self.node_manager.node_config = self.node_config
        self.node_manager.rename_solver_input_part(old_name, new_name)
        self.node_config = self.node_manager.node_config
        self.node_manager.rename_part_nodes(old_name, new_name)
        self._save_part_configs()
        self._refresh_part_buttons()
        self._sync_cloth_graphic_widgets()
        self._on_select_part(new_name)
        self._refresh_lists()
        self._sync_classification_nodes()
        self._log("Renamed cloth part: {} -> {}".format(old_name, new_name))

    def _on_delete_cloth_part(self):
        part_name = self.data.active_part
        if not part_name:
            self._log("Select a cloth part first.")
            return
        reply = QtWidgets.QMessageBox.question(
            self,
            "Delete Cloth Part",
            "Remove cloth part '{}' from the tool configuration?\n"
            "Managed Houdini nodes and its Network Box will also be deleted.".format(part_name),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )
        if reply != QtWidgets.QMessageBox.Yes:
            return
        self.node_manager.delete_part_nodes(part_name)
        if not self.data.delete_part(part_name):
            self._log("Unable to delete cloth part: {}".format(part_name))
            return
        self._unbind_cloth_graphic_part(part_name)
        self.rules.setdefault("cloth_parts", {}).pop(part_name, None)
        self.node_config.setdefault("parts", {}).pop(part_name, None)
        self.node_manager.node_config = self.node_config
        self.node_manager.remove_solver_input_part(part_name)
        self.node_config = self.node_manager.node_config
        self._save_part_configs()
        self._refresh_part_buttons()
        self._sync_cloth_graphic_widgets()
        next_part = sorted(self.data.cloth_parts)[0] if self.data.cloth_parts else ""
        if next_part:
            self._on_select_part(next_part)
        else:
            self._set_native_parm_node(None)
            self._refresh_lists()
        self._sync_classification_nodes()
        self._log("Deleted cloth part from tool config: {}".format(part_name))

    def _normalize_part_name(self, name):
        normalized = str(name).strip().lower()
        normalized = re.sub(r"[^0-9a-zA-Z_]+", "_", normalized).strip("_")
        return normalized

    def _default_part_node_config(self):
        return {
            "blast": "",
            "display_null": "",
            "blast_group_parm": "group",
            "attribute_wrangle": "",
            "attribute_wrangle_group_parm": "group",
            "attribute_paint": "",
            "attribute_paint_name_parm": "attribname1",
            "vlp_trans": "",
            "cloth_cache": "",
            "time_blend": "",
            "point_velocity": "",
            "primitive_group": "",
            "primitive_group_parm": "groupname",
            "primitive_group_base_parm": "basegroup",
            "primitive_group_type_parm": "grouptype",
            "constraint_group": "",
            "constraint_group_parm": "groupname",
            "constraint_group_base_parm": "basegroup",
            "constraint_group_type_parm": "grouptype",
            "vellumcloth": "",
            "vellumconstraint_attach": "",
            "vellumconstraint_pin": "",
            "vellumpack": "",
            "output_blast": "",
            "output_blast_group_parm": "group",
            "vlp_warp": "",
            "pointdeform": "",
            "flow": {}
        }

    def _save_part_configs(self):
        self.node_manager.save_tool_state_to_scene(self._current_scene_tool_state())

    def _rename_cloth_graphic_part(self, old_name, new_name):
        changed = False
        for zone in self.cloth_graphic_zones:
            if zone.get("part") == old_name:
                zone["part"] = new_name
                zone["label"] = new_name
                changed = True
        if changed:
            self._save_cloth_graphic_layout()

    def _unbind_cloth_graphic_part(self, part_name):
        changed = False
        for zone in self.cloth_graphic_zones:
            if zone.get("part") == part_name:
                zone["part"] = ""
                changed = True
        if changed:
            self._save_cloth_graphic_layout()

    def _save_cloth_graphic_layout(self):
        self.cloth_graphic_zones = _portable_graphic_zones(self.cloth_graphic_zones)
        self.cloth_graphic_config = {
            "version": 1,
            "role": self.node_manager.current_scene_role_name() if hasattr(self, "node_manager") else "",
            "zones": self.cloth_graphic_zones,
        }
        config.save_json(self._graphic_layout_config_path("cloth"), self.cloth_graphic_config)
        self._sync_cloth_graphic_widgets()

    def _save_hair_graphic_layout(self):
        self.hair_graphic_zones = _portable_graphic_zones(self.hair_graphic_zones)
        self.hair_graphic_config = {
            "version": 1,
            "role": self.node_manager.current_scene_role_name() if hasattr(self, "node_manager") else "",
            "zones": self.hair_graphic_zones,
        }
        config.save_json(self._graphic_layout_config_path("hair"), self.hair_graphic_config)
        self._sync_hair_graphic_widgets()

    def _load_graphic_layout_config(self, kind):
        default_file = "{}_graphic_layout.json".format(kind)
        default_config = config.load_json(config.config_path(default_file), {})
        scene_path = self._graphic_layout_config_path(kind)
        if scene_path != config.config_path(default_file) and os.path.exists(scene_path):
            return config.load_json(scene_path, default_config)
        return default_config

    def _reload_graphic_layouts_for_current_scene(self):
        self.cloth_graphic_config = self._load_graphic_layout_config("cloth")
        self.cloth_graphic_zones = _portable_graphic_zones(
            self.cloth_graphic_config.get("zones", ClothPartMapWidget.default_layout_zones())
        )
        self.hair_graphic_config = self._load_graphic_layout_config("hair")
        self.hair_graphic_zones = _portable_graphic_zones(
            self.hair_graphic_config.get("zones", [])
        )
        self._sync_cloth_graphic_widgets()
        self._sync_hair_graphic_widgets()

    def _graphic_layout_config_path(self, kind):
        role = self.node_manager.current_scene_role_name() if hasattr(self, "node_manager") else ""
        hip_path = ""
        if hou is not None:
            try:
                hip_path = hou.hipFile.path()
            except Exception:
                hip_path = ""
        if not hip_path or hip_path == "untitled.hip":
            return config.config_path("{}_graphic_layout.json".format(kind))
        key = "{}|{}".format(os.path.normpath(hip_path), role or "role")
        digest = hashlib.md5(key.encode("utf-8")).hexdigest()[:12]
        folder = os.path.join(config.CONFIG_DIR, "graphic_layouts")
        filename = "{}_{}_{}.json".format(
            kind,
            re.sub(r"[^0-9a-zA-Z_]+", "_", role or "role").strip("_") or "role",
            digest
        )
        return os.path.join(folder, filename)

    def _sync_cloth_graphic_widgets(self):
        if hasattr(self, "cloth_map"):
            self.cloth_map.set_layout_zones(self.cloth_graphic_zones)
            self.cloth_map.set_parts(self.data.cloth_parts.keys())
            self.cloth_map.set_active_part(self.data.active_part)
        panel = getattr(self, "cloth_graphic_panel", None)
        if panel is not None:
            panel.sync_from_owner()

    def _sync_hair_graphic_widgets(self):
        groups = self.node_manager.hair_group_names()
        if hasattr(self, "hair_map"):
            self.hair_map.set_layout_zones(self.hair_graphic_zones)
            self.hair_map.set_parts(groups)
            self.hair_map.set_active_part(self.active_hair_group)

    def _refresh_hair_group_combo(self):
        if not hasattr(self, "hair_group_combo"):
            return
        self.node_manager.sync_existing_hair_groups_from_scene()
        self.node_config = self.node_manager.node_config
        groups = self.node_manager.hair_group_names()
        self._refreshing_hair_group_combo = True
        self.hair_group_combo.clear()
        for group_name in groups:
            self.hair_group_combo.addItem(group_name)
        if self.active_hair_group not in groups:
            self.active_hair_group = groups[0] if groups else ""
        if self.active_hair_group:
            index = self.hair_group_combo.findText(self.active_hair_group)
            if index >= 0:
                self.hair_group_combo.setCurrentIndex(index)
        self._refreshing_hair_group_combo = False
        self.node_config["active_hair_group"] = self.active_hair_group
        self._sync_hair_graphic_widgets()

    def _on_hair_group_combo_changed(self, index):
        if self._refreshing_hair_group_combo or index < 0:
            return
        self._on_select_hair_group(self.hair_group_combo.itemText(index))

    def _on_select_hair_group(self, group_name):
        if not group_name:
            return
        self.active_hair_group = group_name
        self.node_config["active_hair_group"] = group_name
        self._refresh_hair_group_combo()
        self._refresh_hair_flow_controls()
        self.node_manager.save_tool_state_to_scene(self._current_scene_tool_state())
        node_path = self.node_manager.get_hair_flow_node_path(group_name, "vellum_hair")
        if not node_path:
            node_path = self.node_manager.get_hair_flow_node_path(group_name, "null")
        if node_path:
            self.node_manager.jump_to_node(node_path)
        self._log("Active hair group: {}".format(group_name))

    def _refresh_hair_flow_controls(self):
        if not hasattr(self, "hair_flow_status_label"):
            return
        group_name = self.active_hair_group
        self.hair_flow_part_label.setText("Active Hair: {}".format(group_name or "—"))
        widgets = [
            self.hair_solve_enabled_chk,
            self.hair_density_spin,
            self.hair_thickness_spin,
            self.hair_stretch_stiffness_spin,
            self.hair_stretch_exp_spin,
            self.hair_bend_stiffness_spin,
            self.hair_bend_exp_spin,
            self.hair_bend_damping_spin,
            self.hair_pin_stretch_spin,
            self.hair_pin_exp_spin,
        ]
        for widget in widgets:
            widget.blockSignals(True)
        if not group_name:
            self.hair_flow_map.set_node_status({})
            self.hair_flow_status_label.setText("Build hair groups, then select a hair part.")
            for widget in widgets:
                widget.blockSignals(False)
            return
        self.node_manager.sync_existing_hair_groups_from_scene()
        self.hair_solve_enabled_chk.setChecked(self.node_manager.hair_group_solve_enabled(group_name))
        self.hair_density_spin.setValue(float(self.node_manager.get_hair_flow_node_parm(
            group_name, "vellum_hair", "density", 0.000003
        ) or 0.000003))
        self.hair_thickness_spin.setValue(float(self.node_manager.get_hair_flow_node_parm(
            group_name, "vellum_hair", "thickness", 0.0003
        ) or 0.0003))
        self.hair_stretch_stiffness_spin.setValue(float(self.node_manager.get_hair_flow_node_parm(
            group_name, "vellum_hair", "stretchstiffness", 1.0
        ) or 1.0))
        self.hair_stretch_exp_spin.setValue(self._hair_exp_parm_value(group_name, "vellum_hair", "stretchstiffnessexp", 3))
        self.hair_bend_stiffness_spin.setValue(float(self.node_manager.get_hair_flow_node_parm(
            group_name, "vellum_hair", "bendstiffness", 5.0
        ) or 5.0))
        self.hair_bend_exp_spin.setValue(self._hair_exp_parm_value(group_name, "vellum_hair", "bendstiffnessexp", -7))
        self.hair_bend_damping_spin.setValue(float(self.node_manager.get_hair_flow_node_parm(
            group_name, "vellum_hair", "benddampingratio", 0.03
        ) or 0.03))
        self.hair_pin_stretch_spin.setValue(float(self.node_manager.get_hair_flow_node_parm(
            group_name, "vellum_pin", "stretchstiffness", 5.0
        ) or 5.0))
        self.hair_pin_exp_spin.setValue(self._hair_exp_parm_value(group_name, "vellum_pin", "stretchstiffnessexp", -3))
        for widget in widgets:
            widget.blockSignals(False)

        status = {}
        missing = []
        for key, label in (
                ("attribute_wrangle", "Glue Wrangle"),
                ("vellum_hair", "Vellum Hair"),
                ("vellum_pin", "Vellum Pin"),
                ("vellumpack", "Vellum Pack")):
            path = self.node_manager.get_hair_flow_node_path(group_name, key)
            available = bool(path and self.node_manager.get_node(path) is not None)
            status[key] = {"available": available}
            if not available:
                missing.append(label)
        self.hair_flow_map.set_node_status(status)
        if missing:
            self.hair_flow_status_label.setText(
                "Missing: {}. Click Build / Update Hair Flow.".format(", ".join(missing))
            )
        else:
            self.hair_flow_status_label.setText(
                "Ready: density {density:g}, thickness {thickness:g}, pin by glue.".format(
                    density=self.hair_density_spin.value(),
                    thickness=self.hair_thickness_spin.value()
                )
            )

    def _hair_exp_parm_value(self, group_name, key, parm_name, default):
        node = self.node_manager.get_node(
            self.node_manager.get_hair_flow_node_path(group_name, key)
        )
        parm = node.parm(parm_name) if node is not None else None
        if parm is None:
            return int(default)
        try:
            return int(float(parm.evalAsString()))
        except Exception:
            try:
                return int(round(float(parm.eval())))
            except Exception:
                return int(default)

    def _on_ensure_hair_flow(self):
        self._sync_role_before_hair_operation()
        result = self.node_manager.ensure_hair_flow_nodes()
        self._sync_node_config_from_manager()
        self._refresh_hair_group_combo()
        self._refresh_hair_flow_controls()
        self._log("Updated hair flow for {} group(s).".format(len(result or {})))

    def _on_hair_flow_graphic_selected(self, key):
        if not self.active_hair_group:
            self._log("Select a hair group first.")
            return
        node_path = self.node_manager.get_hair_flow_node_path(self.active_hair_group, key)
        if not node_path or self.node_manager.get_node(node_path) is None:
            self._log("Build hair flow before displaying '{}'.".format(key))
            return
        self._display_group_node(node_path, key)

    def _on_hair_parameter_changed(self, *args):
        if not self.active_hair_group:
            return
        self._apply_hair_parameter_widgets_to_group(self.active_hair_group)
        self._refresh_hair_flow_controls()

    def _on_hair_solve_enabled_toggled(self, enabled):
        if not self.active_hair_group:
            return
        self._sync_role_before_hair_operation()
        self.node_manager.set_hair_group_solve_enabled(self.active_hair_group, enabled)
        self.node_manager.ensure_hair_flow_nodes()
        self._sync_node_config_from_manager()
        self._refresh_hair_flow_controls()
        self._log("{} solve nodes for hair group {}.".format(
            "Enabled" if enabled else "Disabled",
            self.active_hair_group
        ))

    def _apply_hair_parameter_widgets_to_group(self, group_name):
        group_data = self.node_manager.get_hair_group_data(group_name)
        flow = group_data.setdefault("flow", {})
        flow["solve_enabled"] = bool(self.hair_solve_enabled_chk.isChecked())
        flow["vellum_hair"] = {
            "density": self.hair_density_spin.value(),
            "thickness": self.hair_thickness_spin.value(),
            "stretchstiffness": self.hair_stretch_stiffness_spin.value(),
            "stretchstiffnessexp": self.hair_stretch_exp_spin.value(),
            "bendstiffness": self.hair_bend_stiffness_spin.value(),
            "bendstiffnessexp": self.hair_bend_exp_spin.value(),
            "benddampingratio": self.hair_bend_damping_spin.value(),
        }
        flow["vellum_pin"] = {
            "stretchstiffness": self.hair_pin_stretch_spin.value(),
            "stretchstiffnessexp": self.hair_pin_exp_spin.value(),
        }
        self.node_manager.set_hair_group_solve_enabled(group_name, flow["solve_enabled"])
        self.node_manager.set_hair_flow_node_parm(group_name, "vellum_hair", "density", self.hair_density_spin.value())
        self.node_manager.set_hair_flow_node_parm(group_name, "vellum_hair", "thickness", self.hair_thickness_spin.value())
        self.node_manager.set_hair_flow_node_parm(group_name, "vellum_hair", "stretchstiffness", self.hair_stretch_stiffness_spin.value())
        self.node_manager.set_hair_flow_node_menu_parm(group_name, "vellum_hair", "stretchstiffnessexp", str(self.hair_stretch_exp_spin.value()))
        self.node_manager.set_hair_flow_node_parm(group_name, "vellum_hair", "bendstiffness", self.hair_bend_stiffness_spin.value())
        self.node_manager.set_hair_flow_node_menu_parm(group_name, "vellum_hair", "bendstiffnessexp", str(self.hair_bend_exp_spin.value()))
        self.node_manager.set_hair_flow_node_parm(group_name, "vellum_hair", "benddampingratio", self.hair_bend_damping_spin.value())
        self.node_manager.set_hair_flow_node_parm(group_name, "vellum_pin", "stretchstiffness", self.hair_pin_stretch_spin.value())
        self.node_manager.set_hair_flow_node_menu_parm(group_name, "vellum_pin", "stretchstiffnessexp", str(self.hair_pin_exp_spin.value()))
        self.node_manager.set_hair_flow_node_menu_parm(group_name, "vellum_pin", "stretchstiffnessscalemode", "attrib")
        self.node_manager.set_hair_flow_node_parm(group_name, "vellum_pin", "stretchstiffnessattrib", "glue")
        self.node_manager.save_tool_state_to_scene(self._current_scene_tool_state())

    def _on_apply_hair_params_to_all(self):
        self._sync_role_before_hair_operation()
        groups = self.node_manager.hair_group_names()
        if not groups:
            self._log("No hair groups to update.")
            return
        for group_name in groups:
            self._apply_hair_parameter_widgets_to_group(group_name)
        self.node_manager.ensure_hair_flow_nodes()
        self._sync_node_config_from_manager()
        self._refresh_hair_flow_controls()
        self._log("Applied hair parameter controls to {} group(s).".format(len(groups)))

    def _on_customize_hair_graphic(self):
        dialog = ClothGraphicEditorDialog(
            self.hair_graphic_zones,
            self.node_manager.hair_group_names(),
            self
        )
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return
        self.hair_graphic_zones = dialog.result_zones()
        self._save_hair_graphic_layout()
        self._log("Saved hair graphic layout.")

    def _sync_node_config_from_manager(self, save=True, save_template=False):
        self.node_config = self.node_manager.node_config
        if save:
            if save_template:
                config.save_json(config.config_path("node_paths.json"), self.node_config)
            self.node_manager.save_tool_state_to_scene(self._current_scene_tool_state())
        self._refresh_scene_role_name_edit()
        self._refresh_node_flow_table()
        self._refresh_hair_group_combo()
        self._refresh_hair_flow_controls()

    def _current_scene_tool_state(self):
        return {
            "scene_role_name": self.node_config.get("scene_role_name", ""),
            "role_info_node": self.node_config.get("role_info_node", ""),
            "abc_path": self.data.abc_path,
            "all_objects": list(self.data.all_objects),
            "collision_objects": list(self.data.collision_objects),
            "cloth_objects": list(self.data.cloth_objects),
            "output_objects": list(self.data.output_objects),
            "cloth_parts": {
                part: list(paths or [])
                for part, paths in self.data.cloth_parts.items()
            },
            "active_part": self.data.active_part,
            "active_hair_group": self.active_hair_group,
            "output_match_mode": self.data.output_match_mode,
            "output_match_overrides": dict(self.data.output_match_overrides),
            "output_match_exclusions": list(self.data.output_match_exclusions),
            "output_match_auto_disabled_parts": list(
                self.data.output_match_auto_disabled_parts
            ),
            "version_data": list(self.version_data or []),
            "version_base_state": self.version_base_state,
            "version_signature": self.version_signature,
            "solver_input": dict(self.node_config.get("solver_input", {}) or {}),
            "hair": dict(self.node_config.get("hair", {}) or {}),
        }

    def _on_add_to_collision(self):
        names = self._selected_abc_names()
        if not names:
            self._log("Select one or more Parsed ABC paths before adding to Collision.")
            return
        self._append_unique(self.data.collision_objects, names)
        self._sync_abc_assignment_node("collision")
        self._refresh_single_assignment_list("collision")

    def _on_add_to_cloth(self):
        names = self._selected_abc_names()
        if not names:
            self._log("Select one or more Parsed ABC paths before adding to Cloth.")
            return
        self._append_unique(self.data.cloth_objects, names)
        self._mark_output_matches_dirty()
        self._sync_abc_assignment_node("cloth")
        self._refresh_cloth_assignment_view()

    def _on_add_to_output(self):
        names = self._selected_abc_names()
        if not names:
            self._log("Select one or more Parsed ABC paths before adding to Output.")
            return
        self._append_unique(self.data.output_objects, names)
        self._mark_output_matches_dirty()
        self._sync_abc_assignment_node("output")
        self._refresh_output_assignment_view()

    def _on_remove_from_collision(self):
        remove_set = set(self._selected_names(self.collision_list.list_widget))
        self.data.collision_objects = [
            path for path in self.data.collision_objects if path not in remove_set
        ]
        self._sync_abc_assignment_node("collision")
        self._refresh_single_assignment_list("collision")

    def _on_remove_from_cloth(self):
        remove_set = set(self._selected_names(self.cloth_list.list_widget))
        self.data.cloth_objects = [
            path for path in self.data.cloth_objects if path not in remove_set
        ]
        for part_name in list(self.data.cloth_parts):
            self.data.cloth_parts[part_name] = [
                path for path in self.data.cloth_parts[part_name]
                if path not in remove_set
            ]
        self._mark_output_matches_dirty()
        self._sync_abc_assignment_node("cloth")
        self._sync_all_part_blast_nodes()
        self._refresh_cloth_assignment_view()

    def _on_remove_from_output(self):
        remove_set = set(self._selected_names(self.output_list.list_widget))
        self.data.output_objects = [
            path for path in self.data.output_objects if path not in remove_set
        ]
        self._mark_output_matches_dirty()
        self._sync_abc_assignment_node("output")
        self._refresh_output_assignment_view()

    def _on_add_to_part(self):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        names = self._selected_names(self.cloth_list.list_widget)
        if not names:
            self._log("Select one or more Cloth paths before adding to the active part.")
            return
        self.data.add_to_part(self.data.active_part, names)
        self._sync_active_part_nodes()
        self._mark_output_matches_dirty()
        self._refresh_active_part_assignment_views()

    def _on_abc_item_double_clicked(self, item, column):
        self._on_add_to_cloth()

    def _on_remove_from_part(self):
        if not self.data.active_part:
            return
        names = self._selected_names(self.part_list.list_widget)
        self.data.remove_from_part(self.data.active_part, names)
        self._sync_active_part_nodes()
        self._mark_output_matches_dirty()
        self._refresh_active_part_assignment_views()

    def _on_pick_collision_paths(self):
        picked = self._pick_object_paths("Pick Collision Object Paths", self.data.collision_objects)
        if picked is None:
            return
        self.data.collision_objects = self._normalized_object_paths(picked)
        self._sync_abc_assignment_node("collision")
        self._refresh_single_assignment_list("collision")

    def _on_pick_cloth_paths(self):
        picked = self._pick_object_paths("Pick Cloth Object Paths", self.data.cloth_objects)
        if picked is None:
            return
        self.data.cloth_objects = self._normalized_object_paths(picked)
        for part_name in list(self.data.cloth_parts):
            self.data.cloth_parts[part_name] = [
                path for path in self.data.cloth_parts[part_name]
                if path in self.data.cloth_objects
            ]
        self._mark_output_matches_dirty()
        self._sync_abc_assignment_node("cloth")
        self._sync_all_part_blast_nodes()
        self._refresh_cloth_assignment_view()

    def _on_pick_output_paths(self):
        picked = self._pick_object_paths("Pick Output Object Paths", self.data.output_objects)
        if picked is None:
            return
        self.data.output_objects = self._normalized_object_paths(picked)
        self._mark_output_matches_dirty()
        self._sync_abc_assignment_node("output")
        self._refresh_output_assignment_view()

    def _on_pick_part_paths(self):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        picked = self._pick_object_paths(
            "Pick {} Object Paths".format(self.data.active_part),
            self.data.cloth_parts.get(self.data.active_part, [])
        )
        if picked is None:
            return
        picked = self._normalized_object_paths(picked)
        self._append_unique(self.data.cloth_objects, picked)
        self.data.set_part_objects(self.data.active_part, picked)
        self._sync_active_part_nodes()
        self._mark_output_matches_dirty()
        self._refresh_active_part_assignment_views()

    def _on_display_full_abc(self):
        self._display_group_node(
            self.node_manager.get_full_abc_display_node_path(),
            "full ABC"
        )

    def _on_display_collision(self):
        self._display_group_node(
            self.node_manager.get_abc_group_display_node_path("collision"),
            "collision"
        )

    def _on_display_cloth(self):
        self._display_group_node(
            self.node_manager.get_abc_group_display_node_path("cloth"),
            "cloth"
        )

    def _on_display_output(self):
        self._display_group_node(
            self.node_manager.get_abc_group_display_node_path("output"),
            "output"
        )

    def _on_display_active_part(self):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        node_path = self.node_manager.get_part_display_node_path(self.data.active_part)
        self._display_group_node(
            node_path,
            "{} active part".format(self.data.active_part)
        )

    def _display_group_node(self, node_path, label):
        if not node_path:
            self._log("No display node is configured for {}.".format(label))
            return
        if self.node_manager.display_node(node_path):
            self._sync_node_config_from_manager()
            self._log("Displaying {}: {}".format(label, node_path))
        else:
            self._log("Unable to display {} node: {}".format(label, node_path))

    def _on_isolate_selected(self, target_group):
        object_paths = self._selected_isolate_paths(target_group)
        if not object_paths:
            self._log("Select one or more {} items before isolating.".format(target_group))
            return
        source_path = self._isolate_source_node_path(target_group)
        if not source_path:
            self._log("No isolate source node configured for {}.".format(target_group))
            return
        preview_path = self.node_manager.display_isolate_preview(
            source_path,
            object_paths,
            target_group
        )
        if preview_path:
            self._log("Isolated {} item(s) from {}: {}".format(
                len(object_paths),
                target_group,
                preview_path
            ))
        else:
            self._log("Unable to isolate {} selection from source: {}".format(
                target_group,
                source_path
            ))

    def _selected_isolate_paths(self, target_group):
        if target_group == "collision":
            return self._selected_names(self.collision_list.list_widget)
        if target_group == "cloth":
            return self._selected_names(self.cloth_list.list_widget)
        if target_group == "output":
            return self._selected_names(self.output_list.list_widget)
        if target_group == "part":
            selected = self._selected_names(self.part_list.list_widget)
            if selected:
                return selected
            if self.data.active_part:
                return list(self.data.cloth_parts.get(self.data.active_part, []))
        return []

    def _isolate_source_node_path(self, target_group):
        if target_group == "collision":
            return self.node_manager.get_abc_group_display_node_path("collision")
        if target_group == "cloth":
            return self.node_manager.get_abc_group_display_node_path("cloth")
        if target_group == "output":
            return self.node_manager.get_abc_group_display_node_path("output")
        if target_group == "part":
            if self.data.active_part:
                return self.node_manager.get_part_display_node_path(self.data.active_part)
            return self.node_manager.get_abc_group_display_node_path("cloth")
        return ""

    def _on_viewport_pick_collision(self):
        self._viewport_pick_group("collision")

    def _on_viewport_pick_cloth(self):
        self._viewport_pick_group("cloth")

    def _on_viewport_pick_output(self):
        self._viewport_pick_group("output")

    def _on_viewport_pick_part(self):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        self._viewport_pick_group("part")

    def _viewport_pick_group(self, target_group):
        abc_group = target_group if target_group in ("collision", "output") else "cloth"
        candidates = None
        mode = self._viewport_pick_mode()
        source_node_path = None
        source_label = "full ABC"
        if target_group == "part":
            candidates, source_label, source_node_path = self._part_viewport_pick_scope(mode)
            if candidates is None:
                return
            if not candidates:
                self._log(
                    "No viewport pick candidates for {} in {} mode.".format(
                        self.data.active_part,
                        mode
                    )
                )
                return
        object_paths = self._viewport_pick_candidates(
            abc_group,
            candidates,
            "Select geometry from {} for {}".format(
                source_label if target_group == "part" else "full ABC",
                self.data.active_part if target_group == "part" else target_group
            ),
            source_node_path=source_node_path
        )
        if object_paths is None:
            return
        if target_group == "collision":
            current_paths = self.data.collision_objects
            self.data.collision_objects = self._apply_viewport_pick_mode(
                current_paths, object_paths, mode
            )
        elif target_group == "cloth":
            current_paths = self.data.cloth_objects
            self.data.cloth_objects = self._apply_viewport_pick_mode(
                current_paths, object_paths, mode
            )
            if mode in ("replace", "remove"):
                for part_name in list(self.data.cloth_parts):
                    self.data.cloth_parts[part_name] = [
                        path for path in self.data.cloth_parts[part_name]
                        if path in self.data.cloth_objects
                    ]
        elif target_group == "output":
            current_paths = self.data.output_objects
            self.data.output_objects = self._apply_viewport_pick_mode(
                current_paths, object_paths, mode
            )
        else:
            current_paths = self.data.cloth_parts.get(self.data.active_part, [])
            next_paths = self._apply_viewport_pick_mode(
                current_paths, object_paths, mode
            )
            if mode == "remove":
                self.data.remove_from_part(self.data.active_part, object_paths)
            else:
                self.data.set_part_objects(self.data.active_part, next_paths)
        self._refresh_lists()
        self._sync_classification_nodes()
        self._log("Viewport {} {} objects for {}.".format(
            mode, len(object_paths), target_group
        ))

    def _part_viewport_pick_scope(self, mode):
        active_part = self.data.active_part
        if not active_part:
            return None, "", None
        current_part_paths = self._normalized_object_paths(
            self.data.cloth_parts.get(active_part, [])
        )
        cloth_paths = self._normalized_object_paths(self.data.cloth_objects)
        current_set = set(current_part_paths)
        if mode == "remove":
            source_node_path = self.node_manager.get_part_display_node_path(active_part)
            return current_part_paths, "current part", source_node_path
        if mode == "add":
            candidates = [
                path for path in cloth_paths
                if path not in current_set
            ]
            source_node_path = self._viewport_pick_isolate_source(
                candidates,
                "add_{}".format(active_part)
            )
            return candidates, "Cloth outside current part", source_node_path
        return cloth_paths, "all Cloth", None

    def _viewport_pick_isolate_source(self, candidates, label):
        if not candidates:
            return None
        source_path = self.node_manager.get_abc_group_node_path("cloth")
        if not source_path:
            source_path = self.node_manager.get_full_abc_node_path()
        preview_path = self.node_manager.display_isolate_preview(
            source_path,
            candidates,
            "viewport_pick_{}".format(label)
        )
        return preview_path or source_path

    def _viewport_pick_candidates(self, abc_group, candidates, prompt, source_node_path=None):
        node_path = source_node_path or self.node_manager.get_abc_group_node_path(abc_group)
        if not node_path:
            node_path = self.node_manager.get_full_abc_node_path()
        picked = self.node_manager.pick_geometry_paths(node_path, prompt)
        if picked is None:
            self._log("Viewport pick was cancelled or the node has no path attribute.")
            return None
        object_paths = self._normalize_viewport_paths(picked, candidates=candidates)
        object_paths = self._normalized_object_paths(object_paths)
        if candidates is not None:
            candidate_set = set(candidates or [])
            object_paths = [path for path in object_paths if path in candidate_set]
        return object_paths

    def _viewport_pick_mode(self):
        if not hasattr(self, "viewport_pick_mode_buttons"):
            return "replace"
        for mode, button in self.viewport_pick_mode_buttons.items():
            if button.isChecked():
                return mode
        return "replace"

    def _apply_viewport_pick_mode(self, current_paths, picked_paths, mode):
        current = list(current_paths or [])
        picked = list(picked_paths or [])
        if mode == "add":
            result = list(current)
            self._append_unique(result, picked)
            return result
        if mode == "remove":
            remove_set = set(picked)
            return [path for path in current if path not in remove_set]
        return picked

    def _normalize_viewport_paths(self, picked_paths, candidates=None):
        """Map selected Shape paths back to the visible parent model paths."""
        candidates = sorted(candidates or self.data.all_objects, key=len, reverse=True)
        result = []
        for picked_path in picked_paths:
            normalized = str(picked_path).replace("\\", "/").rstrip("/")
            matched = ""
            for candidate in candidates:
                if (normalized == candidate
                        or normalized.endswith(candidate)
                        or candidate.rstrip("/") + "/" in normalized):
                    matched = candidate
                    break
            if matched and matched not in result:
                result.append(matched)
        return result

    def _pick_object_paths(self, title, selected_paths):
        if not self.data.all_objects:
            self._log("Load an ABC file before picking object paths.")
            return None
        if hou is not None and hasattr(hou.ui, "selectFromTree"):
            try:
                picked = hou.ui.selectFromTree(
                    tuple(self.data.all_objects),
                    picked=tuple(selected_paths or []),
                    exclusive=False,
                    title=title,
                    clear_on_cancel=False
                )
                return self._normalized_object_paths(list(picked))
            except Exception as error:
                self._log("Houdini tree picker unavailable; using panel picker: {}".format(error))
        dialog = ObjectPathPickerDialog(
            self.data.all_objects,
            selected_paths=selected_paths,
            title=title,
            parent=self
        )
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return None
        return dialog.selected_paths

    def _sync_classification_nodes(self):
        result = self.node_manager.sync_classification_nodes(self.data)
        self._sync_node_config_from_manager()
        self._last_houdini_groups = self._classification_snapshot_from_data()
        self._log("Synced classification nodes: collision={}, cloth={}, output={}".format(
            result.get("collision"), result.get("cloth"), result.get("output")
        ))

    def _sync_active_part_nodes(self):
        if not self.data.active_part:
            return
        self.node_manager.update_existing_part_blast_group(
            self.data.active_part,
            self.data.cloth_parts.get(self.data.active_part, [])
        )
        self._sync_node_config_from_manager(save=True)
        self._last_houdini_groups = self._classification_snapshot_from_data()

    def _sync_all_part_blast_nodes(self):
        for part_name, object_paths in self.data.cloth_parts.items():
            self.node_manager.set_blast_group(part_name, object_paths)
        self._sync_node_config_from_manager(save=True)
        self._last_houdini_groups = self._classification_snapshot_from_data()

    def _sync_abc_assignment_node(self, group_name):
        object_paths = {
            "collision": self.data.collision_objects,
            "cloth": self.data.cloth_objects,
            "output": self.data.output_objects,
        }.get(group_name, [])
        self.node_manager.set_abc_group_object_paths(
            group_name,
            object_paths,
            all_objects=self.data.all_objects
        )
        self._last_houdini_groups = self._classification_snapshot_from_data()
        self.node_manager.save_tool_state_to_scene(self._current_scene_tool_state())

    def _refresh_active_part_assignment_views(self):
        cloth_selection = self._list_selection_keys(self.cloth_list.list_widget)
        blockers = [
            QtCore.QSignalBlocker(self.cloth_list.list_widget),
            QtCore.QSignalBlocker(self.part_list.list_widget),
            QtCore.QSignalBlocker(self.matched_output_list.list_widget),
        ]
        self._normalize_assignment_data()
        self._set_cloth_list_items(self.cloth_list.list_widget, self.data.cloth_objects)
        self._restore_list_selection(self.cloth_list.list_widget, cloth_selection)
        self._refresh_part_list(preserve_state=True)
        del blockers
        self._update_assignment_status()

    def _refresh_single_assignment_list(self, group_name):
        widget_map = {
            "collision": self.collision_list.list_widget,
            "cloth": self.cloth_list.list_widget,
            "output": self.output_list.list_widget,
        }
        data_map = {
            "collision": self.data.collision_objects,
            "cloth": self.data.cloth_objects,
            "output": self.data.output_objects,
        }
        list_widget = widget_map.get(group_name)
        if list_widget is None:
            return
        selection = self._list_selection_keys(list_widget)
        blocker = QtCore.QSignalBlocker(list_widget)
        if group_name == "cloth":
            self._set_cloth_list_items(list_widget, data_map[group_name])
        elif group_name == "output":
            self._set_output_list_items(list_widget, data_map[group_name])
        else:
            self._set_list_items(list_widget, data_map[group_name])
        self._restore_list_selection(list_widget, selection)
        del blocker
        self._update_assignment_status()

    def _refresh_cloth_assignment_view(self):
        blockers = [
            QtCore.QSignalBlocker(self.cloth_list.list_widget),
            QtCore.QSignalBlocker(self.part_list.list_widget),
            QtCore.QSignalBlocker(self.matched_output_list.list_widget),
        ]
        self._normalize_assignment_data()
        self._set_cloth_list_items(self.cloth_list.list_widget, self.data.cloth_objects)
        self._refresh_part_list(preserve_state=True)
        del blockers
        self._update_assignment_status()

    def _refresh_output_assignment_view(self):
        self._refresh_output_list_status()
        if hasattr(self, "matched_output_list"):
            blocker = QtCore.QSignalBlocker(self.matched_output_list.list_widget)
            self._set_matched_output_items(self.matched_output_list.list_widget, [])
            del blocker
        self._update_assignment_status()

    def _classification_snapshot_from_data(self):
        return {
            "collision": list(self.data.collision_objects),
            "cloth": list(self.data.cloth_objects),
            "output": list(self.data.output_objects),
            "parts": {
                part_name: list(object_paths)
                for part_name, object_paths in self.data.cloth_parts.items()
            }
        }

    def _on_refresh_groups(self):
        if not self.data.all_objects:
            self._log("Load an ABC file before refreshing groups.")
            return
        values = self.node_manager.read_classification_nodes(self.data.all_objects)
        self._apply_houdini_groups(values, allow_new_parts=False)
        self._last_houdini_groups = values
        self._log("Refreshed Collision, Output, and Cloth Part groups from Houdini nodes.")

    def _poll_houdini_groups(self):
        # Reverse group sync is intentionally manual now. Reading Houdini nodes,
        # resolving long group expressions, and rebuilding lists every second
        # makes large Alembic scenes feel sluggish. Use Refresh Groups when
        # external node edits need to be pulled back into the UI.
        self._poll_active_part_params()

    def _poll_active_part_params(self):
        if not self.data.active_part:
            return
        vellum_path = self.node_manager.get_vellum_node_path(self.data.active_part)
        if not vellum_path or self.node_manager.get_node(vellum_path) is None:
            return
        state = self.param_manager.get_state(vellum_path)
        if self._last_param_state is None:
            self._last_param_state = state
            return
        if state == self._last_param_state:
            return
        self._set_ui_params(state.get("params", {}))
        self._set_ui_exponents(state.get("exponents", {}))
        self._last_param_state = state
        self._log("Detected Houdini Vellum parameter changes; refreshed Value and multiplier.")

    def _update_param_sync_baseline(self):
        if not self.data.active_part:
            self._last_param_state = None
            return
        vellum_path = self.node_manager.get_vellum_node_path(self.data.active_part)
        if vellum_path:
            self._last_param_state = self.param_manager.get_state(vellum_path)

    def _apply_houdini_groups(self, values, allow_new_parts=False):
        if "collision" in values:
            self.data.collision_objects = self._normalized_object_paths(values["collision"])
        if "cloth" in values:
            self.data.cloth_objects = self._normalized_object_paths(values["cloth"])
        if "output" in values:
            self.data.output_objects = self._normalized_object_paths(values["output"])
        part_values = values.get("parts", {})
        for part_name, object_paths in part_values.items():
            if not allow_new_parts and part_name not in self.data.cloth_parts:
                continue
            self.data.cloth_parts.setdefault(part_name, [])
            self.data.cloth_parts[part_name] = self._normalized_object_paths(object_paths)
        if "cloth" not in values and part_values:
            cloth_objects = []
            for object_paths in self.data.cloth_parts.values():
                self._append_unique(cloth_objects, object_paths)
            self.data.cloth_objects = cloth_objects
        self._refresh_lists()

    def _on_apply_preset(self):
        if not self.data.active_part:
            self._log("Select a cloth part before applying a preset.")
            return
        preset_name = self.preset_combo.currentText()
        preset = self.preset_manager.get(preset_name)
        if not preset:
            self._log("Preset is empty or missing: {}".format(preset_name))
            return
        params = {
            name: preset[name]
            for name in self.vellum_config.get("parm_map", {})
            if name in preset and preset[name] is not None
        }
        exponents = {
            name: preset.get(name + "_exp", self._current_exponents().get(name, 0))
            for name in self.vellum_config.get("exponent_map", {})
        }
        if self.data.active_part:
            self.param_manager.apply_state_to_part(
                self.data.active_part, params, exponents
            )
            self._update_param_sync_baseline()
        self._refresh_visible_vellum_parameters()
        self._log("Applied preset: {}".format(preset_name))

    def _on_save_preset(self):
        if not self.data.active_part:
            self._log("Select a cloth part before saving a preset.")
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Preset Name", "Preset name:")
        if not ok or not name:
            return
        preset = {
            key: value
            for key, value in self._base_ui_params().items()
            if value is not None
        }
        for param_name, exponent in self._current_exponents().items():
            if exponent is not None:
                preset[param_name + "_exp"] = exponent
        self.preset_manager.set(name, preset)
        self._refresh_preset_combo()
        self.preset_combo.setCurrentText(name)
        self._log("Saved preset: {}".format(name))

    def _on_apply_params(self):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        self.param_manager.apply_state_to_part(
            self.data.active_part,
            self._current_ui_params(),
            self._current_exponents()
        )
        self._update_param_sync_baseline()
        self._refresh_visible_vellum_parameters()
        self._log("Applied parameters to {}.".format(self.data.active_part))

    def _on_apply_all_params(self):
        if not self.data.active_part:
            self._log("Select a source cloth part first.")
            return
        params = self._current_ui_params()
        exponents = self._current_exponents()
        for part_name in self.data.cloth_parts:
            self.param_manager.apply_state_to_part(part_name, params, exponents)
        self._update_param_sync_baseline()
        self._refresh_visible_vellum_parameters()
        self._log("Applied parameters to all parts.")

    def _on_generate_versions(self):
        """Generate wedge versions and configure matching TOP/File Cache nodes."""
        if not self.data.active_part:
            self._log("Select a cloth part before generating versions.")
            return
        if not self.wedge_enabled_chk.isChecked():
            self.version_data = []
            self.version_signature = ""
            self.version_multipliers = {}
            self.btn_cook_versions.setEnabled(False)
            top_result = self._sync_part_cache_top_nodes_from_ui(log=False)
            if top_result:
                self._log(
                    "Parameter versions are disabled; synced {} part File Cache TOP fetch node(s), enabled: {}.".format(
                        len(top_result.get("part_cache_fetches", {})),
                        ", ".join(top_result.get("enabled_parts", [])) or "none"
                    )
                )
            else:
                self._log(
                    "Parameter versions are disabled; no part File Cache TOP fetch nodes were synced."
                )
            return
        self._sync_scene_role_name_from_edit(
            sync_role_info=True,
            save_scene_state=True
        )
        base_params = self._current_ui_params()
        multipliers = self._current_multiplier_values()
        if not multipliers:
            self._log("No version multipliers are enabled.")
            return
        self.version_signature = ""
        self.version_multipliers = dict(multipliers)
        self.reused_version_records = {}
        self.version_base_state = {
            "part": self.data.active_part,
            "params": dict(base_params),
            "exponents": dict(self._current_exponents())
        }
        try:
            self.version_data = self.wedge_manager.generate_versions(
                base_params, multipliers
            )
            self.version_signature = self._versions_signature()
            top_nodes = self.node_manager.configure_version_top_nodes(
                self.data.active_part,
                base_params,
                multipliers,
                self.vellum_config.get("parm_map", {}),
                self.version_data,
                self._current_preview_options()
            )
        except ValueError as error:
            self.version_data = []
            self.version_signature = ""
            self.version_multipliers = {}
            self._log(str(error))
            return
        except Exception as error:
            self.version_data = []
            self.version_signature = ""
            self.version_multipliers = {}
            self.btn_cook_versions.setEnabled(False)
            self._log("Unable to create TOP version nodes: {}".format(error))
            return
        self.version_list.clear()
        self.preview_list.clear()
        self._clear_preview_frames()
        self._clear_preview_tiles("No version")
        for version in self.version_data:
            label = "V{:03d}  {}".format(version["index"], version["name"])
            self.version_list.addItem(label)
            self.preview_list.addItem(label)
        if self.version_data:
            self.preview_list.setCurrentRow(1 if len(self.version_data) >= 2 else 0)
        self.btn_cook_versions.setEnabled(True)
        self._log("Generated {} parameter versions.".format(len(self.version_data)))
        self._log(
            "Expected caches: $HIP/cloth_versions/{}_<version>.$F4.bgeo.sc".format(
                self.data.active_part
            )
        )
        if self.preview_render_chk.isChecked():
            self._log(
                "Expected previews: $HIP/cloth_previews/{}_<version>.$F4.jpg".format(
                    self.data.active_part
                )
            )
        else:
            self._log("JPG preview rendering is disabled; only bgeo caches will cook.")
        if top_nodes.get("part_cache_fetches"):
            part_fetch_count = len(top_nodes.get("part_cache_fetches", {}))
            top_log_data = dict(top_nodes)
            top_log_data["part_fetch_count"] = part_fetch_count
            top_log_data["enabled_parts_label"] = (
                ", ".join(top_nodes.get("enabled_parts", [])) or "none"
            )
            self._log(
                "TOP nodes ready: {wedge} -> {part_fetch_count} part File Cache fetch node(s) -> {fetch} -> {preview_fetch}; "
                "enabled parts: {enabled_parts_label}; "
                "File Cache: {file_cache}; output ROP: {render_rop}; "
                "preview ROP: {preview_rop}".format(
                    **top_log_data
                )
            )
        else:
            self._log(
                "TOP nodes ready: {wedge} -> {fetch} -> {preview_fetch}; "
                "File Cache: {file_cache}; output ROP: {render_rop}; "
                "preview ROP: {preview_rop}".format(
                    **top_nodes
                )
            )

    def _on_cook_versions(self):
        """Cook generated versions, reusing cache records with matching signatures."""
        if not self.version_data:
            self._log("Generate versions before cooking.")
            return
        self._sync_scene_role_name_from_edit(
            sync_role_info=True,
            save_scene_state=True
        )
        cook_versions, reused_records = self._split_versions_for_cook()
        self.reused_version_records = reused_records
        if reused_records:
            self._log("Reusing {} versions with matching cooked parameters.".format(
                len(reused_records)
            ))
        if not cook_versions:
            self._write_preview_manifest("complete")
            self._refresh_selected_preview_frames(log_missing=False)
            self._log("All generated versions matched existing cooked caches; cook skipped.")
            return
        if len(cook_versions) != len(self.version_data):
            try:
                self.node_manager.configure_version_top_nodes(
                    (self.version_base_state or {}).get("part"),
                    (self.version_base_state or {}).get("params", {}),
                    self.version_multipliers,
                    self.vellum_config.get("parm_map", {}),
                    cook_versions,
                    self._current_preview_options()
                )
            except Exception as error:
                self._log("Unable to configure uncooked version subset: {}".format(error))
                return
        self._write_preview_manifest("cooking")
        try:
            cache_path = self.node_manager.cook_version_top_nodes()
        except Exception as error:
            self._log("Unable to cook versions: {}".format(error))
            return
        self.current_cook_node_path = cache_path
        self.current_cook_poll_count = 0
        self.cook_monitor_timer.start()
        self.node_manager.jump_to_node(cache_path)

    def _on_open_solver(self):
        solver_path = self.node_config.get("solver_node", "")
        if not self.node_manager.jump_to_node(solver_path):
            self._log("Unable to open configured Solver node: {}".format(solver_path))

    def _on_open_preview(self, item=None):
        if not hasattr(item, "text"):
            item = None
        row = self.preview_list.row(item) if item is not None else self.preview_list.currentRow()
        if row < 0 or row >= len(self.version_data):
            self._log("Select a generated version first.")
            return
        generated_part = (self.version_base_state or {}).get("part")
        if generated_part != self.data.active_part:
            self._log("Active cloth part changed; generate versions again for this part.")
            return
        version = self.version_data[row]
        result = self.param_manager.apply_params_to_part(
            self.data.active_part, version["params"]
        )
        if not result or not all(result.values()):
            self._log("Unable to apply the selected version to the active Vellum node.")
            return
        self._update_param_sync_baseline()
        self._log("Applied version V{:03d}: {}".format(version["index"], version["name"]))
        self._refresh_selected_preview_frames(log_missing=False)

    def _on_restore_version_base(self):
        state = self.version_base_state
        if not state:
            self._log("Generate versions before restoring the base parameters.")
            return
        part_name = state.get("part")
        result = self.param_manager.apply_state_to_part(
            part_name, state.get("params", {}), state.get("exponents", {})
        )
        if not result:
            self._log("Unable to restore the base parameters.")
            return
        self._update_param_sync_baseline()
        self._log("Restored base parameters for {}.".format(part_name))

    def _poll_version_cook(self):
        """Poll asynchronous TOP cook and refresh preview/cache state on completion."""
        if not self.current_cook_node_path:
            self.cook_monitor_timer.stop()
            return
        self.current_cook_poll_count += 1
        if self.current_cook_poll_count <= 1:
            return
        if self.node_manager.is_top_node_cooking(self.current_cook_node_path):
            return
        self.cook_monitor_timer.stop()
        generated_part = (self.version_base_state or {}).get("part")
        if self.node_manager.set_version_cache_load_from_disk(True, generated_part):
            pass
        self._write_preview_manifest("complete")
        self._refresh_selected_preview_frames(log_missing=False)
        self.current_cook_node_path = ""

    def _split_versions_for_cook(self):
        cook_versions = []
        reused_records = {}
        for version in self.version_data:
            record, _message = self._preview_record_for_version(version)
            if record and self._cache_frame_paths(version, record):
                reused_records[int(version.get("index", 0))] = record
            else:
                cook_versions.append(version)
        return cook_versions, reused_records

    def _on_preview_row_changed(self, row):
        self._refresh_selected_preview_frames(log_missing=False)

    def _on_preview_selection_changed(self):
        self._refresh_preview_tiles()

    def _on_preview_frame_changed(self, index):
        if index < 0 or index >= len(self.preview_frames):
            return
        self.current_preview_frame_index = index
        self._refresh_preview_tiles()
        self._update_preview_frame_label()

    def _on_preview_play_toggled(self, checked):
        if checked:
            if len(self.preview_frames) <= 1:
                self._set_preview_playing(False)
                return
            self.btn_preview_play.setText("Stop")
            self._update_preview_playback_interval()
            self.preview_play_timer.start()
        else:
            self._set_preview_playing(False)

    def _advance_preview_playback(self):
        if len(self.preview_frames) <= 1:
            self._set_preview_playing(False)
            return
        next_index = self.current_preview_frame_index + 1
        if next_index >= len(self.preview_frames):
            if self.preview_loop_chk.isChecked():
                next_index = 0
            else:
                self._set_preview_playing(False)
                return
        self.preview_frame_slider.setValue(next_index)

    def _update_preview_playback_interval(self, value=None):
        fps = self._preview_playback_fps()
        self.preview_play_timer.setInterval(max(1, int(round(1000.0 / fps))))

    def _preview_playback_fps(self):
        if hou is not None:
            try:
                fps = float(hou.fps())
                if fps > 0:
                    return fps
            except Exception:
                pass
        return 24.0

    def _set_preview_playing(self, playing):
        if not playing:
            self.preview_play_timer.stop()
            self.btn_preview_play.blockSignals(True)
            self.btn_preview_play.setChecked(False)
            self.btn_preview_play.blockSignals(False)
            self.btn_preview_play.setText("Play")
            return
        if len(self.preview_frames) > 1:
            if self.btn_preview_play.isChecked():
                self.btn_preview_play.setText("Stop")
                self._update_preview_playback_interval()
                self.preview_play_timer.start()
            else:
                self.btn_preview_play.setChecked(True)

    def _refresh_selected_preview_frames(self, checked=False, log_missing=True):
        was_playing = self.preview_play_timer.isActive()
        self._set_preview_playing(False)
        row = self.preview_list.currentRow()
        if row < 0 or row >= len(self.version_data):
            self._clear_preview_frames()
            self._clear_preview_tiles("No version")
            return
        tile_payloads = self._collect_preview_tile_payloads()
        self.preview_tile_frames = [
            payload["frames"] if payload else []
            for payload in tile_payloads
        ]
        center_frames = self.preview_tile_frames[1] if len(self.preview_tile_frames) > 1 else []
        frames = center_frames or next((item for item in self.preview_tile_frames if item), [])
        self.preview_frames = frames
        self.current_preview_frame_index = 0
        if not frames:
            self._clear_preview_frames()
            self._refresh_preview_tiles(tile_payloads)
            if log_missing:
                self._log("No matching preview JPG frames found for the visible versions.")
            return
        self.preview_frame_slider.blockSignals(True)
        self.preview_frame_slider.setEnabled(True)
        self.preview_frame_slider.setRange(0, len(frames) - 1)
        self.preview_frame_slider.setValue(0)
        self.preview_frame_slider.blockSignals(False)
        self.btn_preview_play.setEnabled(len(frames) > 1)
        self._refresh_preview_tiles(tile_payloads)
        self._update_preview_frame_label()
        if was_playing and len(frames) > 1:
            self._set_preview_playing(True)
        if log_missing:
            self._log("Loaded preview frame controls for {} visible versions.".format(
                len([item for item in self.preview_tile_frames if item])
            ))

    def _on_open_preview_folder(self, checked=False):
        folder = self._preview_folder()
        if not folder:
            self._log("Unable to resolve $HIP preview folder.")
            return
        if not os.path.isdir(folder):
            self._log("Preview folder does not exist yet: {}".format(folder))
            return
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))

    def _preview_folder(self):
        if hou is not None:
            try:
                return hou.text.expandString("$HIP/cloth_previews")
            except Exception:
                pass
        return os.path.join(os.getcwd(), "cloth_previews")

    def _preview_manifest_path(self, signature=None):
        folder = self._preview_folder()
        part_name = (self.version_base_state or {}).get("part") or self.data.active_part
        if not folder or not part_name:
            return ""
        if signature:
            return os.path.join(
                folder,
                "manifests",
                "{}_{}.json".format(part_name, signature[:12])
            )
        return os.path.join(folder, "{}_preview_manifest.json".format(part_name))

    def _write_preview_manifest(self, status):
        current_path = self._preview_manifest_path()
        signature = self.version_signature or self._versions_signature()
        archive_path = self._preview_manifest_path(signature)
        if not current_path:
            return False
        manifest = {
            "schema": 1,
            "status": status,
            "part": (self.version_base_state or {}).get("part"),
            "signature": signature,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "preview_options": self._current_preview_options(),
            "versions": {}
        }
        for version in self.version_data:
            index = str(int(version.get("index", 0)))
            version_entry = {
                "index": int(version.get("index", 0)),
                "name": version.get("name", ""),
                "signature": self._single_version_signature(version),
                "content_signature": self._version_content_signature(version),
                "params": self._jsonable(version.get("params", {})),
                "multipliers": self._jsonable(version.get("multipliers", {})),
                "cache_pattern": "$HIP/cloth_versions/{part}_{index}.$F4.bgeo.sc".format(
                    part=manifest["part"],
                    index=index
                ),
                "preview_pattern": "$HIP/cloth_previews/{part}_{index}.$F4.jpg".format(
                    part=manifest["part"],
                    index=index
                )
            }
            reused = self.reused_version_records.get(int(version.get("index", 0)))
            if reused:
                reused_manifest = reused.get("manifest", {})
                reused_version = reused.get("version", {})
                version_entry["reused_from"] = {
                    "part": reused_manifest.get("part"),
                    "manifest_signature": reused_manifest.get("signature"),
                    "version_index": reused_version.get("index"),
                    "version_signature": reused_version.get("signature"),
                    "content_signature": reused_version.get("content_signature")
                }
                version_entry["cache_pattern"] = reused_version.get(
                    "cache_pattern", version_entry["cache_pattern"]
                )
                version_entry["preview_pattern"] = reused_version.get(
                    "preview_pattern", version_entry["preview_pattern"]
                )
            manifest["versions"][index] = version_entry
        try:
            for path in (current_path, archive_path):
                if not path:
                    continue
                folder = os.path.dirname(path)
                if folder and not os.path.isdir(folder):
                    os.makedirs(folder)
                with open(path, "w") as stream:
                    json.dump(manifest, stream, indent=2, sort_keys=True)
            return True
        except Exception as error:
            self._log("Unable to write preview manifest: {}".format(error))
            return False

    def _read_preview_manifest(self):
        path = self._preview_manifest_path()
        if not path or not os.path.exists(path):
            return None
        try:
            with open(path, "r") as stream:
                return json.load(stream)
        except Exception:
            return None

    def _preview_record_for_version(self, version):
        current = self._read_preview_manifest()
        content_signature = self._version_content_signature(version)
        for manifest, source in self._candidate_preview_manifests(current):
            if manifest.get("status") != "complete":
                continue
            if manifest.get("part") != ((self.version_base_state or {}).get("part")):
                continue
            for version_data in manifest.get("versions", {}).values():
                if version_data.get("content_signature") == content_signature:
                    message = "Cooked preview matches current generated parameters."
                    if version_data.get("reused_from"):
                        message = "Reused cooked preview from matching real parameters."
                    if source != "current":
                        message = "Reused cooked preview from historical matching parameters."
                    return {
                        "manifest": manifest,
                        "version": version_data,
                        "source": source
                    }, message
        return None, "No cooked preview with matching real parameter values was found."

    def _candidate_preview_manifests(self, current_manifest):
        yielded = set()
        if current_manifest:
            signature = current_manifest.get("signature", "")
            yielded.add(signature)
            yield current_manifest, "current"
        folder = os.path.join(self._preview_folder(), "manifests")
        for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
            try:
                with open(path, "r") as stream:
                    manifest = json.load(stream)
            except Exception:
                continue
            signature = manifest.get("signature", path)
            if signature in yielded:
                continue
            yielded.add(signature)
            yield manifest, path

    def _preview_frame_paths(self, version, record=None):
        folder = self._preview_folder()
        if not folder:
            return []
        if record:
            manifest = record.get("manifest", {})
            version_data = record.get("version", {})
            part_name = self._record_output_part(
                manifest, version_data
            ) or (self.version_base_state or {}).get("part")
            version_index = self._record_output_index(version_data, version)
        else:
            part_name = (self.version_base_state or {}).get("part") or self.data.active_part
            version_index = int(version.get("index", 0))
        pattern = "{}_{}.*.jpg".format(part_name, version_index)
        frame_start = self.preview_frame_start_spin.value()
        frame_end = self.preview_frame_end_spin.value()
        if frame_end < frame_start:
            frame_start, frame_end = frame_end, frame_start
        result = []
        for path in sorted(glob.glob(os.path.join(folder, pattern))):
            frame = self._frame_from_preview_path(path)
            if frame is None or frame_start <= frame <= frame_end:
                result.append(path)
        return result

    def _cache_folder(self):
        if hou is not None:
            try:
                return hou.text.expandString("$HIP/cloth_versions")
            except Exception:
                pass
        return os.path.join(os.getcwd(), "cloth_versions")

    def _cache_frame_paths(self, version, record=None):
        folder = self._cache_folder()
        if not folder:
            return []
        if record:
            manifest = record.get("manifest", {})
            version_data = record.get("version", {})
            part_name = self._record_output_part(
                manifest, version_data
            ) or (self.version_base_state or {}).get("part")
            version_index = self._record_output_index(version_data, version)
        else:
            part_name = (self.version_base_state or {}).get("part") or self.data.active_part
            version_index = int(version.get("index", 0))
        pattern = "{}_{}.*.bgeo.sc".format(part_name, version_index)
        return sorted(glob.glob(os.path.join(folder, pattern)))

    def _record_output_index(self, version_data, fallback_version):
        reused_from = version_data.get("reused_from", {}) if version_data else {}
        try:
            return int(reused_from.get("version_index"))
        except Exception:
            pass
        try:
            return int(version_data.get("index"))
        except Exception:
            return int(fallback_version.get("index", 0))

    def _record_output_part(self, manifest, version_data):
        reused_from = version_data.get("reused_from", {}) if version_data else {}
        return reused_from.get("part") or manifest.get("part")

    def _versions_signature(self):
        payload = {
            "part": (self.version_base_state or {}).get("part"),
            "base_params": self._jsonable((self.version_base_state or {}).get("params", {})),
            "exponents": self._jsonable((self.version_base_state or {}).get("exponents", {})),
            "versions": [
                self._version_signature_payload(version)
                for version in self.version_data
            ]
        }
        return self._hash_payload(payload)

    def _single_version_signature(self, version):
        payload = {
            "part": (self.version_base_state or {}).get("part"),
            "exponents": self._jsonable((self.version_base_state or {}).get("exponents", {})),
            "version": self._version_signature_payload(version)
        }
        return self._hash_payload(payload)

    def _version_content_signature(self, version):
        payload = {
            "part": (self.version_base_state or {}).get("part"),
            "exponents": self._jsonable((self.version_base_state or {}).get("exponents", {})),
            "params": self._jsonable(version.get("params", {}))
        }
        return self._hash_payload(payload)

    def _version_signature_payload(self, version):
        return {
            "index": int(version.get("index", 0)),
            "name": version.get("name", ""),
            "params": self._jsonable(version.get("params", {})),
            "multipliers": self._jsonable(version.get("multipliers", {}))
        }

    def _hash_payload(self, payload):
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    def _jsonable(self, value):
        if isinstance(value, dict):
            return {
                str(key): self._jsonable(value[key])
                for key in sorted(value)
            }
        if isinstance(value, (list, tuple)):
            return [self._jsonable(item) for item in value]
        if isinstance(value, float):
            return round(value, 10)
        return value

    def _version_title_text(self, version, status):
        labels = self.vellum_config.get("labels", {})
        params = version.get("params", {})
        multipliers = version.get("multipliers", {})
        parts = []
        for name in sorted(params):
            if name not in multipliers:
                continue
            label = labels.get(name, name)
            try:
                value = "{:.6g}".format(float(params[name]))
            except Exception:
                value = str(params[name])
            parts.append("{}={}".format(label, value))
        summary = "; ".join(parts) if parts else version.get("name", "")
        return "V{index:03d}  {name}\n{summary}\n{status}".format(
            index=int(version.get("index", 0)),
            name=version.get("name", ""),
            summary=summary,
            status=status
        )

    def _frame_from_preview_path(self, path):
        match = re.search(r"\.(\d+)\.jpe?g$", path, re.IGNORECASE)
        if not match:
            return None
        try:
            return int(match.group(1))
        except Exception:
            return None

    def _scene_frame_range(self):
        if hou is not None:
            try:
                return (
                    int(round(float(hou.hscriptExpression("$FSTART")))),
                    int(round(float(hou.hscriptExpression("$FEND"))))
                )
            except Exception:
                pass
        return 1, 240

    def _refresh_preview_tiles(self, tile_payloads=None):
        if tile_payloads is None:
            tile_payloads = self._collect_preview_tile_payloads()
            self.preview_tile_frames = [
                payload["frames"] if payload else []
                for payload in tile_payloads
            ]
        target_frame = self._current_preview_frame_number()
        for tile_index in range(3):
            payload = tile_payloads[tile_index] if tile_index < len(tile_payloads) else None
            if not payload:
                self._set_preview_tile(tile_index, None, [], "No version")
                continue
            display_frame = self._matching_preview_frame(
                payload["frames"], target_frame, self.current_preview_frame_index
            )
            self._set_preview_tile(
                tile_index,
                payload["version"],
                payload["frames"],
                payload["message"],
                display_frame
            )

    def _preview_tile_rows(self):
        selected = sorted(
            self.preview_list.row(item)
            for item in self.preview_list.selectedItems()
        )
        selected = [
            row for row in selected
            if row >= 0 and row < len(self.version_data)
        ]
        if len(selected) >= 2:
            rows = selected[:3]
            return rows + [None] * (3 - len(rows))
        current = self.preview_list.currentRow()
        if current < 0:
            current = 1 if len(self.version_data) >= 2 else 0
        return [
            current - 1 if current - 1 >= 0 else None,
            current if current < len(self.version_data) else None,
            current + 1 if current + 1 < len(self.version_data) else None
        ]

    def _collect_preview_tile_payloads(self):
        payloads = []
        for row in self._preview_tile_rows():
            if row is None or row < 0 or row >= len(self.version_data):
                payloads.append(None)
                continue
            version = self.version_data[row]
            record, message = self._preview_record_for_version(version)
            frames = self._preview_frame_paths(version, record) if record else []
            payloads.append({
                "version": version,
                "frames": frames,
                "message": message
            })
        return payloads

    def _current_preview_frame_number(self):
        if not self.preview_frames:
            return None
        index = max(0, min(self.current_preview_frame_index, len(self.preview_frames) - 1))
        return self._frame_from_preview_path(self.preview_frames[index])

    def _matching_preview_frame(self, frames, target_frame, fallback_index):
        if not frames:
            return ""
        if target_frame is not None:
            for path in frames:
                if self._frame_from_preview_path(path) == target_frame:
                    return path
        index = max(0, min(fallback_index, len(frames) - 1))
        return frames[index]

    def _set_preview_tile(self, tile_index, version, frames, message, display_frame=None):
        title = self.preview_tile_title_labels[tile_index]
        image = self.preview_tile_image_labels[tile_index]
        if version is None:
            title.setText("Preview {}".format(tile_index + 1))
            image.setPixmap(QtGui.QPixmap())
            image.setText(message)
            image.setToolTip("")
            return
        title.setText(self._compact_version_title(version, message))
        if not frames:
            image.setPixmap(QtGui.QPixmap())
            image.setText("No matching cooked frame")
            image.setToolTip(message)
            return
        display_frame = display_frame or frames[0]
        pixmap = QtGui.QPixmap(display_frame)
        if pixmap.isNull():
            image.setPixmap(QtGui.QPixmap())
            image.setText("Unable to load")
            image.setToolTip(display_frame)
            return
        image.setPixmap(pixmap.scaled(
            image.size(),
            QtCore.Qt.KeepAspectRatio,
            QtCore.Qt.SmoothTransformation
        ))
        image.setText("")
        image.setToolTip(display_frame)

    def _compact_version_title(self, version, message):
        params = version.get("params", {})
        multipliers = version.get("multipliers", {})
        labels = self.vellum_config.get("labels", {})
        parts = []
        for name in sorted(multipliers):
            label = labels.get(name, name)
            try:
                value = "{:.4g}".format(float(params.get(name)))
            except Exception:
                value = str(params.get(name))
            parts.append("{}={}".format(label, value))
        return "V{:03d}\n{}\n{}".format(
            int(version.get("index", 0)),
            "; ".join(parts[:3]),
            message
        )

    def _clear_preview_frames(self):
        self._set_preview_playing(False)
        self.preview_frames = []
        self.preview_tile_frames = [[], [], []]
        self.current_preview_frame_index = 0
        self.preview_frame_slider.setEnabled(False)
        self.preview_frame_slider.setRange(0, 0)
        self.preview_frame_label.setText("Frame: —")
        self.btn_preview_play.setEnabled(False)

    def _clear_preview_tiles(self, message):
        for tile_index in range(3):
            self._set_preview_tile(tile_index, None, [], message)

    def _update_preview_frame_label(self):
        if not self.preview_frames:
            self.preview_frame_label.setText("Frame: —")
            return
        frame = self._current_preview_frame_number()
        if frame is None:
            text = "Frame: {} / {}".format(
                self.current_preview_frame_index + 1,
                len(self.preview_frames)
            )
        else:
            text = "Frame: {}  ({}/{})  FPS: {:.3g}".format(
                frame,
                self.current_preview_frame_index + 1,
                len(self.preview_frames),
                self._preview_playback_fps()
            )
        self.preview_frame_label.setText(text)

    def resizeEvent(self, event):
        super(HoudiniClothToolPanel, self).resizeEvent(event)
        if self.preview_frames:
            self._refresh_preview_tiles()

    def _refresh_lists(self):
        self._output_match_cache = {}
        state = self._capture_assignment_view_state()
        blockers = self._assignment_signal_blockers()
        self._normalize_assignment_data()
        self._set_tree_items(
            self.abc_list.tree_widget,
            self.data.all_objects,
            expanded_paths=state.get("abc_expanded"),
            selected_paths=state.get("abc_selected")
        )
        self._set_list_items(self.collision_list.list_widget, self.data.collision_objects)
        self._set_cloth_list_items(self.cloth_list.list_widget, self.data.cloth_objects)
        self._set_output_list_items(self.output_list.list_widget, self.data.output_objects)
        self._refresh_part_list(preserve_state=False)
        self._restore_list_selection(
            self.collision_list.list_widget,
            state.get("collision_selected", [])
        )
        self._restore_list_selection(
            self.cloth_list.list_widget,
            state.get("cloth_selected", [])
        )
        self._restore_list_selection(
            self.output_list.list_widget,
            state.get("output_selected", [])
        )
        self._restore_list_selection(
            self.part_list.list_widget,
            state.get("part_selected", [])
        )
        self._restore_list_selection(
            self.matched_output_list.list_widget,
            state.get("matched_output_selected", [])
        )
        del blockers
        self._refresh_status_item_selection(self.cloth_list.list_widget)
        self._refresh_status_item_selection(self.output_list.list_widget)
        self._update_assignment_status()

    def _refresh_part_list(self, preserve_state=True):
        state = {}
        blockers = []
        if preserve_state:
            state = {
                "part_selected": self._list_selection_keys(self.part_list.list_widget),
                "matched_output_selected": self._list_selection_keys(
                    self.matched_output_list.list_widget
                ),
            }
            blockers = [
                QtCore.QSignalBlocker(self.part_list.list_widget),
                QtCore.QSignalBlocker(self.matched_output_list.list_widget),
            ]
        names = []
        matched_status = []
        if self.data.active_part:
            names = self.data.cloth_parts.get(self.data.active_part, [])
            matched_status = self._matched_output_preview_rows()
        self._set_part_list_items(self.part_list.list_widget, names)
        if hasattr(self, "matched_output_list"):
            self._set_matched_output_items(self.matched_output_list.list_widget, matched_status)
        if preserve_state:
            self._restore_list_selection(
                self.part_list.list_widget,
                state.get("part_selected", [])
            )
            self._restore_list_selection(
                self.matched_output_list.list_widget,
                state.get("matched_output_selected", [])
            )
            del blockers
        self._update_assignment_status()

    def _refresh_output_list_status(self):
        state = self._list_selection_keys(self.output_list.list_widget)
        blocker = QtCore.QSignalBlocker(self.output_list.list_widget)
        self._set_output_list_items(self.output_list.list_widget, self.data.output_objects)
        self._restore_list_selection(self.output_list.list_widget, state)
        del blocker

    def _matched_output_preview_rows(self):
        if not self.data.active_part:
            return []
        if not self._output_match_preview_dirty:
            return list(self._last_matched_output_status or [])
        return []

    def _on_refresh_output_matches(self):
        self._refresh_output_matches_for_all_parts()
        self._refresh_part_list()
        self._refresh_output_list_status()
        self._log("Refreshed output matches for all cloth parts.")

    def _refresh_output_matches_for_all_parts(self):
        """Recompute cached output matches only when the user explicitly refreshes."""
        self._output_match_cache = {}
        rows = []
        for part_name in sorted(self.data.cloth_parts):
            rows.extend(self._cached_match_output_status_for_part(
                part_name,
                self.data.cloth_parts.get(part_name, []),
            ))
        self._last_matched_output_status = rows
        self._output_match_preview_dirty = False
        return rows

    def _refresh_output_matches_for_active_part(self):
        # Kept as a compatibility wrapper for older call sites.
        return self._refresh_output_matches_for_all_parts()

    def _mark_output_matches_dirty(self):
        self._output_match_preview_dirty = True

    def _update_assignment_status(self, *args):
        if not hasattr(self, "abc_status_label"):
            return
        selected_abc = self._selected_abc_names() if hasattr(self, "abc_list") else []
        part_total = sum(len(values) for values in self.data.cloth_parts.values())
        active_count = 0
        matched_count = 0
        if self.data.active_part:
            active_count = len(self.data.cloth_parts.get(self.data.active_part, []))
            if self._output_match_preview_dirty:
                matched_count = 0
            else:
                matched_count = len(self._cached_match_output_objects_for_part(
                    self.data.active_part,
                    self.data.cloth_parts.get(self.data.active_part, []),
                ))
        source = self.data.abc_path or self.node_config.get("alembic_node", "")
        source_label = source if source else "configured Houdini Alembic node"
        self.abc_status_label.setText(
            "Source: {source} | Parsed: {parsed} | Selected: {selected} | "
            "Collision: {collision} | Cloth: {cloth} | Part assigned: {part_total} | "
            "Output: {output}".format(
                source=source_label,
                parsed=len(self.data.all_objects),
                selected=len(selected_abc),
                collision=len(self.data.collision_objects),
                cloth=len(self.data.cloth_objects),
                part_total=part_total,
                output=len(self.data.output_objects)
            )
        )
        if hasattr(self, "part_summary_label"):
            if self.data.active_part:
                self.part_summary_label.setText(
                    "Active part: {} | assigned: {} | matched output: {}".format(
                        self.data.active_part, active_count, matched_count
                    )
                )
            else:
                self.part_summary_label.setText("No active cloth part.")

    def _assignment_signal_blockers(self):
        widgets = [
            self.abc_list.tree_widget,
            self.collision_list.list_widget,
            self.cloth_list.list_widget,
            self.output_list.list_widget,
            self.part_list.list_widget,
        ]
        if hasattr(self, "matched_output_list"):
            widgets.append(self.matched_output_list.list_widget)
        return [QtCore.QSignalBlocker(widget) for widget in widgets]

    def _capture_assignment_view_state(self):
        state = {
            "abc_expanded": self._tree_expanded_paths(self.abc_list.tree_widget),
            "abc_selected": self._tree_selection_paths(self.abc_list.tree_widget),
            "collision_selected": self._list_selection_keys(self.collision_list.list_widget),
            "cloth_selected": self._list_selection_keys(self.cloth_list.list_widget),
            "output_selected": self._list_selection_keys(self.output_list.list_widget),
            "part_selected": self._list_selection_keys(self.part_list.list_widget),
            "matched_output_selected": [],
        }
        if hasattr(self, "matched_output_list"):
            state["matched_output_selected"] = self._list_selection_keys(
                self.matched_output_list.list_widget
            )
        return state

    def _list_selection_keys(self, list_widget):
        result = []
        for item in list_widget.selectedItems():
            result.append(self._list_item_key(item))
        return result

    def _list_item_key(self, item):
        return (
            item.data(QtCore.Qt.UserRole) or item.text(),
            item.data(QtCore.Qt.UserRole + 1) or "",
        )

    def _restore_list_selection(self, list_widget, keys):
        key_set = set(keys or [])
        if not key_set:
            return
        for index in range(list_widget.count()):
            item = list_widget.item(index)
            if self._list_item_key(item) in key_set:
                item.setSelected(True)

    def _tree_selection_paths(self, tree_widget):
        return [
            item.data(0, QtCore.Qt.UserRole)
            for item in tree_widget.selectedItems()
            if item.data(0, QtCore.Qt.UserRole)
        ]

    def _tree_expanded_paths(self, tree_widget):
        root = tree_widget.invisibleRootItem()
        if root.childCount() == 0:
            return None
        result = set()

        def visit(item):
            path = item.data(0, QtCore.Qt.UserRole)
            if path and item.isExpanded():
                result.add(path)
            for child_index in range(item.childCount()):
                visit(item.child(child_index))

        for index in range(root.childCount()):
            visit(root.child(index))
        return result

    def _set_list_items(self, list_widget, names):
        list_widget.clear()
        for name in names:
            item = QtWidgets.QListWidgetItem(name)
            item.setToolTip(name)
            list_widget.addItem(item)

    def _set_part_list_items(self, list_widget, names):
        list_widget.clear()
        for name in names:
            label = abc_parser.object_basename(name) or name
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.UserRole, name)
            item.setToolTip(name)
            list_widget.addItem(item)

    def _set_cloth_list_items(self, list_widget, names):
        assigned_map = self._cloth_assignment_map()
        names = self._visible_cloth_list_names(names, assigned_map)
        list_widget.clear()
        for name in names:
            assigned_parts = assigned_map.get(name, [])
            if assigned_parts:
                label = assigned_parts[0] if len(assigned_parts) == 1 else "MULTI"
                background, foreground = self._part_status_colors(label)
                self._add_status_list_item(
                    list_widget,
                    "[{}] {}".format(label, name),
                    name,
                    background,
                    foreground,
                    "{}\nAssigned to: {}".format(name, ", ".join(assigned_parts))
                )
            else:
                self._add_plain_status_list_item(
                    list_widget,
                    "[UNASSIGNED] {}".format(name),
                    name,
                    "{}\nNot assigned to any cloth part.".format(name)
                )
        self._refresh_status_item_selection(list_widget)
        self._refresh_unassigned_cloth_filter_button(assigned_map)

    def _visible_cloth_list_names(self, names, assigned_map=None):
        if not (
                hasattr(self, "btn_show_unassigned_cloth")
                and self.btn_show_unassigned_cloth.isChecked()):
            return list(names or [])
        assigned_map = assigned_map or self._cloth_assignment_map()
        return [
            name for name in (names or [])
            if not assigned_map.get(name)
        ]

    def _refresh_unassigned_cloth_filter_button(self, assigned_map=None):
        if not hasattr(self, "btn_show_unassigned_cloth"):
            return
        assigned_map = assigned_map or self._cloth_assignment_map()
        unassigned_count = sum(
            1 for name in self.data.cloth_objects
            if not assigned_map.get(name)
        )
        visible_count = len(self._visible_cloth_list_names(
            self.data.cloth_objects,
            assigned_map
        ))
        if self.btn_show_unassigned_cloth.isChecked():
            text = "Unassigned Only ({})".format(unassigned_count)
        else:
            text = "Show Unassigned ({})".format(unassigned_count)
        self.btn_show_unassigned_cloth.setText(text)
        self.btn_show_unassigned_cloth.setToolTip(
            "Showing {} of {} Cloth item(s). {} item(s) are not assigned to any cloth part.".format(
                visible_count,
                len(self.data.cloth_objects),
                unassigned_count
            )
        )

    def _set_output_list_items(self, list_widget, names):
        matched = set()
        if not self._output_match_preview_dirty:
            matched = set(
                row.get("output", "")
                for row in (self._last_matched_output_status or [])
                if row.get("output")
            )
        list_widget.clear()
        for name in names:
            if name in matched:
                self._add_status_list_item(
                    list_widget,
                    "[MATCHED] {}".format(name),
                    name,
                    "#2a5236",
                    "#e8f5e8",
                    "{}\nMatched by at least one cloth part.".format(name)
                )
            else:
                if self._output_match_preview_dirty:
                    text = name
                    tooltip = "{}\nOutput matching has not been refreshed.".format(name)
                else:
                    text = "[UNMATCHED] {}".format(name)
                    tooltip = "{}\nNo cloth part currently matches this output element.".format(name)
                self._add_plain_status_list_item(list_widget, text, name, tooltip)
        self._refresh_status_item_selection(list_widget)

    def _add_plain_status_list_item(self, list_widget, text, value, tooltip):
        item = QtWidgets.QListWidgetItem(text)
        item.setData(QtCore.Qt.UserRole, value)
        item.setToolTip(tooltip)
        list_widget.addItem(item)
        return item

    def _add_status_list_item(self, list_widget, text, value, background, foreground, tooltip):
        item = QtWidgets.QListWidgetItem(text)
        item.setData(QtCore.Qt.UserRole, value)
        item.setData(QtCore.Qt.UserRole + 10, background)
        item.setData(QtCore.Qt.UserRole + 11, foreground)
        item.setToolTip(tooltip)
        item.setBackground(QtGui.QBrush(QtGui.QColor(background)))
        item.setForeground(QtGui.QBrush(QtGui.QColor(foreground)))
        list_widget.addItem(item)
        return item

    def _refresh_status_item_selection(self, list_widget):
        return

    def _apply_status_label_style(self, label, background, foreground, selected):
        border = "2px solid #d8eeff" if selected else "1px solid transparent"
        padding = "2px 5px" if selected else "3px 6px"
        label.setStyleSheet(
            "QLabel {{"
            " background-color: {background};"
            " color: {foreground};"
            " border: {border};"
            " border-radius: 3px;"
            " padding: {padding};"
            "}}".format(
                background=background,
                foreground=foreground,
                border=border,
                padding=padding
            )
        )

    def _part_status_colors(self, part_name):
        palette = [
            ("#2a5236", "#e8f5e8"),
            ("#244f78", "#e2f0ff"),
            ("#604080", "#f1e6ff"),
            ("#7a4b24", "#fff0d8"),
            ("#6b2d4a", "#ffe4f0"),
            ("#2f5f66", "#e2fbff"),
            ("#66612f", "#fffbd6"),
            ("#4e4e78", "#eeeeff"),
        ]
        if part_name == "MULTI":
            return "#7a6220", "#fff3c2"
        names = sorted(self.data.cloth_parts.keys())
        try:
            index = names.index(part_name)
        except ValueError:
            index = sum(ord(char) for char in str(part_name))
        return palette[index % len(palette)]

    def _set_matched_output_items(self, list_widget, rows):
        list_widget.clear()
        for row in rows or []:
            if (
                    hasattr(self, "btn_show_unmatched_only")
                    and self.btn_show_unmatched_only.isChecked()
                    and row.get("matched")):
                continue
            part_path = row.get("part", "")
            output_path = row.get("output", "")
            part_label = abc_parser.object_basename(part_path) or part_path
            if output_path:
                output_label = abc_parser.object_basename(output_path) or output_path
                rule = row.get("rule", "")
                text = "{}  ->  {}{}".format(
                    part_label,
                    output_label,
                    "  [{}]".format(rule) if rule else ""
                )
                tooltip = "Part: {}\nMatched Output: {}\nScore: {}\nRule: {}".format(
                    part_path,
                    output_path,
                    row.get("score", 0),
                    rule or "auto"
                )
                item = QtWidgets.QListWidgetItem(text)
                item.setForeground(QtGui.QBrush(QtGui.QColor(190, 230, 190)))
            else:
                text = "[UNMATCHED] {}  ->  assign output manually".format(part_label)
                tooltip = (
                    "No matching output found for this selected part element.\n"
                    "Part: {}\n"
                    "Try another Output Match mode or manually assign an Output element."
                ).format(part_path)
                item = QtWidgets.QListWidgetItem(text)
                item.setForeground(QtGui.QBrush(QtGui.QColor(255, 170, 80)))
            item.setToolTip(tooltip)
            item.setData(QtCore.Qt.UserRole, part_path)
            item.setData(QtCore.Qt.UserRole + 1, output_path)
            item.setData(QtCore.Qt.UserRole + 2, bool(output_path))
            item.setData(QtCore.Qt.UserRole + 3, row.get("rule", ""))
            list_widget.addItem(item)

    def _set_tree_items(self, tree_widget, paths, expanded_paths=None, selected_paths=None):
        tree_widget.clear()
        items_by_path = {}
        for object_path in sorted(set(paths)):
            normalized = object_path.replace("\\", "/").strip("/")
            if not normalized:
                continue
            parent = tree_widget.invisibleRootItem()
            current_parts = []
            for part in normalized.split("/"):
                current_parts.append(part)
                full_path = "/" + "/".join(current_parts)
                item = items_by_path.get(full_path)
                if item is None:
                    item = QtWidgets.QTreeWidgetItem([part, full_path])
                    item.setData(0, QtCore.Qt.UserRole, full_path)
                    parent.addChild(item)
                    items_by_path[full_path] = item
                parent = item
        if expanded_paths is None:
            tree_widget.expandAll()
        else:
            expanded_set = set(expanded_paths)
            for path, item in items_by_path.items():
                item.setExpanded(path in expanded_set)
        selected_set = set(selected_paths or [])
        if selected_set:
            for path, item in items_by_path.items():
                if path in selected_set:
                    item.setSelected(True)
        tree_widget.resizeColumnToContents(0)

    def _selected_abc_names(self):
        selected_paths = []
        object_paths = sorted(set(self.data.all_objects))
        for item in self.abc_list.tree_widget.selectedItems():
            selected = item.data(0, QtCore.Qt.UserRole)
            if not selected:
                continue
            selected = str(selected).replace("\\", "/").rstrip("/")
            for object_path in object_paths:
                normalized = str(object_path).replace("\\", "/").rstrip("/")
                if normalized == selected or normalized.startswith(selected + "/"):
                    selected_paths.append(object_path)
        return self._normalized_object_paths(selected_paths)

    def _selected_names(self, list_widget):
        result = []
        for item in list_widget.selectedItems():
            value = item.data(QtCore.Qt.UserRole)
            result.append(value if value else item.text())
        return result

    def _append_unique(self, target, names):
        for name in names:
            if name not in target:
                target.append(name)
        target[:] = self._normalized_object_paths(target)

    def _all_cloth_part_objects(self):
        result = []
        for names in self.data.cloth_parts.values():
            self._append_unique(result, names)
        return result

    def _cloth_assignment_map(self):
        result = {}
        for part_name, names in self.data.cloth_parts.items():
            for name in names:
                result.setdefault(name, [])
                if part_name not in result[name]:
                    result[name].append(part_name)
        for name in result:
            result[name].sort()
        return result

    def _all_matched_output_objects(self):
        result = []
        for part_name, part_paths in self.data.cloth_parts.items():
            matches = self._cached_match_output_objects_for_part(
                part_name,
                part_paths,
            )
            self._append_unique(result, matches)
        return result

    def _cached_match_output_objects_for_part(self, part_name, part_paths):
        cache_key = self._output_match_cache_key("objects", part_name, part_paths)
        if cache_key not in self._output_match_cache:
            self._output_match_cache[cache_key] = self.node_manager.match_output_objects_for_part(
                part_name,
                part_paths,
                self.data.output_objects,
                match_mode=self.data.output_match_mode,
                cardinality=self.data.output_match_cardinality
            )
        return self._output_match_cache[cache_key]

    def _cached_match_output_status_for_part(self, part_name, part_paths):
        cache_key = self._output_match_cache_key("status", part_name, part_paths)
        if cache_key not in self._output_match_cache:
            self._output_match_cache[cache_key] = self.node_manager.match_output_status_for_part(
                part_name,
                part_paths,
                self.data.output_objects,
                match_mode=self.data.output_match_mode,
                cardinality=self.data.output_match_cardinality
            )
        return self._output_match_cache[cache_key]

    def _output_match_cache_key(self, kind, part_name, part_paths):
        return (
            kind,
            part_name,
            tuple(part_paths or []),
            tuple(self.data.output_objects or []),
            self.data.output_match_mode,
            self.data.output_match_cardinality,
            tuple(
                sorted(
                    (key, tuple(value) if isinstance(value, list) else value)
                    for key, value in (self.data.output_match_overrides or {}).items()
                )
            ),
            tuple(
                sorted(
                    (record.get("part", ""), record.get("output", ""))
                    for record in (self.data.output_match_exclusions or [])
                )
            ),
            tuple(sorted(self.data.output_match_auto_disabled_parts or [])),
        )

    def _normalize_assignment_data(self):
        self.data.collision_objects = self._normalized_object_paths(
            self.data.collision_objects
        )
        self.data.cloth_objects = self._normalized_object_paths(
            self.data.cloth_objects
        )
        self.data.output_objects = self._normalized_object_paths(
            self.data.output_objects
        )
        for part_name in list(self.data.cloth_parts):
            self.data.cloth_parts[part_name] = self._normalized_object_paths(
                self.data.cloth_parts[part_name]
            )
        self.data.dedupe_part_assignments(self.data.active_part)

    def _normalized_object_paths(self, paths):
        object_paths = [
            str(path).replace("\\", "/").rstrip("/")
            for path in (self.data.all_objects or [])
            if path
        ]
        order = {path: index for index, path in enumerate(object_paths)}
        result = []
        for path in paths or []:
            normalized = str(path).replace("\\", "/").rstrip("/")
            matches = []
            for object_path in object_paths:
                object_norm = object_path
                if object_norm == normalized or object_norm.startswith(normalized + "/"):
                    matches.append(object_path)
            if not matches and normalized in order:
                matches = [normalized]
            for match in matches:
                if match not in result:
                    result.append(match)
        result = self._leaf_only_paths(result)
        return sorted(result, key=lambda item: order.get(item, len(order)))

    def _leaf_only_paths(self, paths):
        normalized_paths = []
        for path in paths or []:
            normalized = str(path).replace("\\", "/").rstrip("/")
            if normalized and normalized not in normalized_paths:
                normalized_paths.append(normalized)
        path_set = set(normalized_paths)
        leaves = []
        for path in normalized_paths:
            if any(
                other != path and other.startswith(path + "/")
                for other in path_set
            ):
                continue
            leaves.append(path)
        return leaves

    def _current_ui_params(self):
        return self._active_param_state().get("params", {})

    def _current_exponents(self):
        return self._active_param_state().get("exponents", {})

    def _base_ui_params(self):
        return self._current_ui_params()

    def _active_param_state(self):
        if not self.data.active_part:
            return {"params": {}, "exponents": {}}
        vellum_path = self.node_manager.get_vellum_node_path(self.data.active_part)
        if not vellum_path:
            return {"params": {}, "exponents": {}}
        return self.param_manager.get_state(vellum_path)

    def _current_multiplier_values(self):
        result = {}
        for name, widget in self.param_version_multiplier_widgets.items():
            enabled = self.param_version_enabled_widgets.get(name)
            if enabled is None or not enabled.isChecked():
                continue
            result[name] = self._combo_multiplier_list(widget)
        return result

    def _combo_multiplier_list(self, widget):
        text = widget.currentText().replace("x", "")
        values = []
        for token in text.split("/"):
            token = token.strip()
            if not token:
                continue
            try:
                values.append(float(token))
            except Exception:
                pass
        return values or [1.0]

    def _refresh_visible_vellum_parameters(self):
        self._refresh_native_parm_nodes()
        if hasattr(self, "dynamic_parm_editor"):
            self.dynamic_parm_editor.refresh_values()

    def _current_preview_options(self):
        frame_start = self.preview_frame_start_spin.value()
        frame_end = self.preview_frame_end_spin.value()
        if frame_end < frame_start:
            frame_start, frame_end = frame_end, frame_start
        return {
            "enabled": self.preview_render_chk.isChecked(),
            "resolution": (
                self.preview_width_spin.value(),
                self.preview_height_spin.value()
            ),
            "frame_start": frame_start,
            "frame_end": frame_end,
            "frame_step": self.preview_frame_step_spin.value()
        }

    def _set_ui_params(self, params):
        for name, value in params.items():
            widget = self.param_widgets.get(name)
            if widget is not None and value is not None:
                widget.setValue(float(value))

    def _set_ui_exponents(self, exponents):
        for name, value in exponents.items():
            widget = self.param_adjust_multiplier_widgets.get(name)
            if widget is None or value is None:
                continue
            index = widget.findData(int(value))
            if index >= 0:
                widget.setCurrentIndex(index)

    def _log(self, message):
        self.log_edit.append(message)

    def closeEvent(self, event):
        if hasattr(self, "preview_play_timer"):
            self.preview_play_timer.stop()
        if getattr(self, "group_sync_timer", None) is not None:
            self.group_sync_timer.stop()
        if hasattr(self, "cook_monitor_timer"):
            self.cook_monitor_timer.stop()
        if hasattr(self, "dynamic_parm_editor"):
            self.dynamic_parm_editor.stop()
        super(HoudiniClothToolPanel, self).closeEvent(event)


def show():
    global _TOOL_WINDOW
    if _TOOL_WINDOW is not None:
        try:
            _TOOL_WINDOW.close()
            _TOOL_WINDOW.deleteLater()
            QtWidgets.QApplication.processEvents()
        except Exception:
            pass
        _TOOL_WINDOW = None

    parent = None
    if hou is not None:
        try:
            parent = hou.qt.mainWindow()
        except Exception:
            parent = None
    _TOOL_WINDOW = HoudiniClothToolPanel(parent=parent)
    _TOOL_WINDOW.show()
    _TOOL_WINDOW.raise_()
    _TOOL_WINDOW.activateWindow()
    return _TOOL_WINDOW




