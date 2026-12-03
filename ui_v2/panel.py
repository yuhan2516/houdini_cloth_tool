# -*- coding: utf-8 -*-
"""Minimal non-mutating v2 panel for ABC assignment and FinalMesh diff."""
from __future__ import print_function

from PySide2 import QtCore, QtWidgets

try:
    import hou
except Exception:  # pragma: no cover - exercised outside Houdini.
    hou = None

from ..core_v2.abc_source import read_alembic_source
from ..core_v2.assignment_model import AssignmentService, classify_objects
from ..core_v2.assignment_writer import (
    set_blast_group_paths,
    sync_assignment_groups,
)
from ..core_v2.preview_profile import (
    default_maya_match_profile,
    profile_warnings,
)


_TOOL_WINDOW = None


class CollapsiblePane(QtWidgets.QFrame):
    """Small Houdini-like pane wrapper copied into v2 as a UI primitive."""

    def __init__(self, title, content, parent=None, collapsible=True, fixed_width=None):
        super(CollapsiblePane, self).__init__(parent)
        self._content = content
        self._collapsed = False
        self._collapsible = bool(collapsible)
        self._fixed_width = fixed_width
        self._expanded_minimum_width = int(fixed_width or 140)
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        if fixed_width:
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
        self.toggle_button.setText("▾")
        self.toggle_button.setEnabled(self._collapsible)
        self.toggle_button.clicked.connect(self.toggle_collapsed)
        label = QtWidgets.QLabel(title)
        label.setStyleSheet("QLabel { font-weight: bold; }")
        header_layout.addWidget(self.toggle_button)
        header_layout.addWidget(label)
        header_layout.addStretch()
        layout.addWidget(header)
        layout.addWidget(content, 1)

    def toggle_collapsed(self):
        if not self._collapsible:
            return
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed):
        if not self._collapsible:
            collapsed = False
        self._collapsed = bool(collapsed)
        self._content.setVisible(not self._collapsed)
        self.toggle_button.setText("▸" if self._collapsed else "▾")
        if self._collapsed:
            self.setMaximumWidth(28)
            self.setMinimumWidth(28)
        elif self._fixed_width:
            self.setFixedWidth(int(self._fixed_width))
            self.setMaximumWidth(16777215)
        else:
            self.setMinimumWidth(self._expanded_minimum_width)
            self.setMaximumWidth(16777215)


class V2AssignmentPanel(QtWidgets.QWidget):
    """Small v2 panel whose open/refresh operations do not write the scene."""

    def __init__(self, parent=None):
        super(V2AssignmentPanel, self).__init__(parent)
        if parent is not None:
            self.setWindowFlags(QtCore.Qt.Tool)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self.setWindowTitle("Houdini Cloth Tool v2")
        self.setMinimumSize(860, 560)
        self.resize(1120, 760)
        self._apply_base_style()
        self.state = classify_objects([], {})
        self.service = AssignmentService(self.state)
        self.node_config = {"abc_groups": {}}
        self.preview_profile = default_maya_match_profile()
        self._build_ui()
        self._connect_signals()
        self._refresh_lists()

    def _apply_base_style(self):
        self.setAutoFillBackground(True)
        self.setStyleSheet(
            """
            V2AssignmentPanel {
                background-color: #2b2b2b;
                color: #dddddd;
            }
            QGroupBox {
                border: 1px solid #555555;
                border-radius: 4px;
                margin-top: 8px;
                padding-top: 8px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 8px;
                padding: 0 3px;
            }
            QListWidget, QTextEdit, QLineEdit, QSpinBox, QComboBox {
                background-color: #232323;
                color: #dddddd;
                border: 1px solid #555555;
            }
            QPushButton {
                min-height: 22px;
            }
            """
        )

    def _build_ui(self):
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(8, 8, 8, 8)
        main_layout.setSpacing(6)

        self.workflow_tabs = QtWidgets.QTabWidget()
        self.workflow_tabs.setDocumentMode(True)

        assignment_page = QtWidgets.QWidget()
        assignment_layout = QtWidgets.QVBoxLayout(assignment_page)
        assignment_layout.addWidget(self._build_abc_group())
        assignment_layout.addWidget(self._build_assignment_panes(), 1)
        self.workflow_tabs.addTab(assignment_page, "1. ABC / Assignment")

        cloth_page = QtWidgets.QWidget()
        cloth_layout = QtWidgets.QVBoxLayout(cloth_page)
        cloth_layout.addWidget(self._build_placeholder_group(
            "Cloth Parameters / Node Flow",
            "下一步从旧工具移植 Cloth Graphic、Node Flow、Vellum 参数编辑。"
        ))
        self.workflow_tabs.addTab(cloth_page, "2. Cloth Parameters")

        hair_page = QtWidgets.QWidget()
        hair_layout = QtWidgets.QVBoxLayout(hair_page)
        hair_layout.addWidget(self._build_placeholder_group(
            "Hair",
            "后续从旧工具移植 Hair ABC、Hair Groups、Hair Flow、Hair Export。"
        ))
        self.workflow_tabs.addTab(hair_page, "3. Hair")

        version_page = QtWidgets.QWidget()
        version_layout = QtWidgets.QVBoxLayout(version_page)
        version_layout.addWidget(self._build_preview_profile_group())
        version_layout.addWidget(self._build_placeholder_group(
            "Versions / Sequence Preview",
            "后续从旧工具移植 wedge 版本、TOP cook、三联预览和播放。"
        ), 1)
        self.workflow_tabs.addTab(version_page, "4. Versions / Preview")

        main_layout.addWidget(self.workflow_tabs, 1)

        self.log_edit = QtWidgets.QTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumHeight(96)
        main_layout.addWidget(self.log_edit)
        self._log("v2 ready. Opening this panel does not modify Houdini.")

    def _build_abc_group(self):
        group = QtWidgets.QGroupBox("ABC Load")
        layout = QtWidgets.QGridLayout(group)

        self.role_edit = QtWidgets.QLineEdit()
        self.role_edit.setPlaceholderText("Role name, e.g. HanMing")
        self.abc_path_edit = QtWidgets.QLineEdit()
        self.abc_path_edit.setPlaceholderText("Alembic file path, supports $HIP")
        self.btn_browse_abc = QtWidgets.QPushButton("Browse")
        self.btn_parse = QtWidgets.QPushButton("Load / Parse")
        self.btn_refresh_scene = QtWidgets.QPushButton("Refresh Scene")
        self.btn_refresh_scene.setToolTip("Read scene state only. It does not create or modify nodes.")
        self.btn_validate_scene = QtWidgets.QPushButton("Validate")
        self.btn_validate_scene.setToolTip("Validate configured paths only. No scene write.")
        self.btn_sync_assignment_nodes = QtWidgets.QPushButton("Sync Assignment Nodes")
        self.btn_sync_assignment_nodes.setToolTip(
            "Explicitly update existing collision/cloth/output/finalmesh marker nodes."
        )
        self.auto_classify_chk = QtWidgets.QCheckBox("Auto Classify")
        self.auto_classify_chk.setChecked(True)
        self.abc_status_label = QtWidgets.QLabel("No ABC parsed yet.")
        self.abc_status_label.setWordWrap(True)
        self.abc_status_label.setStyleSheet("QLabel { color: #bbbbbb; }")

        layout.addWidget(QtWidgets.QLabel("Role"), 0, 0)
        layout.addWidget(self.role_edit, 0, 1, 1, 3)
        layout.addWidget(self.btn_refresh_scene, 0, 4)
        layout.addWidget(self.btn_validate_scene, 0, 5)
        layout.addWidget(self.abc_path_edit, 1, 0, 1, 4)
        layout.addWidget(self.btn_browse_abc, 1, 4)
        layout.addWidget(self.btn_parse, 1, 5)
        layout.addWidget(self.auto_classify_chk, 2, 0)
        layout.addWidget(self.btn_sync_assignment_nodes, 2, 1)
        layout.addWidget(self.abc_status_label, 2, 2, 1, 4)
        layout.setColumnStretch(3, 1)
        return group

    def _build_assignment_panes(self):
        container = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        preset_bar = QtWidgets.QHBoxLayout()
        self.btn_layout_step_classify = QtWidgets.QPushButton("1 Classify")
        self.btn_layout_step_parts = QtWidgets.QPushButton("2 Cloth → Part")
        self.btn_layout_step_match = QtWidgets.QPushButton("3 Output / FinalMesh")
        self.btn_layout_step_all = QtWidgets.QPushButton("All Panes")
        preset_bar.addWidget(QtWidgets.QLabel("Pane Preset"))
        preset_bar.addWidget(self.btn_layout_step_classify)
        preset_bar.addWidget(self.btn_layout_step_parts)
        preset_bar.addWidget(self.btn_layout_step_match)
        preset_bar.addWidget(self.btn_layout_step_all)
        preset_bar.addStretch()
        outer.addLayout(preset_bar)

        self.parsed_list = self._make_list_group("Parsed ABC")
        self.collision_list = self._make_list_group("Collision")
        self.cloth_list = self._make_list_group("Cloth")
        self.output_list = self._make_list_group("Output")
        self.finalmesh_list = self._make_list_group("Final Mesh")
        self.selected_part_list = self._make_list_group("Selected Part")
        self.matched_output_list = self._make_list_group("Matched Output")

        self.btn_remove_collision = QtWidgets.QPushButton("Remove Selected")
        self.btn_remove_cloth = QtWidgets.QPushButton("Remove Selected")
        self.btn_remove_output = QtWidgets.QPushButton("Remove Selected")
        self.btn_remove_finalmesh = QtWidgets.QPushButton("Remove Selected")
        self.btn_show_unassigned_cloth = QtWidgets.QPushButton("Show Unassigned")
        self.btn_show_unassigned_cloth.setCheckable(True)
        self.btn_display_full_abc = QtWidgets.QPushButton("Display Full ABC")
        self.btn_display_collision = QtWidgets.QPushButton("Display Collision")
        self.btn_display_cloth = QtWidgets.QPushButton("Display Cloth")
        self.btn_display_output = QtWidgets.QPushButton("Display Output")
        self.btn_display_finalmesh = QtWidgets.QPushButton("Display FinalMesh")

        self.parsed_list.layout().addWidget(self.btn_display_full_abc)
        self.collision_list.layout().addWidget(self.btn_remove_collision)
        self.collision_list.layout().addWidget(self.btn_display_collision)
        self.cloth_list.layout().addWidget(self.btn_show_unassigned_cloth)
        self.cloth_list.layout().addWidget(self.btn_remove_cloth)
        self.cloth_list.layout().addWidget(self.btn_display_cloth)
        self.output_list.layout().addWidget(self.btn_remove_output)
        self.output_list.layout().addWidget(self.btn_display_output)
        self.finalmesh_list.layout().addWidget(self.btn_remove_finalmesh)
        self.finalmesh_list.layout().addWidget(self.btn_display_finalmesh)

        action_scroll = QtWidgets.QScrollArea()
        action_scroll.setWidgetResizable(True)
        action_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        action_widget = QtWidgets.QWidget()
        action_scroll.setWidget(action_widget)
        action_layout = QtWidgets.QVBoxLayout(action_widget)
        action_layout.setContentsMargins(4, 4, 4, 4)
        action_layout.setSpacing(6)

        classify_box = QtWidgets.QGroupBox("1. Parsed ABC -> Groups")
        classify_layout = QtWidgets.QVBoxLayout(classify_box)
        self.btn_add_collision = QtWidgets.QPushButton("Add Selected -> Collision")
        self.btn_add_cloth = QtWidgets.QPushButton("Add Selected -> Cloth")
        self.btn_add_output = QtWidgets.QPushButton("Add Selected -> Output")
        self.btn_add_finalmesh = QtWidgets.QPushButton("Add Selected -> FinalMesh")
        classify_layout.addWidget(self.btn_add_collision)
        classify_layout.addWidget(self.btn_add_cloth)
        classify_layout.addWidget(self.btn_add_output)
        classify_layout.addWidget(self.btn_add_finalmesh)
        action_layout.addWidget(classify_box)

        part_box = QtWidgets.QGroupBox("2. Cloth -> Part")
        part_layout = QtWidgets.QVBoxLayout(part_box)
        self.part_name_edit = QtWidgets.QLineEdit()
        self.part_name_edit.setPlaceholderText("part name, e.g. coat")
        self.btn_add_part = QtWidgets.QPushButton("Add / Set Part")
        self.btn_add_to_active_part = QtWidgets.QPushButton("Add Selected Cloth -> Part")
        part_layout.addWidget(self.part_name_edit)
        part_layout.addWidget(self.btn_add_part)
        part_layout.addWidget(self.btn_add_to_active_part)
        action_layout.addWidget(part_box)

        match_box = QtWidgets.QGroupBox("3. Output / FinalMesh")
        match_layout = QtWidgets.QVBoxLayout(match_box)
        self.output_match_mode_combo = QtWidgets.QComboBox()
        self.output_match_mode_combo.addItem("Exact basename only", "exact")
        self.output_match_mode_combo.addItem("Exact, then strip suffix", "exact_suffix")
        self.output_match_mode_combo.addItem("Relaxed best match", "relaxed")
        self.btn_plan_all_warp = QtWidgets.QPushButton("Preview All Warp Matches")
        self.btn_build_all_warp = QtWidgets.QPushButton("Build All VLP Warp")
        self.btn_build_all_warp.setEnabled(False)
        self.finalmesh_only_blast_edit = QtWidgets.QLineEdit()
        self.finalmesh_only_blast_edit.setPlaceholderText("/obj/<role>/blast_finalmesh_only")
        self.btn_apply_finalmesh_only_blast = QtWidgets.QPushButton("Apply FinalMesh Only -> Blast")
        self.btn_apply_finalmesh_only_blast.setToolTip(
            "Compute finalmesh-output and write it directly to the configured Blast group parm."
        )
        match_layout.addWidget(QtWidgets.QLabel("Output Match"))
        match_layout.addWidget(self.output_match_mode_combo)
        match_layout.addWidget(self.btn_plan_all_warp)
        match_layout.addWidget(self.btn_build_all_warp)
        match_layout.addWidget(QtWidgets.QLabel("FinalMesh Only Blast"))
        match_layout.addWidget(self.finalmesh_only_blast_edit)
        match_layout.addWidget(self.btn_apply_finalmesh_only_blast)
        action_layout.addWidget(match_box)
        action_layout.addStretch()

        self.classification_splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.classification_splitter.setChildrenCollapsible(False)
        self.assignment_panes = {
            "parsed": CollapsiblePane("Parsed ABC", self.parsed_list),
            "collision": CollapsiblePane("Collision", self.collision_list),
            "cloth": CollapsiblePane("Cloth", self.cloth_list),
            "actions": CollapsiblePane("Parts / Operations", action_scroll, collapsible=False, fixed_width=260),
            "selected": CollapsiblePane("Selected Part", self.selected_part_list, fixed_width=230),
            "matched": CollapsiblePane("Matched Output", self.matched_output_list),
            "output": CollapsiblePane("Output", self.output_list),
            "finalmesh": CollapsiblePane("Final Mesh", self.finalmesh_list),
        }
        self.assignment_pane_order = [
            "parsed", "collision", "cloth", "actions", "selected",
            "matched", "output", "finalmesh"
        ]
        for key in self.assignment_pane_order:
            self.classification_splitter.addWidget(self.assignment_panes[key])
        outer.addWidget(self.classification_splitter, 1)

        self._apply_assignment_pane_preset("all")
        return container

    def _build_placeholder_group(self, title, text):
        group = QtWidgets.QGroupBox(title)
        layout = QtWidgets.QVBoxLayout(group)
        label = QtWidgets.QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("QLabel { color: #bbbbbb; }")
        layout.addWidget(label)
        layout.addStretch()
        return group

    def _build_preview_profile_group(self):
        group = QtWidgets.QGroupBox("Maya Match Preview Profile")
        layout = QtWidgets.QGridLayout(group)
        profile = self.preview_profile

        self.preview_camera_edit = QtWidgets.QLineEdit()
        self.preview_camera_edit.setPlaceholderText("/obj/cam1")
        self.preview_camera_edit.setText(profile.camera.get("camera_path", ""))

        self.preview_res_x_spin = QtWidgets.QSpinBox()
        self.preview_res_x_spin.setRange(1, 16384)
        self.preview_res_x_spin.setValue(int(profile.camera.get("resolution_x", 1920)))
        self.preview_res_y_spin = QtWidgets.QSpinBox()
        self.preview_res_y_spin.setRange(1, 16384)
        self.preview_res_y_spin.setValue(int(profile.camera.get("resolution_y", 1080)))

        self.preview_frame_start_spin = QtWidgets.QSpinBox()
        self.preview_frame_start_spin.setRange(-100000, 100000)
        self.preview_frame_start_spin.setValue(1)
        self.preview_frame_end_spin = QtWidgets.QSpinBox()
        self.preview_frame_end_spin.setRange(-100000, 100000)
        self.preview_frame_end_spin.setValue(100)

        self.preview_output_edit = QtWidgets.QLineEdit()
        self.preview_output_edit.setText(profile.capture.get("file_pattern", "$HIP/preview/$OS.$F4.jpg"))

        self.preview_ocio_edit = QtWidgets.QLineEdit()
        self.preview_ocio_edit.setPlaceholderText("OCIO config path or project display config")
        self.preview_view_transform_edit = QtWidgets.QLineEdit()
        self.preview_view_transform_edit.setPlaceholderText("View transform / display look")

        self.preview_shadows_chk = QtWidgets.QCheckBox("Shadows")
        self.preview_ao_chk = QtWidgets.QCheckBox("Ambient Occlusion")
        self.preview_aa_chk = QtWidgets.QCheckBox("Anti Alias")
        self.preview_aa_chk.setChecked(True)

        self.btn_preview_profile_refresh = QtWidgets.QPushButton("Refresh Profile Warnings")
        self.btn_preview_flipbook = QtWidgets.QPushButton("Build/Run Flipbook")
        self.btn_preview_flipbook.setEnabled(False)
        self.preview_status_label = QtWidgets.QLabel("Preview profile is read-only until flipbook builder is migrated.")
        self.preview_status_label.setWordWrap(True)
        self.preview_status_label.setStyleSheet("QLabel { color: #bbbbbb; }")

        frame_row = QtWidgets.QHBoxLayout()
        frame_row.addWidget(self.preview_frame_start_spin)
        frame_row.addWidget(QtWidgets.QLabel("to"))
        frame_row.addWidget(self.preview_frame_end_spin)
        res_row = QtWidgets.QHBoxLayout()
        res_row.addWidget(self.preview_res_x_spin)
        res_row.addWidget(QtWidgets.QLabel("x"))
        res_row.addWidget(self.preview_res_y_spin)
        display_row = QtWidgets.QHBoxLayout()
        display_row.addWidget(self.preview_shadows_chk)
        display_row.addWidget(self.preview_ao_chk)
        display_row.addWidget(self.preview_aa_chk)
        display_row.addStretch()

        layout.addWidget(QtWidgets.QLabel("Camera"), 0, 0)
        layout.addWidget(self.preview_camera_edit, 0, 1, 1, 3)
        layout.addWidget(QtWidgets.QLabel("Resolution"), 0, 4)
        layout.addLayout(res_row, 0, 5)
        layout.addWidget(QtWidgets.QLabel("Frames"), 1, 0)
        layout.addLayout(frame_row, 1, 1)
        layout.addWidget(QtWidgets.QLabel("Output"), 1, 2)
        layout.addWidget(self.preview_output_edit, 1, 3, 1, 3)
        layout.addWidget(QtWidgets.QLabel("OCIO"), 2, 0)
        layout.addWidget(self.preview_ocio_edit, 2, 1, 1, 2)
        layout.addWidget(QtWidgets.QLabel("View Transform"), 2, 3)
        layout.addWidget(self.preview_view_transform_edit, 2, 4, 1, 2)
        layout.addWidget(QtWidgets.QLabel("Display"), 3, 0)
        layout.addLayout(display_row, 3, 1, 1, 3)
        layout.addWidget(self.btn_preview_profile_refresh, 3, 4)
        layout.addWidget(self.btn_preview_flipbook, 3, 5)
        layout.addWidget(self.preview_status_label, 4, 0, 1, 6)
        layout.setColumnStretch(3, 1)
        return group

    def _connect_signals(self):
        self.btn_parse.clicked.connect(self._on_parse_abc)
        self.btn_browse_abc.clicked.connect(self._on_browse_abc)
        self.btn_refresh_scene.clicked.connect(lambda: self._log("Refresh Scene is read-only; scene reader migration pending."))
        self.btn_validate_scene.clicked.connect(lambda: self._log("Validate is read-only; node registry migration pending."))
        self.btn_sync_assignment_nodes.clicked.connect(self._on_sync_assignment_nodes)
        self.btn_add_collision.clicked.connect(lambda: self._add_selected_to_group("collision"))
        self.btn_add_cloth.clicked.connect(lambda: self._add_selected_to_group("cloth"))
        self.btn_add_output.clicked.connect(lambda: self._add_selected_to_group("output"))
        self.btn_add_finalmesh.clicked.connect(lambda: self._add_selected_to_group("finalmesh"))
        self.btn_remove_collision.clicked.connect(lambda: self._remove_selected_from_group("collision"))
        self.btn_remove_cloth.clicked.connect(lambda: self._remove_selected_from_group("cloth"))
        self.btn_remove_output.clicked.connect(lambda: self._remove_selected_from_group("output"))
        self.btn_remove_finalmesh.clicked.connect(lambda: self._remove_selected_from_group("finalmesh"))
        self.btn_add_part.clicked.connect(self._on_add_or_set_part)
        self.btn_add_to_active_part.clicked.connect(self._on_add_selected_cloth_to_part)
        self.btn_plan_all_warp.clicked.connect(self._on_preview_all_warp_matches)
        self.btn_build_all_warp.clicked.connect(lambda: self._log("Build All VLP Warp will be enabled after v2 warp builder migration."))
        self.btn_apply_finalmesh_only_blast.clicked.connect(self._on_apply_finalmesh_only_to_blast)
        self.btn_layout_step_classify.clicked.connect(lambda: self._apply_assignment_pane_preset("classify"))
        self.btn_layout_step_parts.clicked.connect(lambda: self._apply_assignment_pane_preset("parts"))
        self.btn_layout_step_match.clicked.connect(lambda: self._apply_assignment_pane_preset("match"))
        self.btn_layout_step_all.clicked.connect(lambda: self._apply_assignment_pane_preset("all"))
        for button in (
                self.btn_display_full_abc, self.btn_display_collision,
                self.btn_display_cloth, self.btn_display_output,
                self.btn_display_finalmesh):
            button.clicked.connect(lambda checked=False, b=button: self._log("{} is pending v2 display/isolate migration.".format(b.text())))
        self.btn_preview_profile_refresh.clicked.connect(self._on_refresh_preview_profile_warnings)
        self.btn_preview_flipbook.clicked.connect(lambda: self._log("Flipbook builder migration pending."))

    def _make_list_group(self, title):
        group = QtWidgets.QGroupBox(title)
        layout = QtWidgets.QVBoxLayout(group)
        list_widget = QtWidgets.QListWidget()
        list_widget.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        layout.addWidget(list_widget)
        group.list_widget = list_widget
        return group

    def _on_browse_abc(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select Alembic", "", "Alembic (*.abc);;All Files (*.*)"
        )
        if path:
            self.abc_path_edit.setText(path)

    def _current_node_config(self):
        cfg = {"abc_groups": {}}
        role = self.role_edit.text().strip()
        if role:
            cfg["abc_groups"].update({
                "collision": {
                    "alembic": "/obj/{}/alembic40".format(role),
                    "object_path_parm": "objectPath",
                },
                "cloth": {
                    "alembic": "/obj/{}/alembic42".format(role),
                    "object_path_parm": "objectPath",
                },
                "output": {
                    "alembic": "/obj/{}/alembic41".format(role),
                    "object_path_parm": "objectPath",
                },
            })
            if not self.finalmesh_only_blast_edit.text().strip():
                self.finalmesh_only_blast_edit.setText("/obj/{}/blast_finalmesh_only".format(role))
        finalmesh_node = "/obj/{}/finalmesh".format(role) if role else ""
        if finalmesh_node:
            cfg["abc_groups"]["finalmesh"] = {
                "alembic": finalmesh_node,
                "object_path_parm": "objectPath",
            }
        self.node_config = cfg
        return cfg

    def _on_parse_abc(self):
        raw_path = self.abc_path_edit.text().strip()
        snapshot = read_alembic_source(raw_path)
        if snapshot.error:
            self._set_abc_status(snapshot.error)
            self._log(snapshot.error)
            return
        if self.auto_classify_chk.isChecked():
            self.state = classify_objects(snapshot.objects, {})
            self.state.abc_path = snapshot.raw_path
            self.service = AssignmentService(self.state)
        else:
            self.service.set_all_objects(snapshot.objects)
            self.state.abc_path = snapshot.raw_path
        self._refresh_lists()
        message = (
            "Parsed {} ABC object(s). Raw path preserved: {}".format(
                len(snapshot.objects),
                snapshot.raw_path,
            )
        )
        self._set_abc_status(message)
        self._log(message)

    def _add_selected_to_group(self, group_name):
        selected = self._selected_values(self.parsed_list.list_widget)
        if not selected:
            self._log("Select Parsed ABC item(s) first.")
            return
        self.service.add_to_group(group_name, selected)
        self._refresh_lists()
        self._log(
            "Added {} item(s) to {}. Scene was not modified.".format(
                len(selected),
                group_name,
            )
        )

    def _remove_selected_from_group(self, group_name):
        widget = {
            "collision": self.collision_list.list_widget,
            "cloth": self.cloth_list.list_widget,
            "output": self.output_list.list_widget,
            "finalmesh": self.finalmesh_list.list_widget,
        }.get(group_name)
        selected = self._selected_values(widget) if widget is not None else []
        if not selected:
            self._log("Select {} item(s) first.".format(group_name))
            return
        self.service.remove_from_group(group_name, selected)
        self._refresh_lists()
        self._log("Removed {} item(s) from {}. Scene was not modified.".format(len(selected), group_name))

    def _on_add_or_set_part(self):
        part_name = self.part_name_edit.text().strip()
        if not part_name:
            self._log("Set a part name first.")
            return
        self.service.ensure_part(part_name)
        self.state.active_part = part_name
        self._refresh_lists()
        self._log("Active part: {}. Scene was not modified.".format(part_name))

    def _on_add_selected_cloth_to_part(self):
        part_name = self.part_name_edit.text().strip() or self.state.active_part
        if not part_name:
            self._log("Set a part name first.")
            return
        selected = self._selected_values(self.cloth_list.list_widget)
        if not selected:
            self._log("Select Cloth item(s) first.")
            return
        self.service.add_to_part(part_name, selected)
        self.state.active_part = part_name
        self._refresh_lists()
        self._log("Added {} cloth item(s) to part {}. Scene was not modified.".format(len(selected), part_name))

    def _on_preview_all_warp_matches(self):
        from ..core_v2.warp_plan import plan_warp_for_all_parts
        plans = plan_warp_for_all_parts(
            self.state.cloth_parts,
            self.state.output_objects,
            match_mode=self.output_match_mode_combo.currentData(),
        )
        rows = []
        for plan in plans:
            if plan.pairs:
                for pair in plan.pairs:
                    rows.append("{}: {} -> {}".format(
                        plan.part_name,
                        pair.get("part", ""),
                        pair.get("output", ""),
                    ))
            else:
                rows.append("{}: {}".format(plan.part_name, plan.status))
        self._set_list_items(self.matched_output_list.list_widget, rows)
        self._log("Previewed VLP Warp matches for {} part(s). Scene was not modified.".format(len(plans)))

    def _refresh_lists(self):
        self._set_list_items(self.parsed_list.list_widget, self.state.all_objects)
        self._set_list_items(self.collision_list.list_widget, self.state.collision_objects)
        self._set_list_items(self.cloth_list.list_widget, self.state.cloth_objects)
        self._set_list_items(self.output_list.list_widget, self.state.output_objects)
        self._set_list_items(self.finalmesh_list.list_widget, self.state.finalmesh_objects)
        part_values = self.state.cloth_parts.get(self.state.active_part, []) if self.state.active_part else []
        self._set_list_items(self.selected_part_list.list_widget, part_values)

    def _on_sync_assignment_nodes(self):
        cfg = self._current_node_config()
        result = sync_assignment_groups(cfg, self.state, include_finalmesh=True)
        self._log_writer_result("Synced assignment marker nodes", result)

    def _on_apply_finalmesh_only_to_blast(self):
        self._current_node_config()
        node_path = self.finalmesh_only_blast_edit.text().strip()
        values = self.service.finalmesh_only()
        result = set_blast_group_paths(node_path, values)
        if result.get("ok"):
            self._log(
                "Applied FinalMesh-Output to Blast: {} item(s), {}.group = {}".format(
                    len(values),
                    node_path,
                    result.get("expression", ""),
                )
            )
            return
        self._log("Apply FinalMesh Only failed: {}".format(result.get("error", "")))

    def _log_writer_result(self, title, result):
        ok_count = sum(1 for item in (result or {}).values() if item.get("ok"))
        errors = [
            "{}: {}".format(group_name, item.get("error", ""))
            for group_name, item in (result or {}).items()
            if not item.get("ok")
        ]
        if errors:
            self._log("{} with {} success(es), {} error(s): {}".format(
                title,
                ok_count,
                len(errors),
                "; ".join(errors),
            ))
            return
        self._log("{}: {} group(s) updated. No nodes were created.".format(title, ok_count))

    def _current_preview_profile(self):
        profile = default_maya_match_profile()
        profile.camera["camera_path"] = self.preview_camera_edit.text().strip()
        profile.camera["resolution_x"] = self.preview_res_x_spin.value()
        profile.camera["resolution_y"] = self.preview_res_y_spin.value()
        profile.capture["frame_start"] = self.preview_frame_start_spin.value()
        profile.capture["frame_end"] = self.preview_frame_end_spin.value()
        profile.capture["file_pattern"] = self.preview_output_edit.text().strip()
        profile.color["ocio_config"] = self.preview_ocio_edit.text().strip()
        profile.color["view_transform"] = self.preview_view_transform_edit.text().strip()
        profile.display["shadows"] = self.preview_shadows_chk.isChecked()
        profile.display["ambient_occlusion"] = self.preview_ao_chk.isChecked()
        profile.display["anti_alias"] = self.preview_aa_chk.isChecked()
        self.preview_profile = profile
        return profile

    def _on_refresh_preview_profile_warnings(self):
        warnings = profile_warnings(self._current_preview_profile())
        if warnings:
            message = "Preview profile warnings: {}".format("; ".join(warnings))
        else:
            message = "Preview profile looks complete. Scene was not modified."
        self.preview_status_label.setText(message)
        self._log(message)

    def _selected_values(self, list_widget):
        return [item.data(QtCore.Qt.UserRole) for item in list_widget.selectedItems()]

    def _list_values(self, list_widget):
        return [
            list_widget.item(index).data(QtCore.Qt.UserRole)
            for index in range(list_widget.count())
        ]

    def _set_list_items(self, list_widget, values):
        selected = set(self._selected_values(list_widget))
        list_widget.blockSignals(True)
        list_widget.clear()
        for value in values or []:
            item = QtWidgets.QListWidgetItem(value)
            item.setData(QtCore.Qt.UserRole, value)
            list_widget.addItem(item)
            if value in selected:
                item.setSelected(True)
        list_widget.blockSignals(False)

    def _apply_assignment_pane_preset(self, preset):
        visible = {
            "classify": {"parsed", "collision", "cloth", "actions", "output", "finalmesh"},
            "parts": {"parsed", "cloth", "actions", "selected"},
            "match": {"selected", "matched", "output", "finalmesh", "actions"},
            "all": set(self.assignment_pane_order),
        }.get(preset, set(self.assignment_pane_order))
        for key, pane in self.assignment_panes.items():
            pane.set_collapsed(key not in visible)
        sizes = []
        for key in self.assignment_pane_order:
            if key not in visible:
                sizes.append(28)
            elif key == "actions":
                sizes.append(260)
            elif key == "selected":
                sizes.append(230)
            else:
                sizes.append(240)
        self.classification_splitter.setSizes(sizes)

    def _set_abc_status(self, text):
        self.abc_status_label.setText(text)

    def _log(self, text):
        if not hasattr(self, "log_edit"):
            return
        self.log_edit.append(str(text))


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
    _TOOL_WINDOW = V2AssignmentPanel(parent=parent)
    _center_on_parent(_TOOL_WINDOW, parent)
    _TOOL_WINDOW.show()
    _TOOL_WINDOW.raise_()
    _TOOL_WINDOW.activateWindow()
    return _TOOL_WINDOW


def _center_on_parent(window, parent):
    if window is None or parent is None:
        return
    try:
        parent_geo = parent.frameGeometry()
        window_geo = window.frameGeometry()
        center = parent_geo.center()
        window_geo.moveCenter(center)
        window.move(window_geo.topLeft())
    except Exception:
        pass
