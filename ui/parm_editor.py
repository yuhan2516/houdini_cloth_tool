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
        self._bindings = []

        self._content = QtWidgets.QWidget()
        self._layout = QtWidgets.QVBoxLayout(self._content)
        self._layout.setContentsMargins(4, 4, 4, 4)
        self._placeholder = QtWidgets.QLabel(
            "Select a configured Cloth Part to edit its Vellum parameters."
        )
        self._placeholder.setAlignment(QtCore.Qt.AlignCenter)
        self._layout.addWidget(self._placeholder)
        self._layout.addStretch()
        self.setWidget(self._content)

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.refresh_values)
        self._timer.start()

    def set_node(self, node):
        if node == self._node:
            return
        self._node = node
        self._rebuild()

    def node(self):
        return self._node

    def stop(self):
        self._timer.stop()

    def refresh_values(self):
        if self._node is None:
            return
        for binding in self._bindings:
            try:
                parm = self._node.parm(binding["name"])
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

        if self._node is None or hou is None:
            self._placeholder = QtWidgets.QLabel(
                "Select a configured Cloth Part to edit its Vellum parameters."
            )
            self._placeholder.setAlignment(QtCore.Qt.AlignCenter)
            self._layout.addWidget(self._placeholder)
            self._layout.addStretch()
            return

        for group_data in self._groups:
            group_box = QtWidgets.QGroupBox(group_data.get("label", "Parameters"))
            form = QtWidgets.QFormLayout(group_box)
            form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
            added = 0
            for parm_name in group_data.get("parms", []):
                parm = self._node.parm(parm_name)
                if parm is None:
                    continue
                row = self._create_row(parm)
                if row is None:
                    continue
                form.addRow(parm.parmTemplate().label(), row)
                added += 1
            if added:
                self._layout.addWidget(group_box)
            else:
                group_box.deleteLater()
        self._layout.addStretch()
        self.refresh_values()

    def _create_row(self, parm):
        template = parm.parmTemplate()
        widget = None
        kind = ""

        if isinstance(template, hou.MenuParmTemplate):
            widget = QtWidgets.QComboBox()
            for token, label in zip(template.menuItems(), template.menuLabels()):
                widget.addItem(label, token)
            widget.currentIndexChanged.connect(
                lambda index, name=parm.name(), target=widget: self._set_menu(name, target, index)
            )
            kind = "menu"
        elif isinstance(template, hou.ToggleParmTemplate):
            widget = QtWidgets.QCheckBox()
            widget.toggled.connect(
                lambda checked, name=parm.name(): self._set_parm(name, int(checked))
            )
            kind = "toggle"
        elif isinstance(template, hou.IntParmTemplate):
            widget = QtWidgets.QSpinBox()
            widget.setRange(-1000000000, 1000000000)
            self._apply_numeric_range(widget, template)
            widget.valueChanged.connect(
                lambda value, name=parm.name(): self._set_parm(name, value)
            )
            kind = "int"
        elif isinstance(template, hou.FloatParmTemplate):
            widget = QtWidgets.QDoubleSpinBox()
            widget.setDecimals(6)
            widget.setRange(-1000000000.0, 1000000000.0)
            self._apply_numeric_range(widget, template)
            widget.valueChanged.connect(
                lambda value, name=parm.name(): self._set_parm(name, value)
            )
            kind = "float"
        elif isinstance(template, hou.StringParmTemplate):
            widget = QtWidgets.QLineEdit()
            widget.editingFinished.connect(
                lambda name=parm.name(), target=widget: self._set_parm(name, target.text())
            )
            kind = "string"
        else:
            return None

        row = QtWidgets.QWidget()
        row_layout = QtWidgets.QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(widget, 1)
        reset = QtWidgets.QToolButton()
        reset.setText("↺")
        reset.setToolTip("Revert to Houdini default")
        reset.clicked.connect(lambda checked=False, name=parm.name(): self._reset_parm(name))
        row_layout.addWidget(reset)
        self._bindings.append({"name": parm.name(), "widget": widget, "kind": kind})
        return row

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

    def _set_menu(self, parm_name, widget, index):
        if index >= 0:
            self._set_parm(parm_name, widget.itemData(index))

    def _set_parm(self, parm_name, value):
        if self._node is None:
            return
        try:
            parm = self._node.parm(parm_name)
            if parm is not None:
                parm.set(value)
        except Exception:
            pass

    def _reset_parm(self, parm_name):
        if self._node is None:
            return
        try:
            parm = self._node.parm(parm_name)
            if parm is not None:
                parm.revertToDefaults()
                self.refresh_values()
        except Exception:
            pass

