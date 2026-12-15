# 开放路径平行镜双条带 MR-TOF 项目状态

## 当前状态

- **新直链（开发中）**：OA 聚焦 → 反射镜 → 漂移周期 → 两级棱镜 → S1/S2 → 探测器聚焦。
  每级把下一步所需的科学结果直接发布为同一 Store 的工作点；恢复从已封存的工作点读取原设计，
  不允许拿另一套几何继续。漂移周期阶段保持已封存的镜电压和实测轴向能量，用目标 K 反求 P2 之后的慢向动能；5 eV 只是名义值。
  P1 从已声明的电压窗口取初始试算，先通过负镜前的接口；P1/P2 联调才检查正镜转折位置和漂移入射角。
  恒压输入沿用同一粒子观察与终态，只求一套稳态场；显式定时脉冲才需要两套端点场。
  区域场已构建、独立重开失败时，可显式提供同库的停写清单与库存摘要。运行方锁定原库存和三份场来源，
  在新的受管进程中比较原场与合成场。只有对照成功且进程已释放，原资产才可发布为可复用代次。
  P1/P2 的累计预算包括同工况旧场代的实际试飞。继续时提交这些轨迹的引用，避开已试电压；
  只有当前场代、同一来源的封存轨迹可作为拟合前缀或用于发布工作点。
  OA 阶段直接读取公共 OA 轨迹；先把观测从独立算例坐标还原到部件坐标，
  再按 MR 装配位姿放置，不复制粒子数据。P1/P2 可追踪、拟合并恢复；S1/S2 软件可用实测轨迹拟合并封存，
  不以探测器命中作为本级通过条件。探测器基线与单步 TE1 试算共用同一测量入口，读取实际施加的镜电压；
  保持同一 Stripe 工作点、驱动和原始受控粒子，仅在原生终止与有效面证据吻合时计入命中。
  直接从 Stripe 归档的规范初态识别原三粒子，不另造旧 bunch 收据或 Fly2 副本。
  Stripe 工作点保留选中试算的 OFF／ON 场，探测器基线直接读取；仅改压试算才请求不同的场。
  只有实测到达时间斜率符合显式给出的上限，才能发布合格的探测器工作点；冷读复核原归档轨迹，不重跑求解器。
  只验流程时，`detector_fit` 可显式设置 `te1_coordinate=0`（不改电压）
  和由原三粒子确定的 `half_span_mm`，不得同时给出斜率上限。只执行一次观测，成功时发布
  `detector_measurement`，不是合格的 `detector_focus`。原有观测完整性判据不变；若无法测得，
  保留原生轨迹，但不发布测量结果。要改做科学调焦，须从封存的 Stripe 工作点另行发起。
  公开 Python 入口是 `calculate(MrOperatingPointRequest(...), artifact_store=store, context=context, approved_native=True)`。
  首次提交装配、条件和本次计算的设置。运行方把这些输入与阶段预算封存在同一 Store。
  中断后以相同输入再次调用，入口沿该合同的父子关系找到最后一个已发布工作点，再执行下一阶段。
  修改参数重新计算会得到独立的合同。两版并存时，各自只沿自己的工作点接续。
  棱镜组数上限也参与合同身份计算。原合同会自动找回已登记试飞；直接修改上限会生成另一合同，
  不能用来追加额度。在能将新额度明确绑定原合同并保留全部已用组数之前，预算用尽即停止。
  也可用 `MrOperatingPointRequest(resume=已发布的工作点编号)` 读取该次封存的参数。
  只跑一段时，例如 `MrOperatingPointRequest(resume=P1工作点编号,
  start_from="second_prism", stop_after="second_prism")`，
  P2 成功封存并校验后返回，不进入 Stripe；阶段内的试算上限和判据仍沿用原合同。
  停点只限制本次调用，不改变合同或试算编号。重复同一窗口返回已封存的目标；
  `start_from` 限定最早允许执行的阶段。除首段 `oa_focus` 无前置外，必须在同一合同中找到
  紧邻的合格封存前置，缺失就报错，不补跑前段。可用 `resume` 明示该前置，无需手填后续进度。
  例如只指定 `start_from="second_prism"` 时，尚无 P1 就拒绝；已有 P1 就从 P2 开始；
  P2 已封存就从 Stripe 或更靠后的首个未完成阶段继续；末段已完成就直接返回校验过的结果。
  不指定起点时允许首次从头计算。两种方式都从最远合格工作点续到 `stop_after` 指定的目标
  （默认末段），已封存的阶段不重跑。失败或尚未封存的结果不能推进工作点。
  即使直接给出末段编号，也要核验所属合同和连续的唯一工作点链。封存损坏、分叉或身份
  不匹配时报告错误，不回退到较早结果，也不从头重算。
  后续阶段失败时，异常保留原始错误，并给出最后一个已验证工作点的 `MR resume run_id`。
  Windows 软件夹具从 P2 经公开入口在同一临时 Store 发布 Stripe，在探测器首次测量时中断。
  重新打开 Store 并提交原请求编号后，入口复用 Stripe，完成探测器基线和 TE1 试点并封存结果；再次冷续新增回调为零。
  上游工作点和原生测量使用夹具。S1/S2 原生收敛、探测器调焦和安装后全链仍待验收，旧条件网格尚未退役。
- **K=24.5 的区域场与棱镜试飞**：`20261212_104810__sim__simion__regional-verify-19332ecf`
  在独立 SIMION 进程中重开原 29 项库存，父场及五个局部窗的基准点均通过原场对照，进程退出 0。
  Store 已发布场代 `9CD234CAF41E8F301DEA24AAD9C23DDE84CECE305696EBD38C7C242A95DB5A30`。
  旧场代第十组的转折位置残差为 −0.003966 mm，入射角残差为 +0.067996°，超过 ±0.01° 的角度要求。
  首次用新场代从 P1 续接时，运行 `20261212_105622__sim__simion__mr-prism-8a9889f528d4` 在 Fly 前因暂存额度不足而停止，实飞组数仍为十组。
  第十一组 `20261212_110550__sim__simion__mr-prism-dc7a067369de` 的三粒子 Fly 已退出，五个观测面都达到每面 32 条的记录上限。采集器拒绝发布轨迹；该组计入实飞预算。
  Windows 普通安装版 `9cf0ba941` 以合同 `8e1c001d46ddce16040ce72f212872ce` 从同一 P1 续接。一次公开调用自动完成第 12–20 组串行 Fly，复用同一已封存场，每组读回三颗粒子终态。
  第 20 组位置偏差 −0.003063 mm，角度偏差 +0.037228°；角度超过 ±0.01°。累计 20 组后自动停止，未发布 P2。独立进程冷读该合同得到的最近合格工作点仍是原 P1。
  从原生回调独立重算，第 12–20 组的正向低场穿面角和随后正镜转折位置均与封存记录一致。第 15–20 组的 P2 电压改变量每次都达到冻结合同的 0.25% 步幅上限。逐步预测与实测的位置差小于 0.000942 mm，角度差小于 0.000195°。九次 Fly 共 319.275 秒，含准入和发布的调用历时 1711.854 秒。
- **已验证的 B–E 窄链**：冻结 K=24.5、y=−55 mm 工况的四组响应已发布。公开采样复用这四组，
  无新求场，659 个轴向点与 20,429 个场点的 Parquet 已冷读，写手已停止。
  清单 SHA256：`1388A90E9F2D35EAC726015E69B4ED5613770137D3E6A02606053A4C4CCA7E3A`。
  该证据仅覆盖场与采样，不证明整机飞行或工作点资格。
- **筛选边界**：1 mm 的历史样本仅供诊断，不能替代 0.5 mm 科学筛选合同；拒绝试点不能进入排名，
  也不能跨越该试点续根。单独的 `calculate(MirrorNativeDiagnosticsRequest(...))` 可诊断未合格的
  五电压方案；先验证周期，再决定是否做 L1，不等同于正式工作点。
- **数值与复用**：周期积分按原生网格分段并批量求值，不放宽误差容限。封存九个周期的单次对照
  0.843→0.080 秒，最大周期差 2.76e−11，最大斜率差 1.72e−12；不是端到端加速倍数。
  `workers` 默认 4，可显式调节；两条 E 续算各自有序。分层 PA 合成、原生停写与能量证据须独立核验。


区域碰撞实例采用同一套已合成层，不把 B/C/D/E 四响应伪称四个碰撞角色。区域入口通过
SIMION 官方 [instance_adjust](https://simion.com/info/workbench_program_extensions.html#segment.instance_adjust)
仅将不应使用的当前候选 `ion_instance` 置 0；按原 active-box 顺序只保留目标层，避免 PA halo
覆盖与电场责任区不一致。官方 [Multiple PAs](https://simion.com/info/multiple_pas.html#programmatically-controlling-pa-instance-priority)
及本机 SIMION 2020 `examples/bender_cut/bend.lua` 提供该支持路径（8.2，自 2017-02-14；2026-12-09 查阅）。
冷开只证明路径、网格和位姿；槽位不充当优先级证据，假对象测试不充当实际碰撞选择实证。
官方 [I341](https://simion.com/issue/341) 与 [I351](https://simion.com/issue/351) 说明加载 IOB 时
未精炼 PA 可触发 Refine 提示，普通 `.pa` 的状态不能仅由扩展名判断。区域 IOB 构建在载入后、
保存 Workbench 前将实际 PA 的 `refinable` 仅设为内存 false；冷开先预载同一对象并设 false，
再核重开后的对象身份与内存标志，不保存或改写封存 PA。该软件守卫及假对象回归不证明实际
SIMION 加载行为、无求场或源未写，首次受控原生运行须另行核验。
能量读回使用同一公共 recorder 的三速度／质量官方转换；显式经典动力学、原 1e-9 eV 门槛不变。

历史 prepared-run 的完成证据只从 manifest 绑定、当前字节经校验的已审阅固定版本读取，不依赖 Git 根；未知或篡改的证据不得作为已完成结果复用。
历史联合事件由 `msplatform.adapters.simion.mr_observations` 读取，公开入口为 `msplatform mr-recorded-event-report`。结构化比较必须有显式事件读取器。

现役公开 MR 工作点与原生条件计算写入显式注册的 Store；装配子阶段以同一 Store 返回的运行目录及清单绑定，不拼接旧目录。旧 `artifacts/components/multi_reflection_tof/` 与 `artifacts/assemblies/instrument_assembly/` 路径仅用于定位历史记录，不作为这两条公开入口的执行或恢复依据。

现行生产实现、科研配置、当前文档、Lua/PowerShell 资源及测试均已迁至规范组件、工作流、backend
和 `tests/components/multi_reflection_tof/`；旧项目目录不再保留活动文件或回退入口。
完整 MR 几何、固定镜、IP LP60 平移接口、原 ID/clock/6D/weight、未知终态、接触/损失及五质量
合同保持原实现。本次所有权迁移不重跑原生求解，不改变 N100 无 MR 到达时的标签、物理或资格边界。

The coarse-raw, corridor-qualification and response-bank entrypoints resolve code and scientific defaults from the selected Python's installed `msplatform` package. Their `WorkspaceRoot`, `ArtifactRoot` and `PythonExe` are explicit and independent; response workers retain separate admission, split logs, stop-dispatch and natural-drain behavior. Focused software regression passed 48 MR tests and 49 public-gate tests. No native solver or complete outside-install acceptance follows from those tests.

The symmetric coarse-raw, corridor-qualification and response-bank entries now additionally require an explicit `StoreRoot`. Their existing PowerShell scientific actions run inside `standalone_native_store`/`run_managed_stage`; Store schema-3 PA assets bind the exact member namespace, payload inventory and copied native-reopen evidence. Store claims protect materialization, pins and claims exclude GC, and interrupted atomic publication is recovered without rebuilding. Resumable corridor builds keep payload, scratch, response-recipe and exact member-recovery evidence inside their publishing Store asset; Store remains the only lifecycle/GC owner. Qualification retains independent worker stdout/stderr, child lease acquisition, first-error stop-dispatch and natural drain. Response-bank retains synchronous response calls and per-response logs. Historical PA evidence is unchanged. Focused verification passed 143 PA-cache, 19 qualification-runner and 12 response-bank tests. The real PowerShell inert response-bank vertical built eight native/detached pairs, published them, selected exactly eight detached runtime responses, then reused the bank with zero additional native calls. Store tests cover missing/tamper, independent missing members, exact response-member recovery, generation-to-seal interruption and consumer reuse. No commercial SIMION run or scientific qualification follows from the software fixtures.

Mirror L0/L1, exact-K and dual-Stripe remain independent typed requests in
[`inputs.mr_operations`](../../../inputs/mr_operations.py) through the shared `calculate` entry.
Use the [MR operating-point flow](#当前状态) above for a full calculation.
Each calculation takes explicit scientific JSON. Execution context, run identity and reservation are
supplied separately. The shared `run_managed_stage` and ArtifactStore own reservation, process binding,
split logs and terminal publication. `msplatform recover-store-stage` finalizes the exact identified
stage or publication. The native condition consumes the published Stripe result and passes its
admitted host context to the same entry.

Fixed-grid voltage correction, single-centre timestep convergence and bunch-pulse schedule
freezing use their own named typed requests. The application guards the exact manifest-bound receipts,
observation logs and selected configuration, and restores its `execution_request` and capacity-policy bindings
after an action rewrites scientific run inputs. Fixed-grid proposal-only outcomes remain visible
as `scientific_status` while Store execution `status=success`; the detailed correction JSON is
unchanged. Real solver-free fixtures publish N=100 pulse schedule success, reject a nonstatic
pilot without replaying recovery, and compare three sealed timestep runs. The three former
PowerShell owner entrypoints are removed; no native solver or new numerical qualification follows.

IP/Prism 的出口状态→局部新 source→新 native plan/Fly 生产入口已在 D1 实际退役。
当前实现保留既有记录的只读分析、孔径数学比较和 assembly-only replay；
这些功能不重新求场或飞行，原 run/合同/粒子身份不变。合法整机连续追踪仍从原始出生经公共 Assembly
执行，完整批次和受支持恢复不回退到旧重释。D1 定向测试覆盖旧请求在 Store 登记前拒绝、历史分析和
replay 正向路径；未启动商业求解器。

Engineering STEP export uses the shared `CadExportRequest` and an explicitly resolved
Component or placed Assembly. The retired SolidWorks writer is not an MR geometry,
field, flight or validation prerequisite. Historical native CAD deliveries remain
read-only evidence; they do not supply a new simulation-run-to-STEP entry or a
private publication/recovery mechanism. See [current STEP export](CAD.md#current-step-export).

The MR condition, COMSOL-corridor and three native corridor entrypoints now obtain their HostContext from the canonical four-root workspace resolver. Distinct payload roots therefore retain distinct artifact destinations without deriving distinct host ledgers; an explicit `MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH` remains authoritative. Real PowerShell regressions cover two payload roots, the environment override and native startup ordering without creating a host ledger or starting a solver. Native Refine/Fly, COMSOL Compute and CAD/GUI acceptance remain unexecuted for this closure.

Current MR corridor and field-lineage records no longer use total Candidate/Formal eligibility fields.
COMSOL corridor finalization uses the same checked window receipt to stage its scalar grid. A failed window
still prevents publication of every grid in that run.
Terminal execution, binding validity, retirement preconditions and downstream references remain independent checks;
old manifests are not rewritten.

`analysis.recorded_joint_trial` compares recorded trajectory representations. `components.multi_reflection_tof.centroid_probe`
retains the single-particle handoff residual, energy and angle calculations. Existing centroid projections remain
available through the manifest-bound historical reader. A new reconstruction requires the original producer,
input bindings and stopped-writer evidence.
`assembly.ip_mr_connection` owns the IP/MR component-exit identity check, while neutral JSON and exact-byte primitives
remain in `io`. The former analysis contract/energy modules are retired without aliases. Frozen input bytes, original
source/run identities, missing/tampered-record refusal, historical read-only behavior and scientific outputs are unchanged.
This ownership repair starts no native solver and grants no new field, flight, GUI or scientific qualification.

The native candidate condition and chain now forward the same verified workspace, artifact root and Python to every child that requires them. The condition reads new OA provider manifests and runtime receipts through their explicit Store result receipt, never by guessing the retired `projects` root; explicitly reused historical manifests retain their original identity, and condition context cannot override orchestrator arguments. The chain supplies its frozen composition plan and optional local scope to screening and workpoint children, and selects the provider's explicit COMSOL roots or native `HostContextJson` according to the frozen field request. Real PowerShell fixtures cover the actual child calls, OA component-only publication, required-parameter rejection and tampered native-context refusal before flight. Scientific inputs, thresholds and numerical parameters are unchanged; these software fixtures do not launch SIMION/COMSOL or grant native, GUI or scientific qualification.

Native condition registration enters `msplatform.applications.mr_condition_execution.run_condition`; the public ordered-condition entry is `msplatform mr-condition-grid`. `ArtifactStore`, `standalone_native_store` and `run_managed_stage` own the parent reservation, native stage, terminal publication and public recovery; the PowerShell actions no longer call `New-RunPackage`, old capacity sessions or private manifest/failure writers. The registered `ArtifactRoot` selects the Store. Safe-exit now uses the condition's existing OA–MR broker and canonical `run_oa_mr`, consumes the returned Store `manifest.path`/`run_directory`, and no longer invokes `oa_mr.ps1` directly or reconstructs an Assembly path. New prism coverage/continuation executes in that same condition scope: the condition action pauses after safe-exit, the two scientific actions publish their own native stages under the existing parent, and the condition resumes with their exact Store manifests. Their former independent PowerShell entrypoints are retired. All scientific children use the active Store; a context carrying retired `legacy_artifact_root` is rejected before registration. Campaign recovery reads the saved condition result and manifest-bound workpoint handoff, then follows the explicit workpoint manifest and iteration lineage without reconstructing component or Assembly run paths. Campaign conditions return manifest-bound result receipts, retain their existing identities and stop new dispatch at the first failed condition. The candidate chain now also runs as a nested native stage: the condition freezes a candidate handoff after the workpoint, invokes the candidate scientific action with explicit source-run terminal/OS guards, and finalizes its condition summary from the candidate Store manifest. Historical flights lacking the standard source-z output are analyzed inside that candidate stage under their original logical child IDs; the independent source-z runner is retired. Workpoint iteration is also a nested scientific action: its serial OA–MR JSON requests execute through direct `run_oa_mr` calls in the parent Python Store context, and candidate TE1 reclosures use the same explicit workpoint-manifest handoff. Fixed-grid audits, all three candidate bunch-source publications, native corridor bunch screening, and both COMSOL/SIMION field providers now publish their own native stages through that same broker, retaining source guards, independent host leases and original scientific inputs. Screening cohorts recursively use the nested OA–MR broker; screening and field consumers use the returned Store run directory and manifest rather than reconstructing legacy paths. Provider stages retain `solver_review` or request-declared retention and their compiled byte commitments, while field actions seal all PA/window payloads in the Store manifest. The outer reservation still uses the stage-policy default unless the existing condition context explicitly declares a larger integer `native_store_budget_bytes` for the total nested workload; a smaller or non-integer value is rejected before Store registration. No standalone OA–MR subprocess parent, nested standalone provider parent or cross-process parent attachment is used. The workpoint's staged-compose retirement consumer is now read-only: existing retirement receipts are verified, while live payloads remain with their current owner and no deleted wrapper, apply, lease rotation or `finalize-ready` mutation is performed. Solver-independent Store/process fixtures cover prism, workpoint, OA–MR broker, fixed-grid/source leaves, screening/cohort recursion, provider retention/budgets, exact payload manifests, candidate success, child failure and idempotent reopen without commercial native execution; real MR fields, Fly, GUI and scientific qualification remain unexecuted.

OA–MR resource-profile discovery now enumerates only native runs registered in the current explicit `ArtifactStore`. The Store owner passes its root directly to the scientific controller, and OA–MR requests no longer transport a separate legacy discovery root. The existing verified-run reader remains the sole profile validator: foreign-store paths, mismatched run identities, missing manifests and modified profiles yield no observation. Scientific inputs, profile contents, fixed partitions and recovery behavior are unchanged; this is solver-independent Store/dispatch wiring, not native execution or scientific qualification.

The Store migration regression fixtures now isolate private host contexts from an inherited parent GATE
lease without weakening the production cross-ledger check. The workpoint scientific-child broker helper
is defined before its first provider call; completed-provider reuse still performs no solve and protects
its source. Bunch-source publication and trajectory-recording contracts assert the Store-owned terminal
and frozen recording authority rather than retired retention/capacity calls. These are solver-free
regression repairs; native fields, Fly and scientific qualification remain unchanged. The six direct modules
passed 115 tests with one existing skip; no commercial native process was run.

Cox--de Boor basis evaluation now shares local recursive subexpressions through a per-call dynamic calculation. A content-keyed cache bounded to 65,536 entries covers the measured 42,542 distinct canonical edge/parameter pairs without unbounded process-global growth. On the unchanged `simion_candidate_two_zone.json`, one local original/dynamic pair took 3.702478/1.559438 seconds; the subsequent cached cold/warm pair took 1.237612/0.187433 seconds. Every version produced the same 50,282-byte canonical resolved-geometry JSON, SHA-256 `05b1adb00d9f1dee678be0119d391f1e3caa11b9899bc2192c17dc543abfae6c` and geometry fingerprint `6b71d29c5af6f9aff5f5ceb644c8046afd1b16980a51f5f3c771476876e89f18`. These are controlled local software measurements, not full-gate timings, changed physics or native qualification.

The native static-field PowerShell scientific action resolves implementation resources
from the installed package and obtains workspace, Python and host policy from
an explicit HostContext. Unapproved compilation remains pure and needs no package;
approved production requires the parent Store `PackagePath` and derives its run identity
from that package. Prepare, metadata binding and validation use isolated installed Python
calls without checkout-root discovery or `PYTHONPATH` injection. Native source guards,
GEM/Refine/crop operations, host leases and failure closure remain in the scientific action;
its closeout writes only `summary.json`. Retention, terminal publication and capacity sealing
belong to the parent Store, not a second provider ledger or manifest writer.

The seven affected workflow resources now resolve the default MR candidate contract beside the
installed package resources instead of reconstructing a checkout `src/msplatform` path. Explicit
contract overrides, verified input copies, source hashes and continuation comparisons remain
unchanged. Native composition also uses the same isolated `python -I -B -m` boundary as prepare
and binding; direct child-process negatives prove that same-named modules in both the working
directory and `PYTHONPATH` cannot replace the installed provider. No native solver was started.

The mirror/Stripe, single-centre timing, source-z, segmented-prism and bunch-source PowerShell
entries now require explicit `WorkspaceRoot`, `ArtifactRoot` and `PythonExe`. They resolve
execution resources, default scientific contracts and audited source copies from that Python's
installed package; the target operating-point parent forwards the same three values to both
children. Python calls use `-I -B`, with no checkout `.venv` or `PYTHONPATH` fallback. Scientific
inputs, numerical controls and host-lease ownership are unchanged. Eleven real PowerShell
missing-input preflights rejected foreign `PYTHONPATH` code without creating artifacts, and the
seven directly affected modules passed 151 tests with 14 existing external-evidence skips using
a temporary installation of this checkout. No native solver or scientific qualification follows.

The COMSOL-corridor, downstream fixed-grid/iteration, IP/prism-distance, bunch-screening and
resolved-CAD entries likewise require explicit `WorkspaceRoot`, `ArtifactRoot` and `PythonExe`.
Their direct Python calls use `-I -B` and the selected installed package; audited source copies,
scientific defaults and child entry points resolve there instead of a checkout `.venv` or
`PYTHONPATH`. Corridor finalization and IP/prism analysis therefore consume the selected installed
implementation while retaining their run-local source/resource evidence. Native arguments,
host/capacity leases, checkpoint recovery, source protection and historical retirement verification remain owned
by the existing mechanisms. This wiring change grants no native solver or scientific qualification.

All IP/prism preparation, contour and replay resources now resolve from the selected installed/frozen
`msplatform` provider. `freeze_code` no longer accepts or scans a checkout and no retired
`common`/`projects` module closure is collected. The complete 32-test distance-study module passed with
a temporary local installation, including its real PowerShell runner and missing-resource controls;
no native solver was started.

## Installed native static-field provider

`msplatform.applications.mr_native_field` compiles the native field request, while
`msplatform.adapters.simion.native_corridor_plan` supplies SIMION geometry and grid planning.
`msplatform.applications.mr_field_execution` selects the installed provider action;
the former analysis copies are retired. Scientific geometry, voltage authorities, level reuse and no-Fly scope are
unchanged. This ownership migration does not launch SIMION or grant a new field,
trajectory or scientific qualification. Its PowerShell execution owner now loads
host admission, budgeted processes and lifecycle support directly from the installed
execution resources and requires an explicit Python selection instead of defaulting
to the checkout `.venv`. The execution helper root is resolved beneath that installed
package; SIMION Lua companions remain under its backend resource directory. The former
FullJoint consumer closure and its forwarding route have been retired; current interface
preparation does not start particle propagation or claim native solver execution.
Existing host-state overrides, native input guards,
failure closure and frozen scientific inputs remain unchanged. The 14 runner
methods passed with 24 successful records; this software check did not launch
SIMION or complete ordinary-install field production. The PowerShell execution
owner, crop adapter and Dirichlet builder now also live in the installed SIMION
backend. Downstream-workpoint and candidate-chain callers select that
same owner; the candidate chain requires explicit Python. Their former project
entry and common Lua dependencies are removed without a forwarding duplicate.
The Changed-selection regression now names the installed runner too; its original
five consumer-routing cases passed in 1.126 seconds after the migration.
The exact `4daf5458` Changed run `44732682334` passed all selected stages in
9 minutes 20 seconds, with Repository skipped. Earlier RF and MR failures are
retained as distinct source-epoch results, not combined into whole-P4 acceptance.

## Installed resolved-CAD owner

`applications.mr_cad_delivery` admits the frozen MR assembly and starts the owned CAD operation.
The MR component owns exact pose and electrode semantics. `adapters.solidworks` performs native
creation, reopening and exchange. `results.mr_cad_delivery` verifies and republishes admitted CAD bytes.
A controlled software process verified the Store, broker and worker handoff. Commercial CAD reopening is pending.


The frozen Repository run at `8c3fe6a1` failed the scalar resource pin and six
Lua cases. One fixture still rejected supported stored boundary cells; five
consumers exposed a real cache bug when the public serializer omitted declared
dimensions. The shared adapter now derives cache dimensions from each opened
PA header, validates any declared dimensions against that header, and retains
mask/grid identity, unknown-support, sheet and finite-value checks. The original
resource-origin and missing-resource refusals remain. The complete module passed
103 tests in 161.156 s on the isolated `c369f180` successor, with its full source
inventory unchanged. Native synthetic probe `a5063b8723e4` exercised the exact
`ca02c184...` adapter: 32 numeric positives, twelve outside refusals, five unknown
refusals and one header mismatch; both writers exited and the capacity lease
released. This qualifies those API cases, not Fly, field accuracy, full MR or
Repository acceptance. The original frozen Repository failure remains recorded.

Native response-bank input freezing now admits only the current Store native-stage run shape,
with an active `store_native_stage_capacity` receipt exactly matching `paths.artifact_root` and
manifest-bound run/project/mode/config identity. It no longer infers owners from legacy
`artifacts/components|assemblies/<owner>/runs` directories or accepts the historical enabled flag
as a new-run credential. Missing/mismatched evidence and arbitrary directories fail without output;
explicit historical frozen-input manifests remain read-only. New corridor/provider configs and
native workers no longer write or transport `capacity_ledger_lifecycle`.

The native corridor runtime, Fast Adjust family builder and assembler now live only in
`msplatform/adapters/simion/resources`. The current OA–MR continuous stage loads
that installed owner; MR supplies its research parameters and geometry, while guards,
continuation admission and native family construction retain their existing behavior.
Dependency declarations use the scientific-core provider instead of the retired common
or MR project paths. Focused frozen-consumer tests cover this migration; complete
integration, ordinary-install and applicable native acceptance remain separately bounded.
OA–MR resolves `mr_transport.lua`, `mirror_cycle_counter.lua`, `run_iob_flight.lua`
and `build_native_corridor_iob.lua` from the installed adapter. Its default
scientific contract is packaged with the canonical MR component. The native-system
operation is owned by `msplatform.applications.oa_mr`; sealed timing diagnostics use
`msplatform oa-mr-timing`.
fixed-mirror/Stripe evidence readers and mirror Candidate receipts belong to the
canonical MR component. The detached-provider fixture consumes these same frozen
installed owners rather than project production paths. Scientific bytes, thresholds,
run identities and native qualification boundaries are unchanged. The migrated
module/consumer selection passed 228 tests with 20 explicit unavailable-evidence
skips; Ruff and the affected PowerShell parsing also passed. Complete OA–MR and
dependency acceptance remain separate from this focused result.
The bunch-screening entry likewise loads the installed corridor support and
requires explicit Python or `SIMULATION_PYTHON_EXE` before reading scientific
inputs. No native solver or full-chain acceptance follows from this ownership migration.

本页维护MR分析器的当前设计、资格、有效证据和开放动作。操作由[项目入口](../README.md)导航，
推导见[理论索引](theory/index.md)。完整接口迁移、已完成研究、实现修复及原始证据链接冻结在
[文档收口里程碑](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261026__assembly-documentation-consolidation.md)，历史语气不作为当前执行指令。

项目门禁由[mr_verify.ps1](../../../../../tools/repository/mr_verify.ps1)进入，逐测试输出耗时并保留失败传播；
不同门禁等级和实际选择范围仍以该入口为准，不把软件门禁通过当作求解或科学资格。
现役门禁与需要外部工具的入口使用显式 Python 和安装版执行资源。COMSOL corridor 与响应工作器传递已准入的 HostContext，
保留租约释放、独立日志、首错停止派发及已启动工作的自然退出。局部或分段研究的记录不能当作连续原始出生飞行，
软件回归也不替代原生验收。

历史联合工作按职责归属：束团源准备由 `msplatform.applications.mr_bunch_source` 负责，线事件由
`msplatform.adapters.simion.mr_observations` 读取，IP 装配与连通性由 `msplatform.assembly` 校验，
MR 事件分析由 `msplatform.analysis` 负责。历史飞行的 Store 结果由 `msplatform.applications.joint_analysis` 发布，
进程边界归 `msplatform.execution`。已退役的 `msplatform.workflows.prepared_joint` 不再是入口。

The corridor exporter freezes the [shared scalar sampler](../../../../../docs/COMSOL_BACKEND.md#saved-assembly-scalar-export)
with its native sources while retaining its own half-domain mapping and conductor
policy. Its isolated-resource test checks exact frozen bytes and missing-helper
refusal; this software change does not rerun or qualify an MR field.
The native-corridor runner test now checks the canonical cache module in its actual `-m` invocation.
The full-response inventory, probe ordering, physical mapping, capacity and cleanup assertions remain;
this corrects a retired-path expectation, not a native geometry or field result.
The public [COMSOL geometry projector](../../../../../docs/COMSOL_BACKEND.md#complete-assembly-geometry-stage)
now translates the canonical extruded YZ polygons used by the complete OA–MR
Assembly, retaining the original 45 members, 41 scientific groups and instance
poses. Its pure consumer checks representation and refusal boundaries; actual
COMSOL construction/selections, installed polygon execution, common fields and
continuous flight remain open. It does not change the physical MR design.
A controlled native diagnostic reproduced a stopping-callback observation later
than the actual terminal state. Generic pending, advancement/terminal confirmation
and raw candidate serialization now belong to the installed SIMION resource
`scientific_event_reconciliation.lua`, loaded only through the explicitly frozen
`reconciliation_path`; ordinary and prepared-joint materialization bind its file
identity with no checkout fallback. MR retains its prism, mirror/counter and
strict detector-contact rules. Rejected/unknown candidates preserve both original
endpoint states and callback-entry splat, while true terminal 6D/time and the full
cohort remain unchanged. `analysis/mr_observations.py` retains these raw rows separately
from accepted science, and measured population classifies an unconfirmed
detector-stop request as unknown, not detection. Plain-Lua and original-consumer
regressions cover immediate/delayed stops, normal termination and contact; no new
native Fly has been run for this reconciliation, so historical records and
instrument qualification are unchanged. See the
[integration evidence and limits](../../../../../docs/INTEGRATION.md#mr-observation-and-stopping-callbacks).
The canonical MR component now owns `drive.scientific_group_voltages`: candidate,
mirror, detector and shield authorities determine scientific group voltages there.
Both existing OA-MR and IP-MR model consumers use that projection; SIMION retains
exact native-group coverage and target binding checks. Six actual integrated model
parents passed in 98.152 seconds with unchanged sources, including signed voltages,
missing mappings and native-label permutations. No geometry or voltage policy was
changed. Targeted direct-wheel and sdist-rebuilt consumers on `c49aced1` imported
the installed module and passed its 22-group projection with author-tree reads
denied; 576 runtime members matched the frozen source in each arm. The provider
declares its complete package as a frozen source closure; applicable frozen-worker
execution, native qualification and complete MR acceptance remain open.
Joint-flight and IP/prism preparation now read structural IOB containers from the installed SIMION
resource owner. Frozen dependency declarations follow that same owner while retaining the original
template bytes and PA placeholders; opt-in native tests remain separately reported.

工作点控制与恢复的软件回归保留 checkpoint／compose／S-local 的逐案隔离、真实 controller 调用、
原 owner 字节绑定、首错传播、超时后进程树退出及正常工作的自然收尾；这些是软件边界，
不替代原生停止、恢复或科学资格。旧夹具的历次性能及失败证据见
[测试证据](../../../../../../artifacts/projects/parallel_mirror_dual_stripe_mr_tof/scratch/20261101__runner-fixture-cost/agent5/READOUT.md)
；这些定向历史记录不代表完整 MR 或全仓门禁结果。

## 科学核心 P1 接线

`msplatform.analysis.mr_event_analysis` 直接调用 `msplatform.analysis.peak_metrics`；
回归在拒绝旧峰形桥导入时执行真实 KDE，保持原适配及拒绝行为。
`config/ion_processor_dependency.json` schema 2 只声明当前 IP 电压投影依赖。
`provider_voltage_schedule` 指向 SIMION 适配器内的 `resources/native_drive.lua`；
电压投影、IP/Prism距离研究与冻结integration均校验并冻结该同一资源，不再读取已退役项目Lua副本。
时序编译直接使用安装IP component；原仪器时钟、15电极顺序及冻结输入内相对路径不变。
联合与分段研究的科学事件CSV writer现直接冻结安装SIMION backend资源，原运行内别名与记录语义不变。
本轮跨 RF、OA、布局适配和 MR 的 78 项行为测试通过（7.326 秒）；
其后 joint-flight、依赖及路径相关 16 项测试通过（7.465 秒）。
这些结果验证软件接线与来源，未新增飞行、场求解或科学资格。
普通PA的头部读取、分块校验与仿射组合现已迁到`msplatform.adapters.simion.standalone_pa_composition`；
原生场provider、IP/Prism诊断、距离研究和PowerShell冻结路径直接消费该实现，旧项目模块已退役。
普通`.pa`格式、电极标志、sidecar与失败语义保持；此迁移不启动SIMION，也不授予场精度或科学资格。
IP交接、实测源及实测分析现直接调用`msplatform.analysis.particle_census`；旧公共census桥退役，
92项相关回归覆盖完整ID、权重、未知终态与RF冻结缺件拒绝，未新增原生或科学资格。
峰形、刚体变换与中立状态消费者均直接调用安装canonical实现；三份旧公共桥删除，门禁仍覆盖原消费者范围。

IP/Prism 距离研究的 `freeze_code` 显式冻结规范核心与 schema，并保留实际仍调用的
`resolve_assembly`、`release`；调度职责由 `msplatform.execution.simion_dispatch` 承担，
run package、容量与终态发布由共享执行层和 ArtifactStore 管理。机器合同校验直接使用安装实现，
仓库路径边界与科学校验保持分离。
runner 使用所选 Python 的 `-I` 安装实现；准备仍冻结并校验完整源码闭包作为证据，
但运行时不以该快照或宿主 `PYTHONPATH` 替换所选安装。
MR 距离研究整模块 30 项及 IP 隔离 probe 1 项通过（17.414 秒），包括真实冻结源码、
核心来源、缺文件拒绝及原 source/clock/velocity 断言；这是软件验收，没有重跑旧局部物理。

### COMSOL corridor 操作边界

同网格改压 provider 的 `compile_request`、准备、已完成 provider 解析与收尾现由安装包
`msplatform.applications.mr_corridor_field` 与 COMSOL adapter 协同执行。受管原生入口
`src/msplatform/applications/resources/run_corridor_field_provider.ps1` 加载当前安装资源。
四个 MATLAB 文件 `solve_mr_corridor_field.m`、`update_corridor_workpoint_voltages.m`、
`export_corridor_scalar_field.m`、`classify_corridor_conductor_voltage.m` 均归 `msplatform/adapters/comsol/matlab`。

MR owns its physical geometry, electrode authority and scientific constraints.
The installed `msplatform.components.multi_reflection_tof` holds the
domain contracts and response authority. SIMION GEM emission, collision-overlay
geometry, native grid validation and ordinary-PA byte forecasts belong solely to
`msplatform.adapters.simion.mr_geometry`; their former component implementations
are retired without aliases. Candidate permissions, binding/manifest checks and
historical retention readers remain in the existing COMSOL backend boundary.
The neutral physical resolver consumes explicit OA authority in the MR component;
native layout validation remains in the SIMION backend. Neither migration registers
an empty MR provider or qualifies a new field/Fly.
The ideal first-prism contract, hard-boundary prism mathematics and drift-phase
contract are owned by the installed MR component modules `prism_l0`,
`prism_analytic` and `msplatform.contracts.drift_phase_contract`. Research consumers and source
freezers select these sole implementations; the original reference-only,
face-order, charge and return-phase restrictions remain unchanged.
This ownership move does not qualify finite fields, native transport or full MR.
The segmented prism runners record the complete prism/phase triad in their audited
source inputs. Their existing live-code execution mode remains unchanged; those
audit copies do not constitute execution from a frozen source tree.
The scalar field consumer Lua belongs to `msplatform/adapters/simion/resources`.
Its default closure now accepts the selected instance and world position and returns
three PA voltage gradients; the actual MR Program assigns those reserved values.
World E is rotated into PA axes before multiplication by local pitch and scale.
Raw `(V, Ex, Ey, Ez)` sampling, field data, support masks and ordered windows remain
unchanged. New preparations freeze the current Program and adapter together;
historical frozen pairs remain intact. Source/frozen regressions passed 104 parent
tests and 347 records in 160.260 test seconds (169.316 guarded wall), with actual
Program callback and lint checks. The actual measured-source callback harness
also passed with original IDs and absolute clock. Separate ordinary wheel and
sdist-rebuilt environments passed selected joint/HS1/scalar consumers in 251.336
guarded seconds; both contained 526 matching runtime files and denied source-tree
reads. Full installed-parent and representative full MR native acceptance remain
pending. The controlled N=1 native
calibration and its limits are recorded in the [integration evidence](../../../../../docs/INTEGRATION.md#当前单反射原出生与追踪入口).
旧 `simion_candidate_reference.py`、`static_field_binding.py`、`mirror_geometry_parameters.py`、
`analyzer_candidate_geometry.py` 已退役；所有活动消费者直接使用其新 owner，不保留转发。
backend/component 均无 `projects.*` 或 `common.*` 依赖；
收尾 retention/manifest 与 solver-review 退役生命周期由 `msplatform.execution` 提供，
COMSOL backend 不持有 subprocess、ctypes 或环境生命周期；不使用回调注入或第二 CLI。原生脚本继续核对源 MPH
改压前后电压、活动网格与 solver 控制，只清除所选解数据并单次 `runAll`，随后导出基础窗及
全部有序细分窗；`field_v.pa`、`field_valid.pa`、receipt 与无轨迹资格语义不变。
本轮只迁移纯编译／准备／收尾及原生资源，没有启动 COMSOL、实际 Compute 或新增场／GUI／Formal 资格。
prepare 现沿公共源码冻结机制把 `msplatform` Python 闭包及 JSON／MATLAB 资源写入 `inputs/code`，
并将 plan 的 MATLAB 资源目录改为 run 的 `inputs/`；Child 因而消费已复制的四个项目 MATLAB 文件，
finalize 通过公共导入根从 `inputs/code` 加载 Python，而不是当前 editable 安装。回归实际删除准备时的
原 MATLAB 资源目录，并在隔离 Python 进程中完成冻结代码收尾；准备后原安装移走或更新不会改变该闭包。
当前原生入口的 prepare/finalize 由显式选择的 Python `-I` 安装实现执行，冻结闭包保留为来源证据；
workspace、artifact 和 Python 均显式输入，不再由 `repo_root` 选择 `.venv` 或公共启动器。
最终完整 Static 为 1785 项、3 failure、20 error、12 skip；这些失败均来自尚未同步的
`integrations` 旧 binding/Lua 引用，由主 Agent 在 integration 边界处理。MR 内定向及完整门禁
未留下其他失败；该结果不冒充完整 Static PASS。

## 当前决策与完成边界

两Prism分段诊断的阶段B只使用`stage_b_p1_exit_to_p2_low_field_reference`；旧的pre-reflection／Stripe入口别名已退役，
实际阶段终点、后续镜转折／Stripe传播算法及序列化字段不变。

无消费者的`write_geometry_receipt`文件写入包装已退役；中立`geometry_receipt`及物理几何指纹保持，现有指纹回归通过。
`select_runtime_response_bank`本轮保留：bank来源身份仍绑定整个模块，直接删包装会使未来昂贵缓存失效；未改既有身份规则或历史资产。

主设计为对称会聚双镜、五次项偏置Stripe及保留实体的接地线性Stripe。
MR拥有Prism、镜组、Stripe、检测、系统布局约束与匹配判据；跨项目装配和联合执行由
[统一集成](../../../../../docs/ASSEMBLY.md)拥有。独立器件通过不授予MR资格。

| 科学对象 | 当前可支持结论 | 关键限制 |
|---|---|---|
| 原生SIMION候选 | 自动闭合、冻结场消费与高斯N100工程结果可用 | 未取得大样本、全程数值或Formal资格 |
| 同输入COMSOL场复现 | 同几何／电压求场及受控N13已完成 | N13为0/13检测，未获得空间闭合或性能复现 |
| OA／IP组装接口 | 准备及执行主体迁至直属集成，保留提供者物理合同 | 新机械接口、纯回归与任意拓扑支持不能互相替代 |
| IP局部双透镜研究 | 已完成负结果及默认文件重放 | 存在连续几何穿杆疑点，原生到达数不是物理收集率资格 |
| GUI／CAD | 既有加载包及STEP交付保持其原证据 | 不自动覆盖新几何、场或第三方软件验收 |

2026-10-21用户将工作转向同源八极导引接OA，IP碰撞调查暂停。
后续已授权的具名状态交接与迁移验收以集成记录为准，不因它们完成而自动恢复旧IP优化或大型联合研究。

固定硬件 Stripe 联合试验由[工作点计算](../stripe_operating_seed.py)的
`_fixed_hardware_joint_trial_at_turn`构造。已删除无活动调用或动态注册的
`_fixed_hardware_joint_trial`；其余转折位置推导与试验构造路径保持原实现，资格仍以上述证据为界。
该清理通过语法、Ruff及82项既有求解器无关回归；没有新增原生求解或GUI／CAD资格。

`msplatform mr-mirror-family` 在现有 Store 中发布解析镜族与映射选择。Exact-K 和 Stripe 消费同一受管镜族记录；旧资格记录可追溯，不能作为现行镜族输入。
固定硬件镜点的六字段不可变值型 `FixedHardwareMirrorPoint` 由 MR 组件的 `mirror_family_receipt.py` 拥有。
固定网格handoff与Stripe seed共用它，handoff不再反向导入求解器。字段、构造顺序、数值和worker序列化保持，
镜族来源由 `ManagedMirrorFamily` 校验，Stripe 算法沿用相同的物理参数。

## 统一组装迁移任务

OA／IP准备、普通OA→MR飞行及prepared-joint执行已切换到直属
[集成状态](../../../../../docs/INTEGRATION.md#oaip接口准备与绑定)对应入口，旧公开准备／trial入口已删除。
MR继续提供真实几何、场、匹配与执行科学合同，不保留第二套跨器件组装器。

IP替换场计划接受成功封存的`instrument_assembly/accelerator_interface_preparation`准备结果，
同时保留原MR owner的合法历史准备资产；准备receipt及各实际消费记录仍按原封存合同验证。
该接线修复不代表已求场、飞行或取得科学资格。

实测IP→MR源和分析复用公共粒子源的六维速度投影与母群census。原ID、时钟与转交状态继续保留；
完整母群权重可得时分别报告全链与转交条件下的加权效率，历史缺失母群权重时全链加权结果不可计算。
未知权重或未知终态不推断为单位权重或物理损失；软件诊断完成不授予整束性能或Formal资格。

prepared-joint组件及工作点采集消费接口准备记录时，直接调用公共manifest的唯一记录校验，不再导入integration准备CLI。
仍要求原instrument_assembly／accelerator_interface_preparation成功身份，以及实际消费路径的唯一记录、字节数和SHA；
不把MR旧参考入口允许的interrupted状态或run-config内记录混入这一合同。
新进程回归在禁止加载该integration CLI时实际导入组件并校验记录；此依赖调整不改变场、粒子或恢复判据。

### OA→MR 运行组装合同

作者显式给出完整`CompositionPlanPath`；`LocalScopePath`只能从同一冻结父plan派生局部范围。
几何、源与IOB消费同一直接位姿，局部源只变换一次；不从历史focus或实例名称再推导位姿。
MR几何、网格、源和科学诊断保持提供者局部frame，父装配映射由实例直接位姿表达。

`msplatform mr-condition-grid` 接受显式 `--composition-plan` 和可选 `--local-scope`。
工况网格在 Store 冻结原输入及字节身份。工况子运行登记同一份装配和局部范围，组装校验负责验证两者的物理关系。
恢复使用同一 Store 的明确 manifest 与 checkpoint 文件记录，随后核对来源、版本与工况顺序。

恢复及下一条件启动前核对上述身份，源文件或冻结副本缺失、内容变化、路径切换，以及scope有无变化均停止，
不会递增新attempt或用新输入续接旧条件。缺少装配输入身份的旧checkpoint不能自动补写或追认；需用显式输入
建立新campaign，保留原记录。完成／中断／重试、精确K的OA provider复用及原有工作点恢复规则继续生效。
轻量回归运行真实默认condition至输入冻结边界，并在首个物理阶段前停止；这不新增原生飞行或Formal资格。
当前condition/campaign另由真实Store managed-stage夹具覆盖成功、失败、首错停派、冷读和公共恢复幂等。新OA provider仍沿用相同K作用域和runtime checkpoint身份；新receipt指向实际Store native stage，旧checkpoint只按显式manifest恢复，不搜索新根。

OA→MR旧renderer的`native_system_geometry.resolve_accelerator_iob_origin`显式请求OA component1，
校验已部署plan3中的原整数电极表；OA当前component3默认保持，混版与未知版本继续拒绝。
该具名旧消费边界由MR所有者最迟P4随MR科学组／后端迁移退出，不转换或改写旧父plan。
本次软件修复保留原端面、frame、相对旋转、间隙及输入字节检查，不新增原生或几何资格。

当前OA renderer要求OA相对MR的旋转为identity；父装配共同平移／旋转的支持范围按实际冻结对照判定。
IP路径保留native轴置换限制，不能据共同刚体回归声称任意相对角、任意多IP／MR拓扑可用。
真实端面、截面及电极表来自提供者；MR完整组件视图包含镜、Stripe、Prism、屏蔽和detector的20个物理电极身份，
不以PA编号、数值marker或机械端面替代完整驱动与场验收。

OA→MR的原生功能与两代完整批恢复已有证据，结果统一见
[联合飞行状态](../../../../../docs/INTEGRATION.md#历史-ipmr-记录分析)。
旧173601及恢复run的manifest未完整登记父plan／local-scope，不能追认其配方身份已完整绑定；
当前owner已补齐永久输入角色及篡改拒绝。恢复不改写原记录，也不以重复Fly修复统计或发布问题。

关闭条件是OA与IP各自在冻结输入下完成几何／驱动／场及相称原生行为对照，明确相交和净距检查范围。
`pulse_held_rf_zero`不升级成全程动态RF／碰撞耦合；原ID、母群损失、实际6D与绝对时钟始终保留。
接线与迁移进展只查[直属集成状态](../../../../../docs/INTEGRATION.md)。

实测源`measured_component_source.py`的JSON读取与有限实数表示检查现复用公共`strict_json`，
删除同义私有读取器与质心目标的finite helper；重复键、非有限字面量和溢出输入失败关闭，仍接受UTF-8 BOM。
物种、单位、实际能量账本、原ID、母群及绝对时钟的科学校验不变。纯分析同输入对照中，
质心目标完整结果相等，实测源receipt及11个生成文件逐字节相等；实际入口的非法输入与BOM回归
见`tests/analysis/test_measured_component_source.py`。此结果不新增原生运行或Formal资格。

实测源测试曾将原样复制的母群CSV绑定到Windows默认CRLF的固定SHA；同值LF夹具会误报失败。
现将交接夹具默认字节明确为LF，复制件按实际输入字节和SHA核对，四个生成文件仍保留原固定SHA。
LF／CRLF两臂均通过真实handoff→materializer入口，母群字节及身份保持，六份生成／状态文件逐字节相同；
冻结后仅改换行仍在创建输出前被拒绝。两测试模块38项通过（0失败／0跳过，12.450秒），Ruff通过；
生产源码、复制策略和SHA验证未改，未运行商业求解器或新增物理资格。

消费者审计另确认`prepare_accelerator_interface.py`私有`_write`没有活动调用或回调，已删除该函数，
保留仍被实际接口消费者使用的整个模块与独立入口。此删除不改变冻结历史源码或输出；
不能把仅测试引用、独立CLI或动态用途不确定的其他符号一并退役。

镜周期诊断的数值比较与冻结探针解释归组件 `mirror_period_comparison.py`，
SIMION 原生日志解码归适配器 `mirror_period_observations.py`；两者只读已有输入，不启动飞行。
原独立 prepare/analyze CLI、FLY2 writer 及无消费者的两套探针构建器已删除，无兼容入口。
`results/mirror_real_field_period_comparison.json` 仍是历史记录名；工作点校验、条件和
Stripe handoff 继续按原 manifest/哈希读取，不重写结果或因此授予工作点资格。

固定网格电压修正要求来源显式声明既有gamma operator，并与实际one-point／chord输入身份一致；
未知、缺失、部分native或矛盾身份不再默认按sampled解释。PowerShell端点选择消费同一Python校验器，
合法native／sampled及原权威gamma保留；旧证据不足时须从原冻结测量输入重建修正分析，不自动求场或改父记录。
现有模块19项回归通过（公开墙钟10.197秒），包含真实PS参数装配及错误传播；未新增原生或科学资格。

原`analysis/cad_pose_contract.py`实际只服务机械坐标回归，没有生产调用或CLI，现迁到
`tests/test_support/cad_pose_contract.py`，唯一测试导入同步切换；不保留生产转发。
仅模块说明改为独立测试参考，去除该说明后AST相同，变换计算未改。
`config/cad_to_theory_frame.json`及CAD证据保持，机械中面映射与逆变换仍由独立参考验证。
这明确其长期验证归属，不把测试实现当作当前CAD生成入口。

## 加速器接口与整机暂停边界

独立加速器可选OA或IP，器件来源与实际父plan均须显式绑定。IP使用实测出口状态交接，
不是在同一次Fly内连续积分HP捕获／冷却到MR，也不能用缩放速度补能量匹配。
IP峰形必须绑定真实共同提取脉冲，不能沿用OA零出生时钟、逐粒子扣除交接时刻或伪造零脉冲。

| 具名历史链 | 已有结果 | 结论边界 |
|---|---|---|
| 原97出口IP联合链 | 100母群含3上游损失，19检测、78下游损失；旧源脉冲相对KDE FWHM 15.717136 ns、R≈24280.5 | 质心闭合不等于整束匹配；不是零交叉新源或Formal性能 |
| 524 Da真实多极杆→IP→MR | 100母群为19上游未交接、61下游损失、20检测，timeout为0 | 状态／时钟链功能闭合；IP原0.81捕获／提取门限failed保持 |

前者见[联合母群里程碑](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261017__ion-processor-closure-and-joint-population.md)，后者见
[真实状态交接](../../../../../docs/INTEGRATION.md#真实多极杆ip状态交接)。不同源、场、工作点与母群不能混并。

零交叉实测源的大型重新闭合研究按2026-10-20用户决定暂停。185918完整场对照未复现先前NaN，
但仅证明该具名数值设置下全量有限；不是几何／场收敛。被冻结的部分失败、中断与准备工作不当作完整飞行。
IP后续方向是实际横向相空间与慢轴返回匹配，不能只调平均能量、缩源或裁尾代替。

## B/C/D局部研究的有效边界

`dual_stripe_l0.clean_phase_effective_slow_action` 是测得 Cartesian 状态的 L0 slow-action 唯一科学计算。两个现存观测调用共用该实现，保留 x/vx、原慢能残差与输入不变性；实际三维电势及整条轨迹的资格由各自验证提供。

轮廓、局部时间焦点、孔口筛选及默认回放见
[局部里程碑](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261020__ip-bcd-local-focus-and-replay.md)与
[三路线里程碑](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261020__d-routes-theory-local-validation-and-replay.md)。
D保持较高原生到达计数，但未同时优于两轴角宽和最小时宽；各路线必须使用各自冻结出口。
厂家未知尺寸、连续孔口碰撞及局部离散限制仍有效，不由新增透镜覆盖。

prepared-joint与IP局部诊断的PNG／SVG保存复用[公共图形导出](../../../../../src/msplatform/io/figure_export.py)，
分别保留180／200 DPI、白底、文件名及原文件记录／科学metadata。SVG沿公共字节流写LF，记录实际SHA，
不改写旧产物。图形仍由项目创建和关闭；
目标已存在时拒绝覆盖，格式保存失败只清理该次导出创建的文件，成功或失败均关闭图形。
此调整不改变绘图数据、数值诊断或资格，metadata写入失败不回滚已完成的图形文件。

### 双透镜的取舍与当前结论

新大间距配置Q1／Q2中心z=-18／-30 mm、长度5／3 mm、电压+85／-95 V，作为整体候选比较。
同92颗P1到达群相对旧偏置，x角宽降低6.318%，y角宽增加278.669%，y束宽增加128.206%，未满足三目标。
ID11绕到第二镜杆外侧并贡献完整群约95.25%的y角方差，不能删除后宣布改善。
没有可推荐的同时满足三目标的参数；完整数据、轴模型残差和保留负结果见
[双透镜里程碑](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261021__doublet-phase-space-and-wide-spacing-validation.md)。

### 数值、诊断与复现边界

两档时间步均93原生到达、全部96终态身份一致，支持该样本的时间步稳定性；
但存活ID3保存点进入连续Q2杆内约0.029 mm，半步长仍存在，不能把93作为已验证物理收集率。
小型静态查询支持碰撞边界网格敏感性，未证明全部穿越或vendor算法失效；首个OFF探针初始化失败，
十臂Fly碰撞矩阵未完成。候选首接触修正未完成原生验收，不替换默认资产。

新进程默认文件重放的events／samples共195,213行逐字段及字节一致，只证明文件回放一致，
不代替用户GUI确认或修复物理缺陷。手动Fly前完整复制case到独立可写目录，不原位改写封存模板。

## 输入权威与物理定义

参数权威是具名运行的冻结几何、源、数值、场binding与工作点合同；下表只识别保留OA候选，
不能用来覆盖IP分支或重建任意新run。机器身份与当前活动合同由[项目README](../README.md)导航。

| 对象 | OA候选识别性摘要 |
|---|---|
| P1／P2 | +191.69798504788915／-186.47253641442782 V |
| 五次Stripe／线性Stripe | -26.98736945139317／0 V；接地线性实体保留 |
| 镜A–E | 0／-5929.660769425788／-2568.4173725265146／+4162.7537535912525／+6003.305171198471 V |
| 单镜倾角 | 0.025688744787259285°；正负镜设计镜像 |
| K／目标 | 24.5／49个快速半周期 |
| TE1坐标 | -34.10982644173019；增量从当前坐标出发 |

倾斜对象是平面镜电极，不是曲面镜；OA、Prism和detector不具有镜组的全部对称性。
C0为指定外边界假设，完整内表面x=[-162.5,162.5]、y=[-242,558]、z=[-425,425] mm；
半模型五个外面接地，x=0为对称面。它不是已确认机械腔体，省略C0的开放BEM是另一问题。
镜E盖板保持E电位，不接地；不同电位实体不能接触。两区理论出口时间焦不自动证明实际束团聚焦。

## OA真实源与束团证据

冻结源为524 Da、+1，共同出生时刻，沿+y释放的圆柱高1 mm、半径0.5 mm，角宽为零。
位置和标准化能量取同一1000母样本前100，不重居中、不缩源或裁尾；真实出生时间宽、空间电荷、
制造及探测器响应未覆盖。高斯sigma是释放动能标准差，不是速度sigma。

以下同一候选电压、镜区z=0.02 mm场、4 ns／Q8与common KDE，完整来源见
[会聚场及性能里程碑](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261015__converging-field-and-performance-milestone.md)及
[收口前证据索引](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261026__assembly-documentation-consolidation.md)。

| 高斯sigma(Ey)，eV | 平均TOF，μs | KDE FWHM，ns | R | 检测／母群 |
|---|---:|---:|---:|---:|
| [0.15原run](../../../../../../artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs/20261015_040845__sim__simion__converging-y360-z002-gaussian-ey-sigma0p15-n100/summary.json) | 764.216444815 | 3.768379855 | 101398.541848 | 98／100 |
| [0.20原run](../../../../../../artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs/20261015_044251__sim__simion__converging-y360-z002-gaussian-ey-sigma0p2-n100/summary.json) | 764.216316535 | 4.721538636 | 80928.736944 | 95／100 |

主条件sigma=0.2未达十万，0.15的名义结果不能替代主条件或大样本资格。
镜z网格0.04→0.02 mm时峰宽改变约-0.006／-0.005 ns，损失身份不变；公共TOF漂移单列，
不作为峰宽。历史平行／会聚比较同时改变几何、电压、表示和步长，不能将全部差异归因于倾镜。
受控N13含中心及具名扰动，与纯体积N100不同；高斯ID1不是名义源中心。

## 时间峰结果与方法身份

当前活动峰合同使用`common_gaussian_kde_time_v2`，两个MR分析器共用公共纯时间KDE入口；
source-z比较、原生候选链和campaign排名同时要求当前方法及一致的冻结合同。旧v1结果留在原run中
只读解释，活动峰计算请求拒绝v1和未知方法，不重写旧receipt、历史峰数或既有Formal身份。
时间宽度及`mean_tof/(2*FWHM)`保留原数值定义；`mass_resolution_t_over_2fwhm`仍是既有摘要的时间等效投影，
不表示经过质量标定。v2的`significant_time_kde_modes`取时间密度；v1的旧同名峰数实际来自名义质量密度，
两者不能直接比较。公共metadata随结果和图表metadata保留方法、设置、单位、ddof=1、观测数、权重和及资格边界。

非`formal_volume`的原生受控诊断不请求KDE；其历史或未知方法合同仅保留为来源，峰结果明确为
`unavailable_controlled_or_unclassified_cohort`，不可计算metadata不声称已验证方法、设置或时钟。
这使既有单中心run的静态返回／出口诊断可独立重分析，不新增旧峰算法或把旧方法改标v2。
合法v2的所有角色仍走原设置校验与metadata路径；正式束团的v1／未知方法继续失败关闭。
真实`20261006_030113__sim__simion__mrtof-comsol-p1-plus1-center`历史输入的回归保留原残差和出口失败
断言，原文件只读，不将中心返回功能贯通解释为几何出口或Formal资格通过。

OA零出生路径仍要求具名共同零出生合同。实测component路径继续验证共同instrument epoch和冻结提取
时序，对全部detector hit扣同一个pulse，不按每颗交接时刻重居中；母群census和损失保持完整。
canonical `particle_weight`显式传入KDE，当前只接受正有限等权；非等权不会被忽略。
纯时间结果不再附带无需求的名义质量谱；source/检测条件和`detector_survivor_conditioned_time_equivalent_only`
限定保持，不从数值可计算推导Formal或仪器性能资格。

legacy `mass_th`的历史Th命名与实现直接作为SIMION质量及AMU动能因子的用法并不构成任意电荷态的
一致合同。新结果只在已知+1时标注数值相容的`mass_amu/charge_state/mass_to_charge_Th`；未知或非+1
的legacy输入保留原物理运行值，质量派生明确不可计算。已验证canonical状态沿用其三个独立字段，
不把该身份传递测试解释成新的多电荷运行资格。

本轮十个focused模块共333项，330通过；两项因隔离checkout无外部历史证据跳过，一项显式
native-97历史后分析未启用。覆盖公共数值、项目适配的合成参考、源/时钟拒绝以及真实PowerShell
方法门禁，另两份修改PS脚本语法检查通过。
公共旧质量入口对12组合法样本的完整metrics和全部spectra数组与改动前逐值一致。
未重跑历史资产或商业求解器，不称为历史golden重放；Core门禁不能代替这些消费者回归。

辅助直方图现由同一`histogram_half_height_bin_span`实现发布，方法为
`sqrt_count_histogram_half_height_bin_span_v1`：保留原sqrt(N)分箱及所有半高以上bin的首尾包络，
即使中间有空bin也不将它解释成插值FWHM。结果记录原单位、样本数、bin数／宽度、规则及不足8、
零方差或可计算状态，并明确禁止detector resolution解释。target-K摘要改用
`target_k_handoff_histogram_half_height_bin_span_us`及其descriptor；普通分布使用
`histogram_half_height_bin_span`，旧含混字段不作为活动fallback。真实时间plane继续发布v2直接KDE宽度，
短出口试验同步将该辅助量标为不适用，未删除返回位置／能量／角度诊断。

TE1比较的z=0与detector两平面现在都验证当前方法、各自结果／合同设置以及共同零出生时间参考，
z=0合同还须与本次detector一致；缺方法、旧／未知方法、不一致设置和时钟不会进入辅助分辨率比值。
两个MR峰适配器的不可计算分支保留输入数、实际相对权重和、有效样本数、ddof、单位及状态；
缺峰合同时方法／设置和时间参考仍未指定，不由可用的到达时间自行赋予时钟资格或虚构峰值。

该收尾的四个既有测试模块182项通过，另三项真实PowerShell方法／排名门禁通过。
改动前后内存对照中，3组原生与3组实测主峰完整结果相等、21个谱数组逐值相等，
8组辅助直方图数值完全保留；新增回归覆盖断开的半高bin、退化状态、新字段消费、
z=0方法／设置／时钟拒绝及真实当前producer输出消费。仅证明分析合同与数值迁移，
没有运行商业求解器、重写历史产物或新增Formal资格。

## 工作点控制决策职责

D 轮直连流程为 OA 实测聚焦 → 反射镜拟合 → 漂移周期调谐 → 第一、第二棱镜（P1、P2）→ 条带聚焦 → 探测器聚焦。通过本页开头的公开 `calculate` 入口从设计开始，或在同一 ArtifactStore 中从已封存的工作点接续；下一步读取同一装配、条件和上游产物，不另造粒子群、不复制粒子表，也不回退到旧控制器。
MR 调压从已核验的入口工作点开始。上游组合和连接由 Assembly 按显式实例与参数确定；
入口准备由应用在启动时选择，接续时不重跑入口准备。现行原生镜场和探测器出生方向仍由 OA 证据限定。
探测器测量必须使用实际装配解析出的出生位置扰动轴，不默认使用全局 z 或粒子速度方向。
未来 IP 或带前置多极杆的装配也应使用同一调压顺序，但须提交实际装配的原始母群、时钟、框架、出生方向及独立镜极响应；
已能连续飞行不等于已能自动调压，不能把其中固定的 MR 电压场当成镜极响应或把 IP 记录冒充 OA。

反射镜、P2、Stripe、TE1 默认一次、不设通过判据。多次试算的上限和通过判据须分别明确提供；只测量不代表达标。
反射镜的试算上限 `mirror_fit.maximum_trials` 计算不同电压点（含差分探测）；斜率判据 `slope_tolerance_per_v` 可省略。
TE1 只给一个点时不重复计算；给出非零探测点并提高次数上限时，可测基准、探测点和零点预测，每点最多一次。
OA、目标漂移周期和 P1 在此编排中各执行一次固定的计算；原始粒子、有效转折、时钟、归档和数值有效性检查仍保留。

P1 保存连续轨迹的引用；P2 根据同一粒子的实测入射状态、现行棱镜几何和 Mirror–Stripe 目标方向计算初值。低场参考位置由接地屏蔽板开口与棱镜净空共同确定，不等同于实际转折点。解析初值、软件测试和在途运行均不能证明有限场修正、条带或探测器聚焦已获原生验收。
联调以毫米和有符号角度（度）同时验收；试压步长来自物理模型的现有相对电压档位，并限制在当前点附近。
种子和每个不同测量点计入同一预算；只接受实测双达标，预算不足以完成两次单轴探针和候选验证时不继续探测。

粒子可在 MR 局部坐标的 `z=0` 任一侧出生。穿面由相邻已接受步相对该观测面的有符号距离和运动方向决定；
在面上出生不是一次穿面。入口装配位姿或初态改变后，首次穿面的方向与总次数可以不同。
P2 不按从出生累计的穿面序号取数据，而是匹配同一粒子的 P2 入射、随后首个满足开口和方向条件的低场穿面、
再后的有效镜内转折。现有 P2 原生证据限定在通往正侧镜的装配；粒子出生侧本身不决定走哪一侧镜。
原生镜转折观察器与冷读校验均先按装配给出的观测面绑定同粒子的 P1 出口、负侧镜往返和 P2 入射，
再接受后续低场穿面。同一步内的多个事件按插值时刻排序，不按面声明顺序。换位装配仍须独立原生验证；
不沿用旧工作点的穿面序号。

仍有调用的 staged 控制与恢复见 [SIMION 实施说明](SIMION.md)。组件的 `workpoint_controller_state.py` 和 `workpoint_decisions` 分别负责状态规划与数值判定；`applications.mr_workpoint_control --controller-request - --output -` 传递请求，PowerShell 核验身份、执行飞行并按原顺序保存检查点。现行观测准入归 `applications.mr_workpoint_observation`，科学检查点重建归 `applications.mr_workpoint_recovery`；两者复用同一准入边界。

历史 `prepared_joint` 记录只由 `results.historical_joint_source` 核验，历史质心由 `applications.historical_centroid_analysis` 只读复核；两者不参与现行飞行或工作点决策。封存运行的源 z–能量–时间诊断走 `msplatform oa-mr-timing`，诊断不授予最终科学资格。

## 活动原生场与消费合同

跨组件联合连续飞行从 `msplatform oa-mr-continuous` 进入（由 `msplatform.applications.oa_mr` 托管），显式消费 ExecutionContext 与 ArtifactStore；
科学编排和内部原生 controller 保持本工作流独立组合，不改用通用 tracing。MR专属staged工作点及候选控制仍从[操作说明](SIMION.md)选择。
场由现有native static provider与`static_field_binding.py`提供，不能另建手工闭合器。
`static_field_binding.py`是 native／scalar 固定 field-family metadata 投影的唯一 owner；
MR 固定网格工作点另有中心源与完整布局要求；不要在字段投影层重复实现这些科学规则。
响应 metadata 不再反向导入工作点模块，也不读取 PA 全文；此次调整不代表整个 provider
依赖图已完成清理。
运行必须冻结对应实际资产；源码接入和纯回归不授予新原生、GUI或Formal资格。

| 场层 | 冻结布局 | 网格，mm |
|---|---|---|
| C0父场 | 完整半外壳和相关装配 | 0.50／1.00／1.00 |
| 中央局域场 | [0,-100,-325]至[22.5,390,325] mm | 0.25／0.25／0.10 |
| 镜局域场 | x=0..2，y=-65..360，z=±90..±324 mm | 0.04／0.20／0.04，细档z=0.02 |

五面边界继承同电压父场，镜域先完整求解再裁剪存储，裁剪不是重新Refine。
实际优先级、碰撞载体及有效域按binding判定。新规则网格遵守[项目约束](../README.md#项目边界)，
旧冻结资产不静默取整。显式1e-5 V停止参数不是场误差界；历史1e-6对照不授予所有轨迹资格。
电势对电压线性、轨迹不线性；响应组合仍核验几何、网格及边界身份，不用旧y350或粗档响应冒充新y360细场。

`nonaccelerator_scale`非1时，Python静态与Lua运行的电极缩放定义尚不一致；当前scale=1不受影响，
其他值须先明确科学定义再统一投影。完整批续算由公共API按冻结前驱manifest绑定，不搜索未声明来源、
复制旧日志或把复用Fly说成新run执行；不完整批整批重跑。

## 电场表示与数值资格

COMSOL对完整C0独立求场，经标量电势→规则PA→SIMION求导／插值／窗口后追迹，
两来源复用事件与诊断，不是两个独立轨迹求解器的等价验证。场求解、导出、窗口、积分和事件误差分别管理。
原生细档峰宽较稳定不代表全部慢转折、尾部和返回事件收敛；约0.2 ns只是十万目标的总体初始工程预算。

### 有效场与固定输入对照

当前mesh4有30,697,694四面体、Q2、CG+AMG、rhob40000、sol4/dset1；参数和可重复性不等于误差界。
四窗导出基础窗有5664未知节点，需检查真实轨迹支撑，不能补零或当碰撞。
固定输入的mesh4 N13全部有target49，0/13检测，10接触终止＋3拓扑拒绝；无检测峰宽或R。

| 固定输入比较 | 最大相对中心ΔTOF，ns | 最大Δy，mm |
|---|---:|---:|
| mesh2→3，target49 | 0.601675 | 1.878743 |
| mesh3→4，target49 | 0.211393 | 1.006036 |
| native细档→mesh4，target49 | 7.342627 | 15.095070 |
| mesh3→4，同入口正镜五颗 | 0.028632 | 0.013904 |
| mesh4→native，同入口正镜五颗 | 0.037722 | 0.071485 |

同入口单段继承原6D及时钟，不能把局部差乘49当整程误差或性能。
准确冻结输入、场来源及run映射见[匹配比较](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261015__matched-solve-and-trajectory-comparison.md)
和[边界隔离](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261015__boundary-input-isolation.md)。

### 当前已隔离的差异与下一决策

消费分层支持主要慢向跨源差已存在于原始场，不能靠盲目细化导出消除。
五面边界单因素试验把所查正镜空间／速度差缩小约30／12倍，但相对计时与横向差未同步缩小，
仅证明该段慢向状态受边界影响，不授整程资格或指定FEM为真值。
父层同U直接／组合场及停止对照不足以解释跨源差，父z方向的实际查询敏感性明显高于y方向。
详见[边界与父场](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261015__boundary-and-parent-consistency-isolation.md)及
[父场拆轴](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261015__parent-axis-field-isolation.md)。

原文曾写“正在执行”的中央层`20261016_000829__build__simion__zparent-full-central`已由
[终态summary](../../../../../../artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs/20261016_000829__build__simion__zparent-full-central/summary.json)
记录success、5106.1064271秒、Refine完成；未Fly、COMSOL或crop，qualification仍false。
它只用z=0.50 mm父场重建中央层并查询原25点，旧中央为物化、新中央为直接解；
不能把该终态当作纯全局误差界、镜重建或束团资格。

## 剩余时间响应与设计线索

同95颗的分段响应显示P2入口状态可通过P2转换成明显到达时间差，不能仅按差异增大的区段归因。
宽幅z、横向偶响应、Ey和孔径尾部仍需联合解释，不能把各段最大差相加当完整FWHM。
S1单独-0.1 V对Ey改善弱且空间相位变差，保留负结果，不重复同一小扫描。
后续设计依据镜倾角／Stripe／注入联合响应，保持主源条件和全部损失，不恢复未有依据的千伏Stripe。

## 开放动作与关闭条件

1. 先审阅已完成中央层25点结果并核对其输入／输出身份，再决定是否有必要进行镜重建或实际轨迹对照；
   单段、边界、父场、停止与内部离散分别判断，不能靠分别调压冒充固定输入收敛。
2. 代表射线支持后才考虑冻结高斯N100复现，统一KDE、全损失及不确定性；否则交付量化差异与下一物理决策。
3. COMSOL改压provider的readback仍绑定sol1/std1，不授mesh4的sol4重建资格；普通冻结场重放不调用该求场作者。
4. 新组装按实际冻结plan完成驱动、场和原生行为验收；IP碰撞调查及旧大型研究保持上述暂停边界。
5. 非单位scale先统一科学定义，真实几何碰撞疑点关闭前不得将原生到达数发布为物理收集率。

当前场、响应库、GUI和CAD按公共owner及实际消费者保护；旧场退役、容量异常及重建路径见
[收口前记录](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261026__assembly-documentation-consolidation.md)，不得由运行终态推断可删除。
prepared joint 续跑按冻结 Fly 依赖判断批次复用；已验证的 v1 峰分析合同可在新 run 中
切换为完整验证的 v2 分析合同，历史合同和结果保留原身份。已完成批次须有 owner 的退出
证据；历史成功批仅在现有终态、聚合 usage 和已核验的原 owner 版本共同支持时兼容。
IP→MR 新场工作流在求场前验证设计绑定的真实 handoff、粒子绝对时钟与共同脉冲；
预检不代表求场或科学资格通过。
当前 OA→MR 续跑由公开 Store 入口保护显式前驱及其绑定的多代来源，再由当前批续跑规划器决定按整批复用或重算。
历史 prepared joint 留作只读分析，不是续跑入口。软件验证与离仓双臂、完整门禁、原生验收分别记录。
固定原批区间续飞时，已知资源画像须覆盖最大缺批；否则实际观测最大缺批并以原分区单 lane 续跑。
`run_native_corridor_response_bank.ps1`新建receipt recipe使用schema 2及显式`source_location=payload`；
其声明库存同时保留raw、8个原生response、8个standalone和receipt。已有v1响应库按公共严格版本reader读取，
仍要求原source的manifest身份、publication pin及冻结bank身份；不会用当前编译器输出冒用旧cache key。
显式transaction续跑／member recovery若已登记recipe，由公共owner沿原journal重放，不提交新recipe或旁路重写receipt。
保留的[IP联合加载包](../../../../../../artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs/20261018_132106__analysis__python__ip-collision-overlay-workbench/results/joint_workbench/runtime/joint.iob)
复现原97出口／19检测链，含0.05 mm碰撞占据patch；它不是524 Da新链的GUI验收。
手动Fly须使用独立可写的工作台控制／日志目录并核对永久PA绑定；未变大PA按封存身份只读复用。
当前 launcher 的 `load-workbench` 与批处理 Fly 共用碰撞 PA 预载，打开同一 IOB／Program／Fly2，
保持 RAM 中的不可 Refine 标志；使用方法和官方依据见[SIMION说明](SIMION.md#事件与分析)。
这补齐代码中的装载状态差异，不追认旧包已人工打开，也不使普通 PA 查询等于程序回调场。
[STEP交付](../../../../../../artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs/20261014_163154__build__cad__mrtof-tilted-step-publication-recovery/summary.json)
含40独立电极、6个C0参考面及装配概览；5 μm交换精度不是场或制造精度，第三方消费未验收。
[Pulsar英文交接包](../../../../../../artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs/20261016_140921__build__python__pulsar-trajectory-handoff/summary.json)
与待用户发送的邮件保持原发布身份。

## 机器能力与解析输入

`condition_grid` 注册公共 `msplatform mr-condition-grid`，显式消费工况、上下文、装配、Store 和主机合同。子计算以同一 Store 返回的 manifest 与运行目录绑定来源。现行合同以释放记录核对实际质量和电荷。注册的 100／524 Da、+1 条件指输入适用范围，科学资格由对应结果证明。
原生 PA 家族先通过 Python API `calculate(MrNativeFamilyRequest(response_bank_manifest=...))` 单独发布。
传入同一 Store 的响应库 manifest 文件记录、运行 ID、执行环境及批准的 `committed_new_bytes`。
执行环境须含 `prepare_mr_native_family` 阶段策略和 `solver_review` 保留策略。
工况上下文 v3 在 `native_family_manifest` 显式绑定已发布的家族。工作点迭代、筛查和 OA–MR 飞行借用同一组只读 PA，
检查响应库、generation 和内容哈希。后续工况失败时，独立发布的家族仍可复用。
编译结果绑定小定义并持续保护，原owner从同一定义准备／冻结／执行；能力查询不生成GEM、不读大PA。OA几何与IOB pose消费纯几何提供者，新机械exit-origin与合法旧PA frame显式转换；未知frame拒绝，旧plan只读，世界布局不变。查询与执行入口见[公共合同](../../../../../tools/repository/README.md#能力查询与输入诊断)。科学结果见对应 Store。

## 安装后的历史联合记录分析

`python -m msplatform.applications.mr_recorded_analysis --preparation <path> --log <path> --output <directory>`
analyzes recorded data. New outputs use `mrtof_recorded_joint_diagnostics` and
`mrtof_recorded_joint_diagnostic_figure`; prepared-joint names in sealed inputs remain read-only identities.
`measured_population` closes the original source census and `loss_acceptance` supplies
the existing diagnostics; the sole SIMION recorded-event/trajectory implementation is
`msplatform.analysis.mr_observations`. CSV iteration and PNG/SVG export are installed neutral
I/O. Their former project/common implementations and moved CLI operations are retired.

`publish_joint_analysis` owns protected Store publication and freezes any explicit post-hoc contract before use.
The former `msplatform.workflows.prepared_joint` package, private PowerShell owner and admission CLI are removed.
Complete MR geometry/physics primitives remain in the MR component, SIMION programs and native adapters in the
SIMION backend, and recorded-event analysis in `msplatform.results`／`msplatform.analysis`. New flights use the
public original-birth tracing chain, never this historical reader. Complete consumer, isolated-install and native
acceptance remain separately required; this ownership migration does not grant field convergence, Fly, GUI or Formal qualification.

Direct analysis consumes explicit preparation, merge, source, timing, field-binding metadata and declared
observations. It does not discover Git, invoke a supplier or need PA payloads; Store publication separately creates
its managed run owner.
Posthoc peak-method changes preserve the native/nonpeak contract; relative timing records are resolved
against the explicitly supplied analysis contract directory. Original mother IDs, birth/absolute clocks,
repeated/reverse events, unknown loss and declared trajectory choices remain authoritative. Missing or
changed declared data fails; completed raw data can be analyzed independently after a native or analysis
failure. Structured merge records now include the actual closed-log byte count required by the existing
strict bound reader, alongside the unchanged SHA; historical records are not rewritten.

Software validation and installed legacy/CSV reanalysis are recorded separately from native execution.
This ownership migration does not grant field convergence, Fly, GUI or Formal qualification.

## 结构化科学记录

正常试验／批次物化器冻结公共CSV写入器、私有事件和可选轨迹位置；收据、归并、恢复及保留GUI
工作台携带同一来源。原进程日志保留进度、错误和完成事实。新原生程序直接写字段，删除旧整串格式化
再解析及无声明stdout科学记录旁路；既有事件12位、轨迹和原生contact诊断17位分别保持。
软件回归通过实际Lua发射、探测面插值与拓扑拒绝分支及公共CSV writer验证科学字段和I/O失败传播，
不再要求活动程序出现旧stdout格式文本；旧日志读取适配保持。这些受控状态回调不代替原生轨迹验收。
三条plain-Lua回归使用安装的SIMION Lua运行时；加载实际Program的两条夹具声明公共CSV writer与私有临时输出，
原穿面、方向、计时、phase及flush检查保持，科学字段从真实CSV读取，进度仍从stdout读取；不启动Fly或Refine。
ID以十进制字符串保留；Lua数值运输拒绝非有限、非整数及超出连续safe-double整数范围的ID，
避免Lua5.1的%d在大ID上截断。公共canonical整数合同不因此增加全局上限。

读取完整保留原ID、原始绝对时钟／方向／穿越次序及母群；权重仍只消费原有源／census权威，
未知权重不补等权。声明CSV缺失、损坏或不符冻结身份即失败，旧log仅作为历史读取适配，父记录不改。
日志身份与原生完成在同次读取取得，旧归并不再全文驻留或另读日志哈希。
实测组件分析直接沿该读取器取得事件／完成事实并调用唯一的`_close_event_rows`闭合母群；
已删除无消费者的整串`_close_events`包装及其专属导入。终态、ID、绝对时钟及历史log读取判据不变。
20项实测组件分析及1项prepared-joint实际分析消费者回归通过；未新增原生求解或科学资格。
`mrtof_batch_flight.merge_rebased_event_logs`的逐批科学声明与完整批一一对应；显式`None`仅表示已核验的
历史log单元，可与新CSV单元共同归并为本次结构化事件。OA→MR只为公共恢复计划已确认可复用的旧单元
传此声明，新批或已经声明但缺失的CSV继续拒绝。归并保持原完整ID及终态覆盖，不双写科学stdout，父记录不变。

软件覆盖真实Lua5.1.5写入、稀疏ID、混合精度、IO失败、实际冻结／批次／恢复／分析消费者。
明确的20261006单中心历史50,885B／353事件重分析与本主题HEAD分析器的整个JSON逐字节相同，
不据此升级原资格。完整生产程序的小型原生记录边界见下节；正常集成入口代表性链验收另行记录，被动记录不改步长、电压或终止判据。

实测源与轨迹回调夹具同样绑定真实事件／轨迹CSV及ID编码完整闭包；IOB companion复制夹具消费实际builder的路径函数。
三模块17项回归中15项通过、2项显式原生opt-in跳过；保留完整状态／时钟、被动记录与封存失败传播判据，不代表新增Fly。

### 小型完整MR Program科学CSV原生边界

现有`test_native_corridor_runtime_support`的显式原生用例追加完整当前`mrtof_candidate.lua`，
通过项目既有builder保存四槽IOB，再由两个独立原生进程从同一保存IOB Fly，分别写私有CSV并由原MR reader校验。
它复用11³八响应fixture；可选pitch默认1不变，第二个pitch0.2族仅提供2mm的test-only加速器槽。
两族共18次极小Refine，非生产MR场、N100、joint、GUI或精度资格。源位于(5,5,5)，全零电压，
Q8／0.002us与显式0.02us截止只定义该小机制问题，不改变生产默认物理或终止规则。
完整Program及波形／周期计数／电压映射／writer原样冻结，小来源记录绑定实际文件；不以摘录helper代替生产回调。
先做纯生成与惰性Lua接口验收，真实保存／Fly／冷重开结果需单独记录，不把计划写为已完成。

2026-10-31 真实SIMION 2020小机制验收：完整当前MR程序经原builder保存IOB，两个独立进程各Fly一次，
18次11³ Refine调用，外层约11.81秒；观测峰值RSS191,463,424字节。每次事件CSV1,089字节／轨迹CSV780字节，
原ID1，出生／step／terminal齐全；两次CSV逐字节相同。显式test-only零电压域，N1，Q8／最大步长0.002µs；
0.02µs停止触发对应原生终态0.018µs，不声称精确截止或探测成功。非GUI、N100联合链、场精度或科学资格。

实际反例发现停止试探步可在terminate前回退（0.020→0.018µs）。结合真实回调与
[SIMION停止调度说明](https://simion.com/info/trajectory_programming.html)，step仅在未发出终止请求时记录，
terminal仍记录供应商最终状态；ion_splat、步长、电压和接受条件均不变。真实前后事件CSV完全相同，
轨迹仅去掉最后未接受的试探步（12行→11行），没有删除粒子。新增真实回调负例保护这一边界。
早先五轮失败原样保留：隔离缺种子配套、夹具缺x镜面、同名程序导致提前加载、8电极与9槽请求不匹配、
终止试探步记录反例。只修资源／夹具与被动记录，不放宽生产校验。usage最后采样status仍为running，
仅用于观测峰值；终态由公共过程观测exit0、测试及host释放证明，不把旧采样当成完整终态。
证据在instrument_assembly scratch的20261031__mr-csv-native-fixture/agent2/root_native_attempt_01..06及比较记录。

### 原生 IOB 构建行为回归

已删除锁定旧 `wb:save(output)` 拼写的源码断言；当前构建器实际通过路径投影保存和重开。
既有 Lua 行为夹具保留四／五角色、完整电压及错误输入拒绝、保存重开和优先级检查，
并显式断言先加载输入、只保存一次、再重开同一输出；不依赖调用文本或参数包装形式。
三项既有行为方法通过1.194秒；新增顺序断言的方法通过0.578秒。
CI 41181531874 的失败记录仍保留，本修正不是完整软件性能或原生求解资格验收。

MR analytical and native-geometry callers now import the installed OA two-zone renderer. Existing source inventories also retain its three canonical backend files; geometry/voltage semantics and historical runs remain unchanged. This migration does not establish new MR native or frozen-execution qualification.

## 安装后的历史分析准入

`msplatform.applications.joint_analysis.publish_joint_analysis` admits one explicit terminal historical
source and its explicitly named ancestors, then publishes through Store. The source guard verifies terminal and
stopped-writer evidence and holds the original manifests/configs read-only. An external analysis contract is also
write-protected and frozen into the new run; the analyzer receives only that frozen path. Original native logs,
batch receipts, FLY2, preparation and protected source paths remain at their producer locations. Complete original-ID
merge, mother/launched counts and clock epoch remain authoritative. No native Fly is performed and a failed historical
flight is not relabeled successful.

The sole recording validator and query CLI are `msplatform.contracts.trajectory_recording`
(`python -m ... --contract <path>`). Original every-step/fixed-interval choices, positive explicit output budget,
solver-review retention/reason and default-off behavior remain unchanged. The former admission module, package and
PowerShell owner are retired. Historical test numbers above describe only those retired implementations; current
batch-C verification is recorded in `docs/development/architecture-migration.md`, without native or scientific qualification.

### Installed batching dependency

Batch partitioning uses `msplatform.execution.partitioning`. SIMION CSV and
summary handling uses `msplatform.adapters.simion.particle_batch_io`, preserving
global particle IDs and native emission order.

### IP/prism placeholder source ownership

IP/prism preparation keeps the structural IOB under the canonical installed
SIMION resource owner and copies its required PA placeholder from the explicit
installed fixture at `src/msplatform/adapters/simion/resources/iob_seed_placeholder_01.pa0`.
It no longer assumes that this PA is adjacent to the relocated IOB. The original
`inputs/workbench_seed.iob` and `inputs/iob_seed_placeholder_01.pa0` locations and
input records remain unchanged; no PA fixture is added to the package or cache.
The eight original preparation/replay error cases and one missing-original-source
regression passed (9 tests, 2.830 seconds). The copied placeholder's size and SHA
match its original authority and its existing run-input record is retained.
The integrated complete distance-study module then passed 31 tests in 14.660 seconds.
Other modules were not rerun for this path repair. It performs no native load,
Refine or Fly and does not add geometry or scientific qualification.

### Canonical verifier and detached MR fixtures

Bootstrap、corridor 和独立 Exact-K 软件夹具复用公共 manifest 校验、已安装保留策略和运行路径解析。[原软件回执及历史失败](https://github.com/Bibibabibobi96/mass_spectrometry/blob/b46a32ea7141abbea4516b531f72db9c9f20d04b/src/msplatform/components/multi_reflection_tof/docs/PROJECT.md#L1053-L1094)不等于原生求解、Formal 或 Repository 验收。

### Exact-K record-validation provenance

Exact-K 在 Store 内冻结 `mr_physical_model_v2.json`，以 `physical_model` 登记；summary schema 3 绑定路径、字节数和 SHA-256，Stripe 使用同一读取入口。旧 schema 2 只按原 v1 成员冷读，不改身份或原字节。运行使用明确选择的解释器与研究源码；记录校验源码和保留策略只用于溯源，不从冻结树执行，也不改变 Refine/Fly 数值缓存键。

### Standalone Lua provider selection

软件联合准备先从 PATH 找 `lua`，再找 `lua5.1`，最后才用现有独立 Lua 位置。选中的解释器必须存在且名称受支持，不能用 `simion.exe` 代替。

### Software Lua kernel discovery

The four IP-prism collision-fixture, distance-runner, finite-lens-contact and
local-callback test modules now try PATH lua5.1 after lua and before their
original local standalone fallback. The same selected global LUA still controls
the original skip guard and subprocess. No solver executable or vendor-adjacent
library is selected by this software-only change.

All37 original parents passed without skips (8.460seconds unittest,
9.475seconds harness), preserving110 assertion ASTs, five subprocess call ASTs
and every test method. A transparent task-only process observer captured42 actual
Lua calls, all to the pinned portable Lua5.1.5 executable with the recorded SHA.
Twelve actual-selector priority cases and Python lint passed. Inert PA/workbench
and callback fixtures, analytic contact vectors, original clocks and output
checks remain unchanged. These are plain-Lua/preparation proofs, not native
collision/trajectory/field results or scientific qualification.

The measured-source, prepared-trial and scientific-event/trajectory software checks
also discover `lua5.1` after `lua`, preserving the existing local vendor fallback.
This changes test interpreter selection only; source/cohort/clock/event identities,
historical-data skips and native qualification boundaries remain unchanged.
The combined ten modules passed all 143 parents and 274 records on the composed
successor in 71.140 seconds, with no skips. All 792 original assertions and test
identities are retained; this is software evidence, not native execution or the
complete MR/Repository gate.

The measured-source fixture now advances the real reconciler at its existing observation
points before reading deferred CSV rows, and reconciles the nonmirror stop before its
assertion. This preserves the complete injection sequence, original IDs, absolute clock,
physical vectors and detector/terminal expectations. The original parent passes in
0.378 seconds after this fixture correction. No production callback, event timing or
scientific acceptance rule changed; this is plain-Lua software evidence only.


### Software PA-interface Lua discovery

Five PA-interface/corridor/crop/static-binding/trial test modules now try PATH
lua/lua5.1 before their original local standalone fallback. Their existing
selected-variable guards and actual subprocess arguments remain paired. The two
real corridor/workbench native checks retain their exact SIMION_EXE opt-in guards
and bodies; a portable interpreter does not authorize either native check.

The original Lua-dependent round passed23 parents in2.550seconds. The complete
five-module round then passed183 executed parents with two explicit native skips
(185discovered;231.122seconds unittest,232.190seconds harness). All784 assertion
ASTs,31subprocess call ASTs and185test identities remain unchanged. Each software
round captured46 actual Lua process paths/hashes, all using the pinned portable
Lua5.1.5 provider. Forty selector priority cases and Python lint passed. An earlier
task-only observer setup failed before tests imported; that failure is retained,
not a production failure or a result retag. PA queries/crop/save/refine/workbench
methods remain existing inert fixtures. No solver/GUI, solved family copy, native
propagation or scientific qualification is implied.
The composed successor passed the 23 actual Lua-dependent MR parents together
with the three RF/TOF modules: 38 parents and 87 successful records in 2.808 seconds,
without skips. The other MR parents retain the private full-module evidence above;
neither of the native opt-in checks was enabled by this run.

### 完整装配 CAD 部件计划的规范归属

完整 MR＋OA／探测器／C0 的纯 `rectangle`、镜体／槽投影和 `compile_parts` 归
`msplatform.components.multi_reflection_tof.cad_parts`；历史 SolidWorks 生成器已退役，不保留执行或转发入口。
原二十槽电压、独立实体、冻结倾镜多边形、OA 位移和零厚参考面语义不变；
这不新增 MR-only catalog／通用 STEP 支持或商业 CAD 资格。
实际源选择、verified copy 和 live 执行审计见 [CAD 实施说明](CAD.md#current-step-export)。
剩余原生 CAD／原始曲线证据／发布生命周期仍在根入口，本切片不宣称其已完整迁入安装树。
软件、普通安装、原生及科学证据分别验收，源码提案不继承原运行 PASS。

## Explicit neutral MR geometry authority

`msplatform.components.multi_reflection_tof.resolved_geometry` owns the physical
resolver and curve helpers. Geometry construction requires the selected complete OA requirements,
physical profile and profile ID; it does not search the OA project or import a SIMION layout.
The research input reader selects an explicit component-contract file and records its bytes.
The application supplies the Component-owned physical electrode to scientific group mapping;
SIMION assigns native IDs without re-reading Component internals.

Native MR construction separately calls the existing OA layout validator through
`msplatform.applications.mr_geometry_admission.resolve_mr_geometry`, retaining PA span, pitch, margin
and mirrored-grid alignment checks before generating output. Resolved MR geometry now uses
schema 2 and a physical OA view; its fingerprint intentionally differs from the former
PA-translated layout snapshot.

Current construction contexts use schema 2 and freeze the OA authority. Coverage transports that
same authority to continuation; new workpoint/screening children consume their selected frozen
record. Saved schema-1 data and unchanged fixed-field reads retain their original interpretation.
New mirror geometry from schema-1 sources without complete original OA authority is rejected;
no profile is guessed from old extents, and no historical record is rewritten or supplemented.
The existing P1 extension uses canonical physical support solids and one explicit rigid transform;
its supported relative rotation remains identity. This migration does not qualify new native
fields, arbitrary rotations, old-source mirror upgrades, TE1 or fine-domain changes.

### Explicit regional mirror sample reuse

An operating-point author may set `mirror_field.reuse_response_run` to one exact
READY sampled response run ID in the same Store. Keep the current `controls`,
`x_grid` and `z_grid` in the request. The default still builds for the current
OA; a supplied mismatch fails without trying another field or a new native solve.
The fit reopens the original B–E sample tables and verifies their sealed
producer, effective mounted geometry, electrode voltages and boundaries, Refine
and sampling independently of OA birth identity or operating-point run ID.
Mirror/Drift/TE1 preserve the producer's lineage; a later transport keeps the
current OA births and uses its own flight field rather than the diagnostic basis.

The Windows measurement run on `d72cc0cf2` used one new request
(`276aa64e523cfdf48f369928cc1e0f67`) with the sealed OA source and mirror samples.
It stopped after drift for field admission, then continued automatically through P1,
P2, Stripe and TE1. Each transport used one Fly and no Refine. The three initial
states, instrument clock and collision carrier were identical across transports.
The P2 point is measurement-only. TE1 at coordinate zero records three arrivals
at the incident plane 0.5 mm before the detector, without asserting detector
contact or optical qualification. Reopening by request ID and by the original
author returned `d4238d1319464089b5e7b3dab014b4d1` with no new runs or assets.

### Installed neutral MR assembly interface

The complete resolved MR entry-face/electrode publisher is owned by
`msplatform.components.multi_reflection_tof.assembly_interface`.
Accelerator-interface composition and the retained native-system geometry adapter call
that same pure implementation. It consumes explicit resolved physical geometry, retains
the actual E18 rectangular slot, shared closure/ground identities and existing topology
guards, and neither reads a project profile nor performs a native operation. The root
interface body is retired without an alias. Current physical resolution uses the explicit
OA authority described above; native PA validation remains a separate backend operation.
Retained workflow, installation and native evidence remain separate closure obligations;
the publisher does not register an empty provider or establish field or flight support.


## Recorded-study canonical provider snapshots

The IP/prism recorded-study source freezer selects its actually imported canonical
package and four policy resources, including an ordinary installation outside the
research checkout. It verifies the selected bytes into the existing logical
src/msplatform layout; it never substitutes checkout copies for absent installed
code/resources. Loaded research/common code remains bound to the explicit research
tree. Existing owned staging overwrite, scientific inputs, CSV/math, resource
policies and runner missing-core refusal are preserved. This repair changes source
binding only; its external regular-package fixture is a source harness, not new
ordinary wheel, native or scientific qualification.

The source-harness regression verifies distinct selected source/four-policy
bytes, logical snapshot paths, owned staging overwrite and missing/corrupted-input
refusal. Original failure evidence remains separate from successor acceptance.

## Installed ideal-mirror L0 ownership

The ideal planar five-electrode mirror kernel and its fixed-geometry voltage
solve are owned by `msplatform.components.multi_reflection_tof.mirror_l0`.
The explicit global search, deterministic restart list and process-pool family
selection are owned by `msplatform.applications.mr_mirror_search`. Research inputs and
contract selection remain explicit.
The original first-upward turning-point rule, terminal-image convention,
three local period slopes, bounds, seeds and selection status are preserved.
L1 screening and native finite-thickness/slotted-field qualification remain
separate; installed L0 mathematics does not qualify a native mirror.
The existing PowerShell research runner records checked live source snapshots;
it does not claim to execute those snapshots as a separate frozen environment.

The restart workflow preserves caller-supplied values for its four numerical-library
thread controls; missing values retain the original one-thread defaults and the
selected values are recorded. This grants no host or tool-path discovery.
Both the ordinary wheel and sdist-rebuilt wheel execute the kernel and an actual
bounded ProcessPool restart outside checkout. The installed checks verify parent
and worker module origins, original numerical vectors and missing-module refusal.
This is installed software evidence, not full-MR, native or scientific qualification.


## Stripe L0 scientific ownership

The sole Stripe L0 mathematics is now the installed MR component
`msplatform.components.multi_reflection_tof.dual_stripe_l0`.
Its pure response analyzer resolves the same explicit contract and OA physical
requirements/profile once. Native operating-seed consumers call
`msplatform.applications.mr_native_dual_stripe.analyze_native_dual_stripe_l0`, retaining the
original bias/energy → native OA envelope → physical widths → mapping order.
The backend import is lazy; ideal quadrature, spatial-return roots and narrow
verified converging-target analysis do not acquire native authority requirements.
Four research runners retain their original audited-live execution and flat
source-copy identities: the Stripe row changes owner and mr_design is appended.
This ownership move does not qualify finite fields, native transport or scientific
precision; source, installation and native evidence remain separately scoped.
The retired root body has no alias.


## Standalone PA representation ownership

SIMION `pa_identity` owns the standalone operating-PA schema2 identity.
`applications.pa_family_store.compose_operating_pa_group` uses the existing Store to claim
or publish the group. The byte-identical native composer is selected through the
existing SIMION adapter resource resolver. Component voltage/TE1 science, the
binary PA composer, scalar adapter and long-path/immutable-source owners remain
unchanged. Local field preparation freezes the same selected backend Lua.

Completed materialized-response readback verifies the original small plan record
and reconstructs its scientific commands with the recorded generator location and
SHA. It neither opens a retired generator nor substitutes current code; all other
source/member/coefficient/support/output checks remain. New planning resolves and
hashes the actual current resource. Focused cache/readback, actual stock-Lua,
cold-snapshot and dependency-freezer checks cover this boundary. Both ordinary
wheel and sdist-rebuilt wheel clients verify the installed owner/resource and
missing-resource refusal. The unchanged retained original tiny fixture reads
back with its complete original result and cache key, without generator lookup.
These are software and installation evidence; no new native composition, field,
flight, GUI or scientific qualification is claimed. Original failure evidence
remains separate from successor acceptance.


### Prepared-joint field consumer ownership

The prepared-joint field crop, candidate binding and native projection now use the
installed SIMION prepared-field adapter, which consumes the existing COMSOL binding owner. The shared collision topology
projection uses the canonical SIMION structural seed resource. The trial lifecycle
remains in its existing research entry; this slice does not establish full prepared-joint
installation, native field or flight qualification.

The SIMION collision-occupancy header and coverage checks are owned by
`msplatform.adapters.simion.static_field_codec`. The native static-field provider
and installed COMSOL asset verifier consume that implementation; the verifier
no longer imports a nonexistent COMSOL-local provider. Mode -1/-2, planar
symmetry, bit-28 and coverage rules retain their existing meanings. Synthetic
asset-verifier tests stub source materialization explicitly and do not qualify
complete field materialization or native assets. The native-static PowerShell
runner still executes from its repository context; its recorded source copies
are audit evidence, not proof of frozen execution. That remaining lifecycle
boundary stays open within P4.

### Interface field coverage ownership

The first-match IP fine-field coverage and native gradient-halo check used by
interface audit preparation is owned by the SIMION prepared-field backend. The
root audit preparation remains its consumer; this does not qualify a native field,
flight, or physical match.

### Installed measured-source preparation

Measured-source serialization belongs to `msplatform.adapters.simion.mr_bunch_source`; IP/MR source binding,
connection and measured handoff policy are owned by `msplatform.assembly`. Recorded post-hoc analysis belongs to
`msplatform.applications.mr_recorded_analysis`. Its Store publication uses `msplatform.applications.joint_analysis`.
New flights use explicit original births and public tracing. This checkpoint covers recorded-data processing.


### Explicit MR component provider and mechanical composition

The selected Candidate `accelerator.gap_2_mm` is a physical design input. Contract
validation preserves it when the numerical mesh changes, retaining the compact
acceptance bound, reference-voltage and downstream-focus checks. Calling
`derive_compact_accelerator_acceptance_design` without an explicit selected gap
still performs the original mesh-aligned design selection; that is a new design
choice, not a fixed-geometry convergence result. Historical quantization records
and saved designs remain unchanged. The Candidate scalar and the separately
selected canonical OA profile are distinct authorities and are not equated.
The isolated old/new software witness retained the exact original strategy,
focus and placement, and passed four parents and seven subtests in 35.215 seconds
with source, checkout and overlays frozen. This does not qualify off-grid native
representation, new fields or trajectories. After integration, the complete
assembly-interface module, fixed-design regressions, focus case and actual Changed
selector passed 12 parents and 34 subtests in 92.644 seconds with all 2,914 source
paths and checkout unchanged. Ordinary-install and broader regression for this
successor remain pending.

The MR provider resolves the complete selected candidate contract and explicit OA physical
requirements and profile into one full physical design and schema-3 mechanical interface.
Four Stripe bodies remain separate physical groups; the existing two paired voltage-drive
settings do not assert physical wiring. Mirror closures, physical grounds, prism shields,
detector and the actual entry aperture remain in the resolved design. The component group
names do not assert native electrode numbering. The current plan-5 OA-to-MR mechanical
consumer re-resolves the selected authorities and compares the complete physical geometry;
plan-3 source and interface interpretation is retained. The backend retains the existing
OA support and PA placement checks. Public backend compilation now produces three
complete assets for the selected external OA, full analyzer and detector, retaining
their actual group mappings, poses and geometry witnesses. The external OA is not
duplicated inside the analyzer. Default legacy GEM output stays byte-identical;
explicit native-ID mapping does not merge separate physical grounds or cutouts.
The existing geometry owner plans all three builds and a three-slot save/reopen.
Ordinary wheel and sdist-rebuilt consumers exercised the real JSON-restored
Assembly and compared complete geometry/GEM identities; the composed affected
suite passed 124 tests and 314 successful records. This is software geometry/plan
evidence: actual native rasterization, complete electrode coverage and fractional
surface readback remain unverified. OA–MR prepared models, fields and tracking are
explicitly unsupported here; three independent PAs do not prove field coupling.

The public STEP path now projects the complete canonical MR analyzer through its
component-owned physical-member adapter. Mirror closures, shield apertures,
Stripe slots/windows, prism clearances and detector remain source-derived CSG;
instance poses are applied once. A separately selected complete OA must match
MR's canonical OA geometry and declared relative pose. The analyzer adapter does
not instantiate another OA or crop the selected instrument. CAD probe culling
only excludes solids whose conservative, tolerance-expanded bounds cannot
contain a point; admitted probes still use the unchanged kernel predicate.
The complete ordinary wheel/sdist parent now covers the canonical MR projection
and resource closure; full MR export/cold-import remains pending. The historical
SolidWorks writer is retired and is not a prerequisite for the shared exporter.
Source projection tests and the small real-kernel
culling test do not grant full CAD, field, flight or scientific qualification.

Two-zone OA snapshots, including MR's embedded OA geometry, use the shared
`ClosedTwoZoneGeometry.as_dict()` projection. Rings and grid supports survive JSON
write/read as lists while the internal dataclass and original serialized bytes stay
unchanged. Actual public OA–MR reconstruction and persisted OA STEP-member tests
reject physical mutations; the complete source-to-resolved comparison is retained.
Direct-wheel and sdist-rebuilt consumers exercised the real roundtrip in the composed
software candidate. This fixes a representation mismatch, not a physical design.

For a static-field overlay, plan 5 requires the complete selected field geometry to
equal the explicitly re-resolved provider design, including nonphysical metadata. A
difference is refused; no historical geometry is reconstructed or supplemented.
Existing schema-1 field geometry was used with the retained plan-3 path, which does
not establish its equivalence to a new plan-5 source. Use plan 3 for that historical
interpretation, or select a field with a compatible complete plan-5 authority.

The complete-cohort collection gate is implemented by `msplatform.components.multi_reflection_tof.collection_gate`.
The OA–MR executor verifies the frozen helper and package before invoking that module in isolation;
missing or changed frozen code cannot fall back to the author checkout. The migrated scientific body
and cohort/flight evidence are unchanged, and the old project implementation has been removed.
Six focused Main tests passed (18 successful records; 18.357 seconds), including the actual public
freezer, executor boundary and missing/tampered dependency refusals. Direct-wheel and sdist-rebuilt
wheel probes passed outside the checkout (84.453 seconds; 518 runtime payloads per arm), checking
installed origin, accepted/invalid cohorts, missing-module refusal and unchanged installed payloads.
Both test runs retained frozen source/index identities. These are selected software/installation
checks, not full ordinary-install, Repository, native flight or scientific qualification.
