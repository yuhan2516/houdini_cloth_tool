# Houdini Cloth Tool Development Status

This file is the handoff checkpoint for long Codex sessions.

## Current Phase

MVP phase 1: project skeleton, ABC parsing/classification, and PySide2 panel layout.

## Completed

- Created an isolated `houdini_cloth_tool` package so it does not mix with the existing Maya blendshape tool.
- Added default config files for cloth part rules, Vellum parameters, presets, and node paths.
- Added core data model, ABC parser, classifier, Houdini node manager, Vellum parameter manager, and preset manager.
- Added first PySide2 panel layout with ABC loading, collision/cloth/output lists, cloth part assignment, Vellum parameter controls, preset controls, wedge controls, preview list, and log output.
- Updated the Vellum parameter UI to use a Houdini-style grouped parameter layout: Base, Stretch / Compression, and Bend.
- Added multiplier combo boxes beside each parameter value and integrated parameter version generation into the cloth parameter group.
- Replaced the separate manual multiplier text field with multiplier combo presets such as x0.5/x1/x2.
- Added a clickable clothing schematic selector between the ABC classification area and the parameter editor.
- Split cloth parameter adjustment multipliers from version/wedge multipliers.
- Added a per-parameter Version checkbox so wedge multipliers only affect enabled rows.
- Started ABC parsing/classification workflow: manual ABC load, Houdini Alembic hierarchy parsing, object path picker dialog, and classification sync to configured nodes.
- Expanded `node_paths.json` for fixed collision/cloth/output Alembic nodes and per-part blast / primitive group / constraint group nodes.
- Added a node configuration dialog with Houdini node picking, parameter-name editing, JSON persistence, and immediate validation.
- Added `houdini_test_ui.py` as a Houdini Source Editor / Shelf launcher with module hot reload and detailed error reporting.
- Fixed direct ABC hierarchy parsing for Houdini 20.5 by using `_alembic_hom_extensions.alembicGetSceneHierarchy` with a `hou` fallback.
- Changed ABC loading to leave assignment groups empty by default, with optional keyword auto-classification.
- Replaced the Parsed ABC flat list and fallback object picker with hierarchical trees; group picking now prefers Houdini's native `selectFromTree` dialog.
- Matched Houdini's Alembic chooser more closely by removing the synthetic `ABC/unknown` archive root, filtering FaceSet/material entries, fixing the native tree-picker API arguments, and disabling alternating row colors.
- Hid Alembic geometry shape children while keeping their selectable transform parents.
- Added per-list removal controls for Collision, Output, and the active Cloth Part.
- Added manual and one-second change-detected reverse synchronization from configured Houdini nodes into the assignment lists.
- Added mutually exclusive checked styling to show the active Cloth Part button.
- Added Houdini Scene Viewer primitive picking for Collision, Output, and the active Cloth Part, mapping selected Shape paths back to visible parent model paths.
- Reorganized the UI into three workflow tabs: ABC/Assignment, Cloth Parameters, and Versions/Preview.
- Added resizable horizontal/vertical splitters, a compact two-row ABC toolbar, and a smaller adaptive minimum window size.
- Moved all per-parameter version enable/multiplier controls to the Versions tab.
- Rebuilt the cloth parameter editor around Houdini's native mantissa-plus-base-10-exponent model for Stretch, Compression, and Bend stiffness.
- Corrected Houdini 20.5 parameter mappings (`density`, `compressstiffness`, `stretchdampingratio`) and added exponent mappings.
- Added automatic Houdini-to-tool polling plus tool-to-Houdini apply support for both parameter Values and exponent multiplier menus.
- Replaced the hand-authored Cloth Parameters page with Houdini's embedded native `hou.qt.ParmDialog`, bound directly to the active Vellum node.
- Added mapped Thickness/Mass calculation modes, separate Stretch/Bend damping ratios, Normal/Tangent Drag, and an exact Houdini 20.5 default preset.
- Hardened native `hou.qt.ParmDialog` lifecycle after a tab-switch crash: lazy creation now requires a valid node, `setNode(None)` was removed, timers stop on close, and pending Qt deletion is processed before hot reload.
- Disabled embedded `hou.qt.ParmDialog` after confirming node assignment still caused a native Houdini crash; the Parameters tab now opens Houdini's managed Floating Parameter Editor for the active node instead.
- Added a safe embedded dynamic parameter renderer driven by `hou.ParmTemplate` metadata and JSON group routing, with native labels, menus, strict ranges, reset-to-default controls, disabled-state updates, and two-way node synchronization.
- Added embedded Mass/Thickness calculation, Stretch, Compression, Bend, and Drag groups; the floating native editor remains available as an optional full-node view.
- Kept the new code Python 2/3 friendly where practical because some Houdini installs still use older Python runtimes.

## Verification

- Houdini 20.5 `hython` AST syntax checks pass for the core parser, node manager, main panel, and test launcher.
- A synthetic Alembic hierarchy test confirms Shape and FaceSet nodes are filtered while transform paths remain.
- All configured Value and exponent parameter names were verified against a live Houdini 20.5 `vellumconstraints` node; none are missing.
- Native mappings and every value in the `houdini_default` preset were compared with a newly created Houdini 20.5 `vellumconstraints` node; no mismatches were found.
- Every parameter routed to the dynamic embedded editor was verified against a live Houdini 20.5 node, including default and disabled-state APIs.

## Next Steps

1. Test the panel inside Houdini Python.
2. Fill `config/node_paths.json` with the real fixed Houdini node paths and verify each configured parameter name.
3. Verify actual Houdini Vellum parameter names against the target node network.
4. Add Wedge/TOPs implementation after the base parameter workflow works.

## Resume Prompt

If work is interrupted, continue from this file and inspect:

- `houdini_cloth_tool/ui/main_panel.py`
- `houdini_cloth_tool/core/abc_parser.py`
- `houdini_cloth_tool/core/node_manager.py`
- `houdini_cloth_tool/config/node_paths.json`



