# Houdini Cloth Tool 工程结构说明

本文档从维护者视角梳理当前工程的模块边界、主要调用链、类和函数职责。目标不是替代源码，而是让后续继续微调工具时，能快速判断“该改哪里、改动会影响什么”。

## 1. 总体定位

这是一个运行在 Houdini Python 环境中的布料制作辅助工具，核心目标是把新镜头/新角色的 Alembic 解析、cloth part 分组、节点链路生成、Vellum 参数调节、PDG/TOP 批量版本 cook、预览序列管理整合到一个 PySide 面板中。

当前工程大致分为三层：

| 层级 | 主要文件 | 职责 |
| --- | --- | --- |
| UI 编排层 | `ui/main_panel.py`, `ui/parm_editor.py` | 构建 Qt 面板、响应按钮/列表/图形选择、把用户操作转换为数据或节点命令 |
| 业务数据层 | `core/cloth_data.py`, `core/output_matcher.py`, `core/wedge_manager.py`, `core/vellum_param_manager.py`, `core/preset_manager.py` | 保存 UI 状态、输出匹配、版本组合、Vellum 参数读写、预设管理 |
| Houdini 适配层 | `core/node_manager.py`, `core/abc_parser.py`, `core/config.py` | 读写 Houdini 节点、创建 SOP/TOP 链路、解析 ABC 层级、读写 JSON 配置 |

## 2. 目录结构

```text
houdini_cloth_tool/
├─ houdini_test_ui.py              # Houdini 工具架/测试入口
├─ CODE_STRUCTURE.md               # 本说明文档
├─ DEVELOPMENT_STATUS.md           # 阶段开发记录
├─ config/
│  ├─ node_paths.json              # 固定节点路径、part 节点路径、solver input 等配置
│  ├─ cloth_part_rules.json        # ABC 分类规则、输出匹配规则、默认 cloth parts
│  ├─ cloth_graphic_layout.json    # cloth graphic selector 图元布局
│  ├─ vellum_params.json           # UI 暴露的 Vellum 参数映射
│  └─ vellum_presets.json          # 参数预设
├─ core/
│  ├─ abc_parser.py                # Alembic 层级和 Houdini geometry path 解析
│  ├─ cloth_data.py                # 面板内存数据模型
│  ├─ config.py                    # JSON 配置读写
│  ├─ node_manager.py              # Houdini 节点创建、同步、TOP cook 配置
│  ├─ output_matcher.py            # selected part 与 output 的规则匹配
│  ├─ preset_manager.py            # Vellum 参数预设
│  ├─ vellum_param_manager.py      # Vellum 节点参数读写
│  └─ wedge_manager.py             # 根据倍率生成版本参数组合
├─ ui/
│  ├─ main_panel.py                # 主面板与大部分交互逻辑
│  └─ parm_editor.py               # Houdini 参数的紧凑 Qt 编辑器
└─ tests/
   ├─ test_cloth_data.py
   ├─ test_node_manager_top.py
   └─ test_wedge_manager.py
```

## 3. 核心流程

### 3.1 ABC 解析和分类

1. `HoudiniClothToolPanel._on_load_abc()` 读取 UI 输入路径或场景中配置的 Alembic 路径。
2. `abc_parser.parse_abc_file()` 解析 Alembic 层级，返回标准化 object path。
3. 自动分类开启时，`abc_parser.classify_objects_by_name()` 根据 `cloth_part_rules.json` 分配 collision / cloth / output / cloth parts。
4. 自动分类关闭时，UI 优先尝试从 Houdini 节点 group 参数反向恢复已有分组。
5. `NodeManager.sync_classification_nodes()` 和 `NodeManager.sync_part_nodes()` 将分类结果写回 Houdini 节点。

### 3.2 Cloth part 节点链路

`NodeManager.ensure_part_flow_nodes(part_name)` 是主要入口。每个 part 会在 `cloth_parts_root` 所在 SOP 网络下生成或定位一套规范节点：

```text
blast_<part>
  -> null_<part>
  -> primitive_<part>
  -> point_<part>
  -> attribwrangle_<part>
  -> attribpaint_<part>
  -> filecache / retime / pointvelocity / vellumcloth / constraints / vellumpack
```

具体节点顺序由 `NodeManager.part_flow_specs()` 定义，参数固定配置由 `_configure_part_flow_parameters()` 处理。节点位置、命名、network box 由同一管理器统一维护。

### 3.3 Solver input 聚合

`NodeManager.ensure_solver_input_nodes()` 根据当前模式控制进入 solver 的 part：

| 模式 | 缓存名后缀 | 含义 |
| --- | --- | --- |
| `active_part` | `cloth_tool_<part>` | 只使用当前 active part |
| `selected_parts` | `cloth_tool_selected` | 使用 UI 选择的多个 part |
| `all_parts` | `cloth_tool_all` | 使用全部已有 part |

函数会维护 `merge_solver_input -> null_solver_input -> filecache_vellumin`。当前实现不强制连接 solver，方便用户保留手动控制空间。

### 3.4 输出匹配和 VLP Warp

1. `OutputMatcher` 根据 basename、后缀清理、正则规则、手动 override、排除列表生成匹配。
2. 自动匹配保持一对一，避免 relaxed match 抢占更强匹配。
3. 手动匹配支持一个 selected part 对多个 output。
4. `NodeManager.sync_pointdeform_nodes()` / `ensure_part_pointdeform()` 根据匹配结果创建 `vlp_warp` 节点链路。

### 3.5 Wedge 版本和 TOP cook

1. `WedgeManager.generate_versions()` 根据基础参数和倍率生成版本列表。
2. `NodeManager.configure_version_top_nodes()` 创建或更新 TOP 链路：

```text
cloth_tool_wedge
  -> cloth_tool_colfetch
  -> cloth_tool_clothoutfetch_<part...>
  -> cloth_tool_velluminfetch
  -> cloth_tool_ropfetch
  -> cloth_tool_previewfetch
```

3. Vellum 参数使用 PDG HScript 表达式读取 work item 属性；File Cache 路径也使用 PDG 属性表达式，并有普通 Houdini 评估 fallback。
4. `HoudiniClothToolPanel._on_cook_versions()` 会先检查已有 manifest/cache，能复用的版本跳过 cook。
5. `HoudiniClothToolPanel._poll_version_cook()` 在 TOP cook 结束后切回 `loadfromdisk` 并刷新预览。

### 3.6 预览和图形选择

- 预览数据由 manifest + 实际帧文件共同判断，避免只靠版本号误加载旧结果。
- 三格 tile 预览由同一个时间滑块控制。
- `ClothPartMapWidget` 负责 cloth graphic selector，可绑定 part、自定义图元、移动/缩放基础形状或使用截图图元。
- 截图生成通过当前 Houdini viewport，切换到对应 display null 作为 template 目标，并清理其他节点 template 标记以减少干扰。

## 4. 配置文件职责

| 文件 | 内容 | 使用时机 |
| --- | --- | --- |
| `node_paths.json` | 固定节点路径、part 生成节点路径、solver input 状态、TOP/缓存节点路径 | 启动工具、Configure Nodes、Build/Sync 节点后实时更新 |
| `cloth_part_rules.json` | 初始 cloth part 列表、ABC 分类关键词、output 匹配规则 | 初次分类、自动匹配、初始化默认 part |
| `cloth_graphic_layout.json` | 图形选择器图元位置、绑定 part、图片路径 | 启动工具、编辑/生成图元后保存 |
| `vellum_params.json` | UI 参数组、Houdini 参数名映射、指数映射 | 参数面板构建、wedge 参数写入 |
| `vellum_presets.json` | 用户保存的 Vellum 参数预设 | Apply/Save preset |

建议保持：`node_paths.json` 是“当前工具配置快照”，场景内 userData 是“随 HIP 文件保存的交互状态”。当两者冲突时，打开已有 HIP 时优先从场景恢复，初始化新文件时优先使用 JSON 模板。

## 5. 类和函数职责索引

### 5.1 `core/abc_parser.py`

| 名称 | 说明 |
| --- | --- |
| `parse_from_houdini_alembic_node` | 从 Houdini 节点 geometry 的 primitive 属性和 prim group 读取可选 object path。 |
| `parse_abc_file` | 从 ABC 文件读取对象层级；失败时用文件名作为保底路径。 |
| `classify_objects_by_name` | 按规则把 object path 分类到 collision、cloth、output、cloth_parts。 |
| `object_basename` | 返回标准化 path 的最后一级名称。 |
| `object_paths_to_group_expression` | 把 ABC path 转为 Houdini blast/group 可用的 basename group 表达式。 |
| `object_paths_to_object_path_expression` | 把 ABC path 转为 Alembic object path 参数使用的长路径表达式。 |
| `_parse_with_hou_alembic` | 调用 Houdini/Alembic HOM 接口读取层级。 |
| `_walk_hierarchy` | 递归展开 Alembic 层级数据结构。 |
| `_is_non_geometry_type` / `_is_shape_type` | 过滤 Houdini picker 不应暴露的节点类型。 |
| `_strip_archive_root` | 如果所有路径共享单个 archive root，则隐藏该根。 |
| `_join_abc_path` | 拼接标准 Alembic 路径。 |
| `_prim_string_attrib` | 从 primitive 上读取第一个可用字符串属性。 |
| `_normalize_object_path` | 统一路径斜杠和前导 `/`。 |
| `_path_to_group_token` | 将 object path 转为 group token。 |
| `_matches_any` / `_match_part` | 分类规则匹配辅助函数。 |

### 5.2 `core/cloth_data.py`

| 名称 | 说明 |
| --- | --- |
| `ClothAssetData` | UI 内存数据模型，保存 ABC 路径、分类列表、part 分配、output 匹配状态。 |
| `ensure_part` | 确保 part key 存在。 |
| `add_to_part` | 添加对象到 part，并从其他 part 移除，保证一个 cloth 元素只属于一个 part。 |
| `set_part_objects` | 用完整列表替换 part 对象，同样保持唯一分配。 |
| `remove_from_other_parts` | 从除目标 part 外的其他 part 删除指定对象。 |
| `dedupe_part_assignments` | 清理重复分配，可优先保留指定 part。 |
| `remove_from_part` | 从指定 part 删除对象。 |
| `rename_part` / `delete_part` | 修改或删除 part，同时维护 active_part。 |
| `set_output_match_override` | 写入手动 output 匹配，可是一对一或一对多。 |
| `remove_output_match_override` | 删除手动匹配。 |
| `add_output_match_exclusion` | 排除指定 part-output，并禁用该 part 自动匹配。 |
| `remove_output_match_exclusion` / `remove_output_match_exclusions_for_part` | 删除排除记录。 |
| `_remove_output_from_override` | 从手动 override 中移除一个 output。 |
| `disable_output_auto_match` / `enable_output_auto_match` | 控制某个 part 是否参与自动匹配。 |
| `_as_list` | 把单值或列表统一为列表。 |

### 5.3 `core/config.py`

| 名称 | 说明 |
| --- | --- |
| `config_path` | 返回 config 目录下文件的绝对路径。 |
| `load_json` | 安全读取 JSON，失败时返回默认值。 |
| `save_json` | 写入 JSON，保持缩进和 key 排序。 |

### 5.4 `core/output_matcher.py`

| 名称 | 说明 |
| --- | --- |
| `OutputMatcher` | 根据项目规则匹配 selected part 元素和 output 元素。 |
| `set_rules` | 更新匹配规则。 |
| `match_object` / `match_objects` | 返回匹配到的 output，一个或多个。 |
| `match_status` | 返回 UI 列表需要的匹配状态行。 |
| `match_pairs` | 核心匹配算法；手动 override 优先，自动匹配按全局得分一对一选择。 |
| `score_matches` | 返回候选得分，便于调试匹配规则。 |
| `normalized_disabled_parts` / `is_part_disabled` | 判断 part 是否关闭自动匹配。 |
| `normalized_override_outputs` | 兼容单 output 和多 output override。 |
| `normalized_cardinality` | 标准化一对一/一对多配置；当前自动匹配仍保持一对一。 |
| `normalized_exclusions` | 标准化排除记录。 |
| `basename_pair_score` | basename 主评分入口，依次 exact、regex、suffix、relaxed。 |
| `regex_pair_score` / `apply_regex_rule` | 应用项目自定义正则规则。 |
| `name_match_score` / `has_strong_name_overlap` | relaxed 模式下的保守名称相似度。 |
| `exact_key` / `suffix_key` / `match_parts` | 名称 token 标准化。 |
| `normalized_match_mode` | 标准化匹配模式别名。 |
| `leaf_only_paths` | 移除父子重复 path，只保留叶子元素。 |
| `_merged_rules` | 合并默认规则和项目规则。 |

### 5.5 `core/wedge_manager.py`

| 名称 | 说明 |
| --- | --- |
| `WedgeManager` | 根据 base parameters 和 multipliers 生成版本组合。 |
| `generate_versions` | 计算笛卡尔积版本，输出 index/name/params/multipliers，并限制最大版本数。 |

### 5.6 `core/vellum_param_manager.py`

| 名称 | 说明 |
| --- | --- |
| `VellumParamManager` | 通过 `NodeManager` 定位 Vellum 节点并读写参数。 |
| `get_params` / `set_params` | 读取或写入参数值。 |
| `get_exponents` / `set_exponents` | 读取或写入 UI 使用的指数倍率状态。 |
| `get_state` | 同时返回参数和指数状态。 |
| `apply_params_to_part` / `apply_state_to_part` | 按 part 名称定位 Vellum 节点并应用状态。 |

### 5.7 `core/preset_manager.py`

| 名称 | 说明 |
| --- | --- |
| `PresetManager` | 管理 `vellum_presets.json`。 |
| `names` | 返回预设名列表。 |
| `get` / `set` / `delete` | 读取、保存、删除一个预设。 |
| `save` | 写回 JSON 文件。 |

### 5.8 `core/node_manager.py`

`NodeManager` 是当前工程最重的类，承担 Houdini 节点 API 适配、节点模板生成、场景状态同步、TOP cook 配置等职责。函数较多，可按功能域理解。

| 功能域 | 主要函数 | 说明 |
| --- | --- | --- |
| 角色模板 | `infer_scene_role_name`, `current_scene_role_name`, `apply_scene_role_template`, `rename_scene_role_roots`, `ensure_scene_role_template_nodes`, `sync_scene_role_info_node` | 根据 role 字符串维护 `/obj/<role>`、`/obj/<role>_cloth`、`/obj/<role>_hair` 及固定节点。 |
| 节点路径配置 | `_get_config_path`, `_set_config_path`, `validate_required_nodes`, `get_*_path`, `set_*_path` | 从 `node_config` 读写路径，统一管理固定节点位置。 |
| 场景绑定/反向同步 | `bind_scene_node_roles`, `auto_locate_scene_nodes`, `save_tool_state_to_scene`, `load_tool_state_from_scene`, `sync_existing_part_nodes_from_scene` | 通过 Houdini userData 和命名规则恢复工具状态。 |
| ABC 分组节点 | `set_abc_group_object_paths`, `get_abc_group_object_paths`, `read_classification_nodes`, `sync_classification_nodes` | 维护 collision/cloth/output 的 Alembic object path 参数。 |
| Cloth part 基础节点 | `ensure_part_blast_node`, `ensure_part_display_null`, `ensure_part_group_nodes`, `sync_part_nodes` | 为单个 part 创建 blast/null/group 等基础分支。 |
| Part flow | `part_flow_specs`, `ensure_part_flow_nodes`, `_configure_part_flow_parameters`, `_connect_part_vellum_second_inputs`, `_apply_flow_node_enabled` | 创建并配置进入 Vellum 前的完整节点链路。 |
| Part 生命周期 | `rename_part_nodes`, `delete_part_nodes`, `rename_part_display_null`, `ensure_part_network_box` | part 重命名/删除时同步节点和 network box。 |
| Solver input | `get_solver_input_mode`, `set_solver_input_mode`, `set_solver_input_selected_parts`, `ensure_solver_input_nodes`, `ensure_solver_input_cache_node`, `solver_input_part_names`, `solver_input_cache_key` | 控制 active/selected/all part 聚合和 vellumin 缓存。 |
| Hair | `parse_hair_curve_groups`, `group_hair_curve_paths`, `build_hair_groups`, `_ensure_hair_group_nodes`, `_ensure_hair_merge_node` | 按父级/祖父级生成 hair 曲线分组和 merge。 |
| Collision cache | `ensure_collision_flow_nodes`, `_configure_collision_filecache`, `sync_collision_cache_top_node` | 创建 collision 预处理、filecache 和 TOP fetch。 |
| Part cache | `_configure_part_cloth_cache`, `get_part_cloth_cache_node`, `sync_part_cloth_cache_top_nodes` | 创建每个 part 的 pre-solver cache 并同步 TOP ropfetch。 |
| VLP Warp | `sync_pointdeform_nodes`, `ensure_part_pointdeform`, `_ensure_warp_pair_nodes`, `_ensure_vlp_warp_node` | 将动态 part 结果和 output 目标模型建立 warp 链路。 |
| Output matching facade | `match_output_object_for_part`, `match_output_objects_for_part`, `match_output_status_for_part`, `score_output_matches_for_part` | UI 调用的 output matcher 门面。 |
| Viewport/显示 | `pick_geometry_paths`, `select_group_parm_from_viewport`, `jump_to_node`, `display_node`, `display_isolate_preview` | 封装 Houdini 选择和显示操作。 |
| TOP 版本 cook | `ensure_version_top_nodes`, `configure_version_top_nodes`, `cook_version_top_nodes`, `set_version_cache_load_from_disk`, `is_top_node_cooking` | Wedge、ROP Fetch、File Cache、preview ROP 的创建和 cook。 |
| 表达式/路径辅助 | `_set_pdg_hscript_expression`, `_set_pdg_hscript_file_path`, `_role_file_prefix_expression`, `_set_scene_frame_range` | 统一设置 PDG 属性表达式和帧范围表达式。 |
| 命名/匹配辅助 | `_safe_node_name`, `_part_node_name`, `_part_group_name`, `_node_type_matches`, `_resolve_path_expression` | 规范 Houdini 节点名、group 名和表达式解析。 |

### 5.9 `ui/parm_editor.py`

| 名称 | 说明 |
| --- | --- |
| `HoudiniParmEditor` | 紧凑渲染 Houdini 参数，不嵌入 `hou.qt.ParmDialog`。 |
| `set_node` / `set_nodes` | 设置单节点或多 part 参数列。 |
| `refresh_values` | 手动刷新当前参数值。 |
| `_rebuild` / `_build_node_column` | 根据参数组重建 UI。 |
| `_validated_node` / `_validated_node_items` | 防止 Houdini 已删除节点导致 UI 崩溃。 |
| `_create_row` | 根据 ParmTemplate 创建对应 Qt 控件。 |
| `_apply_compact_widget_size` / `_apply_numeric_range` | 控件尺寸和范围配置。 |
| `_set_widget_value` / `_set_menu` / `_set_parm` / `_reset_parm` | UI 与 Houdini parm 的双向同步。 |

### 5.10 `ui/main_panel.py`

`main_panel.py` 同时包含多个 Qt 控件类和主面板类。

| 类/函数 | 说明 |
| --- | --- |
| `CollapsiblePane` | 可折叠的左右 pane 容器。 |
| `ClothPartMapWidget` | cloth graphic selector，支持 part 图元绘制、点击、拖拽、自定义图片图元。 |
| `NodeFlowMapWidget` | 节点流图形选择器，按节点状态绘制流程图。 |
| `ObjectPathPickerDialog` | object path 树状选择对话框。 |
| `NodePathConfigDialog` | 节点路径配置对话框，读写 `node_config`。 |
| `OutputMatchRulesDialog` | 输出匹配正则规则编辑对话框。 |
| `ImageCropWidget` / `ImageCropDialog` | 截图裁剪控件和对话框。 |
| `ClothGraphicEditorDialog` | cloth 图元编辑器，支持新增、删除、截图、布局保存。 |
| `ClothGraphicPanelDialog` | 独立浮动的图形选择面板。 |
| `HoudiniClothToolPanel` | 主工具面板，整合 ABC、part、参数、版本、预览、node flow。 |
| `show` | Houdini shelf 调用入口。 |

`HoudiniClothToolPanel` 的方法可按功能域理解：

| 功能域 | 主要函数 | 说明 |
| --- | --- | --- |
| UI 构建 | `_build_ui`, `_build_abc_group`, `_build_classification_layout`, `_build_param_group`, `_build_version_group`, `_build_preview_group` | 构建三个主要标签页和各功能分组。 |
| 信号连接 | `_connect_signals` | 将按钮、列表、combo、timer 连接到槽函数。 |
| ABC 加载/恢复 | `_on_load_abc`, `_restore_assignment_state_from_houdini`, `_apply_scene_tool_state`, `_refresh_assignment_widgets_after_restore` | 新文件正向加载和已有 HIP 反向恢复。 |
| 分类列表 | `_refresh_lists`, `_refresh_part_list`, `_set_*_items`, `_update_assignment_status` | 刷新列表、颜色状态、选择状态和统计信息。 |
| Viewport pick | `_viewport_pick_group`, `_part_viewport_pick_scope`, `_viewport_pick_candidates`, `_apply_viewport_pick_mode` | 根据 add/remove/replace 动态调整拾取范围。 |
| Part 操作 | `_on_add_cloth_part`, `_on_rename_cloth_part`, `_on_delete_cloth_part`, `_on_add_to_part`, `_on_remove_from_part` | 维护 part 列表、图元绑定和节点配置。 |
| Output 匹配 | `_on_refresh_output_matches`, `_refresh_output_matches_for_all_parts`, `_on_assign_selected_output_match`, `_on_exclude_selected_output_match` | 手动/自动匹配、排除、列表联动。 |
| 节点构建 | `_on_build_active_part_nodes`, `_on_build_all_part_nodes`, `_build_part_nodes`, `_update_solver_input_from_ui`, `_sync_part_cache_top_nodes_from_ui` | 调用 `NodeManager` 生成 part flow、solver input 和 TOP fetch。 |
| 参数编辑 | `_refresh_native_parm_nodes`, `_on_apply_params`, `_on_apply_all_params`, `_update_param_sync_baseline` | 同步 active part/multi part 的 Vellum 参数。 |
| Graphic selector | `_on_customize_cloth_graphic`, `_on_open_cloth_graphic_panel`, `_on_generate_graphics_from_cloth_parts`, `_frame_viewport_for_graphic_capture`, `_trim_graphic_capture_pixmap` | 图元编辑、独立窗口、从 Houdini viewport 生成图元。 |
| Hair | `_update_hair_abc_controls`, `_hair_paths_from_current_source`, `_on_pick_hair_paths`, `_on_build_hair_groups` | hair ABC 路径和分组节点生成。 |
| 版本生成/cook | `_on_generate_versions`, `_on_cook_versions`, `_poll_version_cook`, `_split_versions_for_cook` | 版本列表、TOP 节点、缓存复用、cook 状态轮询。 |
| 预览 | `_write_preview_manifest`, `_read_preview_manifest`, `_refresh_selected_preview_frames`, `_refresh_preview_tiles`, `_advance_preview_playback` | manifest 记录、三格预览、播放控制、帧同步。 |
| 工具状态 | `_current_scene_tool_state`, `_sync_node_config_from_manager`, `_save_part_configs`, `closeEvent` | 保存 JSON 和场景 userData，关闭时停止 timer。 |

### 5.11 `houdini_test_ui.py`

| 名称 | 说明 |
| --- | --- |
| `_reload_tool_modules` | 在 Houdini 当前 Python 会话中重载工具模块，便于开发调试。 |
| `show_test_ui` | 创建并显示主面板。 |

## 6. 当前设计优点

1. **核心 Houdini 操作集中在 `NodeManager`**：UI 不直接散落大量 `hou.node().createNode()`，后续重构边界明确。
2. **配置和场景状态分层**：JSON 负责默认/当前配置，HIP userData 负责随文件恢复的交互状态。
3. **复杂流程已有测试覆盖**：`test_node_manager_top.py` 覆盖 role、part flow、hair、TOP、filecache、solver input 等关键链路。
4. **性能方向已经收敛**：去掉高频 group 轮询，output match 改为显式刷新/脏标记，参数编辑器不使用定时轮询。

## 7. 主要维护风险

1. **`ui/main_panel.py` 和 `core/node_manager.py` 过大**：功能完整但文件接近“系统总线”。后续可按 `assignment_panel`、`graphic_panel`、`version_panel`、`top_manager`、`part_flow_manager` 拆分。
2. **Houdini 节点类型/参数名强依赖环境**：自定义节点如 `vlp_trans`、`vlp_warp`、File Cache 内部 `render` ROP 在不同 Houdini/插件环境下需要防御。
3. **JSON 与 HIP 状态的优先级要保持稳定**：新项目初始化和旧文件恢复必须避免互相覆盖。
4. **自动匹配不要隐式触发太多**：output 匹配应保持“手动刷新 + 缓存结果”，否则列表操作会再次变卡。

## 8. 后续重构建议

优先级建议如下：

1. 将 `NodeManager` 中 TOP/File Cache 相关逻辑拆到 `core/top_manager.py`。
2. 将 part flow 规格和配置拆到 `core/part_flow.py`，保留 `NodeManager` 作为 Houdini 低层适配。
3. 将 `main_panel.py` 的大标签页拆为 `ui/assignment_panel.py`、`ui/cloth_parameter_panel.py`、`ui/version_preview_panel.py`。
4. 为 `node_config` 增加 schema/版本号，方便以后迁移旧配置。
5. 为自定义 Houdini 节点参数名建立集中常量表，减少散落字符串。
