# -*- coding: utf-8 -*-
"""Safe Qt renderer for selected Houdini node parameters."""
from PySide2 import QtCore, QtWidgets

try:
    import hou
except Exception:
    hou = None


class HoudiniParmEditor(QtWidgets.QScrollArea):
    """Render hou.ParmTemplate metadata without embedding hou.qt.ParmDialog."""

    def __init__(self, groups=None, parent=None):
        super(HoudiniParmEditor, self).__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._groups = groups or []
        self._node = None
        self._nodes = []
        self._bindings = []

        self._content = QtWidgets.QWidget()
        self._layout = QtWidgets.QVBoxLayout(self._content)
        self._layout.setContentsMargins(4, 4, 4, 4)
        self._layout.setSpacing(6)
        self._placeholder = QtWidgets.QLabel(
            "Select a configured Cloth Part to edit its Vellum parameters."
        )
        self._placeholder.setAlignment(QtCore.Qt.AlignCenter)
        self._layout.addWidget(self._placeholder)
        self._layout.addStretch()
        self.setWidget(self._content)

        # Do not poll Houdini parameters from a Qt timer.  A multi-part editor
        # can otherwise evaluate dozens of parms twice per second while the
        # artist is navigating or cooking a scene.  The owner refreshes this
        # editor when the selected nodes change, and exposes an explicit
        # refresh action for values edited outside this panel.

    def set_node(self, node):
        node = self._validated_node(node)
        current = self._validated_node(self._node)
        if node == current and not self._nodes:
            self._node = current
            return
        self._node = node
        self._nodes = []
        self._rebuild()

    def set_nodes(self, node_items):
        items = []
        for label, node in node_items or []:
            node = self._validated_node(node)
            if node is not None:
                items.append((label, node))
        current_paths = [(label, node.path()) for label, node in self._nodes]
        next_paths = [(label, node.path()) for label, node in items]
        if current_paths == next_paths:
            return
        self._nodes = items
        self._node = items[0][1] if items else None
        self._rebuild()

    def node(self):
        return self._node

    def stop(self):
        """Compatibility hook for the panel close event; no timer is owned."""
        return None

    def refresh_values(self):
        for binding in self._bindings:
            try:
                node = self._validated_node(binding.get("node"))
                if node is None:
                    continue
                parm = node.parm(binding["name"])
                if parm is None:
                    continue
                widget = binding["widget"]
                widget.blockSignals(True)
                self._set_widget_value(widget, binding["kind"], parm)
                widget.setEnabled(not parm.isDisabled())
                widget.blockSignals(False)
            except Exception:
                try:
                    binding["widget"].blockSignals(False)
                except Exception:
                    pass

    def _rebuild(self):
        self._bindings = []
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        node_items = self._validated_node_items()
        if not node_items or hou is None:
            self._placeholder = QtWidgets.QLabel(
                "Select a configured Cloth Part to edit its Vellum parameters."
            )
            self._placeholder.setAlignment(QtCore.Qt.AlignCenter)
            self._layout.addWidget(self._placeholder)
            self._layout.addStretch()
            return

        columns = QtWidgets.QWidget()
        columns_layout = QtWidgets.QHBoxLayout(columns)
        columns_layout.setContentsMargins(0, 0, 0, 0)
        columns_layout.setSpacing(8)
        for label, node in node_items:
            columns_layout.addWidget(self._build_node_column(label, node))
        columns_layout.addStretch()
        self._layout.addWidget(columns, 0, QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
        self._layout.addStretch()
        self.refresh_values()

    def _build_node_column(self, label, node):
        column = QtWidgets.QGroupBox(label or node.name())
        column.setMaximumWidth(360)
        column_layout = QtWidgets.QVBoxLayout(column)
        column_layout.setContentsMargins(6, 6, 6, 6)
        column_layout.setSpacing(6)
        for group_data in self._groups:
            group_box = QtWidgets.QGroupBox(group_data.get("label", "Parameters"))
            form = QtWidgets.QFormLayout(group_box)
            form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldsStayAtSizeHint)
            form.setFormAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
            form.setLabelAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            form.setHorizontalSpacing(10)
            form.setVerticalSpacing(4)
            added = 0
            for parm_name in group_data.get("parms", []):
                try:
                    parm = node.parm(parm_name)
                except Exception:
                    continue
                if parm is None:
                    continue
                row = self._create_row(parm)
                if row is None:
                    continue
                form.addRow(parm.parmTemplate().label(), row)
                added += 1
            if added:
                column_layout.addWidget(group_box, 0, QtCore.Qt.AlignTop)
            else:
                group_box.deleteLater()
        column_layout.addStretch()
        return column

    def _validated_node(self, node):
        if node is None:
            return None
        try:
            node.path()
            return node
        except Exception:
            return None

    def _validated_node_items(self):
        if self._nodes:
            result = []
            for label, node in self._nodes:
                node = self._validated_node(node)
                if node is not None:
                    result.append((label, node))
            self._nodes = result
            return result
        self._node = self._validated_node(self._node)
        return [("", self._node)] if self._node is not None else []

    def _create_row(self, parm):
        template = parm.parmTemplate()
        widget = None
        kind = ""

        if isinstance(template, hou.MenuParmTemplate):
            widget = QtWidgets.QComboBox()
            for token, label in zip(template.menuItems(), template.menuLabels()):
                widget.addItem(label, token)
            widget.currentIndexChanged.connect(
                lambda index, node=parm.node(), name=parm.name(), target=widget: self._set_menu(node, name, target, index)
            )
            kind = "menu"
        elif isinstance(template, hou.ToggleParmTemplate):
            widget = QtWidgets.QCheckBox()
            widget.toggled.connect(
                lambda checked, node=parm.node(), name=parm.name(): self._set_parm(node, name, int(checked))
            )
            kind = "toggle"
        elif isinstance(template, hou.IntParmTemplate):
            widget = QtWidgets.QSpinBox()
            widget.setRange(-1000000000, 1000000000)
            self._apply_numeric_range(widget, template)
            widget.valueChanged.connect(
                lambda value, node=parm.node(), name=parm.name(): self._set_parm(node, name, value)
            )
            kind = "int"
        elif isinstance(template, hou.FloatParmTemplate):
            widget = QtWidgets.QDoubleSpinBox()
            widget.setDecimals(6)
            widget.setRange(-1000000000.0, 1000000000.0)
            self._apply_numeric_range(widget, template)
            widget.valueChanged.connect(
                lambda value, node=parm.node(), name=parm.name(): self._set_parm(node, name, value)
            )
            kind = "float"
        elif isinstance(template, hou.StringParmTemplate):
            widget = QtWidgets.QLineEdit()
            widget.editingFinished.connect(
                lambda node=parm.node(), name=parm.name(), target=widget: self._set_parm(node, name, target.text())
            )
            kind = "string"
        else:
            return None

        row = QtWidgets.QWidget()
        row_layout = QtWidgets.QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(4)
        self._apply_compact_widget_size(widget, kind)
        row_layout.addWidget(widget, 0)
        reset = QtWidgets.QToolButton()
        reset.setText("↺")
        reset.setToolTip("Revert to Houdini default")
        reset.clicked.connect(lambda checked=False, node=parm.node(), name=parm.name(): self._reset_parm(node, name))
        row_layout.addWidget(reset)
        row_layout.addStretch()
        self._bindings.append({"node": parm.node(), "name": parm.name(), "widget": widget, "kind": kind})
        return row

    def _apply_compact_widget_size(self, widget, kind):
        if kind == "toggle":
            return
        if kind == "menu":
            widget.setMinimumWidth(150)
            widget.setMaximumWidth(220)
        elif kind in ("int", "float"):
            widget.setMinimumWidth(110)
            widget.setMaximumWidth(150)
        elif kind == "string":
            widget.setMinimumWidth(180)
            widget.setMaximumWidth(320)

    def _apply_numeric_range(self, widget, template):
        try:
            minimum = template.minValue()
            maximum = template.maxValue()
            if template.minIsStrict():
                widget.setMinimum(minimum)
            if template.maxIsStrict():
                widget.setMaximum(maximum)
        except Exception:
            pass

    def _set_widget_value(self, widget, kind, parm):
        if kind == "menu":
            token = parm.evalAsString()
            index = widget.findData(token)
            if index < 0:
                try:
                    index = int(parm.eval())
                except Exception:
                    index = -1
            if index >= 0:
                widget.setCurrentIndex(index)
        elif kind == "toggle":
            widget.setChecked(bool(parm.eval()))
        elif kind == "int":
            widget.setValue(int(parm.eval()))
        elif kind == "float":
            widget.setValue(float(parm.eval()))
        elif kind == "string":
            if not widget.hasFocus():
                widget.setText(parm.evalAsString())

    def _set_menu(self, node, parm_name, widget, index):
        if index >= 0:
            self._set_parm(node, parm_name, widget.itemData(index))

    def _set_parm(self, node, parm_name, value):
        node = self._validated_node(node)
        if node is None:
            return
        try:
            parm = node.parm(parm_name)
            if parm is not None:
                parm.set(value)
        except Exception:
            pass

    def _reset_parm(self, node, parm_name):
        node = self._validated_node(node)
        if node is None:
            return
        try:
            parm = node.parm(parm_name)
            if parm is not None:
                parm.revertToDefaults()
                self.refresh_values()
        except Exception:
            pass
