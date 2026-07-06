# -*- coding: utf-8 -*-
import copy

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


class ClothPartMapWidget(QtWidgets.QWidget):
    partSelected = QtCore.Signal(str)

    def __init__(self, parent=None):
        super(ClothPartMapWidget, self).__init__(parent)
        self.setMinimumHeight(150)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        self.active_part = ""
        self.available_parts = []
        self._zones = []
        self._part_labels = {
            "coat": "Coat",
            "shirt": "Shirt",
            "sleeve": "Sleeve",
            "skirt": "Skirt",
            "pants": "Pants",
            "belt": "Belt",
            "scarf": "Scarf"
        }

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
        for zone in self._zones:
            if zone["rect"].contains(event.pos()):
                self.partSelected.emit(zone["part"])
                return
        super(ClothPartMapWidget, self).mousePressEvent(event)

    def _build_zones(self):
        width = self.width()
        height = self.height()
        cx = width // 2
        top = 18
        zones = []

        def add(part, x, y, w, h):
            if not self.available_parts or part in self.available_parts:
                zones.append({"part": part, "rect": QtCore.QRect(x, y, w, h)})

        add("scarf", cx - 58, top, 116, 22)
        add("sleeve", cx - 142, top + 36, 58, 82)
        add("sleeve", cx + 84, top + 36, 58, 82)
        add("coat", cx - 82, top + 32, 164, 78)
        add("belt", cx - 78, top + 112, 156, 22)
        add("skirt", cx - 76, top + 138, 152, 58)
        add("pants", cx - 72, top + 138, 68, 72)
        add("pants", cx + 4, top + 138, 68, 72)
        return zones

    def _paint_zone(self, painter, zone):
        part = zone["part"]
        rect = zone["rect"]
        active = part == self.active_part
        base = QtGui.QColor(74, 96, 115) if not active else QtGui.QColor(120, 166, 210)
        border = QtGui.QColor(150, 176, 198) if active else QtGui.QColor(92, 92, 92)

        painter.setPen(QtGui.QPen(border, 1.4))
        painter.setBrush(base)
        painter.drawRoundedRect(rect, 5, 5)

        painter.setPen(QtGui.QColor(230, 230, 230))
        font = painter.font()
        font.setPointSize(8)
        painter.setFont(font)
        painter.drawText(rect, QtCore.Qt.AlignCenter, self._part_labels.get(part, part))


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
        self.selected_paths = sorted(set(
            item.data(0, QtCore.Qt.UserRole)
            for item in self.tree_widget.selectedItems()
            if item.data(0, QtCore.Qt.UserRole)
        ))
        super(ObjectPathPickerDialog, self).accept()


class NodePathConfigDialog(QtWidgets.QDialog):
    """Editor for fixed Houdini node and parameter mappings."""

    def __init__(self, node_config, node_manager, parent=None):
        super(NodePathConfigDialog, self).__init__(parent)
        self.setWindowTitle("Node Path Configuration")
        self.setMinimumSize(820, 620)
        self.node_config = copy.deepcopy(node_config or {})
        self.node_manager = node_manager
        self.fields = {}

        layout = QtWidgets.QVBoxLayout(self)
        tabs = QtWidgets.QTabWidget()
        tabs.addTab(self._build_abc_tab(), "ABC / Global")
        tabs.addTab(self._build_parts_tab(), "Cloth Parts")
        layout.addWidget(tabs)

        hint = QtWidgets.QLabel(
            "Pick selects a node from Houdini. Parameter fields expect internal parameter names."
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
        self._add_field(global_form, "Vellum Solver", ("solver_node",), True)
        self._add_field(global_form, "TOP Network", ("top_network",), True)
        layout.addWidget(global_group)

        for group_name in ("collision", "cloth", "output"):
            group = QtWidgets.QGroupBox("{} ABC".format(group_name.title()))
            form = QtWidgets.QFormLayout(group)
            base = ("abc_groups", group_name)
            self._add_field(form, "Alembic Node", base + ("alembic",), True)
            self._add_field(form, "File Parameter", base + ("file_parm",))
            self._add_field(form, "Object Path Parameter", base + ("object_path_parm",))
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
            self._add_field(form, "Blast Group Parameter", base + ("blast_group_parm",))
            self._add_field(form, "Primitive Group Node", base + ("primitive_group",), True)
            self._add_field(form, "Primitive Group Parameter", base + ("primitive_group_parm",))
            self._add_field(form, "Constraint Group Node", base + ("constraint_group",), True)
            self._add_field(form, "Constraint Group Parameter", base + ("constraint_group_parm",))
            self._add_field(form, "Vellum Cloth Node", base + ("vellumcloth",), True)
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
        if not is_node_path:
            form.addRow(label, edit)
            return
        row = QtWidgets.QWidget()
        row_layout = QtWidgets.QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        pick = QtWidgets.QPushButton("Pick")
        pick.setMaximumWidth(70)
        pick.clicked.connect(lambda checked=False, target=edit: self._pick_node(target))
        row_layout.addWidget(edit, 1)
        row_layout.addWidget(pick)
        form.addRow(label, row)

    def _value_at(self, key_path):
        value = self.node_config
        for key in key_path:
            if not isinstance(value, dict):
                return ""
            value = value.get(key, {})
        return value if isinstance(value, string_types) else ""

    def _pick_node(self, edit):
        picked = self.node_manager.pick_node_path(edit.text().strip() or "/obj")
        if picked:
            edit.setText(picked)

    def accept(self):
        for key_path, edit in self.fields.items():
            target = self.node_config
            for key in key_path[:-1]:
                target = target.setdefault(key, {})
            target[key_path[-1]] = edit.text().strip()
        super(NodePathConfigDialog, self).accept()


class HoudiniClothToolPanel(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super(HoudiniClothToolPanel, self).__init__(parent)
        if parent is not None:
            self.setWindowFlags(self.windowFlags() | QtCore.Qt.Tool)
        self.setWindowTitle("Houdini Cloth Simulation Tool")
        self.setMinimumSize(820, 600)
        self.resize(1200, 820)

        self.rules = config.load_json(config.config_path("cloth_part_rules.json"), {})
        self.node_config = config.load_json(config.config_path("node_paths.json"), {})
        self.vellum_config = config.load_json(config.config_path("vellum_params.json"), {})

        self.data = ClothAssetData()
        self.data.cloth_parts = {
            part_name: []
            for part_name in self.rules.get("cloth_parts", {})
        }

        self.node_manager = NodeManager(self.node_config)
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
        self._last_param_state = None

        self._build_ui()
        self._connect_signals()
        self._refresh_part_buttons()
        self._refresh_preset_combo()
        self.cloth_map.set_parts(self.data.cloth_parts.keys())
        self._last_houdini_groups = None
        self.group_sync_timer = QtCore.QTimer(self)
        self.group_sync_timer.setInterval(1000)
        self.group_sync_timer.timeout.connect(self._poll_houdini_groups)
        self.group_sync_timer.start()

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

        version_page = QtWidgets.QWidget()
        version_layout = QtWidgets.QVBoxLayout(version_page)
        version_splitter = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        version_splitter.setChildrenCollapsible(False)
        version_splitter.addWidget(self._build_version_group())
        version_splitter.addWidget(self._build_preview_group())
        version_splitter.setSizes([480, 300])
        version_layout.addWidget(version_splitter)
        self.workflow_tabs.addTab(version_page, "3. Versions / Preview")

        main_layout.addWidget(self.workflow_tabs, 1)

        self.log_edit = QtWidgets.QTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumHeight(100)
        main_layout.addWidget(self.log_edit)

    def _build_abc_group(self):
        group = QtWidgets.QGroupBox("ABC Load")
        layout = QtWidgets.QGridLayout(group)

        self.abc_path_edit = QtWidgets.QLineEdit()
        self.abc_path_edit.setPlaceholderText("Alembic file path or leave empty to parse configured Houdini node")
        self.btn_browse_abc = QtWidgets.QPushButton("Browse")
        self.btn_load_abc = QtWidgets.QPushButton("Load / Parse")
        self.btn_refresh_groups = QtWidgets.QPushButton("Refresh Groups")
        self.auto_classify_chk = QtWidgets.QCheckBox("Auto Classify")
        self.auto_classify_chk.setChecked(False)
        self.btn_config_nodes = QtWidgets.QPushButton("Configure Nodes")
        self.btn_validate_nodes = QtWidgets.QPushButton("Validate Nodes")

        layout.addWidget(self.abc_path_edit, 0, 0, 1, 4)
        layout.addWidget(self.btn_browse_abc, 0, 4)
        layout.addWidget(self.btn_load_abc, 0, 5)
        layout.addWidget(self.btn_refresh_groups, 1, 0)
        layout.addWidget(self.auto_classify_chk, 1, 1)
        layout.setColumnStretch(2, 1)
        layout.addWidget(self.btn_config_nodes, 1, 4)
        layout.addWidget(self.btn_validate_nodes, 1, 5)
        return group

    def _build_classification_layout(self):
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        splitter.setChildrenCollapsible(False)

        self.collision_list = self._make_list("Collision")
        self.output_list = self._make_list("Output")
        self.btn_remove_collision = QtWidgets.QPushButton("Remove Selected")
        self.btn_remove_output = QtWidgets.QPushButton("Remove Selected")
        self.collision_list.layout().addWidget(self.btn_remove_collision)
        self.output_list.layout().addWidget(self.btn_remove_output)

        cloth_group = QtWidgets.QGroupBox("Cloth Parts")
        cloth_layout = QtWidgets.QVBoxLayout(cloth_group)
        cloth_splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        cloth_splitter.setChildrenCollapsible(False)

        self.abc_list = self._make_path_tree("Parsed ABC")
        part_button_widget = QtWidgets.QWidget()
        self.part_button_layout = QtWidgets.QVBoxLayout(part_button_widget)
        self.part_button_layout.setContentsMargins(4, 4, 4, 4)
        self.part_button_layout.addStretch()
        self.part_list = self._make_list("Selected Part")
        self.btn_remove_from_part = QtWidgets.QPushButton("Remove Selected")
        self.part_list.layout().addWidget(self.btn_remove_from_part)

        cloth_splitter.addWidget(self.abc_list)
        cloth_splitter.addWidget(part_button_widget)
        cloth_splitter.addWidget(self.part_list)
        cloth_splitter.setStretchFactor(0, 3)
        cloth_splitter.setStretchFactor(1, 1)
        cloth_splitter.setStretchFactor(2, 2)
        cloth_splitter.setSizes([480, 210, 360])
        cloth_layout.addWidget(cloth_splitter)

        splitter.addWidget(self.collision_list)
        splitter.addWidget(cloth_group)
        splitter.addWidget(self.output_list)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 4)
        splitter.setStretchFactor(2, 1)
        splitter.setSizes([220, 780, 220])
        return splitter

    def _build_cloth_map_group(self):
        group = QtWidgets.QGroupBox("Cloth Graphic Selector")
        layout = QtWidgets.QVBoxLayout(group)
        self.cloth_map = ClothPartMapWidget()
        layout.addWidget(self.cloth_map)
        return group

    def _build_native_param_group(self):
        group = QtWidgets.QGroupBox("Houdini Vellum Cloth Parameters")
        layout = QtWidgets.QVBoxLayout(group)

        toolbar = QtWidgets.QHBoxLayout()
        self.preset_combo = QtWidgets.QComboBox()
        self.btn_apply_preset = QtWidgets.QPushButton("Apply Preset To Active Part")
        self.btn_save_preset = QtWidgets.QPushButton("Save Active Node As Preset")
        self.btn_apply_all_params = QtWidgets.QPushButton("Copy Mapped Parameters To All Parts")
        toolbar.addWidget(self.preset_combo, 1)
        toolbar.addWidget(self.btn_apply_preset)
        toolbar.addWidget(self.btn_save_preset)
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

    def _set_native_parm_node(self, node):
        """Track the active node without embedding Houdini's crash-prone widget."""
        self.native_parm_node = node
        self.dynamic_parm_editor.set_node(node)
        if node is None:
            self.native_parm_status.setText("No active Vellum node")
            self.btn_open_native_parameters.setEnabled(False)
            return
        self.native_parm_status.setText("Active Vellum node: {}".format(node.path()))
        self.btn_open_native_parameters.setEnabled(True)

    def _open_native_parameter_editor(self):
        node = self.native_parm_node
        if hou is None or node is None:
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
        version_top.addWidget(self.wedge_enabled_chk)
        version_top.addStretch()
        version_top.addWidget(self.btn_generate_versions)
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
        self.preview_list = QtWidgets.QListWidget()
        self.btn_open_preview = QtWidgets.QPushButton("Open Selected Preview")
        preview_layout.addWidget(self.preview_list)
        preview_layout.addWidget(self.btn_open_preview)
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
        self.btn_config_nodes.clicked.connect(self._on_config_nodes)
        self.btn_validate_nodes.clicked.connect(self._on_validate_nodes)
        self.btn_apply_preset.clicked.connect(self._on_apply_preset)
        self.btn_save_preset.clicked.connect(self._on_save_preset)
        self.btn_apply_all_params.clicked.connect(self._on_apply_all_params)
        self.btn_generate_versions.clicked.connect(self._on_generate_versions)
        self.btn_remove_collision.clicked.connect(self._on_remove_from_collision)
        self.btn_remove_output.clicked.connect(self._on_remove_from_output)
        self.btn_remove_from_part.clicked.connect(self._on_remove_from_part)
        self.cloth_map.partSelected.connect(self._on_select_part)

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
            button.clicked.connect(lambda checked=False, name=part_name: self._on_select_part(name))
            self.part_button_group.addButton(button)
            self.part_buttons[part_name] = button
            self.part_button_layout.addWidget(button)

        self.btn_add_to_collision = QtWidgets.QPushButton("-> Collision")
        self.btn_add_to_output = QtWidgets.QPushButton("-> Output")
        self.btn_add_to_part = QtWidgets.QPushButton("-> Active Part")
        self.btn_pick_collision = QtWidgets.QPushButton("Pick Collision")
        self.btn_pick_output = QtWidgets.QPushButton("Pick Output")
        self.btn_pick_part = QtWidgets.QPushButton("Pick Active Part")
        self.btn_viewport_collision = QtWidgets.QPushButton("Viewport -> Collision")
        self.btn_viewport_output = QtWidgets.QPushButton("Viewport -> Output")
        self.btn_viewport_part = QtWidgets.QPushButton("Viewport -> Active Part")
        self.btn_add_to_collision.clicked.connect(self._on_add_to_collision)
        self.btn_add_to_output.clicked.connect(self._on_add_to_output)
        self.btn_add_to_part.clicked.connect(self._on_add_to_part)
        self.btn_pick_collision.clicked.connect(self._on_pick_collision_paths)
        self.btn_pick_output.clicked.connect(self._on_pick_output_paths)
        self.btn_pick_part.clicked.connect(self._on_pick_part_paths)
        self.btn_viewport_collision.clicked.connect(self._on_viewport_pick_collision)
        self.btn_viewport_output.clicked.connect(self._on_viewport_pick_output)
        self.btn_viewport_part.clicked.connect(self._on_viewport_pick_part)

        self.part_button_layout.addSpacing(12)
        self.part_button_layout.addWidget(self.btn_add_to_collision)
        self.part_button_layout.addWidget(self.btn_add_to_output)
        self.part_button_layout.addWidget(self.btn_add_to_part)
        self.part_button_layout.addWidget(self.btn_pick_collision)
        self.part_button_layout.addWidget(self.btn_pick_output)
        self.part_button_layout.addWidget(self.btn_pick_part)
        self.part_button_layout.addWidget(self.btn_viewport_collision)
        self.part_button_layout.addWidget(self.btn_viewport_output)
        self.part_button_layout.addWidget(self.btn_viewport_part)
        self.part_button_layout.addStretch()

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
        abc_path = self.abc_path_edit.text().strip()
        objects = []
        if abc_path:
            objects = abc_parser.parse_abc_file(abc_path)
            self.data.abc_path = abc_path
            self.node_manager.set_abc_file_for_all_groups(abc_path)
        else:
            objects = abc_parser.parse_from_houdini_alembic_node(
                self.node_config.get("alembic_node", "")
            )

        self.data.all_objects = objects
        self.data.collision_objects = []
        self.data.output_objects = []
        for part_name in self.data.cloth_parts:
            self.data.cloth_parts[part_name] = []

        if self.auto_classify_chk.isChecked():
            classified = abc_parser.classify_objects_by_name(objects, self.rules)
            self.data.collision_objects = classified["collision"]
            self.data.output_objects = classified["output"]
            self.data.cloth_parts.update(classified["cloth_parts"])
        self.cloth_map.set_parts(self.data.cloth_parts.keys())
        self._refresh_lists()
        self._last_houdini_groups = self.node_manager.read_classification_nodes(objects)
        if self.auto_classify_chk.isChecked():
            self._sync_classification_nodes()
            self._log("Parsed and classified {} Alembic paths.".format(len(objects)))
        else:
            self._log("Parsed {} Alembic paths. Groups were left empty.".format(len(objects)))

    def _on_validate_nodes(self):
        missing = self.node_manager.validate_required_nodes()
        if not missing:
            self._log("Node validation passed.")
            return
        for key, path in missing:
            self._log("Missing node: {} -> {}".format(key, path))

    def _on_config_nodes(self):
        dialog = NodePathConfigDialog(self.node_config, self.node_manager, self)
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return
        config.save_json(config.config_path("node_paths.json"), dialog.node_config)
        self.node_config = dialog.node_config
        self.node_manager.node_config = self.node_config
        self._log("Saved node path configuration.")
        self._on_validate_nodes()

    def _on_select_part(self, part_name):
        self.data.active_part = part_name
        button = self.part_buttons.get(part_name)
        if button is not None:
            button.setChecked(True)
        self.cloth_map.set_active_part(part_name)
        self._refresh_part_list()
        vellum_path = self.node_manager.get_vellum_node_path(part_name)
        if vellum_path:
            state = self.param_manager.get_state(vellum_path)
            self._last_param_state = state
            self._set_native_parm_node(self.node_manager.get_node(vellum_path))
            self.node_manager.jump_to_node(vellum_path)
        else:
            self._last_param_state = None
            self._set_native_parm_node(None)
        self._log("Active part: {}".format(part_name))

    def _on_add_to_collision(self):
        self._append_unique(self.data.collision_objects, self._selected_abc_names())
        self._refresh_lists()
        self._sync_classification_nodes()

    def _on_add_to_output(self):
        self._append_unique(self.data.output_objects, self._selected_abc_names())
        self._refresh_lists()
        self._sync_classification_nodes()

    def _on_remove_from_collision(self):
        remove_set = set(self._selected_names(self.collision_list.list_widget))
        self.data.collision_objects = [
            path for path in self.data.collision_objects if path not in remove_set
        ]
        self._refresh_lists()
        self._sync_classification_nodes()

    def _on_remove_from_output(self):
        remove_set = set(self._selected_names(self.output_list.list_widget))
        self.data.output_objects = [
            path for path in self.data.output_objects if path not in remove_set
        ]
        self._refresh_lists()
        self._sync_classification_nodes()

    def _on_add_to_part(self):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        self.data.add_to_part(self.data.active_part, self._selected_abc_names())
        self.node_manager.set_blast_group(
            self.data.active_part,
            self.data.cloth_parts.get(self.data.active_part, [])
        )
        self._sync_classification_nodes()
        self._refresh_part_list()

    def _on_remove_from_part(self):
        if not self.data.active_part:
            return
        names = self._selected_names(self.part_list.list_widget)
        self.data.remove_from_part(self.data.active_part, names)
        self.node_manager.set_blast_group(
            self.data.active_part,
            self.data.cloth_parts.get(self.data.active_part, [])
        )
        self._sync_classification_nodes()
        self._refresh_part_list()

    def _on_pick_collision_paths(self):
        picked = self._pick_object_paths("Pick Collision Object Paths", self.data.collision_objects)
        if picked is None:
            return
        self.data.collision_objects = picked
        self._refresh_lists()
        self._sync_classification_nodes()

    def _on_pick_output_paths(self):
        picked = self._pick_object_paths("Pick Output Object Paths", self.data.output_objects)
        if picked is None:
            return
        self.data.output_objects = picked
        self._refresh_lists()
        self._sync_classification_nodes()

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
        self.data.cloth_parts[self.data.active_part] = picked
        self._refresh_part_list()
        self._sync_classification_nodes()

    def _on_viewport_pick_collision(self):
        self._viewport_pick_group("collision")

    def _on_viewport_pick_output(self):
        self._viewport_pick_group("output")

    def _on_viewport_pick_part(self):
        if not self.data.active_part:
            self._log("Select a cloth part first.")
            return
        self._viewport_pick_group("part")

    def _viewport_pick_group(self, target_group):
        abc_group = target_group if target_group in ("collision", "output") else "cloth"
        node_path = self.node_manager.get_abc_group_node_path(abc_group)
        picked = self.node_manager.pick_geometry_paths(
            node_path,
            "Select geometry for {}".format(
                self.data.active_part if target_group == "part" else target_group
            )
        )
        if picked is None:
            self._log("Viewport pick was cancelled or the Alembic node has no path attribute.")
            return
        object_paths = self._normalize_viewport_paths(picked)
        if target_group == "collision":
            self.data.collision_objects = object_paths
        elif target_group == "output":
            self.data.output_objects = object_paths
        else:
            self.data.cloth_parts[self.data.active_part] = object_paths
        self._refresh_lists()
        self._sync_classification_nodes()
        self._log("Viewport picked {} objects for {}.".format(len(object_paths), target_group))

    def _normalize_viewport_paths(self, picked_paths):
        """Map selected Shape paths back to the visible parent model paths."""
        candidates = sorted(self.data.all_objects, key=len, reverse=True)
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
                return list(picked)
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
        self._last_houdini_groups = self.node_manager.read_classification_nodes(
            self.data.all_objects
        )
        self._log("Synced classification nodes: collision={}, cloth={}, output={}".format(
            result.get("collision"), result.get("cloth"), result.get("output")
        ))

    def _on_refresh_groups(self):
        if not self.data.all_objects:
            self._log("Load an ABC file before refreshing groups.")
            return
        values = self.node_manager.read_classification_nodes(self.data.all_objects)
        self._apply_houdini_groups(values)
        self._last_houdini_groups = values
        self._log("Refreshed Collision, Output, and Cloth Part groups from Houdini nodes.")

    def _poll_houdini_groups(self):
        if not self.isVisible():
            return
        if self.data.all_objects:
            values = self.node_manager.read_classification_nodes(self.data.all_objects)
            if self._last_houdini_groups is None:
                self._last_houdini_groups = values
            elif values != self._last_houdini_groups:
                self._apply_houdini_groups(values)
                self._last_houdini_groups = values
                self._log("Detected Houdini node changes; refreshed assignment groups.")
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

    def _apply_houdini_groups(self, values):
        if "collision" in values:
            self.data.collision_objects = values["collision"]
        if "output" in values:
            self.data.output_objects = values["output"]
        part_values = values.get("parts", {})
        for part_name, object_paths in part_values.items():
            if part_name in self.data.cloth_parts:
                self.data.cloth_parts[part_name] = object_paths
        self._refresh_lists()

    def _on_apply_preset(self):
        if not self.data.active_part:
            self._log("Select a cloth part before applying a preset.")
            return
        preset_name = self.preset_combo.currentText()
        preset = self.preset_manager.get(preset_name)
        params = {
            name: preset[name]
            for name in self.vellum_config.get("parm_map", {})
            if name in preset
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
        self._log("Applied preset: {}".format(preset_name))

    def _on_save_preset(self):
        if not self.data.active_part:
            self._log("Select a cloth part before saving a preset.")
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Preset Name", "Preset name:")
        if not ok or not name:
            return
        preset = self._base_ui_params()
        for param_name, exponent in self._current_exponents().items():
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
        self._log("Applied parameters to all parts.")

    def _on_generate_versions(self):
        if not self.data.active_part:
            self._log("Select a cloth part before generating versions.")
            return
        if not self.wedge_enabled_chk.isChecked():
            self._log("Parameter versions are disabled.")
            return
        base_params = self._current_ui_params()
        multipliers = self._current_multiplier_values()
        if not multipliers:
            self._log("No version multipliers are enabled.")
            return
        self.version_data = self.wedge_manager.generate_versions(base_params, multipliers)
        self.version_list.clear()
        self.preview_list.clear()
        for version in self.version_data:
            self.version_list.addItem(version["name"])
            self.preview_list.addItem(version["name"])
        self._log("Generated {} parameter versions.".format(len(self.version_data)))

    def _refresh_lists(self):
        self._set_tree_items(self.abc_list.tree_widget, self.data.all_objects)
        self._set_list_items(self.collision_list.list_widget, self.data.collision_objects)
        self._set_list_items(self.output_list.list_widget, self.data.output_objects)
        self._refresh_part_list()

    def _refresh_part_list(self):
        names = []
        if self.data.active_part:
            names = self.data.cloth_parts.get(self.data.active_part, [])
        self._set_list_items(self.part_list.list_widget, names)

    def _set_list_items(self, list_widget, names):
        list_widget.clear()
        for name in names:
            list_widget.addItem(name)

    def _set_tree_items(self, tree_widget, paths):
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
        tree_widget.expandAll()
        tree_widget.resizeColumnToContents(0)

    def _selected_abc_names(self):
        return sorted(set(
            item.data(0, QtCore.Qt.UserRole)
            for item in self.abc_list.tree_widget.selectedItems()
            if item.data(0, QtCore.Qt.UserRole)
        ))

    def _selected_names(self, list_widget):
        return [item.text() for item in list_widget.selectedItems()]

    def _append_unique(self, target, names):
        for name in names:
            if name not in target:
                target.append(name)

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
        if hasattr(self, "group_sync_timer"):
            self.group_sync_timer.stop()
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




