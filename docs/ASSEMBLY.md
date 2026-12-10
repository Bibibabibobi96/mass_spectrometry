# 跨项目装配与物理工作流

本目录是跨项目装配的固定入口：器件与仪器项目拥有真实设计、组件、电极和端口，装配引用这些权威。
当前能力、证据与未完成验收只查[集成状态](INTEGRATION.md)；目标与职责见
[连接标准](COMPONENT_CONNECTION_ARCHITECTURE.md)、[迁移计划](ROADMAP.md#统一组装迁移计划)。

分体 OA 与下游单反射 TOF 使用同一 STEP 准入和实际导出投影。物理成员名称依据实例和
成员身份生成。能力查询会校验形状、实体选择和名称碰撞，且不会启动 CAD 引擎。
`calculate(CadExportRequest(...))` 发布装配的 STEP 引用；`calculate(CadInspectionRequest(...))`
可用该引用独立重读实体和显式坐标探针。
导出与冷读的实测范围见[当前迁移记录](development/architecture-migration.md#当前批次-d-检查点)。

联合 OA–反射器理想匹配归 `assembly.models.oa_tof.accelerator_reflectron`，消费独立 OA
的时间量与下游 TOF 的反射器理论。二区可直接使用 `AcceleratorState`，三区提供独立求出的导数；
这是轴向理想模型。

按任务进入：[装配与公共机制](INTEGRATION.md#装配与公共机制)、
[单反射整机](INTEGRATION.md#单反射整机)、[共同场／有限脉冲](INTEGRATION.md#共同场与有限脉冲)、
[门禁与剩余动作](INTEGRATION.md#依赖冻结与门禁)。组件自身资格继续归各项目PROJECT。

`verify_integration.ps1`默认执行完整Ruff与测试发现；Repository范围沿公共catalog分为四组，按实际需要完成一次preflight，
各组在独立GATE预算内执行明确模块并即时报告失败与耗时。分组PASS不单独代表完整集成门禁通过。

## Saved machine deployment

Configure one machine document once, then select a named engineering profile for each
study with `msplatform.execution.load_environment`. The loader reads explicit files;
it neither probes tools nor creates the study, ledger, aliases or policy files. Relative
references are anchored to the deployment file directory. A supplied mapping requires
absolute references. Python and PowerShell paths must name the intended installed tools.

For example, save `machine.json` beside `stages.json`:

```json
{
  "schema_version": 1,
  "role": "execution_environment",
  "tools": {"python": "C:/tools/msplatform/python.exe", "powershell": "C:/Program Files/PowerShell/7/pwsh.exe"},
  "policy": {"host_state_path": "C:/shared/msplatform/host-resources.sqlite3"},
  "profiles": {
    "standard": {"stage_policy_path": "stages.json"},
    "long_export": {"stage_policy_path": "stages.json", "overrides": {"export_cad": {"limits": {"wall_clock_seconds": 900}}}}
  }
}
```

The stage file uses the existing `execution_stage_policy` format shown in the
[standalone STEP tutorial](REPOSITORY_OPERATIONS.md#独立导出-step普通安装后的最短完整例子).
Optional machine policy fields are `policy_path` (host resource policy),
`execution_root` (shared short execution aliases), and `capacity_policy_path`
(the storage policy file, with the existing `artifact_capacity_policy` schema).
File-relative policy paths resolve beside the saved machine document. Omission
retains the installed storage policy unchanged: 700 GiB target and 295 GiB free
reserve. Select another explicit deployment file when configuring a different
machine; this does not change the artifact root, host ledger or protection leases.
A new managed owner captures that policy once, records the selected source
identity and freezes its snapshot in `inputs/capacity_policy.json`. Renewal and
readmission use this frozen policy, so changing the deployment file affects new
owners only. Existing run lifecycle budgets and historical records are not
rewritten. A legacy session can renew the same commitment and finalize using its
original evidence; increasing its commitment requires explicit current-phase
admission authority rather than inventing a historical policy. Storage policy
is machine configuration, not a per-study stage override. The existing repository
maintenance CLI retains its default policy; an explicit pressure-maintenance
callback receives the owner's captured policy in its capacity session.
Omission of the host policy and execution root retains the installed host policy
and the workspace's existing alias convention. The shared host ledger belongs
to the machine, never an individual study or profile.

```python
from pathlib import Path
from msplatform import execution

context = execution.load_environment(
    Path("deployment/machine.json").absolute(),
    workspace=Path("study").absolute(), profile="standard",
    overrides={"export_cad": {"limits": {"wall_clock_seconds": 900}}},
)
print(context.environment)  # independent profile, overrides and exact source record
```

Profile and per-call overrides merge existing engineering sections (`limits`,
`artifact_retention`, `runtime`); the original stage-policy owner validates the effective
action. Scientific dimensions, drives, sources, solver numerics and qualification criteria
stay in domain requests. Managed runs freeze the selected profile, overrides, effective
stage and exact deployment/stage authorities in their normal request and manifest chain.
Independent sources and offline analysis need no execution context. `ExecutionContext`
remains an explicit expert constructor for callers already holding resolved paths.

## 装配组成与计划

作者显式声明完整装配的所有实例。默认选择全部实例，局部范围由同一完整装配声明派生。
参数职责与源／时钟语义见[统一装配标准](COMPONENT_CONNECTION_ARCHITECTURE.md#完整装配粒子源与局部求解范围)，
波形与同步职责见[驱动标准](COMPONENT_CONNECTION_ARCHITECTURE.md#电压波形器件驱动与同步)。

现行作者使用 [Assembly 组成 v5](../src/msplatform/contracts/schemas/assembly_composition_v5.schema.json)，
引用 [Component 接口 v5](../src/msplatform/contracts/schemas/component_geometry_interface_v5.schema.json)，
生成 [Assembly 计划 v9](../src/msplatform/contracts/schemas/composition_plan_v9.schema.json)。
`assembly_definition_id` 标识作者定义。`instance_id` 标识装配实例，`component_id` 标识其物理组件，
`provider_id` 选择组件解析器。原生输入的 `assembly_id` 仍是按实际装配内容计算的 SHA-256。
实例直接给出局部到装配坐标的刚体位姿。声明的连接校验真实端面、法向和间隙。
独立几何可用空连接和空包含关系列表。历史计划 v3–v8 由 `read_historical_assembly_plan` 按原格式只读校验。
旧作者字段与计划用于历史证据，新请求使用 v5 并重新核验产物复用资格。

从任意目录用已安装的命令，输入根须明确给出。

```powershell
msplatform assembly-compile --source-root "<inputs>" `
  --composition "<composition.json>" --components "<resolved-components.json>" `
  --plan-output "<run-inputs>/composition_plan.json"
msplatform assembly-verify --source-root "<inputs>" `
  --plan "<run-inputs>/composition_plan.json"
```

可选`--local-scope "<local-scope.json>"`显式派生范围。
`stage=layout_only`不代表任何求解器都能执行该装配；实际支持集、资格和拒绝边界见集成状态。

## 活动计算入口

以下为公开入口。商业执行须有明确科学输入、授权及相称预算；准备成功不代表求场、Fly或物理验收。
跨项目新run归`instrument_assembly`，独立组件几何／场／CAD仍归其提供者项目。
每项计算由显式领域输入提交。数值阶段与结果由对应运行记录和 ArtifactStore 管理。

公开原生追踪直接读取组件、装配、真实场和显式原出生。历史 recorded-birth 请求版本12
仅可用 `results.historical_flight.decode_flight_request` 读取，不自动补造粒子种类或恢复旧执行入口。
当前 canonical recorded source 必须显式冻结物种、原母群与时钟；能力与 native 证据以
[追踪合同](TRACING.md)和[迁移记录](development/architecture-migration.md)为准。

### 模拟路径选择

声明的科学范围决定轨迹起点、场、时钟和母群；新整机追踪使用原出生连续传播，
组件边界观测不等于重新释放。局部研究须明确独立初态和边界。

### 联合连续模拟

历史跨组件重新释放只按原版本读取，不可用于新运行。独立粒子批、观测事件、数值积分分区及失败恢复
都不把上游终态当成新的粒子源。

当前公共入口是 `msplatform run` 和 `compute.trace_input.calculate_trace_input`。显式输入确定组件、
连接、场、原出生、时钟和数值。一次连续追踪保留同一母群，中间观测不触发重新释放。
原生执行提交 schema 4 JSON；安装包的 [OA–TOF 示例](../src/msplatform/examples/oa_split_tof_native_small_v1.json)
可用于预检。部署文件、能力与适用范围见[追踪合同](TRACING.md#原生追踪与验证边界)。
COMSOL 几何阶段的执行来源登记为实际生成及重开的适配器文件，不登记调用它的编排文件。
参考追踪的 schema 3 TOML 不用于原生装配。历史 `FullJoint`、分段重释放和旧单反射脚本
不再作为新执行入口；历史资产按原版本读取。

```powershell
python -m msplatform validate <author.json> --execution-environment <environment.json> --profile <profile> --workspace <workspace>
python -m msplatform run <author.json> --execution-environment <environment.json> --profile <profile> --workspace <workspace> --artifact-root <store> --reserve-bytes <bytes>
python -m msplatform results inspect <run-id> --artifact-root <store>
```

OA + 单反射 TOF 支持显式原出生和选定场；RF → IP 支持原出生、显式 HS1 和空观察面，
其原始场 producer 可经严格身份与来源保护复用；商业 native 资格尚未验证。
IP → MR 及 RF → IP → MR 的公共路径要求实际匹配的
已发布采样场及显式 HS1 环境。单 MR 局部研究需要明确 `local_scope`、独立原出生和与模型
完全匹配的已发布 neutral sampled 场；当前尚无该组合的实际场与 native 资格证据。
自动发现脉冲的公共两阶段按原母群先进行 held-off 采样，再认证占据决策并进行 timed 追踪；
现有证据限惰性软件，尚未证明该组合的商业原生运行，不能将单次飞行或默认时间视为完成。

OA→MR 的独立计算入口是 `msplatform oa-mr-continuous`。API 将 `OaMrContinuousFlightRequest`
交给 `compute.api.calculate`，使用明确的 `ExecutionContext` 与 `ArtifactStore`。
该计算保留 Fast Adjust、整批恢复、GUI 和原源／场／粒子身份，实际资格范围见集成状态。

共同静态场比较使用 `msplatform paired-static-field`，也可将 `PairedStaticFieldRequest` 直接提交给
`calculate(request, context=..., artifact_store=..., run_id=..., committed_new_bytes=...)`。
它支持新求解、受保护的已保存解原位采样、同边值问题同采样点的已完成样本复用，及有完整 writer/host
证据的 Store failed prepared 模型原位重开。当前输入引用同一 Store 发布的 SIMION `prepared_model`，从中核对 OA 的几何、坐标与电极电压。
请求与来源模式的用法见[配对场与脉冲](INTEGRATION.md#当前-paired-静态场脉冲-store-入口)。
历史平面成功借用链按冻结版本只读，核对消费者及原成功来源。有限脉冲诊断使用 `msplatform paired-accelerator-pulse` 或
`calculate(PairedAcceleratorPulseRequest(...), ...)`，消费同一 Store 的已求解配对静场与实际轨迹观测。
发现模式还要核验轨迹绑定的 pilot 和冻结决策。可选前驱仅消费同 Store 的已完成阶段和完整批。
基线飞行的接续、阶段准入和证据登记由应用层统一编排；SIMION 适配器负责原生飞行与技术验证。
`msplatform recover-store-stage` 接续已有阶段或 Run 发布，不重新准备、求解或飞行。
软件测试覆盖准备与接续。商业原生求解、联合飞行和数值精度的验收见当前迁移记录。

## 当前文本绑定编译

唯一入口为`python -m tools.repository.refresh_repository_bindings [--check]`。
它刷新oaTOF required port的受管文本绑定，不改科学设计或历史证据；
运行依赖只由[runtime_dependencies.json](../src/msplatform/execution/resources/runtime_dependencies.json)声明，冻结机制见状态页。

## 历史追溯

[历史索引](history/integrations/README.md)仅用于追溯冻结阶段证据及旧入口的原始记录，不提供当前可运行入口。当前操作和能力由本页和[集成状态](INTEGRATION.md)维护。
