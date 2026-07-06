# -*- coding: utf-8 -*-
r"""Development launcher for the Houdini Cloth Tool UI.

Run this file from Houdini's Python Source Editor, or use this in a shelf tool:

    exec(compile(open(r"C:\Users\dell\Documents\houdini20.5\scripts\houdini_cloth_tool\houdini_test_ui.py", "rb").read(), "houdini_test_ui.py", "exec"))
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


def _reload_tool_modules():
    """Reload package modules so UI edits appear without restarting Houdini."""
    old_panel = sys.modules.get("{}.ui.main_panel".format(PACKAGE_NAME))
    old_window = getattr(old_panel, "_TOOL_WINDOW", None)
    if old_window is not None:
        try:
            old_window.close()
            old_window.deleteLater()
            QtWidgets.QApplication.processEvents()
        except RuntimeError:
            pass

    module_order = (
        "core.config",
        "core.cloth_data",
        "core.abc_parser",
        "core.node_manager",
        "core.preset_manager",
        "core.vellum_param_manager",
        "core.wedge_manager",
        "ui.parm_editor",
        "ui.main_panel",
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

    _reload_tool_modules()
    main_panel = importlib.import_module("{}.ui.main_panel".format(PACKAGE_NAME))
    window = main_panel.show()
    print("Houdini Cloth Tool opened from: {}".format(PACKAGE_DIR))
    return window


try:
    TEST_WINDOW = show_test_ui()
except Exception:
    error_text = traceback.format_exc()
    print(error_text)
    hou.ui.displayMessage(
        "Houdini Cloth Tool failed to open.",
        details=error_text,
        severity=hou.severityType.Error,
        title="Cloth Tool UI Test",
    )
    raise
