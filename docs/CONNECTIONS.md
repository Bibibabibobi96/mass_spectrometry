# 公共器件连接合同层

已安装的布局 API 位于 `msplatform.assembly.resolve_assembly`。装配文件编译和验证由
`msplatform.applications.assembly` 编排，成对端口验证由 `msplatform.applications.connection` 编排。
回归测试位于 `tests/assembly`。

[连接架构](COMPONENT_CONNECTION_ARCHITECTURE.md)定义求解器中立公共边界。组件拥有provided/required port；
装配层拥有具体拓扑和物理连接。公共连接层核对显式端口并冻结兼容性或布局结果。

已批准的多组件目标见[统一组装规范](COMPONENT_CONNECTION_ARCHITECTURE.md#统一组装目标)。
多实例[装配组成与计划](ASSEMBLY.md#装配组成与计划)校验提供者机械接口和直接位姿。
现行 Assembly 组成 v5 引用 Component 接口 v5，生成 Assembly 计划 v9，结果只证明布局
（`layout_only`），不等于已求场或连续追踪。历史 v3–v8 计划只按冻结版本读取，不作为新装配输入。
使用完整父计划派生局部范围的入口、组件支持集和原生验证边界见[集成状态](INTEGRATION.md)。

## Python API

- `msplatform.assembly.resolve_assembly.compile_assembly_layout(composition, components, *, local_scope=None)`
  校验直接位姿、真实端面、法向和间隙，并派生实际范围。
- `msplatform.assembly.resolve_assembly.derive_assembly_scope(parent_plan, *, local_scope=None)`
  核对完整父计划的内嵌组成和接口，从同一对象派生实际范围。
- `msplatform.applications.assembly.compile_assembly_files` 从显式输入读取组成和接口，冻结源文件身份。
  `verify_assembly_plan_file` 复验计划及其绑定的文件。
- `msplatform.inputs.connection.load_connection_profile_registry` 校验端口连接 profile 注册表。
  `msplatform.applications.connection.validate_port_pair` 按选定 profile 锁定两端端口和各自物理来源，校验
  SHA-256 和 JSON Pointer，再检查坐标、法向、单位、时钟、间隙、孔径、电位和场责任区。

## 完整与局部范围 API

省略 `local_scope` 时，`scope.kind=full`，范围就是此次组成的全部实例与连接。拓扑变化需显式使用新组成。
既有计划继续绑定原组成。输入演进与失效规则见[连接标准](COMPONENT_CONNECTION_ARCHITECTURE.md#演进时的稳定性与失效边界)。

局部声明只包含 `instance_ids`（非空、唯一、已知实例 ID 列表）、`research_scope` 与
`boundary_assumptions`（均为非空说明）。Python 使用 `local_scope`，CLI 使用 `assembly-compile --local-scope`。
文件入口将声明冻结到 `input_files`。显式选择全部实例仍保留 `kind=local` 和作者研究范围。

计划保留完整 `composition`、`components` 和全部端面 `connection_checks`。`scope.instance_ids`
明确实际选中实例，`scope.connection_ids` 是两端都选中的内部连接，`scope.boundary_connection_ids`
是仅一端选中的边界连接，均从同一父连接表派生。`local_scope` 保存作者原声明，重验时重新派生并比较；
消费者按实际范围选择同一父对象。`boundary_assumptions` 是作者说明。计算入口负责确认粒子源与实际范围的匹配。
`read_historical_assembly_plan` 对冻结旧计划做精确版本校验。

## 安装后的纯布局调用

`composition.json` 与 `components.json` 分别保存组成和按实例 ID 组织的实际提供者接口。
位姿、mm 单位及法向由作者显式提供。安装后可在仓库外直接调用：

```python
import json
from pathlib import Path
from msplatform.assembly.resolve_assembly import compile_assembly_layout, derive_assembly_scope

composition = json.loads(Path("composition.json").read_text(encoding="utf-8"))
components = json.loads(Path("components.json").read_text(encoding="utf-8"))
parent = compile_assembly_layout(composition, components)
# scope 是含 instance_ids、research_scope、boundary_assumptions 的作者声明。
# local = derive_assembly_scope(parent, local_scope=scope)
```

## 执行边界

使用 `msplatform assembly-verify` 复验已绑定来源的装配计划。计划编译和连接验证本身只读输入并写布局或校验结果。
计算入口接收已冻结的完整组件和连接，负责后续求解与发布。


## 身份与兼容性

当前 component 电极行使用 `electrode_group_id`，同一冻结提供者拓扑修订内唯一，
不承诺拓扑增删后顺序型ID不变。`role`为物理分类，可重复，不能代替身份；机械坐标为接口声明的local frame和mm。
冻结历史中的整数接口和 `component_electrode_id` 继续按原 schema 读取。机械字段引用对应本地资源。
`msplatform.assembly.electrode_binding.validate_electrode_bindings`以
`ElectrodeKey(instance_id, electrode_group_id)`校验完整覆盖、重复、域与调用方已有冻结provider记录一致性；
backend binding记录v2仅消费component3和新字段，旧binding1显式消费component2及`scientific_id`。
新格式拒绝旧同义字段，旧接口的非空`electrical_group_id`不自动转成新ID或静默丢弃。
不打开路径、不造第二哈希，不将后端selection强制解释为整数。
默认绑定覆盖完整接口的全部组。若某场域只投影完整提供者的一部分，调用方须从冻结提供者的
域投影独立取得`electrode_group_scope`并作为keyword传入；binding2记录必须逐值匹配该预期范围，
每实例为非空唯一组列表且为完整接口的子集。记录不得自行授权缩小范围，binding1不接受该字段。
完整接口及下游组继续保留；共同电气组可在不同场域投影不同真实成员，成员归属仍由提供者确定。
SIMION原生整数/容量与同域槽位检查仍由后端负责。实际RF/OA消费者切换、新资源普通安装／冻结
及两种编号的N100原生功能已有相应证据；当前覆盖、GUI限制与整轮软件状态只查
[集成状态](INTEGRATION.md#当前边界)，纯API小例不代替该真实链证据。

port 是项目物理合同的发布视图。每个当前端口通过 `authority.source` FileRecord 绑定来源，
并以 `bindings` 逐项声明端口和来源中的 JSON Pointer。
解析和执行复核时任何来源过期、pointer缺失或绑定值漂移都会失败关闭。

零长度直连允许空场责任段；正长度连接必须由无重叠、无空洞的连续segments覆盖。`field_overlap`
必须包含 assembly 拥有的场区。所有数值均在profile读取前由JSON Schema限制，旋转正交性、法向
相对关系和覆盖连续性由解析器进行语义校验。

## Installed explicit file inputs

Use the installed `msplatform` command with explicit file locations.

```text
msplatform assembly-compile --source-root <root> --composition <composition.json> --components <components.json> --plan-output <plan.json>
msplatform assembly-verify --source-root <root> --plan <plan.json>
msplatform connection-validate --source-root <root> --registry <registry.json> --profile-id <id> --output <report.json>
msplatform connection-verify --source-root <root> --report <report.json>
```

The current port schema is v3 and the current registry and profile schema is v2. Current FileRecords bind the original bytes.
Use `--artifact-root` for sources stored under a separate explicit artifact root. An embedded assembly plan without `input_files`
can be verified without a source root.
