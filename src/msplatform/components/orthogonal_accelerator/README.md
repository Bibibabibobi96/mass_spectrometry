# 正交脉冲加速器

本组件独立维护二区／三区正交脉冲加速器；两者是同一硬件设计概念下的结构变体，不是运行mode。
器件接口声明各自局部坐标；消费者可把实际几何、PA、IOB和释放一次装配到MR-TOF全局坐标，
局部多极杆接入工作流即使用 +y 传输、-z 引出，不依靠显示坐标旋转。当前迁移状态、验证边界和未完成工作只查
[`docs/PROJECT.md`](docs/PROJECT.md)。

## 阅读与入口

1. 仓库规则：根[`README.md`](../../../../README.md)。
2. 当前事实：[`docs/PROJECT.md`](docs/PROJECT.md)。
3. 理论：[`docs/theory/README.md`](docs/theory/README.md)。
4. 项目身份：[`config/project.json`](config/project.json)；器件API语义：
   [`component_contract.json`](component_contract.json)。

公共设计请求用`target.structural_variant_id`显式选择`two_zone`或`three_zone`；未选择时返回
`NEEDS_CLARIFICATION`，不会依据目标指标代选。能力声明、器件接口和各变体证据分别校验。

独立二区计算入口是`python -m msplatform.components.orthogonal_accelerator.accelerator_time_focus`，
接受显式输入合同，`--self-test`只验证解析参考。`ideal_field.two_zone_ideal_field()` 将同一理论接成公共
`FieldProvider`，由 `trace_particles()` 的实际 DOP853 消费；模型、SI 局部坐标、区间边界和独立解析验证见
[公共 tracing](../../../../docs/TRACING.md)。仓库工具 [`oa_verify.ps1`](../../../../tools/repository/oa_verify.ps1) 执行静态验收与软件回归。
该门禁还使用显式`-LuaExe`或本机 SIMION 2020 所附 Lua 检查构建参数合同；没有Lua时明确跳过该项。
各API的参数和坐标约定以源码及理论为准；不提供隐藏的仪器电压、尺寸或焦面默认值。
普通安装的独立几何入口为`msplatform.components.resolve_component`：二区`design`显式包含`requirements`和
`geometry_profile`内容，三区包含完整sectioned `requirements`；profile ID不代替内容。包内
`oa_two_three_geometric_v1` 示例经 `assembly.assemble` 生成两变体装配，可通过 `CadExportRequest` 交给 CADQuery 投影 STEP。
`assembly_interface.py`读取组件具名profile并实现机械接口，不复制端口或电极算法。
这些是纯几何／CAD能力，不启动原生求解，也不授予独立器件场、轨迹、GUI或Formal资格。
其 OA→MR 运行时凭据由 `oa-focus-mr-handoff` 读取和发布。
组件工作流的软件接线回归执行实际源投影与冻结分析参数，验证小manifest身份绑定，
并在禁止读取受保护载荷的条件下检查摘要；软件通过不代表原生飞行或科学资格。

原生PA专项回归使用`tests/components/orthogonal_accelerator/simion/test_two_zone_native_geometry.lua`：
只读检查冻结参数生成的环通孔、屏蔽间隙与Fast Adjust电压，须在独立SIMION租约及受管run中执行，
不属于轻量门禁。

[封闭二区合同](config/two_zone_component_focus_campaign.json)约束粒子母群、时钟和焦面。
由 `msplatform oa-focus-design --request <JSON> --release-spec <JSON> --output <JSON>` 解析显式作者输入。
随后按设计产物提交 `oa-focus-controller` 准备 PA 响应库，提交 `oa-focus-flight` 飞行完整母群。
`oa-focus-adjustment` 接受有界试飞请求，`oa-focus-field-contrast` 比较固定理想场和原生场。
需要 MR 接续时，`oa-focus-mr-handoff` 读取通过判据的已发布飞行并发布同一母群的场来源收据。
各后续命令需要显式 `--request`、`--host-context`、`--artifact-root` 与 `--run-id`。
各请求各自提交公共 Store，运行和发布恢复使用公共入口。
公共原生追踪完成后，`msplatform oa-focus-analyze-trace <JSON> --artifact-root <Store>` 读取显式的
`source_run_id` 和 `budget_bytes`。分析核对原 campaign、组件合同、模型及同次出生群，再发布到同一个 Store。
`results.oa_focus.guard_focus_analysis` 为消费者持权核验该分析及原运行。
受控软件测试覆盖该路径。商业 SIMION 焦点飞行需另行验证。
组件的 `focus_theory`、`focus_result` 和 `focus_voltage_adjustment` 拥有对应理论、SI 结果及有界电压计算。
`msplatform oa-focus-adjustment-step <JSON> --artifact-root <Store>` 消费显式原分析、当前试验分析、
预算和可选的上一决策，发布单次数值决策及下一次 campaign。中断发布通过 Store 公共恢复。
同一组件的有界原生试飞仍由 `oa-focus-adjustment` 提交。
`msplatform.analysis.oa_focus_contrast` 提供四种独立OA场模式的同源对照数学；公共四case运行与Store适配仍在迁移。
具体工作流、输入冻结与验收边界见[组件工作流与验收](docs/PROJECT.md#组件工作流与验收)。

## 所有权

组件根拥有器件理论、几何派生和科研配置；`msplatform.applications.oa_focus_*` 拥有聚焦计算接线与发布，
`msplatform.adapters`拥有SIMION/COMSOL资源，`tests/components/orthogonal_accelerator/`拥有独立回归。
焦点运行由相应应用承接，快速调压与飞行的原生资源归 `adapters.simion`。
共享运行、坐标与证据工具归 `msplatform.execution`、`msplatform.assembly` 和 `msplatform.io`，IOB 编码归 SIMION 适配器。
粒子释放、粒子状态和 FLY2 序列化是共享层职责；本组件只声明源包络与组件验收，不得复制释放器。

仪器项目通过明确接口复用本组件，保留系统布局约束、联合聚焦与整机科学验收；
[统一集成](../../../../docs/ASSEMBLY.md)拥有组件实例装配、跨组件执行及冻结依赖，不保存第二份加速器模型。
旧 Candidate／Formal 总等级及其生产入口已退出；数学候选、局部研究和历史证据按准确职责归属，不共用隐式科学合同。
新器件独立运行产物归`artifacts/components/orthogonal_accelerator/`；既有OA/MR历史证据不迁移、不改身份。
旧`projects/orthogonal_accelerator/`活动树已退役，不保留兼容桥。

## History索引

[历史索引](../../../../docs/history/projects/orthogonal_accelerator/README.md)集中列出已冻结实验、迁移和旧方案；
需要追溯证据时按需进入。

The installed SIMION `compile_geometry` accepts standalone two/three-zone OA assemblies.
Supply per-instance `component_domains` with explicit `cell_mm_xyz` and six `pa_bounds_mm` values,
then use the existing `build_geometry` owner. This creates raw geometry and reopens its posed IOB;
it does not Refine, solve fields, Fly, or grant scientific qualification.

The exact ordinary-wheel two/three-zone raw PA and IOB acceptance is recorded in
[the project state](docs/PROJECT.md#ordinary-wheel-native-raw-geometry-acceptance-2026-11-09).
Its cold reopen does not establish fields, Fly, GUI or relocation qualification.
