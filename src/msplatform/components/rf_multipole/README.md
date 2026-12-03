# RF多极杆离子光学

本项目统一维护多极杆设计模型、理论和运行机制，并保留[四极杆](variants/quadrupole/README.md)、
[六极杆](variants/hexapole/README.md)、[八极杆](variants/octupole/README.md)三个显式结构变体。
当前研究包括无碰撞RF传输、轴向加速和四极RF+DC质量过滤。碰撞、空间电荷等扩展物理尚无当前资格。
变体共享机制，分别声明科学输入与证据；项目合并不提升已有结果的资格。
项目门禁的unittest执行通过公共计时runner记录逐测试耗时并即时输出失败详情；测试范围仍由门禁目录选择。
冻结分析回归按真实包目录调用公共源码枚举器，并保留显式跨语言资源；隔离副本验证不回退活动源码。
SIMION 请求以 `native_field_manifest` 显式复用原 producer 的 fractional 场，
场、Fly 与分析依赖分别判断；公共检查点 API 及保留条件见[项目状态](docs/PROJECT.md#当前结论)。
`msplatform rf-finite-transport`、`rf-interface-transport` 和 `rf-mass-filter` 分别接受 [类型化请求](../../compute/rf_transport.py)。
请求 JSON 中的 `solver` 选择 COMSOL 或 SIMION。SIMION 请求还需 `layout_template_reference`，指向同一 Store 发布的布局引用 JSON。
每次显式提供 `--request`、`--run-id`、`--workspace`、`--execution-environment`、`--environment-profile` 和 `--artifact-root`。
同求解器计算比较使用 `msplatform rf-numerical-convergence`，三源质量响应比较使用 `msplatform rf-response-comparison`，两者都显式传入各原运行的 `run_manifest.json`。
ArtifactStore 管理运行、输入保护与发布。发布中断用公共 `msplatform recover-store-stage` 恢复，按原记录传 `--project`、`--mode`、`--artifact-root`、`--stage-asset-id` 和 `--host-context`，恢复仅执行收尾。

COMSOL 正常无碰撞入口支持 `-AnalyzeOnly -ParentManifestPath <原封存manifest> -EngineeringBudgetPath <分析自有预算>` 创建仅分析新run，
复用充分封存CSV且不启动COMSOL；显式增加`-ReextractFromModel`才只读冷重开已解MPH并提取，所需原映射及边界见[项目状态](docs/PROJECT.md#当前结论)。
两个 COMSOL solver 通过项目共用分窗 API 提取原解；保存、实际原生读取证据和范围见[项目状态](docs/PROJECT.md#当前结论)。

有限三维 COMSOL 的显式网格最小尺寸、完整源的精确出生分组及未知末态语义见[项目状态](docs/PROJECT.md#当前结论)。两正式原生消费者共享同一项目分组器，不做相位近似。
四极接口COMSOL正常入口须显式`-LimitsPath`；可用 `-AnalyzeOnly -ParentManifestPath <原manifest> -LimitsPath <本次分析预算>` 创建后继分析run，复用已完成native阶段且不启动COMSOL；checkpoint父另须实际 `-StoppedReceiptPath`，科学与恢复范围见[项目状态](docs/PROJECT.md#接口-store-后继分析)。

## 固定阅读顺序

1. 仓库根[README](../../../../README.md)与[执行规则](../../../../AGENTS.md)。
2. [项目状态](docs/PROJECT.md)：当前事实、各变体资格、限制和开放任务的唯一正文。
3. 选择下表中的变体入口；涉及物理解释时读[理论索引](docs/theory/index.md)。
4. 实现与运行查[多极杆实现说明](docs/IMPLEMENTATION.md)；按所用求解器查
   [COMSOL说明](docs/COMSOL.md)或[SIMION说明](docs/SIMION.md)，各workflow分别声明变体范围。
5. 仅在追溯旧结论、run或资格身份时读[历史索引](../../../../docs/history/projects/rf_multipole_ion_optics/README.md)。

## 设计变体

| 结构变体 | 主要研究范围 | 专属输入 | 当前资格 |
|---|---|---|---|
| [四极杆](variants/quadrupole/README.md) | RF传输、RF+DC质量过滤、接口就绪 | [配置](variants/quadrupole/config) | [四极状态](docs/PROJECT.md#quad) |
| [六极杆](variants/hexapole/README.md) | 理想场、圆杆场筛选、有限三维传输 | [配置](variants/hexapole/config) | [六极状态](docs/PROJECT.md#hex) |
| [八极杆](variants/octupole/README.md) | 有限三维传输、真实机械出口及来源模型比较 | [配置](variants/octupole/config) | [八极状态](docs/PROJECT.md#oct) |

`structural_variant_id`选择四／六／八极结构；typed电气mode选择同一机械base上的电位方式。
装配提供者已有的`variant_id`表达外壳/API变体，不能与极数混用。可装配提供者默认裸杆；接地圆柱壳须显式声明，壳体与可选带孔端盖连续相接、共用0 V。
壳体只输入内半径、壁厚和两个轴向端面，每个端盖只输入孔径半径与厚度；端盖不开放独立电压。
独立孔板、透镜等光学部件由外部提供者拥有，装配间隙由配方显式声明，没有1 mm默认值。多实例由
[组装配方](../../../../docs/ASSEMBLY.md)表达，不复制项目或源码。
普通安装的`msplatform.adapters.simion.geometry_compiler.compile_assembly_geometry`也可对显式选定的纯RF scope编译独立PA GEM；
`component_domains`逐实例提供`cell_mm_xyz`，可选科学组原生映射不改变物理身份。多实例／局部scope保留完整父设计，
无TOF、粒子源或下游占位。
The compiler remains pure. `build_geometry` materializes the selected RF scope through the shared
managed owner; no Refine or Fly is requested. See [implementation and native-validation status](docs/PROJECT.md#independent-rf-geometry-build);
the current RF transport entry points are listed below.
The same public `prepare_model` accepts a published independent RF geometry artifact, explicit
clock authority/phase reference, optional scientific-group drive values, and the external linear
field/zero-Neumann physics policy. It saves and separately reopens an unsolved model using the
existing owner; RF has no pulse input or downstream placeholder. The software, ordinary-install
and native evidence is recorded in [PROJECT](docs/PROJECT.md#independent-rf-preparedmodel).
This does not promote the independent RF field or tracking stages; the current RF transport requests retain their declared field and tracking scope.


## 机器权威

[project.json](config/project.json)声明项目身份与结构变体；[设计注册表](config/design_profiles.json)、
[runtime注册表](config/runtime_profiles.json)、[粒子源注册表](config/particle_source_profiles.json)
分别绑定设计、完整运行与源。极数与物理结构映射归[家族合同](family_contract.json)，
由项目设计解析器校验；公共发现合同只登记变体身份与能力。精确参数和路径只由机器合同维护，完整路由见
[PROJECT的机器权威表](docs/PROJECT.md#机器权威)。

选择具名设计或runtime profile时必须显式带结构变体前缀，例如`octupole_no_acceleration_full_length`；不存在默认极数。
普通传输的runtime同时冻结设计、源、数值与预算；campaign只允许已登记的实验选择，不能成为自由覆盖参数的入口。
专用接口与质量过滤workflow按各自合同绑定输入，不与普通传输互相消费结果。

变量定义与编译机制共用，范围和值由具体设计绑定；长度统一含义而不强制同值，见[变量共享边界](docs/IMPLEMENTATION.md#变量与长度的共享边界)。

## 工作流入口

| 科学问题 | 入口 |
|---|---|
| 预登记campaign与输入解释 | [运行与输入合同](docs/IMPLEMENTATION.md#粒子源与runtime-profile) |
| 六／八极杆无加速设计的理想场与圆杆场传输 | `msplatform rf-ideal-transport`、`msplatform rf-round-rod-transport`。显式选择无加速设计，圆杆场传输还需要原场筛选 manifest |
| 三变体有限三维无碰撞传输 | `msplatform rf-finite-transport` |
| 四极接口就绪 | `msplatform rf-interface-transport` |
| 四极RF+DC质量过滤 | `msplatform rf-mass-filter`、`msplatform rf-response-comparison` |
| 同求解器数值研究 | `msplatform rf-numerical-convergence` |
| 已记录四极轨迹的 RF 相位与横向差异 | `msplatform rf-phase-diagnostics`；证据边界见[项目状态](docs/PROJECT.md#已记录轨迹相位诊断) |
| RF 与 OA 接口证据的合并判定 | `msplatform rf-interface-assessment`；用已记录的两份比较、场收敛、相位诊断、内部释放和原验收模式 |
| 跨组件装配、外部光学与整机状态 | [统一集成入口](../../../../docs/ASSEMBLY.md) |
| 项目软件验证 | [RF 验证器](../../../../tools/repository/verify_rf_multipole.ps1)；Changed 由仓库门禁目录选择受影响测试 |

三个 SIMION 请求均可通过 `continuation_predecessor` 显式指定同类终态前驱的 `run_manifest.json`。
以新的 `--run-id` 执行时，只有科学输入、原分区及所需证据均匹配才复用完整批次。
恢复、分析资源及保留边界见[SIMION活动入口](docs/SIMION.md#活动入口)。

```powershell
msplatform rf-phase-diagnostics --comsol-trajectory <comsol.csv> --simion-trajectory <simion.csv> `
    --resolved-design <resolved.json> --interface <interface.json> --artifact-root <store> --reserve-bytes <bytes> --output-label <label>
msplatform rf-interface-assessment --component-regression <rf-comparison.json> --interface-comparison <interface-comparison.json> `
    --field-convergence <convergence.json> --phase-diagnostics <phase.json> --internal-release <release.json> `
    --mode <original-mode.json> --integration-contract <contract.json> --artifact-root <store> --reserve-bytes <bytes>
```

内部物理handoff不自动等于机械外出口；冻结旧几何运行不能继承为当前裸杆或新壳体的验证。
配置编译、纯回归、真实求解、GUI/CAD和完整器件验收分别判断，边界见PROJECT。
改动范围的软件验证按[统一测试目录](../../../../docs/REPOSITORY_OPERATIONS.md#门禁编排)给项目门禁传入`ChangedTestModules`，
使四极`Core`同时运行本次改动的测试；`Static`运行所选变体的完整回归，Freshness前置保持。
fixture／未知目录的owner发现沿公共目录；Core／Static内部集合不是物理模型或科学资格等级。

## 目录与产物

运行根由[公共路径机制](../../../../docs/PATHS.md)及冻结run上下文提供；旧`rf_quadrupole_paths.m`同级根推导已退役。

组件根的`config/`与`variants/<id>/config/`保存科学输入，`docs/`保存当前状态、实现说明和理论。
求解器无关实现归 `msplatform.components.rf_multipole` 和 `msplatform.analysis`。受管运行由具名应用承接，
原生脚本和数据格式转接归相应适配器。长期测试与夹具位于 `tests/components/rf_multipole_ion_optics`。

新运行的owner为`rf_multipole_ion_optics`，产物进入工作区
`artifacts/components/rf_multipole_ion_optics/`。旧run、manifest、源和资格保留原owner与字节身份，
由[历史索引](../../../../docs/history/projects/rf_multipole_ion_optics/README.md)定位；旧结果不会因目录合并变成新项目已通过的证据。

The same installed `solve_fields` now plans independent RF fields with explicit
`numerics={"refine_policy":"vendor_default"}` or `{"refine_policy":"explicit_convergence",
"convergence_v":{"<actual domain>":<positive volts>}}`. It keeps the actual fractional family at
its producer and accepts `reuse_fields` only for the same spatial operator; no particle source,
pulse, Fly or private copy of a published family is introduced. See the
[field-stage boundary and validation](docs/PROJECT.md#independent-rf-fractional-fields).

Independent RF `trace_particles()` uses that published family directly with the same owner and fixed-unit
recovery. Its explicit collision-free dynamics, RF timestep, clock, observations and current
validation boundary are recorded in [PROJECT](docs/PROJECT.md#independent-rf-tracing).

Paired ION11 mass-scan construction and sampled response aggregation use the installed
`msplatform.particle_release.paired_mass_scan` and `msplatform.analysis.mass_response` owners;
see [scope and validation](docs/PROJECT.md#installed-paired-mass-scans-and-sampled-responses).
