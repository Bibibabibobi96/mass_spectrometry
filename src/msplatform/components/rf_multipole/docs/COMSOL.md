# RF多极杆离子光学：COMSOL实施与验证

本页覆盖统一多极杆项目的COMSOL入口，并区分四极杆专属workflow与四／六／八极共同typed模式。
三变体共用的设计、输入冻结与投影机制见[实现与运行合同](IMPLEMENTATION.md#求解器投影)；
下表中的无碰撞传输支持三变体；接口就绪和质量过滤保留四极杆范围，不由家族名称扩大资格。
本文只说明COMSOL模型入口、模型树边界、当前数值限制和GUI验收。跨求解器状态与开放任务只见
[`PROJECT.md`](PROJECT.md)；2026-07-28以前的完整诊断过程冻结在
[`retired_projects/rf_quadrupole_ion_optics/docs/history/20260728__pre-document-consolidation-comsol.md`](../../../../../docs/history/projects/rf_multipole_ion_optics/retired_projects/rf_quadrupole_ion_optics/docs/history/20260728__pre-document-consolidation-comsol.md)。
多极杆各轴向实体与事件面只采用
[实现与运行合同](IMPLEMENTATION.md)的统一术语。

## 活动入口

| 科学问题 | 入口 |
|---|---|
| 接口就绪输运 | `msplatform rf-interface-transport`，请求的 `solver` 为 `comsol` |
| 四／六／八极无碰撞传输 | `msplatform rf-finite-transport`，请求的 `solver` 为 `comsol` |
| RF+DC质量过滤 | `msplatform rf-mass-filter`，请求的 `solver` 为 `comsol` |
| release 构造诊断 | 接口请求的 `release_construction_gate`；[安装任务](../../../adapters/comsol/matlab/interface_readiness/run_release_construction_gate.m) |
| 四、六、八极杆同源功能闭合 | [公共装配与追踪合同](../../../../../docs/TRACING.md)；具体多极杆组合及后端需分别验证 |

所有任务通过仓库统一MATLAB/COMSOL入口建立连接，不自行`mphstart`。版本、启动及
`EXECUTION_ENVIRONMENT_BLOCKED`分类见[操作指南](../../../../../docs/OPERATIONS.md#工具链与执行入口)与
[公共COMSOL入口](../../../../../docs/COMSOL_BACKEND.md)。
集成入口按本次冻结计划调用适用的 COMSOL／SIMION stage；内部 stage 不是独立公开入口或科学资格。

## RF stationary field-only public stage

`msplatform rf-stationary solve-comsol` is the field-only command for a frozen
`multipole_resolved_runtime_profile` with `stop_stage=field_solve`. It requires explicit
preregistration, resolved budget, sampling plan and the installed COMSOL adapter's
`solve_finite_3d_transport.m` science path. The native transport Store adapter does not accept
this independent stage.

The managed owner runs the official COMSOL launcher twice: first solve and save the field-only
MPH, then cold-load it and export both stationary cases with zero Compute and zero parent save.
The parent includes `multipole_resolved_design` and `finite_3d_transport.mph`, so the existing
`saved-comsol` owner can consume it. The operation creates no charged-particle physics or Study
and no Fly. Preregistration binds runtime/design/source/numerics authorities, implementation files,
sample counts, required checkpoints and zero retries. The Store can recover the saved field result
without recomputing the already completed solve.

Each successful stationary sample run publishes `stationary_field_samples.parquet`
with the v3 `stationary_field_sample_validation.json` index. The index binds the
canonical table by SHA-256. The frozen sampling authority stays with the run inputs.
Use `msplatform results export-csv --kind rf-stationary-samples --reference INDEX --artifact-root STORE --output FILE`
to write a verified CSV outside the Store. Recorded v2 indexes and native CSVs
remain readable by `rf-stationary compare`.

COMSOL 6.4's official [`SolverSequence`](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/api/com/comsol/model/SolverSequence.html)
API supports `createAutoSequence`, `attach`, `runAll`, solution size and solution retrieval
(reviewed 2026-11-17). The implementation uses the existing project science and these official APIs;
the two-operation orchestration and evidence contracts are repository implementation, not a second
commercial driver or a vendor qualification. Native field accuracy, convergence and scientific
qualification remain separate.

## 质量过滤的 Store 执行与恢复

`msplatform rf-mass-filter` 通过 ArtifactStore 管理运行、保留和发布。请求 JSON 指明 `solver`、`source_ion`、
`solver_numerics_contract` 和所用的 `solver_numerics_profile_id`。

```powershell
msplatform rf-mass-filter --request '<mass-filter-request.json>' `
  --workspace '<workspace>' --execution-environment '<environment.json>' `
  --environment-profile '<profile>' --artifact-root '<artifact-store>' --run-id '<new-run-id>'
```

所选 execution environment 的 stage policy 必须显式提供 `rf_mass_filter_comsol` 的完整 limits 与 compact retention。
科学 worker 从所选 Python 的安装包读取资源；最外层 COMSOL launcher 仍返回 `comsol_launcher_completion`，worker 只转换其真实
operation／host-release 事实供 Store 收尾。缺少或身份不符的 launcher receipt、未知 writer 或 release 错误均失败关闭。
功能判据单独写入 `functional_gate`。Store seal／publish 中断由下方公共命令恢复，零新质量点和 COMSOL 启动。

## interface readiness 的预算、分析与 Store 恢复

`rf-interface-transport` 的 [请求 JSON](../../../compute/rf_transport.py) 显式指定 `scientific_mode`、`interface_contract`、`particle_table`、`particle_bundle_metadata`、
`source_family`、`particle_distribution`、`solver_numerics_contract`、`operating_point` 及所用的 `solver_numerics_profile_id` 和 `limits`。四份粒子输入须属于同一已验证源。

```powershell
msplatform rf-interface-transport --request '<interface-request.json>' `
  --workspace '<workspace>' --execution-environment '<environment.json>' `
  --environment-profile '<profile>' --artifact-root '<artifact-store>' --run-id '<new-run-id>'
```

`limits` JSON 包含 `wall_clock_seconds`、`transient_run_directory_bytes`、`process_tree_working_set_bytes` 和 `minimum_system_available_memory_bytes`，均为正整数。
开发粗网格 profile 还须提供其声明的 `numerical_experiment_id` 授权。
`release_construction_gate` 在实际网格与静电求解后的 release 构造验收停止。完整运行执行粒子推进和 GUI Compute，实际重求次数计入结果。

`msplatform rf-reanalyze-interface` 通过 `--parent-manifest` 和 `--limits` 复用已完成的原生输出。使用 checkpoint 时须提供实际 `--stopped-receipt`。
后继读取原冻结科学输入，保留原终态，零新求场或 GUI Compute。

interface 与 finite 的 Store 发布中断均使用同一恢复形式，部署上下文与原执行一致：

```powershell
msplatform recover-store-stage --project '<original-project>' --mode '<original-mode>' `
  --artifact-root '<artifact-store>' --stage-asset-id '<stage-asset-id>' --host-context '<host-context.json>'
```

恢复只执行 Store seal／publish。原科学失败继续记为失败，恢复命令报告收尾结果。

## finite 的 Store 执行与已解数据分析

新 finite run 由 Python ArtifactStore 在原生启动前建立 package、execution request、容量承诺和输入保护。
PowerShell worker 只准备并执行科学链，写 `store_worker_completion.json` 提供真实 native／host release 事实；
Store 统一处理 retention、manifest、容量和发布。COMSOL launcher 的 CompletionPath 继续提供原生 PID／起始时间／退出和真实 host release；
仅有 resource_usage 的 known 状态不能代替这些事实。未知 writer／release 保留原保护，不发布成功。

正常执行用 `msplatform rf-finite-transport`，请求指定 `solver`、`resolved_runtime_profile` 与实际使用的 `evidence_contract`。
解释器由 execution environment 选择。

### 已解数据重分析与冷提取

以下命令创建新的分析运行，预算采用工程合同，科学定义来自父运行的冻结证据。

```powershell
msplatform rf-reanalyze-finite --parent-manifest '<parent/run_manifest.json>' `
  --budget '<new-analysis-budget.json>' --run-id '<new-run-id>' `
  --workspace '<workspace>' --execution-environment '<environment.json>' `
  --environment-profile '<profile>' --artifact-root '<artifact-store>'
```

默认只读原 CSV。显式传 `--reextract-from-model` 时加载原 MPH，调用与正常求解相同的分窗导出实现。
原两组解、保存事实及完整 release 映射必须充分绑定；缺映射不猜测粒子顺序，未知 writer 不启动恢复。
冷提取不调用求解、不保存父 MPH、不复制或重新哈希原模型；实际进程、预算、路径准备与收尾沿 Store 和公共执行机制。
提取后的新 CSV 可再次送入同一重分析。发布未完成时使用公共恢复命令。
支持格式、实测时耗及科学限制见[项目状态](PROJECT.md#当前结论)，其他 COMSOL workflow 不自动继承该能力。

## 单次请求的后端与几何授权

SIMION 与 COMSOL 分别消费明确 solver 的 `FiniteRFTransportRequest`；SIMION 还须绑定同 Store 布局产品引用。
具名 runtime 冻结设计、源和数值，独立工程预算绑定实际 solver、`authorized_run_id` 及所有受管输入哈希。
支持某个后端的配置声明不是商业执行授权；原 `authorized=false`、资源上限、保留政策和 claim limit 仍有效。

COMSOL 的显式设计变量只开放既有 `vacuum_z_min`（mm），仍须通过原目录、窄请求范围、envelope 和唯一设计 compiler。
其他电气变量、SIMION 专属策略与未实现的来源物化继续拒绝。显式保留原因遵守公共政策；不从旧研究行继承授权。
旧 `octupole_simion_transport_campaign_engineering` 等标识只属于原冻结证据，不是现行执行选择。
上游 numerical_domain 改动产生新 resolved 身份，两端场均须重新判断有效性；相同源 CSV 不能证明场可复用。

## 模型与合同

有限三维 COMSOL 的实际 source preflight 显式选择 `--solver comsol`，按 resolved 的 numerical_domain
检查原始源位置；圆柱使用实际半径与轴向范围，旧矩形参考使用实际 box 半宽，不用 working region 代替物理域界。
越界在商业启动前报粒子 ID、位置与边界，不平移或删除粒子。体积 receipt 合法不等于源位于求解域内。
该检查不代替电极占据、接收面或科学接受判据；未选择 COMSOL 的原源校验语义保持。

接口就绪、质量过滤和旧同求解器比较只消费具名profile冻结的resolved、科学mode、粒子bundle和
`../variants/quadrupole/config/comsol_solver_numerics.json`。普通接口profile固定使用`baseline`数值身份；
`time_refined_160`只允许预注册的same-solver实验。
`core_flow_development_coarse`通过同一数值编译器显式选择，并要求`NumericalExperimentId=core_flow_development`；
当前条目采用全局 auto9、显式 hmin0.2mm，working hmax override 仍关闭；RF 每周期80步与80µs窗口保持，
默认 `baseline` 不变。这是已授权流程／源构造开发档，不代表网格精度或科学资格。
这与finite合同的`core_flow_development_coarse_8us`是不同数值角色，不可互相替代。
MATLAB不选择profile，也不从环境或源码回退物理/数值默认值。

三变体有限三维传输的typed电气模式与具名数值档只由`../config/runtime_profiles.json`绑定
`../config/comsol_solver_numerics.json`。它不属于上述专用workflow，专用workflow
也不得读取该合同；两种作用域都不允许wrapper暴露自由design/numerics profile。

共享求解实现`../comsol/solve_deterministic_rf_quadrupole_particles.m`只负责几何、场、求解器release节点、轨迹
和状态导出，不按workflow名称选择科学问题。接口准备任务负责验证RF-only、无碰撞、无静态端场；
质量过滤任务显式建立差分RF/DC与静态公共偏置；轴向加速走本项目多极杆模型入口。

标准输出为canonical逐粒子事件表、稀疏轨迹、原始 solver metadata、Python 生成的 solver summary 及
run 三件套。MPH 是否终态保留由运行前冻结的[保留合同](../../../../../docs/LIFECYCLE.md)决定。
MATLAB/COMSOL 只导出原始状态、事件和求解器元数据；传输率、出口 RMS、输出能量均值/标准差
及其他发布的聚合统计均由Python从canonical状态生成。求解器专属终点表不是新运行的稳定接口。

## 数值与物理边界

- 网格、RF 步数与最长时间来自具名数值合同；生产入口不接受标量覆盖。
- 当前模型无碰撞。轴向加速由本项目多极杆模型消费冻结电势合同。
- 两个生产 solver 使用精确同 birth／release 属性分组的 `ReleaseFromDataFile`；不同 birth 不合并，
  unique-birth 源仍有 N 个节点。旧不等价向量化试验不作为生产入口；分组、映射及验收范围见下节。
- 已完成的空间／时间敏感性、资源中断和 release 诊断见
  [历史记录](../../../../../docs/history/projects/rf_multipole_ion_optics/retired_projects/rf_quadrupole_ion_optics/docs/history/20260911__solver-sensitivity-and-retired-interface.md)；当前资格见 [PROJECT](PROJECT.md)。
- oa-TOF 连接归 integration；本软件文档不维护下游场、运行阶段或整机资格。

## GUI验收

适用的COMSOL候选必须：

1. 保存MPH后由Desktop重开；
2. 核对几何、选择集、网格、物理、Study/Solver、数据集与结果节点；
3. 核对`std1/std2`和`sol1/sol2`附着关系；
4. 由GUI `Study → Compute`等价重算；
5. 按冻结粒子表复核`ReleaseFromDataFile`节点、源释放面、出口孔穿越面、规范交接面、
   近接口统计面、输出列与manifest；
6. 不用旧解、残留报告或第二次启动覆盖首次失败。

release构造 Gate 验证完整 N=100 输入的实际分组节点、每组文件及 breadcrumb 闭包；
按 group_index／source_rows／birth_s 核对完整母群，而非要求100个节点。同 birth 可少于100组，
unique-birth 时仍为100组。这里的 release 是 COMSOL 求解器节点，不是粒子源合同或带孔接口板。Gate不运行
粒子Study，也不能产生传输或资格结论。历史`rel065`调查、Unicode报告修复和runner收尾过程只从
同日history快照追溯。
该诊断保留用于正式接口构建链在 `ReleaseFromDataFile` 节点初始化阶段中断、节点数量或输入绑定
异常时，以同一冻结 N=100 输入隔离重现，不用于性能筛选或替代粒子求解。退出条件是正式构建链已有
覆盖相同 release 节点、粒子初始化及失败证据的行为验证，且该诊断不再有独立消费者；届时连同入口、
专属测试和登记一并退役。当前仍满足独立诊断用途，保留活动实现。

## 当前限制

连续量接受尺度、资源受限的加速模式以及机械交付仍有限制，具体状态与关闭条件统一见
[PROJECT](PROJECT.md#资格边界)。软件入口可执行不等于数值、科学、机械或 GUI/CAD 验收通过。

## 精确同 birth 分组与有界提取

有限三维 `solve_finite_3d_transport.m` 与四极 `solve_deterministic_rf_quadrupole_particles.m`
实际复用项目 `comsol/plan_rf_exact_birth_releases.m`。只有精确 SI birth 和 release 属性相同的粒子才共享
多行 `ReleaseFromDataFile`；ID、完整6D、物种及已有权重保持，不量化 birth 或重置 RF 相位。完整母群保存在
原生解／MPH，提取依据 `native_order` 映回原 source 行；原生导出须与 `release_source_mapping.json` 一起解释。
ION11 的 cwf／颜色保留为来源事实；缺完整权重时不补造等权统计。

release-construction result／breadcrumb 使用现有 schema_version=2 的 group_index／source_rows／birth_s；
schema1 仅作历史只读，活动 Gate 不回退。Gate 在粒子 Study 前停止，不能代替传输或完整 GUI Compute。
确定性四极构造还在官方 `disableUpdates` 作用域内延迟更新，正常／异常恢复原更新状态；构造计时包含最终刷新。
它不减少 unique-birth 的节点数，不能把局部构造段减少直接写成完整命令收益。

两 solver 均在后处理前保存必要原生解，再由同一项目 extractor／visitor 读取原解库存时刻和完整母群。
逻辑窗口保持256点及原跨窗邻接；已知 N100、库存不超过7119时刻时，API 可一次读取两个逻辑窗口，
原采样、记录和终态判据不变。其他／未知 N、其他逻辑大小或更长库存保留原 API 窗口，未外推到 N1000／5000。
API批量不是积分步长或时间降采样；实际返回内存及进程／临时盘仍受本次 owner 预算约束。

本轮两个消费者各自预先声明的 N100 工作量已有正常公开命令收益证据；
finite 的同 birth 入口段与四极 unique-birth 接口正常链具有不同范围，不互相冒充。
此前四极延迟更新实验“构造段减少、完整命令变慢”的负结果仍保留；后来的正常 K1／K2 正配对不抹去它。
最终 finite 冷提取也已从原071000受保护模型验证当前 K2 消费与原七份 CSV 一致，零新 Compute／父保存。
实际规模、命令、计时和限制只见[项目状态](PROJECT.md#当前结论)，不在本操作页重复长表。
这些证据不声明通用较大 N 收益、native 精确 birth 初态独立 echo、积分精度或 Formal 资格；
较大 N 未覆盖也不自动成为新的未授权运行要求。

## 普通无碰撞 COMSOL 的单次请求

finite入口由 Python Store transport 从显式 execution environment 取得源码、产物、执行与主机资源上下文，
再由内部 `rf_store_worker.ps1` 将同一冻结 package/path context 交给科学 worker，不再调用 `New-RunPackage`。
非默认产物根和共享主机状态路径使用[已有配置](../../../../../docs/PATHS.md)；
本次 run 冻结后不随环境默认值改变。仅分析／冷提取及 Store 恢复分别使用上文分支，不把路径接线本身当作恢复资格。

MATLAB源起点消费同一份已冻结的canonical预检元数据：显式体积快照必须具有既有receipt authority，
平面源仍执行原释放面检查；不改源、birth、物种或极性。体积、时钟与能量接受条件仍由原Python owner校验。
冻结收尾闭包包含 retention 实际调用的 `adapters/simion/native_completion.py`，不因此启动SIMION。

现行 finite 入口只接完整命名单次输入和独立预算，不解析历史研究选择。冻结原件仍可只读核对；volume snapshot receipt、源、数值与实际 resolved 设计的身份和拒绝语义保留。

`core_flow_development_coarse_8us`是显式开发数值档（auto9、working hmax2mm、原quadratic/mumps/RF80），不是生产精度或全程传输资格。具体Goal开发请求须另行冻结原source/receipt、研究窗、固定新runID与不抬高的预算，原authorized=false合同不变。8us入口段性能/母群数据结果不能当作已到handoff或census。API保存模型、冷重开与GUI Compute分别报告；正常COMSOL目前不支持SIMION的NativeFieldRunPath场复用参数。

### 网格失败诊断保留

有限三维入口的网格接受条件保持不变。失败断言同时报告全局与真空选择的 empty、has_problems、complete 和真空元素数；原报告保留已有网格统计与 problem 消息。公共 LiveLink 启动器只在 RUNNING 开始新 attempt 时清空报告，终态追加到同一报告，避免异常传播覆盖阶段诊断。`hasproblems` 包括 COMSOL warning 节点，不能仅凭总断言推断具体网格缺陷；按报告中的实际条件与 problem 消息定位，不自动放宽门禁。

具名 COMSOL 数值配置的 `stop_stage` 支持 `transport` 或 `mesh_build`。后者仅构造几何和网格，在场物理／研究和粒子求解前停止；冻结 runtime、独立预算及 launcher 使用同一停止阶段。SIMION 单次传输仍只接受 `transport`，不开放 `field_solve`。网格诊断不是传输或科学资格通过。

开发条目 `core_flow_development_coarse_8us` 明示 `mesh.minimum_element_size_mm=0.2`，用于保留 auto9/hmax2mm 的薄区域网格机制试验；它不是通用默认、精度推荐或资格结论。具名 runtime→独立 budget→launcher→finite 数值文件冻结相同值，实际 MATLAB 同时施加到全局与工作区 Size。省略字段的原数值条目行为不变。报告保留 typed raw Size 参数与问题实体；其他控制若随 custom/hmin 写入发生漂移则失败。旧冻结 run/树不改，变化的数值定义要求新身份和新网格证据，两臂比较必须使用同一新数值。

Mesh-build 报告校验按冻结数值的实际 strategy 分支，策略必须唯一且匹配；缺省为既有 selected_region_free_tetrahedral。两种策略都验证原非空、无 problems、正元素数、正真空体积/选择数/真空最小质量及零场/粒子创建终态。selected 保持原 MATLAB 的 global complete；hybrid 保持原 rod size/分区覆盖门禁，不新增 global/vacuum complete 或 global minimum quality 硬条件。vacuum complete 与 global quality 继续为诊断。

050000 mesh-only 实际已证实 hmin 写读保持其他 Size 控制，原生 mesh PASS（45706/28272 元素、无 problems），但当时公开 run 因旧解析器误要求 hybrid 字段而 failed。修复后只读校验旧封存报告不能改其终态，也不是重新求解/科学资格。历史 CLI ResumeFinalization 仅曾恢复收尾，现行恢复使用公共 Store 恢复入口且不重跑分析；若需持久新分析结论，须沿受管新 analysis run 引用原证据，不能手改父 run 或为补解析重构 mesh。

Finite 单 run 出口状态图显式使用 `--allow-no-exit`：默认 `load_exit_state` 与比较绘图仍要求有效支持出口；仅该单序列可选分支在源字段、6D/时间数值和粒子 ID/归属有效且没有支持出口时写 `status=not_applicable`/具体 reason，figure=null，不创建 PNG、不新增源大载荷 hash，也不推断损失或科学通过。坏源、未知 ID、坏出口数值及其他分析/发布错误继续失败。正常有出口时保持原绘图并记录 status=created。finite summary 保存 exit_state_plot_status/reason，只有 created 才要求 PNG。

8µs 不保证每粒子一定无出口；有无出口以本次实际记录为准。该正常零出口／时间截断分支不改变推进窗、源、场或物理接受条件，
也不把未观测到出口推断为物理损失。

Finite 末态使用当前实际原生时间库存的观测事实：extractor 保留最后库存 index/time、最后有限 index/time、末库存是否有完整有限 6D、有限轨迹是否已结束。有限末样本不等于 native alive，有限轨迹消失也不证明电极碰撞。两个实际 exporter 共用项目纯分类器：保留原 census/rod/接受包络谓词，只有原接受条件为真才 transmitted；其他情况为 unknown，分别记录 time_window_end 或 ended_without_loss_evidence。实际观测到的接受拒绝另以 acceptance_status/reason 两列记录，可与时间截断同时存在，不混成物理 loss。源状态/ID/权重/时间和6D不改。

Python 正常分析调用现 particle_census 关闭全母群 terminal 分区，独立输出接受拒绝 ID/原理由及 unknown 观测原因；源完整权重未在 canonical CSV 记录时，权重指标明确不可计算。旧格式未记录接受列时标 unavailable；旧 finite 默认 lost/electrode 不是原生损失证据，在新分析中归 unknown/loss_evidence_unavailable，同时保留原 reported ID/status/reason。原记录不改，不用旧默认值继续伪称已证实损失。transmission_fraction 明确只表示记录窗口内已观察接受比例，未知不是 1-transmission 的物理损失。
