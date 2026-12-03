# -*- coding: utf-8 -*-
r"""Development launcher for the independent Houdini Cloth Tool v2 UI.

Run this file from Houdini's Python Source Editor, or use this in a shelf tool:

    exec(compile(open(r"C:\Users\dell\Documents\houdini20.5\scripts\houdini_cloth_tool\houdini_v2_test_ui.py", "rb").read(), "houdini_v2_test_ui.py", "exec"))
"""
from __future__ import print_function

import importlib
import os
import sys
import traceback

import hou
from PySide2 import QtWidgets


PACKAGE_NAME = "houdini_cloth_tool"
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(PACKAGE_DIR)


def _reload_v2_modules():
    old_panel = sys.modules.get("{}.ui_v2.panel".format(PACKAGE_NAME))
    old_window = getattr(old_panel, "_TOOL_WINDOW", None)
    if old_window is not None:
        try:
            old_window.close()
            old_window.deleteLater()
            QtWidgets.QApplication.processEvents()
        except RuntimeError:
            pass

    module_order = (
        "core_v2.path_resolver",
        "core_v2.abc_source",
        "core_v2.finalmesh_diff",
        "core_v2.assignment_model",
        "core_v2.flow_builder",
        "core_v2.finalmesh_builder",
        "core_v2.warp_plan",
        "ui_v2.panel",
    )
    reloaded = []
    for suffix in module_order:
        module_name = "{}.{}".format(PACKAGE_NAME, suffix)
        module = sys.modules.get(module_name)
        if module is not None:
            importlib.reload(module)
            reloaded.append(module_name)
    return reloaded


def show_test_ui():
    if SCRIPTS_DIR not in sys.path:
        sys.path.insert(0, SCRIPTS_DIR)

    _reload_v2_modules()
    panel = importlib.import_module("{}.ui_v2.panel".format(PACKAGE_NAME))
    window = panel.show()
    print("Houdini Cloth Tool v2 opened from: {}".format(PACKAGE_DIR))
    return window


try:
    TEST_WINDOW = show_test_ui()
except Exception:
    error_text = traceback.format_exc()
    print(error_text)
    hou.ui.displayMessage(
        "Houdini Cloth Tool v2 failed to open.",
        details=error_text,
        severity=hou.severityType.Error,
        title="Cloth Tool v2 UI Test",
    )
    raise

