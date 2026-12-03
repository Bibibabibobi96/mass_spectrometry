# 单次反射正交加速飞行时间质量分析器当前状态

## 已记录跨求解器诊断的现行入口

`msplatform oa-cross-solver-reanalysis` 仅消费明确绑定的合格已记录观测，不调用商业求解器。
`msplatform oa-saved-trajectory`、`msplatform oa-saved-axis-field --backend comsol|simion` 和
`msplatform oa-saved-vector-field` 分别冷读已存轨迹、轴场与同点矢量场；矢量比较要求同一 Store 的
合格轨迹，SIMION 选择 0–2 µs 及加速器 PA 域内点，COMSOL 在相同坐标取值。冷读不重算或保存原模型。
具体参数与证据边界见[分析说明](ANALYSIS.md#历史发布与跨求解器)。以下带日期的记录描述当时状态，不作为现行入口。

## 理想接受度的结果表

理想接受度计算由 `applications.oa_ideal_source.execute` 发布 Store 结果。方程、密度曲线和粒子数据分别使用具名 Parquet 表。可从运行清单中选择所需的表，导出到 Store 外。

```powershell
msplatform results export-csv --kind oa-ideal-acceptance --table equations --reference <all_theory_equations.parquet> --artifact-root <store> --output <equations.csv>
```

密度曲线和粒子表分别选择 `population-density`、`particles`。使用同一次受管计算的规范结果，缺失飞行时间导出为空单元格。固定长度受管软件对照的四个输出共 667 行，与原版 CSV 逐值一致。

2026-12-02：设计编译首个独立切面为 `compute.oa_design.OaDesignRequest` 与
`compile_oa_design`：显式 baseline/catalog/overrides/mode/numerics 直接返回设计与 resolved geometry，
不要求 proposal、campaign、Run 或供应商启动。物理依赖仍由组件 `design_compilation` 维护，
几何/数值解析复用既有 resolver；本能力不自行持久化或授予 validated 资格。
原 `compile_candidate_design.py` 独立模块与 CLI 已删除；已授权 proposal 检查作为现存
`run_candidate` 的输入消费保留，并调用直接设计能力。radial 的纯 override 调用直接组件编译器，
不再经候选文件加载包装。定向27项通过，包括独立设计结果被静态输入生成器直接消费，
消费失败/重试不改原产品、不重跑设计，且整个路径禁止子进程启动。
这是首个设计切面，不是 Candidate 总控/三 native stage 退役完成；当前二区设计缺少三区侧开口，
现有 split projection 继续明确拒绝，不能借此宣称 DA07/DA08 或 C-F01 等价已完成。

有限 transport 接受度统一由组件 `functional_acceptance` 定义，现存 Candidate 结构检查与
SIMION 完成检查共用 `compute.oa_acceptance` 的证据读取。结构检查显式验证 N100/Q8，
源身份验证与未知损失仍保持。SIMION 阶段复用绑定新验证代码；COMSOL/CAD 阶段身份不变。
定向10项通过，含惰性整合发布和冻结源防篡改。适用范围是本功能检查。

原 `prepare_candidate_consumers.py` 及 CLI 已退役。Candidate 冻结子进程与径向研究使用
`compute.oa_simion_inputs` 的显式设计和 seed。渲染由 SIMION adapter 执行，组件保有路由覆盖
校验。两种设计的 Lua/Fly2 wire 逐字节一致。31 项定向软件通过，输出仅是原生输入准备。
Candidate 的 MPH→SolidWorks 现有交付检查仍有不同合同，继续单独维护至实际替代。

2026-12-02：公共 e/u 常量修正后的 solver-free 回归已重新建立当前参考：活动三区 funnel v2 仅通过
`render_campaign_authorities` 刷新源码身份，科学作者字段不变；Arm8 中心到达时间参考为
31.17087043066573 us，原 1e-9 us 容差不变。理想接受度的固定源/几何测试根用公共 u 重解，
前三阶系数残差小于 3e-13 ns/mm^n；高阶和速度灵敏度参考同步更新。旧常量的冻结数值结果
不能继承当前科学身份，继续失败关闭并要求重算；历史输入字节保持不变。定向35项通过，
此项仅为解析/软件验证，不授予原生求解或 Formal 资格。

2026-12-01：通用 .NET 采样、ION11序列化与写入保留在 `particle_release.dotnet_gaussian_box_ion11`；OA验证、默认科学参数及CLI归 `workflows.oa_tof_design.particle_source`。写入要求显式validator，缺件负例不创建文件；原SHA与CRLF字节不变。源／政策10项、Store消费者8项及Candidate2项通过，未启动商业native。

2026-12-01：OA文件／运行时分析与COMSOL请求适配器分别归 `workflows.oa_tof_design.single_reflection_analysis`、`comsol_detector_events`；纯峰算法与绘图仍归analysis。真实CLI、Candidate冻结相位、recorded-release和安装探针同步，旧模块无转发且安装缺席负例通过。60个相关测试均取得通过证据，科学边界16/16通过；未改变结果schema或启动商业native。

2026-12-01：OA专用诊断及CLI迁至 `msplatform.workflows.oa_tof_design.solver_diagnostics`；通用逐ID粒子导出比较归 `msplatform.analysis.particle_state_comparison`。Candidate/radial冻结闭包、SIMION PowerShell入口和真实CLI同步，旧模块无转发。20项诊断、2项冻结子进程及3项radial消费者测试通过；科学算法、输入输出和冻结字节不变，未运行商业native。

2026-12-01：冻结PA producer交接的证据读取与校验迁至 `msplatform.results.pa_producer_handoffs`；Candidate继续拥有plan/freeze编排，SIMION运行时构建器不再反向导入Candidate。results通过调用方显式注入的校验器消费execution合同，不反向依赖execution。旧函数无alias；真实Store／租约及完成、篡改负例8项通过，0 skip。只改变软件owner，不新增商业native或科学资格。

2026-12-01：OA Candidate／COMSOL失败历史run的专用读取合同迁至
`msplatform.results.historical_comsol_source`；中性manifest绑定文件选择与公共停写读取基础位于
`msplatform.results.historical_run`。保存状态、context／模型字节绑定、native/public完成凭证、失败分类和
OS只读保护保持原义；writer校验仍由外层显式传入唯一`execution.owner`实现，`results`不反向依赖execution。
通用成功／checkpoint读取继续由`execution.native_source_guard.guard_historical_run`拥有，精确v1资产读取
`guard_formal_v1`不含专用科学规则并保留。旧专用函数无转发alias，历史run、receipt和资产字节均未修改。
本次只改变源码owner，不授予商业native、Candidate恢复或科学资格。定向验证为历史COMSOL
17个唯一测试／24条执行记录（56.151秒）、joint 6项（50.150秒）、Candidate冻结闭包4项（40.773秒）、
通用native guard 9项（2.521秒）及树外安装探针1项（4.061秒），均通过且0 skip；Ruff与文档结构通过。
完整科学核心边界用例仍报告本任务外既有的analysis反向依赖等失败，本次新增results模块的定向边界检查为零错误；
未运行商业native或完整门禁。

2026-11-30：单反射峰值／源映射／比较CLI与COMSOL原始事件适配器分别唯一迁至
`msplatform.workflows.oa_tof_design.single_reflection_analysis`和`msplatform.workflows.oa_tof_design.comsol_detector_events`；
recorded-release、truncation、Candidate COMSOL子进程与冻结source IDs同步切换，旧Candidate模块无转发并已进入安装缺席负例。
结果schema、科学算法、输入／输出哈希和原始数据语义保持；历史闭包仍只投影其实际冻结旧身份。直接消费者与Candidate冻结分析窄用例分两轮63项通过、0 skip（测试内104.464+353.159秒），Ruff、diff与文档结构通过；未运行商业native、完整Candidate或完整门禁。

2026-11-30：OA-TOF科学输入路径、文件／JSON解析与backend解析、生成文本同步分别由
`msplatform.workflows.oa_tof_design.science_paths`、`resolve_geometry`和`sync_geometry_contract`唯一拥有；
Candidate继续保留`CandidateSciencePaths`所表达的合法候选语义，但不再承载这些共享实现，也无旧模块转发。
backend数值校验、输入SHA与生成字节、retired campaign字节均保持；本次只迁移软件职责，不授予新的原生或科学资格。

2026-11-30：活动科学配置为 `config/modes/current_design.json`，数值配置为
`config/solver_numerics.json`；原 `formal_current_design_validation` 总等级式profile改为
`recorded_release_cross_solver_diagnostics`，只声明几何合同检查与已记录release的跨求解器诊断。
诊断实现为 `msplatform.workflows.oa_recorded_release_diagnostics`，九项导出／配对／分析操作、
历史guard和Store发布保持。SIMION运行时构建、IOB构建和运行时核验分别使用
`build_oatof_simion_runtime.ps1`、`build_oatof_iob.lua`、`verify_oatof_runtime.lua`；
Candidate运行时不再提供历史release模板回退。`oatof_verify.ps1`默认只承担Static Owner，
参数化几何smoke、Candidate COMSOL同步、Candidate CAD报告和历史release复核由四个具名开关进入，
旧`-Level`在启动工作前拒绝。MATLAB/CAD历史输出保护不再读取或接受promotion transaction，
普通读取保留。`formal_validation.json`、`formal_assets.json`和retired `experiment_campaign.json`
字节不变，精确历史reader继续保留。

2026-11-27：paired OA 静态场改由已安装的
`msplatform.workflows.paired_accelerator_static_field.store_workflow` 管理，旧静态场
PowerShell 和私有事务 runtime 已退役。新入口支持新求解、同物理边界的成功保存模型原位
采样、同点已完成样本读取，以及对 Store 已封存且经写入者和 host 完成证据验证的失败或中断
prepared 模型建立新运行；原失败资产仍为失败。惰性软件测试覆盖 Store 持权、样本、
模型和失败接续；没有在本次运行 COMSOL 或 SIMION，不能据此宣称商业求解通过。
已验证的平面成功借用链保留原始来源身份；未提供可验证完成证据的旧失败/中断来源
及无法认证的借用链明确拒绝；历史 235338
失败 run 未因此改写或提升为成功。

2026-11-26: The paired static-model reader recognizes the authenticated historical
three-zone OA-only composition-plan 3 electrode layout alongside the current
plan 5 layout. It compares ordered physical voltages and rejects incomplete,
ambiguous or conflicting mappings; frozen manifests and native payloads remain
unchanged. The 110745 source / 235338 static-field metadata preparation and the
saved-model BVP reuse regression passed without running COMSOL or SIMION. This
does not qualify a native solve or migrate other historical plan versions.

The retired top-level project tree has no active implementations. Scientific contracts and current documentation belong to the installed component; the active component and public workflows own their respective scientific responsibilities; COMSOL, SIMION, and SolidWorks resources belong to their installed backends/exporters. Tests and frozen witnesses live under `tests/components/single_reflection_oa_tof_mass_analyzer` and the workflow/assembly owners that actually exercise them. Scientific project IDs, historical artifact identities, v1 authority bytes, and Formal controls remain unchanged. New OA MATLAB runs, Formal paths, and scratch paths resolve under `artifacts/components/single_reflection_oa_tof_mass_analyzer`; explicit Assembly inputs use `artifacts/assemblies/<assembly_id>`. Historical manifests may still name their original `artifacts/projects/...` locations for read-only traceability, but current path resolution never falls back to that root. The active v2 authority record is refreshed only through `render_campaign_authorities`.

The OA MATLAB builders and candidate task now resolve only their installed/frozen backend and component roots; they no longer add retired `common`/`projects` directories. The SolidWorks MATLAB bridge passes its selected module root explicitly to an isolated Python process instead of modifying `PYTHONPATH`. R2025b previously passed all 16 artifact-context tests and all 19 path tests without starting COMSOL or SolidWorks; the isolated Python SolidWorks `--help` boundary also passed. These are path/software results, not native model, CAD or scientific qualification. For the current component/assembly artifact-root migration, R2025b passed all 18 artifact-context and seven CAD unit tests with zero failures or incomplete tests; development-standard and documentation-structure checks also passed. No model study, STEP export, or SolidWorks import was run.

Final scoped migration checks passed the registry, Ruff, PowerShell parsing, documentation structure, real verifier preflight/selected modules, 128 integration tests (one skip), 52 paired static/pulse tests, 46 focused gate/compiler tests, and the Candidate design, workflow, causal, postprocess, and legacy-reuse scopes. Candidate workflow was verified in two 41-test slices with focused reruns of four repaired slice-2 cases before acceptance; earlier failed and timed-out attempts are not treated as passes. No commercial solver, full Repository, or final integration verification was run. Wheel inspection was not available in the reused environment because `bdist_wheel` was absent; no dependency was installed.

Current OA run configs, summaries and manifests do not write or read total-grade eligibility or promotion-authorization fields. Actual execution status, lifecycle state, structural/scientific outcomes and source identities remain independent; existing historical bytes and explicitly versioned readers are unchanged.

2026-11-29：OA Static 软件前置不再读取项目v1的`lifecycle_status`，也不向当前v2描述补造该字段。
resolved几何、生成文本同步和`verify_geometry_contract -SkipRuntime`现在无条件执行并失败关闭；
Formal资产身份及明确结果状态仍由现有`asset_references`／`formal_assets.json`／`formal_validation.json`
合同和相应运行验收入口拥有，不由Static软件门禁重新推断。真实`-PreflightOnly`及带直接入口测试的
SelectedTestModules运行通过，直接模块3项（11条含subtest记录）通过；公共Changed中的OA Static阶段也通过。
完整无SelectedTestModules尝试越过原故障后，因既有Candidate fixture的继承host-state归属错误未通过，
随后外层任务超时；该轮不记为完整Static PASS。公共Changed整体另因未改动的`oa_focus` fixture、
缺少standalone Lua及既有科学核心边界清单失败，上述定向通过不替代完整Changed／Repository或商业native验收。

2026-11-28：新Candidate与radial compaction运行由独立ArtifactStore和公共`run_managed_stage`拥有。
旧Candidate run-package、provisional manifest/checkpoint、PowerShell公开owner、通用`resume_finalization`及scratch Result已退役；
科学prepare、场/飞行、分析、campaign、run ID、时钟、seed和失败分类保持。Candidate与radial冻结worker均由真实
`session.run_process`记录，failed父stage可经Store guard只读复用。恢复只接受Store run/stage身份并重放
`recover_managed_native_store_stage`／`recover_run_publication`；重复native run ID拒绝，旧PA handoff仅只读消费，
不再生成`--pa-handoff-output`。旧证据和历史run字节不改，商业native验收不在本次迁移范围。
radial直接模块56项在438.098秒通过，覆盖真实`session.run_process`、成功/失败/中断、whole-unit replay、
失败父复用、缺件/篡改、重复run、发布恢复和父字节不变；均为惰性原生软件夹具，不是商业SIMION资格。
Candidate主直接模块82项均取得最终通过证据：整轮80项通过（2201.290秒），preview CLI与orchestration/generator
两个修复项分别定向复验通过（14.873秒／328.717秒）；因果复用模块10项由整轮7项和三个修复项定向复验闭合。
覆盖campaign/seed、真实`candidate_science`进程、failed父复用、保存失败分类、缺件/篡改、重复run、恢复幂等和父只读；
未运行商业COMSOL/SIMION/SolidWorks、完整Changed/Repository或安装资格验收。
2026-11-29：`run_campaign`的执行支路现显式要求`--store-root`与`--host-context`，并把ArtifactStore和
ExecutionContext传给每个Candidate child；`--artifact-root`仍拥有campaign父run和科学模板，status/receipt及
campaign表、串行失败和历史语义不变。共享manifest-policy回归改由真实managed-stage/Store fixture覆盖，
installed-path探针直接验证execution的Store来源保护／恢复／证据分类owner和radial Store入口；已删除私有生命周期的三个残留引用全部闭合。
相关直接验证为manifest-policy 3项、campaign 16项和installed-path 1项通过，未启动商业native。

2026-11-29：Candidate后处理父选择不再查询`run_capacity_lifecycle`或旧容量owner。旧成功/失败来源及Store native-stage来源分别沿现有只读guard认证，saved-model最终保存完成复用historical detector extraction的公共校验；四阶段`cold_selection`/`csv_selection`形状、changed-export零重求解冷提取、PA handoff和父字节保护保持。后处理14项通过；因果/历史组合轮15项通过，另1项因测试期间继续修改冻结源码而拒绝，后在静止源码上定向复验通过。未运行商业native。

2026-11-29：Formal cross-solver诊断的profile-backed saved-asset导出和比较改由`msplatform.workflows.oa_recorded_release_diagnostics`经ArtifactStore拥有。原3个COMSOL saved-MPH导出、2个SIMION导出、粒子配对和3个比较器保持；Formal/source由原只读guard保护，PowerShell只运输显式Store、HostContext和预算。软件fixture实际运行3个比较器并核对Store身份和父字节，未启动商业COMSOL/SIMION。

2026-11-29：正常24-case理想场矩阵由`ideal_field_diagnostic`经Store拥有，AnalyzeOnly由扩展后的`historical_field_diagnostic`读取原24份日志和4份ION发布；旧PowerShell私有run-package、直接Start-Process和手工manifest退出。正常原生argv、母群、几何验证、24份CSV及Gaussian proxy保持。9项历史/正常Store行为测试通过，另有正常产物→AnalyzeOnly闭环定向复验通过；均为软件原生夹具，未运行商业SIMION。

2026-11-29：区域Ez sweep不再保留旧legacy owner，也不强行投影到split-OA/TOF Recipe。`field_idealization_sweep`直接在Store中执行原selector、共享ION母群、逐case原生argv和detector-census分析；`historical_field_diagnostic`继续拥有成功封存来源的只读重分析。旧独立PowerShell package/capacity/finalization入口及无生产消费者的diagnostic staging API已删除，selector测试直接调用Python校验。软件fixture覆盖成功、原生失败、发布恢复、Formal/历史源保护及正常→历史闭环；未运行商业SIMION。

2026-11-29：参数化OA几何与理想栅穿越smoke改由`msplatform.workflows.parameterized_geometry_smoke`经显式ArtifactStore和ExecutionContext执行。公开`oatof_verify`运输Store根、HostContext和预算；科学owner复用当前安装Lua/GEM与PA-family validator，保留两组件构建、两项family校验、raw审计、IOB构建、单粒子Fly的原argv、网格、receipt、TRACE计数及compact保留。旧`run_parameterized_geometry_smoke.ps1`及其手工三件套/容量/收尾已实际删除，无转发壳。Store恢复只重放stage和外层发布。4项Store行为测试及原入口/根8项测试通过，覆盖7操作、缺件、篡改、恢复、父字节不变和零原生重放；均为惰性原生软件夹具，未运行商业SIMION，不授予几何、原生或Formal资格。

The Candidate source closure now names only the canonical host lease and process
resources, replacing the two retired `common` PowerShell adapters. Its nine real
host/freezer entrypoint regressions passed in 28.144 seconds, including bound
Python, grant inheritance, failure release and unknown-writer protection. This
is software closure evidence, not a new native or scientific qualification.

Candidate stage reuse, design admission, capacity reading, Formal publication
and solver-free expected-value comparisons now import canonical `msplatform`
owners. The source freezer names those installed resources instead of retired
`common` modules. Existing behavior and missing/tamper tests remain; no native
result or scientific qualification is added by this ownership migration.

Candidate first-prepare freezing has three explicit input classes. Installed
`msplatform` Python and non-Python resources resolve only from the package;
`science_root` contains only the five declared JSON/GEM science inputs; newly
built PA/MPH and working files remain run-owned, reconstructible outputs. OA
workflow, COMSOL/SIMION and SolidWorks executable sources have canonical
component/workflow/backend/exporter owners; old project/common implementations
are not closure inputs. Source identity, containment, bytes and SHA-256 remain
strict, and all sources are preflighted before copying. Detached preparation with
only science data, missing/tampered inputs and legacy-source refusal pass, as do
the actual public first-Prepare, Postprocess, radial and compensation fixtures.
Installed public first-Prepare requires an explicit `science_root` through its
API/CLI; project wrappers forward their known root, and no `__file__`-derived
checkout fallback remains in the canonical compile/prepare chain. A real wheel
installed outside the checkout passes the public dry-run first-Prepare using
copied science data and a registered template. This focused wheel test does not
replace the final two-arm installation gate or native/scientific acceptance.

The no-native postprocess author fixture retains all ten independently named PA0 placeholder slots but shares their verified identical bytes within each isolated author directory. This removes about 148 MiB of physical duplication per author without changing capacity thresholds, source identities or the production per-slot freeze. Three former full-Repository failure cases (normal failed export, public postprocess/finalization, and failed cold export followed by analysis-only recovery) passed in 178.083 seconds; a storage probe found ten slots, one physical file identity and an unchanged source SHA. The earlier CI minimum-free-capacity failures remain recorded; same-SHA full-gate and native acceptance are still pending.

The public postprocess fixture now passes that isolated author as `science_root`, so the request `repository_root` and capacity CLI consume the same test-owned policy instead of the checkout's production 295-GiB minimum. The normal failed-export positive verifies the actual request root, zero test minimum and unchanged 64-MiB admission commitment. All three previously capacity-blocked public chains passed again in 206.074 seconds, including recovery and parent-byte assertions; production capacity thresholds and failure/refusal coverage are unchanged. This is fixture-routing evidence, not native or final same-SHA acceptance.

Candidate freezing now hashes the bytes actually read, checks the source once for drift and retains destination verification; phase AST projection still verifies the complete closure on every independent operation but decodes only its named Python consumer. Duplicate/unknown text selections fail closed, and unrelated tampering is still rejected. Three measured affected cases passed with wall times about 97.9→92.0, 91.2→90.8 and 81.2→80.7 seconds. This modest local I/O improvement is not a complete-gate speedup claim or a reason to remove the remaining lifecycle checks.

The five current OA candidate modules now resolve installed science, native-text
and workflow resources from their actual `msplatform` package root. Radial
prepared calls use that package's import parent and selected interpreter, not a
checkout `.venv`. Existing repository-shaped freezer/PA compiler APIs receive a
temporary projection of explicitly declared package files; frozen source IDs,
run identity, recovery and failure rules are unchanged. A real isolated
site-packages copy imported all five modules, read their resources, exercised
the radial owner command path and refused a missing installed baseline without
checkout fallback. Focused sync/analysis/compensation tests (64), radial owner
and frozen-import tests (3), the real geometry `--check`, Ruff and development
checks passed. No dependency installation, commercial native process, complete
OA suite or full repository gate was run.

Candidate PA construction now publishes cacheable component families and detached responses to the workspace-level `artifact_store/oa_candidate` ArtifactStore. `build_oatof_simion_runtime.ps1` uses Store probe/advance and pinned schema-3 assets; its active Store stage authorizes the exact candidate run, while native build verification, producer handoff evidence, and private Fast Adjust assembly remain unchanged. Producer handoffs accept either the exact Store journal or the precise legacy transaction path, and prepared Store verification is rebound through the frozen predecessor manifest. Field audit and native response runtime consume copied Store evidence under exact asset validation; legacy generation readers remain versioned historical paths. Direct verification passed 145 PA-cache, eight managed Candidate PA, 58 radial campaign, and nine runtime/formal-layout tests. No commercial solver or scientific qualification follows. `field_worker.py` retains the only four legacy PA transaction writers for its provider owner's immediate follow-up.

## Installed component PA-plan owner

`msplatform.backends.simion.simion_component_pa_plan` now owns the pure
four-component PA-plan compiler, commitment summation, constants and CLI. It
uses the installed `tof_geometry` physical/instance projection directly; source
paths, numeric commitments, cache identities and plan behavior are unchanged.
The Candidate workflow, Formal delivery builder, radial campaign and reflectron
compensation runner consume the installed owner. Their actual frozen consumers
passed after switching from the retired project path; the old project module has
no remaining production consumer. No native build/cache logic, PA, Refine, Fly
or scientific qualification changed.

The two-zone OA route is available through `msplatform oa-two-zone solve-comsol`,
`evaluate-simion` and `export-cad`. The first two requests consume the same
frozen particle release. CAD consumes the selected successfully saved COMSOL
model. Each result is published by its own calculation owner. The current
experiment runner records the selected results in a single receipt and uses
those same public requests. The prior Candidate aggregate runner and its
dedicated native stages have been retired. Explicit native host context and
the frozen input identity checks apply to the current owners.

The Python host adapter has its production sources in
`msplatform.execution.host_resource_python` and its packaged resource directory;
HostContext is transported with the selected worker environment. Its 37 protocol,
managed-worker and real-scheduler tests pass. The existing single-process observer
now also belongs to `msplatform.execution.process_observation`; its OA/native-stage
consumers and twelve focused observation/native-boundary records pass. One
pre-existing radial-pool fixture wait remains separately unresolved and is not
claimed as a pass. This ownership migration grants no new native or scientific result.

## Installed OA-TOF SIMION input renderer

`msplatform.backends.simion.oatof_inputs` now solely owns pure resolved-contract
validation, Lua/number serialization, resolved Lua, generated adjustables, Program
and Fly2 rendering. It uses the installed physical-geometry resolver and accepts
Program source text explicitly, without project file access. The project sync
entry retains Formal paths, frozen-seed and authority updates as thin delegates;
candidate preparation and reflectron compensation call the installed renderer.
Generated Formal bytes and scientific inputs are unchanged. This is a pure
software migration, not native execution or scientific qualification.

## Installed MATLAB resource roots

The independent `run_oatof_model` and `workspace_paths` entries derive the
repository from their installed MATLAB locations instead of stopping in `src`.
`run_oatof_model` requires an explicit scientific contract instead of inferring
project defaults from a checkout, and restores the MATLAB path on success and
early failure. The real candidate freezer supplies the isolated source layout;
old common/project helpers are not added to its MATLAB path. R2025b executed all
16 `OaTofArtifactContextTest` methods successfully in 147.709 seconds, including
canonical `which` origins, explicit-contract use, default and `FieldDesignOnly`
omission rejection, `GeometryOnly` argument guards and path/cwd restoration. No
COMSOL model or native solve was launched. The strict mass-spectrum decode
regression requires a new reader-thread `UnicodeDecodeError` on every Windows
reload, or the caller exception on other platforms, while preserving
`subprocess.run` identity and restoring the thread hook. The mass-isolation and
MR-history selections passed 30 Python parents / 88 records; no native worker
was started.

Retained MATLAB callers now pass their explicit resolved contract to the installed
`run_oatof_model`; builder and field-idealization smoke also bind a managed
scratch `OutputModelPath`. The two Cartesian negatives still require their
original particle-source and build-scope errors, and Formal destination checks
retain the original write-protection assertions. R2025b passed all 125 MATLAB
unit tests and the Formal COMSOL/CAD write-contract smoke. The real builder N=100
run reached COMSOL solver execution but did not return a completion report before
the outer 1800-second process budget expired, including about nine minutes of I/O
admission waiting. It remains interrupted and unverified, not a scientific failure
or native pass; field-idealization and modular-candidate native smokes were not run.

The project verifier now selects the current checkout `src` and explicit Python,
then initializes the installed execution HostContext instead of the retired common
host adapter. Its actual static preflight passed with confirmed lease release;
the selected installed-geometry partition passed three tests. This closes the
external-interpreter source-selection failure, not the pending native smokes.
Formal validation/delivery, parameterized geometry, field-idealization and the
candidate-flight owner now also use explicit Python and canonical execution
resources. Formal write protection, capacity and original consumer assertions
remain unchanged and are covered by the shared 103-parent/150-record selection.
The Changed fixtures now load canonical workspace resources, classify the
16,403,404-byte `iob_seed_placeholder_01.pa0` as `solver_native_binary`, and bind
Python using the actual explicit-runtime scripts. The three affected modules
passed 27 parents with 57 successful records in 54.357 seconds, including frozen
scheduler inheritance, zero-native refusals and source-missing protection.
The subsequent host-lease migration changed its explicit interpreter selection.
The freezer no longer matches or rewrites any PowerShell text: every frozen source
retains its exact original bytes and declares no transformation. The selected
interpreter is bound only by the existing runtime path and SHA-256 record, which
is checked before consumption. A conflicting environment cannot replace that
explicit interpreter. The payload/three-stage regressions passed in 29.820 seconds,
the actual frozen radial worker passed in 9.121 seconds, and the outside-checkout
frozen import plus missing-provider/source-tree refusals passed in 9.044 seconds.
No implicit `.venv` discovery or live-package fallback was introduced; complete
Changed and Repository acceptance remain separate. The follow-up Changed exposed
three remaining interpreter assumptions. The frozen scheduler now loads its
package-local host resource with the selected Python despite a conflicting
environment; the analysis wrapper accepts an explicit `PythonExe`; and the radial
fixture compares the frozen bytes with its actual controlled source. Their real
regressions passed in 9.955, 9.978 and 27.065 seconds respectively. This is still
software evidence, not native acceptance.
The follow-up remote Changed exposed three stale test contracts: the expected
frozen interpreter variable, package-local host resources in the SFI fixture,
and managed-flight overrides of the installed process owner. These now match
the actual implementations. The freezer method passed in 14.639 seconds, the
managed-flight method passed all four cases in 16.520 seconds, and all three
SFI entry methods passed in 7.772 seconds. These are software fixture results,
not native solver or complete-gate acceptance.

Remote Changed run `45512946727` at `94095504` exposed an initialization-order
defect in the real static entry: the geometry verifier constructed Formal paths
before resolving the component artifact root, so strict PowerShell stopped after
the theory preflight and blocked all four SFI test partitions. The verifier now
resolves its explicit Python and canonical component root before constructing
those paths, and no longer falls back to a checkout `.venv`. The real public
`-PreflightOnly` entry passed geometry derivation, generated-text synchronization,
geometry contracts and lease release; the adjacent layout/partition modules
passed nine tests in 13.311 seconds. This closes that first software failure,
not the blocked partitions, full Changed, native execution or P4 acceptance.

The related stable-entry runtime also constructed its scratch path from an
uninitialized component variable and replaced the already selected interpreter
with a checkout `.venv`. It now resolves the canonical component root once,
derives `formal/` and runtime scratch from that root, and passes the selected
Python to the existing staging owner. Eleven adjacent layout/staging tests pass
in 1.282 seconds, with PowerShell parsing and Ruff clean. No native Formal asset
or runtime qualification was run for this wiring repair.

The first current-source N100 COMSOL run saved its raw 985,127,714-byte MPH and
100-particle context, then spent hours in postprocessing rather than CPT solving.
Its 163,970 unique stored/query times required about 1,282 two-pass
`mphparticle` calls because every logical window contained only 256 fresh rows.
The user authorized stopping that writer; its interrupted run and saved evidence
remain unchanged. The shared reader now derives each logical window from the
existing 30.84 MB XYZ bound, reserves one row for inter-window overlap, and caps
small-population windows at 16,384 rows. Query times, both detection passes,
particle identities and scientific gates are unchanged, and an explicit XYZ
byte assertion protects the bound. N100 uses 12,849 fresh rows per window;
N5000 retains 256. R2025b passed all 125 MATLAB tests with no incomplete tests,
including exact call counts, payload bounds, cross-window events and complete
cohorts. Native run
`20261120_135534__test__comsol__oatof-candidate-functional__n100-read-batching`
then completed CPT, GUI save, all 100 detections and Python analysis in
600.743 seconds, but its original `interrupted` input-freeze manifest incorrectly
blocked retention. That outer failure is preserved; the entry now uses the
existing `checkpoint` state until terminal publication. Its independent cold
child `20261120_140742__analysis__comsol__oatof-n100-cold-read-batching` completed
in 536.606 seconds with 28 API calls and 446.1797491 API seconds, 100/100 hits,
zero field/particle solves, no parent save and unchanged parent SHA-256. These
measurements support removing redundant API calls, not a 49x wall-time claim.
The next native run again passed all scientific checks, then compact retention
removed its unprotected MPH and correctly refused the incomplete success
manifest. A subsequent attempt also confirmed that retention preserve paths
accept only native TRACE, not arbitrary MPH outputs. These failures remain. The
entry now declares `solver_review`, defers capacity finalization after its
success manifest, and seals the stopped heavy payload through the public owner.
Small real fixture `20261120_144333__test__repo__oatof-retention-solver-review`
passed that complete sequence with its MPH retained and ledger
`ready/rebuildable_payload`. Final native run
`20261120_144515__test__comsol__oatof-candidate-functional__n100-read-batching`
then passed the complete public entry in 595.825 seconds: 100/100 detections,
analysis receipt, success manifest and stopped-payload `ready` ledger. Its
992,737,771-byte MPH remains present with a matching manifest SHA-256 record.
This closes the shared-reader native/cold-recovery slice, not complete Changed,
Repository, installation or other scientific acceptance.

## Generic vector-field comparison owner

`msplatform.analysis.vector_comparison` owns static-sample validation and
comparison. Paired static-field execution and this project's cross-solver
diagnostics call `msplatform.compute.vector_field_samples` and publish a single
comparison Parquet. Numerical values, complete-coverage and source
identity checks are unchanged, and RF stationary comparison remains the distinct
non-OA consumer. Thirty-six focused consumer/owner tests pass; final installation,
Repository and scientific acceptance are separate open obligations.

The candidate source closure no longer declares retired `common/solidworks/*.py`
paths. Installed SolidWorks modules enter through the existing `src/msplatform`
enumeration exactly once and load from frozen `src` in isolation. The MATLAB bridge
puts `codeRoot/src` before inherited paths, with missing/tampered/out-of-scope
sources still rejected. Direct wheel and sdist-rebuilt consumers load the same
modules from their own site-packages. These are software checks, not a MATLAB or
SolidWorks native smoke result.


本文件维护项目当前事实、资格与开放任务。精确输入以[机器合同](../README.md#机器权威)为准，
执行入口由[项目README](../README.md#活动入口)导航；跨项目整机状态只查[统一集成状态](../../../../../docs/INTEGRATION.md)。
Paper 1 专用研究准备API的归属与退出条件见[分析说明](ANALYSIS.md#核心分析)。
已闭合的提供者迁移、回归及失败链冻结在[文档收口记录](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20261026__assembly-documentation-consolidation.md)，
不把实现迁移、局部验证或旧运行自动提升为新整机资格。

## 场理想化 sweep 执行与历史分析

`msplatform.workflows.field_idealization_sweep` 是正常区域 Ez sweep 的唯一生产入口。它直接消费原 case JSON，经现有 `build_field_intervention_argv` 保留选择器、同一 ION 母群和逐 case SIMION 参数，由 ArtifactStore 和受管 `RunSession` 拥有原生进程、失败证据及发布恢复；不经过 native Recipe，也不改变 detector-census CSV 或方法可行性声明。`--validate-config-only` 仅做配置/selector校验。

安装包的 `msplatform.workflows.historical_field_diagnostic.analyze_recorded_field_sweep` 接受成功封存的原 sweep `run_manifest.json`、显式 ArtifactStore 和预算。它在 Store claim（适用时）及原 OS 只读持权下认证冻结 case、同一 ION 母群与各 case 日志，使用现有 detector census 分析并发布可重读结果；manifest、run_config 和消费记录原字节随新结果归档。失败或中断源不会被当作完整 sweep；0 hit 的不可用统计与无法从记录证明的原求解耗时保持 null。不启动商业软件、不重采样，不产生新科学资格。旧正常入口的独立 package/capacity/finalization owner 和旧 diagnostic staging reader 已退役，无 forwarding shell。

## 历史质谱分析及旧执行退役

历史成功封存的 v1 质量谱通过 `msplatform.workflows.historical_mass_analysis.analyze_recorded_mass_spectrum` 读取，来源在分析子进程与 Store 发布期间受只读持权保护；结果经 ArtifactStore 和既有 RunSession 发布。输入包括原 manifest、mode、resolved 几何、COMSOL CSV/报告/完成凭证和 SIMION CSV/summary；失败或未收尾记录拒绝。旧 mass study、COMSOL retrace 和 SIMION mixed-fly producer 已移除，当前不再提供旧 PowerShell 入口。软件分析成功不授予新的商业原生运行或科学资格。

<details>
<summary>旧 owner 历史记录（已退役，以下命令不可再作为当前入口）</summary>

## OA mass-spectrum 旧 owner 的历史说明

以下保留迁移前实现的历史说明；其中 normal/partial composite 执行与 per-species retrace 现已退役，当前只支持历史分析及 finalization，不能作为新运行入口。

`msplatform.workflows.single_reflection_mass_spectrum_study` now owns five-species study ordering,
deterministic parent/prefix/mixed-source construction, explicit Formal and resolved-geometry admission,
per-species scientific completion, and sealed-parent selection. The original PowerShell CLI only selects
project defaults and an explicit saved execution environment/profile for normal, partial-successor,
reanalysis and finalization modes. `msplatform.backends.comsol.oatof_retrace` and
`msplatform.backends.simion.mass_spectrum` own the corresponding native actions through the existing
managed process owner; there is no second scheduler. The existing spectrum analysis module and its
mathematics are unchanged. `analysis/mass_spectrum_reanalysis.py` was retired after its selection,
freezing and worker responsibilities moved to the installed workflow/worker. Geometry, Formal and
workbench wrappers retained for other consumers were not removed.

Normal and partial runs freeze installed code and the retrace task from the installed COMSOL backend.
Its loader, segmented-output, detector-arrival and path helpers have sole executable sources in
`msplatform.backends.comsol.matlab`; the study no longer derives support files from the OA project or
`common/paths`. Project geometry, Formal assets, masses, charge, weights and study criteria remain
explicit research inputs. Separate per-species retrace and mixed-species Fly retain their different
physical meanings. The v47 negative native results are unchanged and are not rerun by this migration.
`ResumeAfterComsol` now requires `SourceRunPath` and a distinct new `RunId`: authenticated complete species
are reused from a sealed partial parent, authentic but scientifically incomplete species are retraced,
and altered completed records are rejected. A failed/incomplete species does not block otherwise valid
siblings. Reanalysis executes one observed frozen `python-analysis` operation, verifies analyzer, particle
reader and selected geometry against the original inventory, and starts no COMSOL/SIMION process or PA
materialization. Unknown writers and unconfirmed releases retain protection. Public path/process/host
launch bridges use their installed resource directory before the managed short alias exists, avoiding a
deep workspace failure without changing native run cwd or canonical identity.

The five masses, shared seed, N100-prefix-of-N1000 sources, five separate COMSOL completions, one mixed
500-ion Fly, retrace environment, six analysis products and `resolution_claim_allowed=false` are preserved.
Formal release assets and scientific qualification are unchanged. No commercial native execution was run
for this migration; inert native leaves and real managed owner/process/publication APIs provide software
evidence only. Ordinary wheel/sdist probes cover installed cohort construction, receipt parsing, verified
SIMION staging and resource origins; full two-arm installation acceptance and a real five-species native
acceptance run remain separate follow-up actions after commit.

Focused final verification on this worktree passed all **14 original tests in 585.472 s** and all
**4 new installed-study tests in 313.668 s**, with the shared GATE lease released. The original-to-new
assertion responsibilities are: sealed/tampered parent admission → `select_analysis_source` plus native
completion records; frozen analysis and schema/core negatives → the installed worker and original-inventory
SHA guards; reanalysis success/failure/finalization → the real managed owner; ambiguous CLI inputs → unchanged
PowerShell parameter binding; release-primary protection → actual process receipt and active capacity hold;
deep paths → managed alias plus resource-local bridge cwd; normal native argv/environment → installed CLI
and frozen task; partial replay → distinct successor with incomplete-only retrace; unknown writer → stopped
receipt requirement and retained hold; normal finalization → owner replay without native work; workspace
identity → actual frozen run configuration plus the unchanged ideal-publication check; geometry/Formal
freshness → installed document resolver and frozen-parent binding. Managed Result assertions verify stage,
manifest, capacity and actual lease files instead of retired PowerShell booleans. Import-stage error types,
frozen task paths, successor IDs and receipt field locations changed without dropping scientific or failure
coverage. No original substantive assertion was intentionally retired.

Remote Changed run `43942545593` exposed one stale entrypoint assertion: it still required the retired
PowerShell `New-RunPackage` path and its former resume error text. The assertion now checks the actual
installed-study module and `resume-finalization` dispatch, while the other five entrypoints retain their
existing lifecycle requirements. Real owner, publication and recovery behavior remains covered by the
managed tests above; this is test maintenance, not a production or native change.

The cumulative local Changed run then exposed two more retired-PowerShell assertions. The source-policy test now executes the installed cohort builder and checks all five N100 prefixes, N1000 parents, the 500-row mixed source and validation receipts. The Formal-isolation test requires the installed study for mass-spectrum and retains the existing verified-runtime helper for the other four consumers. Both test modules passed all 11 cases in the ordinary-install environment. Nine Candidate errors in that editable-interpreter gate were the already-diagnosed ambient-package fallback, not new production failures; the cumulative ordinary-install rerun remains separate evidence.

That ordinary-install rerun passed installation (1820.074 s), RF domain, integration and OA partitions 01/03, then exposed two further migration-specific expectations. The mass-spectrum host-resource fixture now verifies its installed entrypoint does not call the retired lease stub, while the other four legacy entrypoints retain their lease assertions. The missing-frozen-core negative accepts the actual FileNotFoundError and still checks the frozen `inputs/code` boundary and unchanged outputs. Both exact methods passed together in 43.750 s. The following rerun passed installation (1824.553 s) and OA partitions 01–03, then exposed two additional mass-spectrum AST assumptions in that host module and one environment-dependent early-error expectation. The fixture now accepts either the missing deployment/profile or missing science-file refusal, retains the old AST checks only for the legacy consumers, and checks the installed mixed-species `session.run_process` role/stage. All four affected methods plus the missing-core negative passed together in 44.999 s. The complete nine-path Changed rerun then passed in 2488.984 s, including ordinary installation, all four integration partitions, RF domain, all four OA test partitions, documentation, Ruff and development checks. Remote Changed run `43980992590` independently passed its changed-scope job in 9 m 25 s at `2dce031e`; repository integration was not selected. This closes the stale software assertions only; it is not a real five-species native run, complete Repository or scientific qualification.

The first real run `20261117_092500__sim__cross__mass-spectrum-five-v39` stopped during the first
COMSOL retrace because the frozen package omitted `load_oatof_contract` and the other existing MATLAB
helpers consumed by the retrace. It did not execute later species or the mixed SIMION Fly. The failed
owner sealed its evidence, confirmed stopped writers and released its capacity lease. The installed
study now freezes the actual `load_oatof_contract`, `oatof_paths`, segmented-output and detector-arrival
helpers plus the backend path and path-identity helpers, with byte-identity regression coverage.
The exact public five-species API test passes all native-inert units, mixed-source construction and new
resource-origin assertions in 72.521 s; focused Ruff also passes. The next run
`20261117_093500__sim__cross__mass-spectrum-five-v40` independently confirmed the same first-species
boundary by reaching `oatof_paths` and then stopping on the previously unlisted `resolve_path_identity`;
that failure is preserved and its dependency is now explicitly frozen. A fresh native identity is required.
These repairs are resource closure only, not yet a successful native or scientific result.

The subsequent real 10 Da retrace completed its COMSOL study but detected only 3/100 ions. All 100
terminal rows, including `no_detector_event`, are now written before the unchanged all-hit assertion.
The failed v41 run also exposed an undeclared generated release file; its owner hold remains protected
because a later finalization attempt correctly rejected the changed bound task hash rather than rewrite
that evidence. Independent species no longer have an incorrect sequential prerequisite: a CSV-proven
scientific detection failure is recorded with its actual count and does not block valid siblings or the
mixed Fly, while infrastructure and contract failures still stop immediately. Such a run remains failed
and does not force spectrum analysis that requires at least three detections. The inert negative/recovery
regression and the other three public study tests pass, including four valid siblings, failed-run evidence
and selective authenticated reuse. This preserves the 3/100 negative and is not scientific acceptance.

The complete native study `20261117_110500__sim__cross__mass-spectrum-five-v47` then executed all five
COMSOL retraces and the mixed 500-ion Fly. COMSOL detections were `mz10=25/100`, `mz100=39/100`,
`mz500=0/100`, `mz1000=18/100` and `mz2000=85/100`; SIMION detected all 500 ions. Every terminal CSV
was retained, the run remained `failed`, writers stopped and capacity was released. No spectrum analysis
was forced and `formal_gate_passed=false`. This closes the native execution and failure-evidence boundary,
not scientific acceptance, model equivalence or Formal qualification. The subsequent Changed gate passed
in 1830.934 s, including direct wheel/sdist-rebuilt outside-checkout use and all four integration partitions.
The isolated native-lifecycle fixture now includes the declared retrace helpers and the generated release
file, and its scientific-failure rows retain all 100 particles with `Hit=false` instead of an empty table.
The four remote-failing methods, four installed-study tests and the measured-source MR parent all passed
on the final candidate in 711.813 s. The complete Changed run then passed in 3596.992 s, including direct
wheel/sdist-rebuilt outside-checkout use. These are inert software fixtures and installation evidence;
they do not alter the negative native results or grant scientific qualification.

P4-120 now selects `run_fixed_particle_retrace.m` only through the active interpreter's installed COMSOL
backend; the public PowerShell entry no longer accepts a checkout `--comsol-task` override. P4-117 rejects
an absent frozen worker before importing scientific modules and binds the worker itself in the source
inventory, before any analysis call. P4-116 scopes the test CLI fixture to explicit calls rather than
replacing `subprocess.run` at import time. P4-122 retains raw timeout output and the complete run fixture,
including run configuration, operation/completion/capture and process/capacity records. The inert timeout
showed all six operations and a success manifest completed despite the 120-second outer limit; the outer
fixture now allows 180 seconds for startup/finalization while the stage observation remains unchanged.
Direct wheel and sdist-rebuilt installations each passed the real PowerShell run, partial resume, analyze,
finalization and wrong-source refusal with installed-only code/resources; these remain inert software checks.

P4-121 corrected the saved-MPH test to derive the repository root with four parent traversals and verify
the extractor's canonical identity. The real R2025b read-only run then passed `EXTRACTOR_SOURCE`,
`HIT=100/100`, `EVENT_FROZEN_ON_DETECTOR=100` and `STATUS_DETECTOR_HIT=100` under
`artifacts/projects/single_reflection_oa_tof_mass_analyzer/scratch/20261118__saved-mph-backend-origin/`.
The COMSOL lease was released. A separate startup-only MATLAB crash was preserved there; an attempted
cross-model N100 comparison was not accepted as this test's reference and does not alter the 1 ps contract.

The candidate freezer now consumes `artifact_identity_archive` only through the default installed-package
closure; the retired common extra is absent rather than duplicated under its new path. All 77 original
candidate-workflow methods passed in 853.185 s, including the Formal preflight without the retired
`comsol_task` keyword and the previous source-missing/duplicate regressions. This is software closure
evidence and does not change the native scientific failure above.

The Candidate native entry `run_oatof_model.m` and its contract-build task now have their sole sources in
`msplatform.backends.comsol.matlab`. The project workflow, source closure, Formal selector and native test
entry consume those same installed files; no second project copy remains. This ownership change does not
rerun COMSOL or alter model physics, the five-species scientific failure or Formal qualification.


</details>

## 当前状态

### 可安装COMSOL原生资源切片

`run_oatof_model` 提供显式几何及场准备。受管二区 N=100 阶段使用冻结的 resolved 合同及 ION，调用私有原生模型入口。原始 `sol2/pdset1` 先保存，同路径再完成 GUI 与观测导出。当前检查和新代码下尚未运行的原生范围见[仓库迁移记录](../../../../../docs/development/architecture-migration.md)。

OA-only配对静态场的MATLAB构建/导出器及加速器实体、仪器投影和零厚栅helper的唯一实现位于
`msplatform.adapters.comsol/matlab/`。活动静态场任务通过`native_resource_directory()`安装路径调用；
候选与历史几何读取使用同一组 helper，项目旧副本已退役。Shared mesh helpers have their sole executable sources in `msplatform.adapters.comsol/matlab/`;
the old common copies are retired.本次只迁移源码与软件接线，不新增MPH、原生求解、保存重开、GUI/CAD或科学资格。

paired静态场SIMION采样器和paired脉冲SIMION回调现唯一保存在`msplatform.backends.simion/resources/`。
当前缓存验证、Lua任务、Program及dispatch代码身份直接消费安装资源，旧项目文件已退役；
旧manifest所绑定的项目路径仅用于历史完成结果只读复用，不改写历史记录。采样坐标、`pa:field_vc`
符号、脉冲时钟与回调、Program嵌入顺序及Lua原始字节保持；本迁移不启动场求解或Fly。

paired CPT主脚本、Cartesian释放读取与CPT步策略helper的唯一实现现位于`msplatform.backends.comsol/matlab/`。
普通构建、Candidate源码闭包、同步、重追踪、冷后处理和MATLAB测试均显式加入该安装目录；paired任务只生成新位置调用。
三份MATLAB原始字节、算法、原生读回及原ID语义保持，项目旧副本退役且无转发；本次不启动COMSOL求解或GUI。
Actual R2025b execution exposed a second path defect: MATLAB refuses a folder named `resources`
on its search path. All eleven installed MATLAB sources now use the ordinary `matlab` directory;
the resource selector, wheel metadata, active launchers, frozen declarations and tests use that same
location. The eleven source files retain their original bytes and SHA values; historical snapshots are
unchanged. The SolverPolicy, CartesianRelease and PairedAcceleratorPulse class fixtures assert actual
function origins, and the existing software runner includes all three classes. This is a source-layout
repair; COMSOL models, field/particle solves and scientific qualification require separate evidence.
Official basis: [MathWorks genpath](https://www.mathworks.com/help/matlab/ref/genpath.html), checked
2026-11-09; the installed R2025b `toolbox/matlab/general/genpath.m` excludes `resources`, and the
runtime refused its `addpath` before any tests ran. The 2026-11-11 R2025b source-origin recheck passed all 38 selected SolverPolicy, CartesianRelease and
PairedAcceleratorPulse cases (21.7814939 seconds; zero failures or incomplete tests). Before and after
the run, `which` resolved all three production functions to this canonical `matlab` directory.
The original MATLAB path and current folder were restored and the public GATE lease was released.
No COMSOL server/model, field solve, particle solve, SIMION or GUI was started.

2026-11-16 current-source P4-12复验经原九suite公共R2025b launcher运行
`20261116_212939__test__comsol__oatof-matlab-unit-p4-12`：125/125通过，0 failed／0 incomplete，
外墙262.271秒。其中SolverPolicy 18、CartesianRelease 8、PairedAcceleratorPulse 12共38项全部通过，
`which`分别绑定本checkout的`oatof_cpt_solver_policy.m`、`oatof_read_cartesian_release.m`和
`run_paired_accelerator_pulse.m`至`src/msplatform/adapters/comsol/matlab/`。MATLAB PathFixture及teardown通过，
但本轮没有独立前后path／cwd transcript，不另称单独测量。launcher attempt 1退出0并最终释放COMSOL lease；
外层审计wrapper在成功报告及释放后因未设置`$LASTEXITCODE`退出1，保留为wrapper次错，不改写原测试结果。
未运行独立finite-pulse科学脚本或场／粒子求解。

飞行管、反射镜和检测器variant Lua旧项目路径原先仅转发安装实现；实际smoke、冻结依赖、集成及物理测试现已直接消费新位置，
三份旧桥已删除。新原生builder字节、错误拒绝及fast_adjust输入不变；本切片未启动SIMION或生成PA。

### P2 V6：理论与峰结果的公共语义

完整科学电极几何及工作电位由`geometry_contract.resolve_electrode_geometry`唯一构造，
拓扑直接消费该中立结果；不再要求SIMION detector marker或从原生电压表按标签回查。
`resolve_physical_geometry` projects the canonical detector and electrical groups into SIMION.
New SFI, Formal and compensation builds use the complete physical detector: the baseline has a
40 mm radius, 1 mm thickness and active face at z=0. The 0.1 mm marker parameter and 0.02 mm
capture depth remain separate numerical controls. The explicitly selected Formal detector build
limit is 128 MiB; a 64 MiB request still fails its capacity check. The earlier two- and three-zone
parity results apply to their original implementation and frozen runs. The current SFI geometry
build and selected native IOB point observations now cover the 1 mm body; their exact overlap
and vacuum-priority limits are recorded in the [integration state](../../../../../docs/INTEGRATION.md#单反射整机). Coupled fields and trajectories for the new physical detector remain open.
The integration Program now retains that body at every flight phase; only return observation
is armed by trajectory history. All 38 Program tests passed on the integrated successor
(32.344 seconds), including outbound, stationary, unarmed and valid-return callback cases.
The new detector projection/Formal placement modules also passed all nine tests (1.466 seconds)
after supplying explicit temporary working directories and software-process timeouts.
These are standalone-Lua software checks, not native field or flight qualification.
The first public Changed attempt failed in development standards and ordinary installation;
its mass-spectrum test rejected current geometry bytes against an older immutable witness
before analysis. The fixture now materializes the witness's original geometry and verifies
its size and SHA, retaining every original input/output assertion. The active Formal Program now rejects outbound, stationary and unarmed detector splats,
matching return observation while keeping the physical body present. Its generated-source sync
and 18 Formal/contract tests passed (0.271 seconds), including all four real Lua termination
cases. Two later Changed runs exposed stale software checks: the integration detector-domain
test still expected the former 0.1 mm body, and the Formal text guard required the former
unconditional detector branch. Their successor preserves all geometry checks and explicitly
checks detector instance, return direction and prior reflectron traversal. The full geometry
module passed 25 parents / 55 records in 3.796 seconds; the complete Formal static geometry
check and all three disabled-condition negatives passed. On 2026-11-16 the integrator reran
`test_canonical_detector_formal_program` at current source: all three parents passed in
0.169 seconds, including unarmed/non-detector, wrong-direction and valid-return real Lua
controls plus physical PA coverage and canonical body midpoint negatives. These are software
results, not new native, Formal asset or Repository qualification. The original remote failures remain.
The earlier complete ordinary wheel and sdist-rebuilt-wheel parent passed on its own
production/test candidate in the normal host context (982.713 test seconds, 993.313 command
seconds). Both arms exercised the saved-field SFI consumer, canonical detector projection,
missing-resource and tamper controls. All 515 runtime payloads matched both distributions;
526 nongenerated build-source records matched the checkout. Five generated setuptools
metadata records remain build outputs, separately recorded rather than checkout inputs.
The prior Changed attempt remains FAIL: 10 PASS, one installation failure and 14 blocked
stages, command wall 1524.752 seconds. Its live foreign reservation could not be queried
(OpenProcess error 5); the later normal-host run passed, but the access-denied root cause
is still open. These results do not close Repository, native coupling or the 15-minute goal.


三区理论公开因子改为`time_scale_s_sqrt_v_per_mm`（s·√V/mm），源中心为
`center_extraction_position_mm`，公开提取坐标为`extraction_position_mm`。
原点是理想排斥极参考面，朝中间栅和出口为正；机械sectioned局部坐标须减去排斥极的z原点，
不能将一维理论坐标直接当全仪器x或z。原公式、常量和算序保持；旧版本campaign的`center_x_mm`
仅在具名reader映射，旧配置、schema及run不改写。实际working_points.json新写入schema2 envelope；
旧producer通过精确旧writer投影保持完整执行AST检查，其余数学或执行变更仍拒绝。
独立SI分段运动、负初速、非零原点、单位及历史reader补验通过；不是原生场或轨迹资格。

真实COMSOL检测事件分析现显式发布result4、metadata2及receipt2，直接调用规范
`msplatform.analysis.peak_metrics.compute_nominal_mass_peak_metrics`；新标量为
`nominal_mass_resolution_fwhm`。唯一KDE/FWHM数学和method_id保持，原始CSV和科学分析合同3保持。
metadata明确首个全局峰、最近半高交点及线性插值，质量轴仍未绝对标定；共同钟为unspecified、
科学资格为not_assessed。实际CLI/JSON/CSV/PNG和hash绑定已定向补验。
默认single结果3、SIMION recording、comparison、compensation、radial、ideal-source及其余具名分析
现均直接使用`msplatform.analysis.peak_metrics`；旧活动桥已退役，冻结来源、数值、单位和资格语义保持。
接受域纵向拟合及publisher冻结探针同样直接使用`msplatform.analysis.longitudinal_fit`，旧公共实现退役。
publisher可将checkout外普通安装模块按`src/msplatform`规范目的路径冻结，并绑定实际加载字节；
The aperture readers use the neutral `msplatform.io.file_identity` implementation. Their snapshot includes
the actual root, analysis and I/O package initializers, fitting code and file-identity code, without loading execution.
The four publisher tests pass on Python 3.11, including frozen reader imports with a competing regular package,
snapshot module-origin checks, and rejection when the frozen identity implementation is missing despite that package.
This is bounded software evidence, not wheel/sdist, native solver or scientific qualification.
The subsequent GitHub run exposed a test-only dependency-path assumption: a normal Python installation
does not have a venv's `Scripts/python.exe` layout. The isolated publisher probe now receives the actual
interpreter dependency directories, checks NumPy provenance, and runs with both the selected and base
interpreter when distinct. Frozen-core origin checks, the competing-package control, missing-I/O
rejection and the numerical fitting assertion remain. Candidate crash/replay verification also reads
the journal constant from its canonical I/O owner; publication and recovery assertions are unchanged.
项目粒子物理消费者及Candidate闭包直接使用`msplatform.contracts.particle_physics`，常量、公式和冻结身份边界不变。
机器合同科学函数直接使用安装实现；真实checkout根从`common.paths.repository_root`取得，不进入可安装科学核心。

独立解析验证、二区基准、三区调节量检查、参数搜索和稳健性比较从
[理想场计算入口](theory/three_zone_accelerator_ideal_theory.md#8-理想场计算与研究依据)进入。
各入口冻结实际作者输入、实现来源与所用的已发布结果。旧研究计划和回执留作历史证据。
Joint exact flight-time and deterministic root collection live in `assembly.models.oa_tof.ideal_time_of_flight`
and `ideal_root_solver`. They use the accelerator component’s source and state APIs and preserve the original
equations, constants, root clustering, branch evidence and caller-defined limits.
`ideal_source_comparison` now owns explicit paired axial sources, fixed-geometry working
points, complete mother-cohort fates and total-instrument pulse-relative propagation;
`ideal_acceptance_theory` owns the matching Taylor coefficients (including factorials),
uniform-position variance and first-order residual-velocity projection. Canonical peak
analysis remains in `msplatform.analysis.peak_metrics`. Missing, singular and unsupported
arrivals, the finite-width remainder and one-dimensional scope retain their original
meanings. All four old root bodies are retired without aliases; historical scientific
source hashes remain strict. This migration grants no new native or scientific qualification.

The finite-source quadrature/envelope, deterministic population density, population
moments and linear third-order/fixed-length design implementations now belong solely to
`msplatform.components.single_reflection_oa_tof.ideal_acceptance_design`,
`ideal_acceptance_density`, `ideal_acceptance_experiment` and
`ideal_acceptance_linear_design`. Their public types,
mathematics, explicit controls, exception reasons and original scope are retained;
the four root bodies are retired without aliases. The actual acceptance and slope
callers record the selected canonical kernel sources through their existing input
snapshot mechanism. This is audited live execution, not a claim that copied source
snapshots are executed. The three reusable ideal-source scientific roles now have
one installed workflow closure under `msplatform.workflows.oa_tof_design`: residual/
width comparison, theory-first acceptance and the scalar-reference slope study.
Their public input bases are explicit; a dedicated ArtifactStore owns each new
standalone run, or the workflow joins its matching protected parent Store scope.
The existing managed owner still freezes and observes the native stage. Store claims
or file guards protect every resume source through publication; Store reservations
replace the old ledger/TTL path. The managed result returns actual Store/stage
identities, and finalization recovery replays the existing stage plus outer Store
publication without another state machine. Scientific workers consume selected frozen
records, never re-resolve original author roots. The six corresponding root bodies
are retired without aliases. Same-epoch modern resume and the finite original-basic
reference-only reader are separate contracts; pre-migration modern scientific
identities are not automatically upgraded. Original snapshots remain unchanged.
The finite original-basic reader proves its known producer/input witnesses and
rechecks the original complete CSV with frozen settings and environment. Its older
input set is not a complete transitive frozen execution closure (including the
historical constants); no missing historical source is supplied or executed today.
Four finite provenance associations intentionally map the exact original delegating
source witnesses to their already-selected canonical implementations, and the
source-experiment validator's explicit-path revision. Both original and selected
source SHAs are locked; this is an association-rule migration, not unchanged raw
identity, a generic source waiver or complete historical execution equivalence.
Software, ordinary installation and native qualification require their own evidence;
this solver-free workflow grants no commercial/native or Formal qualification.
The Store lifecycle migration passed 28 source-comparison tests and 16 acceptance/
failure-resume consumer tests, plus two real Store recovery-primitive tests. These
covered explicit/matching Store scopes, ready and failed resume sources, long-path
alias cleanup, scientific failure preservation and publication replay. No commercial
solver ran; the complete two-arm installation probe remains a separate acceptance.

The TOF worker now selects its actual analysis/contracts/execution/I/O and TOF/OA/RF
provider closure through the existing package freezer, instead of copying unrelated
backends and components into every run. Per-run copies, declared resources, source
joins and pre/post execution guards remain. Missing or modified executor resources
and absent numerical modules still fail before science; no author-tree fallback is
allowed. A single sequential source-overlay comparison on the same host, inputs,
seeds and concurrency passed basic, resume, single-candidate, fixed-length and slope
cases for both versions: 152.558427 seconds before and 97.175327 seconds after.
All 17 result CSV files matched byte-for-byte, and both source inventories remained
unchanged. This is one software comparison, not an installed-package or full-gate
speed claim. The complete affected module passed all 26 tests and 24 subtests in
77.561 seconds. Ordinary wheel/sdist acceptance of the combined MR/IP successor
and this closure change passed in 1000.732170 seconds, with both installation arms
and source/HEAD/status/index guards unchanged. This broader successor is not the
same source as the preceding 1130-second installation, so those totals are not a
controlled speed comparison. The full Repository and 15-minute targets remain open.

质量谱树外重分析的冻结检查按实际科学核心schema完整集合及逐文件字节/SHA验证，
不以固定schema数量替代闭包；原母群/几何、坏ID与缺失核心拒绝保持。
Candidate与质量谱冻结声明直接绑定安装SIMION aperture实现；旧公共aperture桥已退出，不改变几何或资产字节。

2026-11-08稳定资产核对定位到`accelerator.pa1.recovery-backup`：其112,550,528字节及SHA-256
`2ec3efe52bcb081bc40141497332fbcf77a4a4aed5a3c9192b2fed5c39e6aacf`与受管`accelerator.pa1`
完全一致。该未登记冗余恢复副本已从Formal目录退役；正式资产、manifest与计数规则未改。此为资产归属修正，
不是缺件豁免或新的原生验证。
The 2026-11-11 read-only stable-entry check independently confirmed that the named backup is absent,
the managed PA retains that recorded identity, and all 54 manifest-listed SIMION assets match the
54 actual payload files. Native runtime verification was explicitly not requested.

2026-11-16 当前只读复核使用现有 `verify_manifest_assets` 对显式Formal根的全部65份资产重新核对实际字节与SHA-256，
无漂移；`accelerator.pa1.recovery-backup`不存在，受管 `accelerator.pa1` 仍为上述身份。当前manifest声明56份SIMION载荷，
实际也为56份且路径集合闭合，因此旧54份是上述历史时点计数，不作为当前期望。此次没有运行SIMION、GUI或Formal科学验收。

### P2 R0：受控测试超时现场

原Changed运行41531065614的partial夹具30秒超时仍保留，历史根因未复现。
测试专用进程边界现保留argv、单调时序、原异常输出（Windows上允许为None）、
独立drain原字节、events/completion及PID创建身份；不会将后续drain字节填回原异常。
只对ACK后归入本夹具Job的合成子树实施有界清理，不改变生产求解器策略或原30秒预算。
该范围采用已安装pywin32的[Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)
及[AssignProcessToJobObject](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject)
官方进程归属接口（2026-11-03核对）；不允许breakaway，启动归属设置和清理耗时另列。

完整适配器测试模块16 PASS／0 skip，79.061秒；默认4路的四方法有界cohort 4 PASS／0 skip，
25.887秒。独立负例覆盖真实超时、原错误与次要诊断失败、子树清理和无关进程存活。
这证明测试边界的取证与清理，不证明旧远端超时根治，也不授予原生、GUI/CAD或Formal资格。
测试诊断默认存入TEMP下唯一`oatof_fixture_diagnostics/compensation-*`目录；
CI两种范围均沿现有always工件上传具名诊断目录，不打包整个TEMP。
全局R0/P2出口及旧证据限制由[路线图](../../../../../docs/ROADMAP.md#科学核心与平台边界迁移)跟踪。

Master CI [42005089427](https://github.com/Bibibabibobi96/mass_spectrometry/actions/runs/42005089427)
at `8855f52ffde79c24ba30f94a7bf7940a0a4a68b6` subsequently failed in the
actual-live-child test's temporary-directory teardown (WinError 32, then 5),
after its body assertions passed. The original directory-handle owner was not
retained and remains unknown. This is distinct from the historical timeout.
A controlled local test now reproduces WinError 32 on the empty owned directory
while its verified child is not yet signaled, despite an empty interposed Job
census. It establishes a missing completion barrier, not the old lock owner's identity.
The shared test helper now pins identity- and membership-verified member handles
before termination and waits on those handles within the existing cleanup budget;
root EOF and an empty census alone cannot establish child completion. Diagnostics
for this test are retained outside its disposable directory. The controlled regression
passed both subcases (0.201 seconds); the complete adapter module passed 19 parent
methods and 21 subtests, zero skips (83.157 seconds; sequential public run 88.0584038
seconds). All four source identities remained unchanged and the resource lease was
released. Required Changed validation then passed 25 stages (27 not applicable):
3,254 unique parent methods, 3,252 successful and two skipped; all 4,387 subtests
successful. Public wall time was 2,114.5653709 seconds, internal 2,113.106669 seconds,
eight workers. All 2,815 captured source paths and the four-file dirty worktree
remained exact. These successor results do not rewrite the original CI failure.
If a snapshot or handle acquisition fails, its secondary diagnostics do not
confirm complete descendant draining; this repair makes no such blanket claim.

This uses Microsoft's Windows Job/Process APIs through installed pywin32:
[TerminateJobObject](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-terminatejobobject)
terminates members as TerminateProcess does; external
[TerminateProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess)
is asynchronous and requires a process-handle wait for completion (Windows 10,
reviewed 2026-11-05). This is project test-support composition of official APIs,
not a production solver policy or new native/scientific qualification.


### 2026-11-02 V4 科学核心与冻结消费者迁移

Candidate 源码闭包使用公共 `enumerate_python_sources` 显式冻结 `src/msplatform` 的完整生产源码和
`.schema.json` 资源，替代已迁走的旧 schema 路径；原始科学合同、父 run、历史 receipt 和既有资格不改写。
COMSOL 普通分析与冷读预检的 Python `-I` 边界消费本次快照的公共 `python_import_roots`，
业务调用前核对所有已导入科学核心的模块来源。冻结核心缺失时不得由宿主 editable 或安装环境补齐；
旧快照未依赖新核心时仍使用自己的原实现。

四阶段因果身份中的 analysis 投影同步绑定实际 canonical 峰形与普通文件摘要实现及其包初始化，
不再仅依赖旧桥文件的摘要；实际峰形实现变化会使 analysis 身份变化，不无依据地改变 native、export 或 sync。
T5、300 mm 与 C3-J3 publisher 从 canonical 包定位实际输出 schema，仍沿原发布身份校验与父输入保护；
安装资源不要求位于工作区，不能把 editable 安装位置当作资源归属合同。

目标软件行为 distinct 16 项通过：隔离导入、缺失冻结核心拒绝、额外声明与非法输入、真实 Candidate 编译
4 项 15.033 秒；正常 argv 运输 1 项 2.543 秒；峰形变化的因果身份 1 项 3.937 秒；
原 CLI postprocess 与实际四阶段后继 2 项 22.730 秒；完整 300 mm publisher 模块 8 项 4.874 秒。
Ruff、定向开发标准与任务差异检查通过。首轮 3 项中 1 项失败（7.693 秒）的事实保留：
公共 roots 模块在设置 src 前间接载入宿主核心；将该公共模块的身份依赖延迟至实际复制操作后复验通过，
未放宽来源校验。
这些证据均为软件与纯分析验证；没有新商业求解、模型保存、GUI／CAD、完整 Candidate 或 Formal 资格。

三个 publisher 将实际规范包的输出 schema 按原字节冻结到本次 `inputs/schemas/`，
run 配置和 manifest 绑定该本地副本的相对路径、字节数与 SHA；普通安装的资源无需位于工作区内。
各自仓库源码输入仍必须属于工作区，发布失败清理私有 staging 与锁，重复发布仍拒绝。
普通 wheel、锁定运行依赖与 Python 3.11 的 `-I` 环境仅加入项目源码根，不加入 `src` 或旧 venv；
已加载核心模块均来自该环境的 `site-packages`。T5 完整模块 10 项中 9 PASS／1 原可选 receipt 未配置而 skip
（2.476 秒）；300 mm 与 C3-J3 两模块 14 项全部通过（8.266 秒），含真实五点候选逐项对照、
父输入不变、schema 身份与故障收尾。保留修前 T5／300 mm 外部资源被错误拒绝的 RED（0.951／0.920 秒）。
此调整仅修复可安装资源的可移植发布，不改变科学编译值、原子发布规则或非 Formal 资格。

独立 mass-spectrum 重分析的源码清单与实际 PowerShell 启动边界也显式冻结规范核心及 schema，
以本次快照的公共导入根执行。计算前核对分析器与已加载核心来源，缺失核心时拒绝宿主安装补齐。
定向真实分析回归通过（16.141 秒），保留父几何、母群 ID 拒绝及父 manifest 原字节保护，
并实际验证删除冻结核心后失败；未重新飞行或改变原分析口径。

径向紧凑化与反射器补偿两个完整软件模块联合复验 78／78 通过（77.455 秒），包含真实冻结 Python worker、
公共 owner 恢复和软件原生边界夹具。此前同范围 27 项 ERROR 的失败事实保留；修复共享 schema 定位及
canonical 源码冻结后重新执行，未将夹具日志中的 Fly／PA PASS 当作商业 SIMION 运行或新物理资格。
The later canonical-dispatch migration exposed a fixture closure omission: its inert dispatcher lacked
regular package initializers and an explicit `src` import root, so the subprocess reached the ambient
real dispatcher and correctly rejected the minimal fixture plan. The fixture now restores its previous
environment and verifies the actual dispatcher origin for all three replans in both recovery modes.
All 19 original test-method bodies remain unchanged; the complete adapter module passed in 79.429 seconds.
The original 231-parent consumer batch remains recorded as FAIL (230 passed, one parent with two failed
subcases); this focused correction does not retroactively make that run pass or confer native qualification.
The later execution-path migration also requires the canonical package closure in
the isolated compensation fixture. It now uses the existing scientific-core copier
before installing its explicit inert dispatcher; all original assertions and three
dispatcher-origin checks remain. The complete 19-parent adapter module passed
(40 records, 116.252 seconds). This is fixture validation, with no native execution.

正常 COMSOL core 的计时与显示移入实际调用的 `oatof_report_model_timing`，该函数不接收模型；
原 native builder、后处理、同路径 GUI 保存及 context 更新次序保留，不增加求解或保存。
完整来源仍冻结新 helper，正式 MATLAB 软件 runner 默认发现其两个行为用例。
Root R2025b 两用例通过（0.750秒），core／report 静态检查无问题；真实冻结 import 与 helper 字节回归通过2.137秒。
这只分离呈现职责，完整阶段依赖与恢复接线仍在整合，不代表新的求场、GUI 或科学资格。

退休 campaign 的 `--status` 读取原请求及终态事实，当前 authority 缺失或变化以诊断返回，
不要求用今日配置重新认证历史，也不重新授权执行。活动请求与执行仍走严格校验，状态查询不做科学评价。
完整对应软件模块15项通过（7.344秒）；同输入对照确认旧实现因 authority 漂移拒绝查询，
修复后仍为 retired／execution_authorized=false，输入原字节保持、零原生调用。

普通 COMSOL builder 恢复在配置电势节点前创建 `es` Electrostatics，并绑定既有 `sel_vac`；
不改变真空选择、几何、电压、材料或数值合同。该三行初始化在静态 ON 重构时遗漏，
`20261031_201923__sim__comsol__candidate-save-fault` 已在几何完成后、网格及求解前真实失败，
公开命令68.974秒；公共 owner 已发布 failed 终态并完成容量、租约和执行 alias 收尾，未产生已解 MPH。
修复采用 [COMSOL 6.4 physics API](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_api_general.47.51.html)
支持的创建与 named selection 方法（2026-10-31核对），与本项目成对静态场提供者一致。
独立运行 `20261031_204430__sim__comsol__candidate-es-configuration` 经正常 CLI 验证4个真空域、
30个电势节点及其实际电压（公开77.855秒）；29个电极选择非空，原残余外壁差集为空。
一次性作者副本在网格前主动停止，公共 owner 保留 failed 终态并安全收尾；检查通过不改写为整次请求成功。
前三轮配置探针的 Java 数组转换、残余外壁及边界全集相等断言错误均保留为失败证据；
最终探针遵循官方物理选择过滤语义，仅检查实际边界不越出原命名选择。
没有网格、求解、已解模型保存或科学资格声明；后续保存／冷恢复验收仍未完成。

MATLAB 原生输出的写入授权现复用公共真实路径身份解析：现有 junction 祖先与未来 MPH 文件名分别处理；
鉴权不依赖环境声明，执行仍保留原短路径。Formal／外部 junction 继续拒绝；软件路径回归不代表求解或科学资格。

候选设计测试另退役锁定旧 core 内反射器电压赋值文本的断言；不把相同字符串搬到新 builder 继续设门。
完整候选设计模块24项通过（3.441秒），实际 resolved 编译、非法几何／电压拒绝、显式数值及默认物理回归保留。
该结果仅关闭此项实现布局 CI 失败，不代表旧结果转换、最终 CI 或真实求场已完成。

2026-10-31 原生保存与后处理拆分后，退役只锁 COMSOL core 文件位置/参数赋值字符串的重复检查；
探测器显式 x/z 与理论焦面的独立性改由真实纯几何投影行为覆盖，MATLAB resolved loader 与命名入口行为
仍负责非法坐标、派生矛盾及合同消费拒绝。Formal 合同消费/资产身份门禁保留，不将源码布局通过当作原生或科学资格。

2026-10-31 执行 profile 的职责字段演进后，既有 `sync_geometry_contract` 同步器现同步活动作者表的
显式 execution profile 来源绑定；只接受固定 `config/execution_profiles.json`，不手填摘要或跳过身份校验。
已退役 campaign 的状态、执行授权、科学行与旧 run 冻结副本不变；状态查询可用不表示允许重新执行。
理想源入口测试按实际 analyze 动作、工具、输入、seed／run 绑定及输出验收，不再读取已退役的验证等级字段。
这项维护只修复源码／合同 CI，不产生商业求解、科学资格或重新授权。

The retired three-zone study used a v2 plan. In the archived implementation its authoring contract was refreshed
through the existing `run_theory --refresh-authorities` compiler when repository-source imports change;
strict authority byte/SHA checks remain in force. The approved canonical-detector
numerical projection changed the generated geometry to 10,603 bytes without
refreshing its active campaign binding. The canonical renderer now updates that
record's byte count and SHA while preserving every scientific field and the
other authorities. Both original mapping and theory modules passed 22 tests /
29 successful records in an isolated fixed candidate; missing, stale and
tampered bindings still refuse. This source repair does not establish a full
Repository, native or scientific result.

The v1 plan remains frozen historical evidence, and current C3/J3 authoring uses explicit working-point inputs.
Its current file bytes are preserved; strict loading rejects its stale source binding. Earlier maintenance
(including the 2026-10-31 geometry refresh and later source migrations) had already updated this repository
copy, so it must not be described as the original historical freeze. Original run/receipt snapshots retain
their own identities. This correction does not execute scientific stages, commercial solvers or native
SIMION, and does not confer scientific qualification. On the composed P4 successor, the original
theory-experiment, C3/J3 mapping and T5 compiler modules passed 31 of 32 parent tests (21.031 seconds);
one existing optional T5 receipt test skipped because `OATOF_THREE_ZONE_T5_RECEIPT` is unconfigured.
All seven executed subtests passed. The public
refresh and validate commands passed, the refresh is idempotent, and non-authority fields are unchanged.

Candidate source freezing selects the canonical particle-count module through the existing complete
`src/msplatform` enumeration and its JSON resource exactly once. Redundant explicit module rows are
removed without changing the selected unique files or their bytes. Duplicate-source rejection remains
strict, including a regression that reinserts the redundant declaration and requires rejection.

The Candidate and mass-spectrum cold launchers add the frozen `src` and root before importing
the relocated source selector. Adding `src` after that import could leave an installed package cached;
the existing module-origin assertions correctly rejected this P4 omission. The mass-spectrum regression
now extracts the actual PowerShell launch assignment and runs its analyze CLI, retaining invalid-ID
and missing-core rejection. All four previously failing Candidate methods and all nine mass-spectrum
parents passed in focused reruns; the complete cold-input scope covered 31 distinct parent methods
with no skips. This is software/frozen-source acceptance, not a new solver or scientific qualification.

ION 生成入口支持显式 `-PythonExe`，其次使用 `SIMULATION_PYTHON_EXE`，否则使用仓库 Python 3.11 环境；所选文件缺失即拒绝。Candidate 冻结源码时仍将该选择绑定为本次唯一解释器，不在后续运行重新选择。受管进程按真实 worker PID、创建身份、握手、退出和输出排空确认归属；系统 Python 的 worker 与 launcher 同 PID 合法，venv 也可能不同，不能用 PID 不等代替归属证据。

COMSOL普通构建的绘图现只取原始完整解中的最多50列，不修改释放N或为大母群重跑`sol2`；科学事件和统计仍消费原完整母群。相同主题另移除“末点未靠近探测面就按8倍因子从头重解”的隐式策略：末点接近性不是合法检测事件，也不是时域截断或增量继续的充分证据。既有检测接受和事件窗口门保持；未发生检测事件不自动成为物理损失，未获得新的增量延长许可，不同观察时域须显式冻结新请求。

完整原解在提取／绘图前沿现有model.save写入原定MPH路径，之后同一路径更新GUI节点。原CLI已接通早期已保存解/context及充分CSV的后继分析，并沿公共owner恢复收尾；软件接线已有回归。相称的真实保存／冷重开及其后处理失败零重算验收仍待完成，保存调用和软件通过不能替代该原生证据。旧运行和Formal资格不改写。2026-10-30 R2025b旧版纯行为证据为68项通过、9.3942932秒（公共路径14、绘图3、检测33、solver政策18），无新增原生求解；修改后的当前软件范围以本页后续回归为准，不能沿旧文件身份宣称当前完整套件或新的整机／精度资格。

径向紧凑化及结构Candidate的返回值包含实际Store run ID、外层run路径和native stage asset ID；
finalization-only恢复使用这两个身份，重放Store stage和外层发布，不重飞或改变父运行的科学终态。
旧PA交接Result仅作为历史只读输入，新run不再写scratch Result。该软件接线不构成新求解或Formal验收。

本项目当前生命周期、capability与Formal asset状态为`formal`，限于原子发布的524 Da、+1设计：
双级环栈反射镜（10+5环），初始能量`5±0.4 eV`。Formal坐标以检测器有效面中心和精确一阶时间焦点
为`z=0`，`+z`从加速器指向反射器；SIMION局部PA通过IOB变换映射到同一坐标。

2026-07-29以零物理变化的同源N=1000输入完成vNext发布；[项目身份](../config/project.json)、
[Formal资产](../config/formal_assets.json)、[验证合同](../config/formal_validation.json)和
[SIMION稳定入口](../config/simion_stable_entry.json)共同冻结该release，GUI/CAD证据由独立run及SHA绑定。
2026-07-20旧基线保持历史身份；[零变化发布请求](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260729__formal-vnext-zero-change-requests.md)已归档。
2026-08-02的PA漂移已从原validation run精确恢复；当前SIMION入口只运行manifest验证后的scratch副本，
处置见[恢复证据](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260802__formal-simion-integrity-recovery.md)。

Formal加速器为闭合屏蔽结构，没有RF注入侧孔。新连接使用run-local组合几何，不修改原baseline、
MPH、SIMION包或CAD；原Formal、Candidate组件与新整机分别验收。
反射器调压现使用官方`pa:fast_adjust`；[隔离诊断][reflectron-api-isolation]保留旧CLI访问冲突的failed终态，
API调压、保存与独立重开通过，后继整机已越过该调压点。官方依据为
[PA API说明](https://simion.com/info/ram_and_memory.html)（2026-10-26核验，接口自8.1提供）。
该替换不改变几何、原电压或精度，也未定位供应商内部崩溃原因；整链零检测命中等结论归统一集成状态。

## 统一组装迁移任务

职责与切换门禁见[组装规范](../../../../../docs/COMPONENT_CONNECTION_ARCHITECTURE.md#统一组装目标)，
阶段依赖见[统一组装计划](../../../../../docs/ROADMAP.md#统一组装迁移计划)。本项目保留反射器、仪器布局、
加速器—反射器联合聚焦、检测及自身验收；跨项目适配、母群、驱动和时钟编排归integration。
纯二区／三区计算与器件构建由独立OA项目提供，依赖见[accelerator_dependency.json](../config/accelerator_dependency.json)；
新运行须冻结实际提供者源码，不能只冻结本项目薄适配器。

| 对外边界 | 当前权威与限制 |
|---|---|
| 完整器件几何与机械接口 | [assembly_interface.py](../assembly_interface.py)消费最终resolved及实际OA投影；共用外罩保持一个物理身份。侧孔来自显式请求，不能从源或Formal required port推定；圆柱variant不具备该平面机械接口，明确拒绝 |
| 加速器几何与候选布局 | [accelerator_geometry.py](../accelerator_geometry.py)与[single_flight_layout_profiles.json](../config/single_flight_layout_profiles.json)发布真实几何及显式设计条件；设计相空间不替代实际母群、出生时钟或脉冲计划 |
| ON电压 | [accelerator_electrical.py](../accelerator_electrical.py)从最终resolved发布语义电极电压与有序环分压，拒绝拓扑冲突及越界外推；OFF电压和脉冲时序由实验显式声明 |
| PA实例与检测器 | [resolve_geometry.py](../../../workflows/oa_tof_design/resolve_geometry.py)派生实例、网格及采样点；真实机械检测器与数值终止标记分开。Candidate标记只用于反射回程，不能用于遮挡出射束 |
| 分析器组件 | [Candidate Lua组件](../../../adapters/simion/resources/oatof_analyzer_component.lua)提供几何、场、电压和检测hooks；Workbench、callback、原生clock及停止调度由调用workflow拥有，`post_pulse_observation_window_us=false`可关闭组件观察窗 |
| COMSOL输入 | [模型合同](COMSOL.md#模型与合同)区分配对几何／电压投影、显式SideOpening、ION表与Cartesian源；GeometryOnly、FieldDesignOnly与粒子运行各有范围，不能互相代替 |

`accelerator_side_shield`及provider-local物理ID `1`仅表示方形加速器连续侧屏蔽与后壁，不是整机电极表或PA编号。
机械接口消费实际孔径投影，不能把粗场／主场参考孔径当作真实开口。提供者位姿只由冻结装配消费、核对，
不在Program中重算覆盖；共同源、绝对时钟及实际场链仍须由所选workflow验收。

下列证据只支持各自范围；闭合过程及测试明细见上述文档收口记录：

| 验证 | 可支持的当前结论 | 尚未证明 |
|---|---|---|
| 提供者与冻结Candidate回归 | 几何、电压、半cell网格、源码闭包及退出码保真；既有baseline序列化保持 | 新Refine/Fly或Formal资格；旧12位电压文本构建场不能自动继承新源码资格 |
| 共同静态场比较 | 按唯一point_id对齐完整坐标／电场，比较与显示机制闭合 | 没有获批容差时仅为COMPARISON_COMPLETE，不判场等价 |
| [完整组件几何保存、重开及STEP][geometry-only-evidence] | 45域／40物理对象，整包及独立STEP发布，geometry_save_reopen_step_only | 上游多极杆、SolidWorks、ES/CPT/Fly及Formal；该run未做人工GUI，当前代码对等与CAD范围见[集成交付边界](../../../../../docs/INTEGRATION.md#工程几何与gui边界) |
| OA-only共同场有限脉冲 | [消费者](../../../../../src/msplatform/adapters/comsol/matlab/run_paired_accelerator_pulse.m)已读取已解ES和实录Cartesian源；真实N100 CPT及状态导出见[集成状态](../../../../../docs/INTEGRATION.md#共同场与有限脉冲) | 完整反射器仪器、RF等价、检测命中、GUI/CAD或Formal资格 |
| 有限ON/OFF微例程 | 具名均匀场单粒子解析对照及保存重开通过，失败前驱原样保留 | 仪器默认数值配置或通用误差界；操作与冻结判据见[COMSOL说明](COMSOL.md#有限脉冲微型回归) |

仍需在所选配方中核对分析器与OA实例边界，避免重复装入加速器；关闭条件是原分段／连续工作流的
冻结输入、端口、驱动、事件、母群与时钟经相称对照一致，调用、身份和实际场链同步切换。
各链已完成与未完成项以统一集成状态为准，独立器件或局部前端通过不授予新整机或Formal资格。

## 物理与几何基线

精确参数、公式和舍入规则只认`../config/baseline.json`、`../config/resolved_geometry.json`及
`theory/`。用于识别设计的摘要为：

| 对象 | 当前设计 |
|---|---|
| 三栅加速器间距 | `d1=3.0 mm`、`d2=16.8 mm` |
| 反射器 | 一级120 mm；二级工程长度96.1563 mm |
| 反射器电位 | 一级压降1628.8001 V；背板2531.1999 V |
| 屏蔽罩 | 内半径350 mm；侧壁和端盖厚10 mm |
| 检测有效面 | 全局`z=0`、半径40 mm |
| SIMION日常加速器网格 | `xy=0.25 mm`、`z=0.05 mm`；`z=0.025 mm`仅为收敛参考 |

这些摘要不能用于重建求解器模型。修改焦点、电压或长度前必须重算理论并同步COMSOL、SIMION和CAD。

## 冻结验证记录

`../config/formal_validation.json`冻结的当前vNext同源N=1000结果为：

| 指标 | COMSOL | SIMION |
|---|---:|---:|
| 命中 | 1000/1000 | 1000/1000 |
| 平均TOF (us) | 71.35281164 | 71.35361153 |
| 直接质量FWHM (Da) | 0.01312031696 | 0.01099407843 |
| 质量分辨率R | 39938.06 | 47662.02 |

两端平均TOF差`0.79989 ns`，逐粒子TOF RMS差`1.06557 ns`，落点RMS差`0.30225 mm`。该release
通过冻结的Formal验证合同与独立GUI/CAD evidence；它是当前拆层合同下的可信Formal参考点，
不把单一分辨率差异解释为需要通过单独调网格、时间步或quality追平的目标。

质量分辨率统一定义为`R=m/FWHM_m`；窄峰时间域等价式为`R=T/(2·FWHM_t)`。近似高斯时才允许以
`2.3548×sigma`代替直接半高宽。

分辨率的唯一飞行时间时钟定义为

$$
t_{\mathrm{TOF}}=t_{\mathrm{detector}}-t_{\mathrm{pulse,effective}}.
$$

正交加速脉冲的有效提取时刻是oa-TOF时间零点。多极杆中脉冲前的离子生成、驻留和传输时间不得
计入oa-TOF分辨率，只能通过脉冲瞬间的位置、速度、能量和相位空间分布影响结果。absolute
instrument clock仅用于调度与诊断，禁止作为分辨率声明；集成分析输出必须保持
`instrument_clock_peak_is_resolution_claim=false`。

2026-08-27 connector-gap工作点对照的旧派生报告曾误用absolute instrument clock；其R与无符号
差异区间已由[脉冲相对时钟勘误与新派生证据](publication/paper_1_jasms/connector_gap_working_point_mechanism_20260827.md)
替代。直接FWHM、粒子命中及原始轨迹不变；收益区间现为以继承工作点为分母的有符号配对统计。
该修正不改变524 Da Formal资产，也不把单源100 Th对照升级为通用算法优越性证据。

## 当前能力与边界

辅助`msplatform.analysis.detector_census.analyze_detector_census`只报告出生相对时间的Gaussian proxy；`msplatform.adapters.simion.detector_census`只读取ION／日志、规范化原始crossing并以既有`analyze_simion_log`签名编排该中性分析。新输出使用
`GaussianProxyFwhmTofNs`与`GaussianProxyTimeEquivalentResolution`，替代旧的`FwhmTofNs`／
`ResolutionFwhm`歧义字段。方法标签、时间参考和`ResolutionClaim=false`随结果发布，不能用于上文的
脉冲相对分辨率声明。缺失事件保留为`not_observed`母群成员；允许不完整census不再放松唯一ID约束。
无命中、单个命中与零方差分别有状态，未观测粒子不被推断为物理损失。历史冻结输出保持原身份。
辅助摘要现对全部状态发布`analysis_metadata`，明确样本sigma为`ddof=1`、等ID单位权重及各自样本数／
权重和／有效数；命中峰宽、全部实录穿面宽度与非命中源统计有独立群范围。方法、单位、实际穿面选择和
出生相对时间随同保留，原Gaussian proxy标量不变，不补造脉冲epoch或质量分辨率资格。
SIMION ION表读取与电荷的精确整数校验由`msplatform.backends.simion.ion_table`唯一拥有；
诊断、五质量CSV／mode、反射器补偿及Formal源准备消费该实现。电荷文本按十进制解析，允许正负非零整数及
整数小数／指数编码，拒绝分数、布尔、零和非有限值；不会先经浮点截断把`1.5`改成`1`。ION仍按ASCII读取，
保留物理行编号与既有错误语义；此归属变更不增加原生或科学资格。

峰形比较和配对bootstrap已接入[公共显式ID合同](../../../../../tests/analysis/README.md)：通用比较入口
不再由等长数组或自动编号推断配对。合法配对的数值定义与随机重采样保持不变，五质量分析仍只比较分布。
该修复关闭通用入口的错误使用路径；既有Formal入口已声明同源配对，历史结果及资格不因此改写。

通用reference分析的新结果已显式标识`nominal_mean_relative_square_v1`名义相对质量映射，保留
原Da数值与CSV列；其输入TOF的时钟资格为`unspecified`，不能仅凭此入口取得脉冲相对或绝对标定资格。
五质量分析明确采用`sqrt_mz_affine_centroid_fit_v1`：每个求解器对同批物种质心拟合
`sqrt(m/z)=a*tof_us+b`并检查同批残差，拟合`-b/a`不代表测得的脉冲epoch。图中m/z单位修正为Th，
非整数电荷在转换前失败关闭，`resolution_claim_allowed=false`保持不变。
同批质心拟合现要求有限正值的一维TOF／m/z输入，并核对
[NumPy `polyfit`原生秩诊断](https://numpy.org/doc/2.4/reference/generated/numpy.polyfit.html)：
一次模型须为秩2，沿用原默认`rcond`，不新增接受容差。质心TOF无法区分、数值秩不足、零斜率或
非有限计算结果在结果写入前拒绝；重复质心只要设计仍满秩可以保留，合法旧拟合系数和残差不变。
五质量CSV同时拒绝整数转换前的分数／布尔／非有限／非正／重复原ID；COMSOL局部ID和SIMION混合源
全局ID分别按对应母群上界校验，COMSOL缺原ID不能自动补号。两求解器含非命中行的物种数量均不得超过
声明emitted，未知或歧义物种也拒绝；无效输入在写结果前失败。保留合法非连续命中ID，不按观察行重编号。
后续独立复核发现已验证ID被二次CSV推断转浮点的路径，现由reference导入边界统一精确整数解析：
ID列保留词法，COMSOL母群校验与命中筛选使用同一源表。大于2^53、int64最大值及整数小数／指数编码
在筛选和CSV输出中保持原值；高精度分数、越界和不同编码的重复ID均拒绝。泛用缺ID导入的生成标志和
禁止生成ID配对边界保持，不能把外部Excel已舍入的数值恢复成原始ID。
这轮修改补齐结果语义，不重算冻结分析合同、历史receipt或524 Da Formal资产。
求解器无关验证包含29项峰形/reference/五质量测试与17项相邻密度、Formal布局及COMSOL事件分析测试。
对B3前的只读源码快照作同输入内存对照：6组质心拟合、31粒子reference和每求解器25粒子的五物种分析
保留全部既有结果字段，5份CSV逐字节一致。新增元数据与图标签不构成真实求解器、独立校准或Formal复验。

最终输入审计后的峰形/reference/五质量模块41项通过；辅助诊断模块19项通过，合计60项、无失败或跳过，含真实PowerShell包装器，
包装器复用既有`SIMULATION_PYTHON_EXE`与Python 3.11校验，不因隔离树缺本地`.venv`跳过。
完整项目回归另发现该赋值变化未同步候选源码冻结器，导致33项共同报错；现冻结器精确替换当前
整块赋值，冻结副本不允许环境变量覆盖绑定解释器。长期测试实际冻结完整closure，再以无效环境
解释器运行冻结包装器仍成功；16项辅助诊断回归通过。修复后的完整Static门禁478项中476通过、
2项skip（194.275秒，总198.677秒），未运行真实求解器或重写正式资产。
新增Python CLI实际验证分数ID及超额物种在写结果前失败、空诊断完整JSON可序列化。
实函数覆盖两求解器原ID、合法非连续编码、非命中行上界、未知物种及四种proxy状态，原有峰形／配对／
质谱输出回归保持通过。精确ID修复另对普通、整数小数、无ID和显式列映射4类旧输入作同输入修前／修后
对照，表值、dtype及导入metadata完全一致。这关闭通用分析入口的非法输入路径，不将缺陷追溯认定为旧Formal结果错误。
`606a0958`基线后的退化拟合／电荷补检先复现两个实际缺陷：各物种相同质心仍报PASS/computed，以及
ION分数电荷被截断。修后两求解器退化质心与真实CLI均在写结果前拒绝；6组合法拟合全部标量和数组、
6种合法ION编码的完整表值／dtype及诊断summary与基线精确一致。此证据仅为求解器无关分析与包装器回归，
没有新增真实求解、独立标定或Formal资格。

| 能力 | 当前范围 | 资格 |
|---|---|---|
| Static合同与候选编译 | baseline/science/numerics分层、resolved与源码冻结 | PASS |
| 结构Candidate | 零变化和`reflectron_midgrid_voltage`、N=100、真实COMSOL/SIMION/CAD receipt | Candidate结构合同；无性能声明 |
| 五质量候选 | 固定10/100/500/1000/2000 Da功能比较 | Candidate；不替代524 Da基线 |
| Formal跨求解器诊断 | 当前冻结资产的轴场、同坐标三维场和代表粒子轨迹 | Diagnostic；不改变Formal资格 |
| 三区加速器理想理论 | 100 Th冻结离散域、精确一维时间和canonical T0—T5漏斗闭合 | Functional / PROVISIONAL / POST_PILOT；solver-free，不改变Formal |
| Formal当前设计 | vNext同源N=1000、COMSOL/SIMION/CAD及GUI证据原子冻结 | Formal |
| RF四极杆离子光学→本项目接口 | 下游只读分析器消费 | 整机Formal BLOCKED |

统一Formal跨求解器诊断已完成真实只读验收，覆盖轴场、同坐标三维场和冻结代表轨迹。它没有预注册
场差接受阈值，成功只表示导出、坐标配对、分析和manifest闭合，不表示场或轨迹等价，也不改变Formal
资格。精确采样数和差异只查run `20260801_011500__analysis__cross__recorded-release-diagnostics`。

Candidate唯一公开入口为`../workflows/design_candidate/run_candidate.py`；必须提供获批request、run ID和
显式seed，依次执行粒子表、COMSOL、SIMION、CAD和结构验收。成功结果固定为
`candidate_accepted_not_promoted`，不含晋升；该结构研究结果不修改历史 release。

首个声明式midgrid campaign以同seed、N=100完成COMSOL、SIMION、SolidWorks与结构验收。诊断电压
显著破坏时间聚焦而未明显改变最大命中半径，支持保留理论名义值；它不含COMSOL粒子级比较、统计重复
或数值收敛，仍是`candidate_accepted_not_promoted`。完整数值与授权边界见
[`../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260802__reflectron-midgrid-campaign-authorization.md`](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260802__reflectron-midgrid-campaign-authorization.md)。

历史2.2 mm源宽候选仅验证变量合同、理论闭合和run-local PA重构，不改变本项目Formal；
旧连接证据查[已退役集成记录](../../../../../docs/history/integrations/20261024__legacy-family-retirement.md)，
新装配状态查[统一集成状态](../../../../../docs/INTEGRATION.md)。三区真实PA及源敏感性的有效范围见
[完成快照](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260823__three-zone-completed-results-snapshot.md)，不继承为当前Formal。
理想源的[残差／束宽](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260827__ideal-source-residual-and-width-comparison.md)与
[斜率比较](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260827__synthetic-affine-slope-scan.md)仅证明受控一维机制，不授权真实三维接受或性能声明。

径向压缩入口的构建父进程与单次 Fly 均以 1800 s 作耗时告警，不以该阈值终止健康求解。
恢复接口使用新 `--run-id` 与显式 `--resume-from`，读取父运行冻结合同与公共 whole-unit continuation
校验过的完整 Fly 单元。原生退出码为零仍须具有唯一完成记录且 splat 数等于冻结粒子数；分析失败
可以重做分析，错误身份摘要、部分日志和未被父 manifest 绑定的裸 receipt 均不能跳过 Fly。
硬杀后尚未发布的单元按未完成重算；本主题不另建逐单元 checkpoint，以保留现有终态发布和恢复合同。

新建运行可用同一入口的 `--campaign` 选择具名已授权合同，默认合同仍为现有生产配置；任何显式
`--campaign` 与 `--resume-from` 同时使用都会拒绝。续跑不回读活动默认合同，冻结复制期间的输入漂移
也会失败关闭。纯计划运行具有专用 plan summary，并不能作为科学恢复前驱。软件夹具已覆盖跨两代
恢复、只重算未完成单元、父运行字节不变、并发异常汇总及未知进程退出阻止终态发布。
恢复同时要求相同的源码闭包和执行器身份；分析源码升级后不能隐式复用旧单元。这是当前保守合同的
明确成本，不另建跨版本豁免或修改旧终态。

运行先由ArtifactStore准入并由`standalone_native_store`建立独立run，再由`run_managed_stage`建立唯一stage，
冻结输入与既有源码闭包。实际科学worker只消费冻结目录，由真实`session.run_process`记录身份、退出、
日志排空和host释放；启动器退出不能代替该证明。内部科学结果只有这些事实确认后才交给公共终态发布入口，
不再建立项目私有package或手工checkpoint。
一个 mode 的所有 case 均有已验证完整单元时，直接在该冻结 worker 重做分析，不启动求解器资源
bridge；尚需 Fly 的混合或全新 case 仍由原整 pool 调度。真实公共 writer 合同回归覆盖全复用时
operations 与 resource releases 均为空，避免给没有启动原生操作的阶段登记孤立释放记录。
软件故障注入已验证“记录已写但 worker 状态未知”不发布、不退役；真实冻结导入回归同时确认了
调度库绝对路径继承，未建立冻结目录私有调度库。
非计划构建还须冻结具名 Candidate runtime 选择、已验证的 layout 注册证据和原同名 IOB／CON 对。
首次准入保护注册与源文件所属 run，实际 builder 消费 `inputs/template` 中的副本；恢复使用父运行
冻结选择，不回读活动 runtime 或最新 template。注册身份复用原 `prepare_candidate_run` 校验入口，
不再为读取验证器反向依赖 design CLI。
共享源码闭包同时补齐容量 policy。冻结目录中的正式 builder `-File` 软件回归已越过实际容量续期、
plan 验证和 cache begin，到首个原生调用由明确 Python 替身退出；这只验证启动前执行依赖与失败传播，
不证明后继 Lua／GEM 或真实 Refine／Fly 已通过。
资源 pool 的新 Python 进程重新导入冻结模块时，也从同一冻结 request 绑定所选解释器和产物根；
真实公共 bridge 回归已验证 Fly 参数不会落到不存在的 `inputs/code/.venv`。分析直接组合SIMION reader与中性
`analyze_detector_census`，沿原 CSV 序列化和严格 JSON 规则；与原 CLI 的诊断及 CSV 字节等价，
不再为每次分析启动额外运输进程或保留重复观察日志。
原生普通 `.log`、stderr、完整单元 receipt 与 ION 仍列为 required outputs；这些普通日志已由公共
retention 分类保留，不再误传仅用于特定 batch TRACE 的 `retention_preserve_paths`。
长期回归实际调用公共 retention，验证旧投影被拒且修正后 required 文件逐字节保留。

实际非计划路径预检发现生产 campaign 的旧 seed `20260713` 与其绑定的 D300 母群 SHA 不一致。
现仅将该 seed 修为具名 reference run 所记录的 `20260729`，母群 SHA、阈值与物理设计保持原值。
`20260810_121500__benchmark__cross__cpu-formal-n1000` 的 `run_config` 与其前驱
`20260729_112246__sim__cross__vnext-n1000-r2` 均记录该 seed；现公共生成器逐字节重建同一
N1000 母群（`D3004697…7179`）及 N100 前缀（`3BD65B6C…F26D`）。长期回归走实际 case 准备及
ION 生成入口，旧 seed 无法满足母群 SHA；其他合同的 seed 未改。

PA 路线保留原物理设置：仅 surface=none 的 accelerator／reflectron 使用公共 raw 与 standalone
response 缓存，随后构造当前运行的私有 family；fractional 的 tube／detector 每个新运行从冻结 GEM
重新构建。容量预算计入全部潜在 case，共用一个持续 session。既有 ThreadPool 只执行共享调度器
批准的波次，SIMION 资源 profile 来自实际原生进程，不能由 PowerShell 包装进程峰值代替。
完成判据分别保留直接 SIMION 进程自然退出、实际 Python worker 同句柄退出与双流排空，以及
资源 owner 的释放事实；worker 非零不能被 native 零退出码覆盖。当前受护输入句柄只覆盖其
PowerShell owner 存活期，未知退出阻止发布和退役，不声明句柄跨 owner 退出仍保持。
未发布PA交接沿同一builder的显式`ProducerHandoffPath`消费冻结映射。共享prepare helper保留原公共owner
Result的完整字节，并将其中实际`stopped_payload_receipt`确定性投影给公共六字段交接合同；每次消费均
核对投影原值、前驱manifest、当前session与保护范围，不从`resume-from`或文件存在推断授权。
现有设计入口`workflows/design_candidate/run_candidate.py`与径向入口
`workflows/radial_compaction/run_campaign.py`均接受重复的
`--pa-producer-handoff TRANSACTION OWNER_RESULT`。准入前用同一prepare helper轻验小证据：精确重复去重，
同key冲突或不属于本次全部编译plan的key拒绝；前驱与原验证证据所属run进入同一容量保护范围。
准入后只冻结一次并将全部小输入登记到run manifest，builder验证整份映射后仅消费当前case的key交集。
容量承诺仍覆盖全计划，部分单元重建不会借交接缩减预算。
新Store run不再生成旧`--pa-handoff-output RUN_EXTERNAL_RESULT`或scratch Result；这些旧输出选项已退役。
历史producer的transaction/Result仍可作为只读handoff输入，由现有文件身份和原生保护验证；
新run的父结果复用改以Store stage身份和claim/guard表达，不能由父run参数本身推断授权。
`--pa-producer-handoff`继续禁止与`--dry-run`组合，consumer输入与父run恢复独立。
构建completion按component绑定cache key、完整响应命名空间及实际构建／导出operation IDs；只有全部
native与实际Python worker成功退出且双流已排空才记录完成集合。完整未发布库存经原官方私有family
重组与逐响应verifier验证后发布，不重复heavy response Refine；原prepared验证证据有效且被前驱
manifest绑定时直接沿公共发布阶段继续。未封存且缺成员的component整体重做，不复用其部分响应。
完整原scratch在Refine／导出后、verification或成员移动时中断，可重跑原全响应验证再移入发布payload。
再次交接只在新completion引用本run inputs内的原始build completion；引用由当前manifest绑定并在下次
冻结时保持扁平，原run身份与原operation不变，新completion仅记录自己实际执行的验证与worker。
已封存却没有原科学完成证明的库存明确拒绝，保留原owner和只读成员；处置须沿现有公共显式取消合同，
普通交接不冒充用户取消。旧run缺少上述completion绑定时不追认科学成功。该接线的软件夹具使用惰性
原生命令替身，只验证身份、调度与发布时序；真实交接场等价和GUI验收单独执行并记录。
2026-10-28 的[正式 CLI 计划运行][radial-owner-dry-run]已贯通真实容量准入、两层实际 Python worker、
compact retention、终态 manifest 和账本收尾：10 个静态 case，0 Fly／0 Refine，命令墙钟 28.394670 s；
独立完整 manifest 验证覆盖 70 个输出，账本为 ready，租约已释放，保留 5,506,448 B 小证据。
该轮只证明计划运行的 metadata 链，不提供真实 PA、Fly 或 GUI 验收结论，不改变 Formal。
首个 N100 实际入口在启动原生工具前暴露了缺失冻结 runtime 配置，保留的
`20261029_000006__test__simion__radial-n100-first` 为 failed 终态，0 Fly／0 Refine；
独立完整 manifest 验证通过 16 个输出，容量 lease 已释放、账本 ready。该失败促成上述模板输入闭合，
不以软件修复或失败收尾通过替代下一新 run 的真实 PA/Fly 验收。
随后 `20261029_001733__test__simion__radial-n100-first-r2` 以原网格、电压、quality 8 与 D300 母群的
N100 前缀完成 shield260 的实际场及原条件自然触发的四个理想场归因模式，每个模式 100 splats、
原生退出码 0；`best_accepted_case=null`，仍是原接受阈值下的负结果，不授予 Candidate／Formal 资格。
首次完整命令为 420.236871 s、exit 1：原生工作已完成，但普通日志被误传为特殊 TRACE 保留路径，
因此公共 retention 在创建任何收据前拒绝收尾。该未封存运行经一次明确授权的 metadata 更正，
仅清空该列表并列入原 completion 字节备份及字段差异审计；科学 summary、五份原生日志、输入与
143 个源码文件保持原身份。更正耗时 3.102785 s，既有 owner 的 finalization-only 收尾耗时
9.394539 s、exit 0，未再构建或 Fly。独立完整 manifest 验证通过 558 个输出；公共 compact
删除 38 个可重建私有载荷、释放 1,275,410,616 B，账本 ready，原容量 lease 已释放。
714 个保留原文件 SHA 核对一致，原 completion 与更正审计保存在该 run 的 `results/` 并由终态
manifest 绑定。此轮只作为含历史收尾缺陷的构建成本参照；后继同源码重复运行、显式恢复及 GUI
验收须分别报告，不能把其总墙钟差全解释为缓存收益。
同一修复后源码与冻结 context 的 `20261029_005100__test__simion__radial-n100-warm-a` 和
`20261029_010000__test__simion__radial-n100-warm-b` 随后分别以 243.841993 s、252.231317 s
自然完成全链，均为 exit 0，独立完整 manifest 各验证 280 个输出。每轮两个 heavy cache 命中，
ground 保持 fresh；六条原生 Refine 完成记录来自两个私有 controller 与 ground 的四次解，
不把 warm 运行称为零 Refine。五份粒子 CSV 字节相等，canonical 指标精确相等；诊断仅有三个
run 路径字段不同。两轮 best accepted case 均为空、容量已释放，实际保留 4,483,222／4,483,225 B。
随后显式父 B 的 `20261029_010500__analysis__python__radial-n100-reanalysis` 已证实零原生构建／
Fly／Refine 和父全部 442 个文件 SHA 不变，但 70.673763 s 后因旧调用方留下五个孤立资源释放
记录而被公共 owner 拒绝首次封存，不能把该原命令列为完整恢复 PASS。经明确授权，一次性更正
仅把五个已经真实启动、同句柄退出的 analysis PS bridge 证据投影为相应操作，并保留原 completion
字节和审计；没有补造原生操作、改变科学结果或资源释放事实。更正 2.851977 s、既有 owner
finalization-only 收尾 7.231395 s、exit 0；独立完整 manifest 验证 33 个输出，父 442 与子 190 个
原文件 SHA 不变、五份 CSV 和指标相等，账本 ready、原 lease 释放，保留 3,560,082 B。
上述全复用分支修复与公共 writer 合同回归已通过 49 项软件测试。后续真实部分构建故障与 prepared
发布故障保留原失败，未完整导出的组件整体重建；发布前遗漏的 key recovery 容量登记由原 cache
owner 修复。修后 [P3 恢复][radial-p3-recovery] 以新 run 自然完成，重用原两组 heavy response，
仍实际构建私有 controller 与 ground，并完成同源 N100 的五种模式。CSV 与 canonical 指标与前驱
一致，实际活动缓存／run 记账闭合；这不将 retired transaction 的历史 bytes 当作当前 journal 盘占。
[P4 重分析][radial-p4-reanalysis] 随后从该冻结父运行自然闭合，零 Build／Fly／Refine，五模式在同一
frozen worker 内分析，未登记孤立的 native operation／release；父输入、CSV 和指标保持原身份。
两轮仍为 best accepted case 为空的功能验收，不晋升 Candidate／Formal。用户已取消本次截图故障排查及
截图依赖的 GUI 复验；原 GUI r3 保持 failed／未验收，不留作本轮后续任务。其私有 PA 经用户精确批准后
由[原 owner 退役][radial-gui-retirement]，保留全部小证据与重建输入；保留 IOB 须重建 PA 后才能再用。
命令行通过不代替截图与四实例实际检查，不授予新的 GUI 等价或 Formal 资格；跨版本恢复校验未降低。

径向完整批恢复区分只在Fly后使用的公共峰指标、求解器日志诊断和径向分析模块；
单次Fly的日志分析、CSV及峰指标发布已从混合driver移入径向分析模块。它们变化时重做分析，保留已封存完整Fly单元；
科学输入、SIMION、Python和其余执行源码身份仍须匹配，新运行记录自身context并引用前驱收据。
当前driver同时负责物理执行和分析，其任何代码变化仍使旧driver的恢复被拒绝；不能把这两项模块的
豁免推广到混合职责源码，也不能宣称全部场／飞行／分析依赖已拆分。上述接线为软件行为回归，
不追认不同driver的历史结果可恢复或授予新的原生资格。

## 已知兼容边界

现有 Formal MPH 保持 Generalized-α／Strict；源码修复及下列诊断候选不追溯修改资产身份或资格。

| COMSOL 当前结论 | 已验证范围与限制 |
|---|---|
| 活动步策略与检测器实现修复 | 构造、重追迹、只读核验共用活动算法策略；零／近零平台、伪穿越和冻结查询下界修复有 57 项 MATLAB 回归。原窗 100 个平面事件复提取不证明有限有效面命中或时间收敛 |
| 同一 FEM、同组 N100 时间参考 | 校准最大 TOF 差 0.117375 ps，通过后同配置重复最大差 0.017286 ps；事件与采样状态门通过。只支持该时间协议，不是电场空间收敛或绝对物理误差界 |
| 真实主链合并读取 | 局部约快 2.76 倍，该次完整流程缩短约 2.82%；单次配对包含求解波动，不证明稳定整体收益。未通过的旧配置、手动缩放、稀疏输出及逐值一致性诊断保留原失败 |
| 稀疏事件读取限制 | 准确 st 不保证 Counter 完整或晚期坐标准确；已定位输出保存及边界归属链，未识别内部公式。StoreExtra、Counter 创建时机和单插时刻的结果均保留，不能作为任意模型的通用修复 |
| 原生五辅助变量候选 | GA／Newtonian 在原稀疏 N100、真实两壁面 50/50、同配置重复和保存重开范围通过；重复终态 CSV 字节相同。DP5 晚期辅助记录丢失／失真，交点读取候选因身份通道不一致被拒用；尚未接入生产或获得整机资格 |
| 小模型读取与曲面表示已隔离 | 平面 GA 两种方程形式终态均正确，DP5 两种均丢失终态辅助记录，排除仅由方程形式造成。解析球面二／四／六次表示的原生时间误差约 605／5.07／0.256 ps，六次 GA 终态通过、DP5 仍失败；粗线性边界将 12 个 CAD 内源排除出离散域并未释放。均只证明具名解析夹具，不是整机精度或默认参数 |
| 极小粒子数兼容绕行 | COMSOL 6.4 当前模型存在非单调原生不稳定；日常用同源 N100，无粒子间耦合时才能分析其小样本前缀。调查已关闭，不据此继续扫描极小 N |

参考、完整流程成本、失败候选和复现分别查[修复后完成记录](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20261021__oatof-cpt-fixed-policy-reference-and-full-flow.md)
及[原生事件候选记录](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20261022__sparse-counter-cause-and-native-event-reader.md)；更早阶段由这些快照回溯。
小模型控制变量、12 次 Compute、全部负结果与复现见[曲面与方程形式隔离](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20261022__curved-events-and-formulation-isolation.md)。
COMSOL 实施步骤只在 COMSOL 文档维护，完整逐轮矩阵不再进入当前状态页。

- SIMION四个理想透明栅统一使用官方零grid-unit厚度的一行raw-PA电极点并由引擎原生穿越；任何Program
  epsilon越层、粒子位移或TOF补偿均被静态门禁禁止。Candidate SIMION门禁保存raw-PA行数与冻结单粒子
  `1/1/2/2`穿越receipt；真实丝网必须使用独立物理profile。Candidate run
  `20260813_160656__gate__simion__native-ideal-grid__smoke`已以SIMION 2020真实构建和飞行闭合该门禁：
  grid1/grid2/entgrid/midgrid分别仅占raw row `260/596/0/480`，冻结单粒子原生穿越`1/1/2/2`并命中探测器。
- 当前许可证不能使用SIMION 2026 `.wgem`，Candidate使用已验收的SIMION 2020 legacy-GEM四槽模板；
  许可证升级并完成隔离GUI/结构复验前不迁移路线。

详细失败矩阵与已关闭调查只在history保存，不作为current开放任务。

## 理想场探索的已验证范围

残差／束宽与仿射斜率比较仅证明受控一维机制。理论宽束重设计采用聚焦方程反求场强与长度，
再做独立粒子检验；原 2.8 mm 结果只约束原参数，不能作为三区结构上限。

| 冻结扫描 | 可支持的结论 | 证据 |
|---|---|---|
| 200 mm 总长 | 声明离散域内总体最大已测通过宽度 4.0 mm；三次独立 5000 粒子重复为 3.6 mm | [200 mm 快照](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260827__200mm-ideal-acceptance-scan.md) |
| 300 mm 总长 | 公平对照的 4.0 mm 冻结候选通过总体及三组粒子检查；支持总长是该受限域的有效自由度 | [300 mm 快照](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260827__300mm-ideal-acceptance-scan.md) |

最大已测宽度、单一冻结设计的接受范围与连续域全局上界是不同结论。上述证据不证明长度单调更优、
真实三维孔径接受或实测性能。重现与配置选择见[分析入口](ANALYSIS.md#自动理想场比较)。

## 开放任务

1. **复现交付。** 按需从自包含Formal目录生成不含日志和收敛参考的ZIP及独立SHA；ZIP不是第二资产权威。
2. **按需求启动的物理候选。** 轴对称圆形加速器、真实丝网、制造/装配误差预算和二维轴对称混合
   COMSOL模型均暂缓；任何一项启动都须重新闭合理论、三维场、传输、网格、跨求解器与CAD。
3. **整合图形诊断能力。** 盘点活动COMSOL、SIMION、跨求解器与集成图形，合并重复的几何、轨迹、
   检查点、相空间、TOF和场诊断；为保留能力建立单一版本化能力目录、固定输入/输出角色和统一分析
   run生命周期，未入目录的实现须归类为测试、迁移历史或删除候选。关闭条件是活动入口不再各自维护
   重叠绘图代码，campaign只声明能力ID和受控参数，且现有Formal/Candidate证据不被重写。
4. **COMSOL 指标迁移的证据验收。** 当前实现已由 MATLAB 导出终态事件、Python 发布 canonical 指标，
   不再把实现迁移列为未做。仍需核对同一冻结 detector-arrival 表的 parity fixture 与真实 COMSOL
   golden 是否完整绑定；关闭条件是 FWHM、R、单位、时钟和 Formal 判定的等价性均有可追溯验收。
   在核验前不因源码迁移重写历史结果或宣称新 Formal 复验完成。
5. **JASMS Paper 1证据闭合。** 按
   [`publication/paper_1_jasms/validation_and_evidence_plan.md`](publication/paper_1_jasms/validation_and_evidence_plan.md)
   完成剩余先行工作、前瞻源输入、公平比较与独立验证；具体阶段、已完成证据及缺口只在发表目录维护。
   实时缺口只查
   [`publication/paper_1_jasms/evidence_matrix.md`](publication/paper_1_jasms/evidence_matrix.md)。关闭条件是候选
   主张通过prior-art gate，预测量能在锁定测试集区分可修正切向失配与不可修正条件厚度，并以受控统计、
   传输率、峰形尾部、数值收敛和独立三维复核支持；当前Formal结果不自动满足该条件。
6. **Analytical Chemistry Paper 2新工作。** 只有Paper 1核心诊断与知识产权顺序闭合后，才按
   [`publication/paper_2_analytical_chemistry/validation_and_evidence_plan.md`](publication/paper_2_analytical_chemistry/validation_and_evidence_plan.md)
   开展上游条件器、条件器—分析器联合鲁棒设计、样机/实验源测量与应用终点验证。关闭条件是产生不依赖
   Paper 1数据复用的独立实验资产、可复现工作流和相对于固定分析器基线的应用收益；当前仓库没有为硬件、
   商业求解器大规模运行或投稿作出授权。

7. **原生 CPT 数值配置与性能落地。** 先声明功能误差预算，再选择生产数值配置，不能直接采用诊断容差。
   关闭条件是目标样本验证、保存重开及 GUI Compute 对等完成并按原发布机制留证，
   不能凭上述 N100 诊断的局部收益更新 Formal。

以上为未完成动作；已闭合的实现及失败前驱见[整治快照](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20261026__assembly-documentation-consolidation.md)，
更早证据由[项目历史索引](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/README.md)追溯。

## 产物与历史

新活动产物根为`artifacts/components/single_reflection_oa_tof_mass_analyzer/`，由公共component路径解析器生成；平台cache、执行alias和host状态位于`artifacts/platform/`。重命名前的Formal、
Candidate run及归档已以原manifest项目身份只读迁入该根的
`archive/20260801_130003__migration-snapshot__repo__oa-tof/legacy-project-root/`。保留证据保持原文件名、
SHA、身份、资格和声明边界；迁移后按根README独立裁剪的可重建重型载荷只由pruning manifest追溯，
不得追加新run。current文档不复制完整run ID清单。旧RF投影诊断只见
[`../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260727__superseded-rf-handoff-diagnostics.md`](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260727__superseded-rf-handoff-diagnostics.md)，
不得恢复为活动生产入口。

[reflectron-api-isolation]: ../../../../../../artifacts/projects/instrument_assembly/runs/20261026_045007__test__simion__reflectron-api-isolation/summary.json
[geometry-only-evidence]: ../../../../../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261026_075441__test__comsol__geo/summary.json
[radial-owner-dry-run]: ../../../../../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261028_230441__test__simion__radial-owner-dry-run/summary.json
[radial-p3-recovery]: ../../../../../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261029_040300__test__simion__radial-handoff-p3/summary.json
[radial-p4-reanalysis]: ../../../../../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261029_073507__test__simion__radial-p4-reanalysis/summary.json
[radial-gui-retirement]: ../../../../../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261029_083000__test__simion__radial-p3-gui-r3/solver_review_retirement_receipt.json

## 普通执行计划的软件边界

`mass_spectrum_candidate`直接调用原五质量候选入口，不每次先跑`static_gate`；其原Formal可读guard、冻结派生物新鲜度、资源与科学判据不变。能力分别声明purpose/action/tools和局部资格；质量谱只交付谱与评价，消费原Formal MPH不等于新交付COMSOL模型。明确Formal验证走原Formal入口，不借软件Level选择科学任务，亦不因此新建跨求解器／CAD资产。

## 机器能力与解析输入

profile 分别声明 purpose/action/tools；本次 release 物种由项目 binding 解析，Formal 入口保留其局部资格含义。
能力查询与执行编译见[公共合同](../../../../../tools/repository/README.md#执行dry-run)；READY 仅描述声明条件。

## 显式研究请求的位置

原 `workflows.experiment_campaign.run_campaign --campaign <JSON路径>` 接受外部只读研究数据。
可用 `python -m msplatform.workflows.oa_tof_design.run_campaign --campaign <JSON路径> --status` 查询。
所有 authority 仍严格相对于本项目，保留其原 SHA、预注册和科学域校验；外部请求不能提供执行代码。
prepare 一次读取并保留本次请求字节，执行在新 managed campaign run 冻结该字节，不受随后改源影响。
读取位置不改变既有输出根、运行身份、商业授权或资格要求。

## 候选与理想源比较的复用依赖

候选 workflow 分别绑定 `candidate_comsol_stage.py`、`candidate_simion_stage.py`、`candidate_cad_stage.py`
中的实际命令、模板选择和完成检查，以及既有输入与求解依赖；`candidate_stage_execution.py`
只保留薄路由和通用参数／报告运输。完整入口仍在 source closure 冻结。CAD 专属参数改变不使已完成的
COMSOL／SIMION 阶段失效；编排入口的报告或收尾文字变化可复用三阶段，
实际执行实现变化失败关闭。旧阶段 receipt 缺少新窄实现身份时不能自动追认；PA 缓存的原物理
身份和消费合同未改变，不能据此推断全部旧 PA 都须重求。当前阶段 receipt 仍包含阶段内分析，
这不是对任意旧分析变更均可复用整个阶段的承诺。

理想源比较将实际 `_settings`、工作点和传播执行移到 `numerical_case.py`；entrypoint 与 plot
保留来源但不再作为数值等价依赖。三类既有比较 role 从本 run 的冻结 analysis contract 核验并读取一次，将不可变 settings 显式传给 case／worker，后续不回读活动合同。完成 case 经原 checkpoint 与 CSV 身份核验后复用，数值源
变化仍拒绝；旧 run 缺新窄实现身份时仅沿下述充分冻结证据派生，不修改原 run 或伪造等价证书。

旧基本 `ideal_source_comparison` 可从原 `--resume-from` 入口派生新的只读引用运行：只接受原冻结源码／完整输入、版本环境 identity、终态及每个 checkpoint／完整母群 CSV 均充分的已知 producer。旧 `_settings()` 曾读取活动路径，故每个复用 case 另用父冻结分析合同从原 CSV 精确重验已有峰形指标，不以今日默认值追认。原 CSV 作为显式绝对 input 与原 owner 的 `SourceReferences` 保存，不复制、不改行、不重采样；当前 case 数值实现身份保持不变，旧源码见证明确不是新执行实现。

读取与后继运行沿现有共享 terminal guard、原 owner 保护租约及释放／续租；后继只回到同一明确原 owner 验证，不递归猜历史格式。缺 source／版本环境／输入／owner、未完成 journal 或未封存 writer 均前置拒绝；CSV 不能重现冻结设置指标时保留原数据并报告重分析所需，不伪称旧科学结果已经确认。引用 session 的旧 CSV 新载荷为零；这不宣称原纯分析 workflow 已新增完整存储预算机制。历史 slope-scan／acceptance-theory 旧格式及未证明字节码不在此转换范围。

现代窄依赖与已知旧格式转换分别保留证据；其他未证明 producer 仍明确拒绝，不据此宣称任意旧结果或整个 Goal 已完成。

### 已知旧 Candidate 阶段的派生复用

当前 Candidate COMSOL 复用按实际 native／export／analysis／sync owner 的冻结输入、输出和完成证据判断。缺少可比较 phase 事实的旧内联三阶段父任务明确拒绝：当前场生成器要求显式 Electrostatics 初始化，不能用旧命令形状或今日默认值追认科学等价。充分封存的 detector CSV 仍可经原 `--postprocess-from` 创建仅分析的后继，不启动 COMSOL；父终态保持只读。

`derive_candidate_source_closure(..., embedded_candidate_plan=True)` 的有界容器派生能力仍保留，核对原 manifest 绑定的 `candidate_workflow_plan.json.execution_source_closure`、容器 role／身份、原 run／project／root 与源码证据。当前 Candidate 正式入口没有调用该分支，不能将能力存在表述为已接入旧 native 阶段复用。默认独立 closure 派生仍由反射器补偿入口实际消费；普通 strict verifier 与损坏、无绑定、未知 extra 拒绝保持。

此前对旧 producer 的三阶段软件转换记录只支持当时实现，不证明当前 Electrostatics 生成器等价，也不授予当前 Candidate／Formal 或任意历史结果的复用资格。未来接入 embedded 容器必须有真实消费者及充分科学依赖证据，本轮不为保留旧测试补造 phase 或修改父记录。

此前旧实现公共GATE下的五方法联合首轮保留FAIL（76.055秒）：两个Candidate实际旧owner／缓存消费者、未受管目标拒绝及默认补偿闭包通过，Ideal正例因夹具保留父token却改选资源DB被正确拒绝。修正夹具保留实际同一hoststate，并显式运输一次解析的artifact／execution／hoststate后，仅该失败正例补验通过（19.693秒）；原父数据与完成事实不改写，未重复已绿方法或新增原生调用。

### 冻结 Lua 原生路径运输

受管 Candidate builder在实际Lua脚本argv达到Windows MAX_PATH边界时，沿既有执行alias运输明确冻结代码根；执行位置取本run配置已冻结的`paths.execution_root`，不随今天环境漂移，不复制PA或改变持久输入身份。别名及实际脚本后缀在启动前校验；仅已确认writer结束才清理。纯运输回归不代表新Refine/Fly或GUI资格。

## 反射器补偿公开支路的所有者

公共 `msplatform.workflows.reflectron_compensation` 接受经原owner保护的独立反射器响应，
以显式正则化拟合固定端点环电压；新Study冻结原配方、轴样本、拟合与驱动身份，
通过公共Recipe与ArtifactStore执行。三臂为原始场、补偿场与全矢量理想反射器；
三者必须共享完整母群、坐标与时钟。无有效峰宽时返回不可用而不伪造增益。
旧独立controller、PowerShell适配与拟合CLI不再是活动入口。

独立Store中断恢复只对显式native stage调用现有owner；Store发布恢复按既有管理合同执行。
合成轴样本、惰性进程与小网格导出只证明各自软件或机制范围，不能代替新三臂的真实SIMION验收。
旧实现曾以版本化作者资源提供默认正则化，并对省略、零、默认值和非默认值比较合成拟合
JSON/Lua；相关安装和软件夹具曾通过。旧公共响应适配曾完成37项controller与21项PowerShell
惰性测试，以及冷读、复用、缺件和身份拒绝测试；这些是原实现的历史软件证据，不能证明新原生链。
原记录也表明旧生产器拒绝重新打开已发布PA族；N100/N1000来源、批次身份与旧失败记录保持原意。

以下是旧运行的历史事实，原输入、状态和证据未改写：

2026-10-30的N100粗网格运行`20261030_145031__sim__simion__compensation-coarse-n100`
完成四实例场构建后，父适配误读继承资源退出的null结果，173.183秒以writer未知停止，未Fly；
原记录和保护保留。`20261030_145701__sim__simion__compensation-coarse-n100-r2`越过该断点，
但冻结Lua路径长261字符时原生验证无法打开文件，许可正常释放并发布failed终态，仍未Fly。
继承退出合同已有真实公共函数回归；长Lua输入沿公共执行别名运输，持久IOB/PA仍做规范路径验证。
随后`20261030_150210__sim__simion__compensation-coarse-n100-r3`越过IOB验证、导出与拟合，
首批因SIMION预分配容量10不被支持而在实际飞行前退出。已沿既有入口规则改为最少100个预分配槽，
实际首批仍是原10行源，ID和分区不变；失败前驱不改写。
`20261030_150614__sim__simion__compensation-coarse-n100-r4`正常完成三臂各N100、各14完整批次，
每臂100探测记录；公开命令墙钟368.618秒。加速器与反射器响应复用已发布standalone缓存，新增响应Refine为0；
必要私有controller、ground及IOB准备仍实际执行，不计为零原生运行。仅支持粗网格三臂功能贯通，
不授予场精度、分辨率或补偿算法性能资格。
全复用`20261030_152653__sim__simion__compensation-reuse-r2`沿原CLI显式父manifest完成，墙钟63.972秒：
42完整批次引用、0原生启动、0新IOB/PA，父manifest身份不变，三臂分析均保持完整100 ID。
首次全复用检查因父代码目录多出17个生产子进程生成的CPython缓存而失败；严格验证器保持拒绝extra。
后继run只对manifest已绑定且与冻结源码静态编译字段一致的缓存生成独立父闭包派生证据，不执行字节码、
不删除父文件或覆盖本次源码；未来子进程禁写字节码。缺失或不一致证据继续拒绝。
运行和恢复命令见[分析API](ANALYSIS.md#反射器电压补偿运行与恢复)。

本次公共路径、异常和跨根Result修订以软件行为验收：首轮44项联合运行保留FAIL（52.841秒），其中未受夹具修订影响的28项通过；修正临时仓库Python绑定及旧路径夹具后，两模块16项补验通过（66.344秒）。释放失败保留对象形式的主异常和独立次错，原CLI按原Result定位冻结根恢复，不重飞。上述20261030原生记录仅支持各自冻结实现，不自动变成本次新源码的原生或科学资格。

旧理想比较的reference-only恢复仅写入公共路径上下文选定的`projects/<本项目>`受管目录；`MASS_SPECTROMETRY_ARTIFACT_ROOT`可选择非默认短根。每个新run冻结本次实际paths，运行内不重读环境默认。此新legacy分支不把任意Python API输出目录自动当容量owner；未受管目标在租约/CSV读取前明确拒绝，普通非legacy API行为不变。跨根来源仍要求公共SourceReferences已有充分冻结capacity-owner证据；无该证据的旧源不按目录猜根。

## 局部理想场诊断与重分析

`simion/workbench/run_ideal_field_diagnostic.ps1`现只运输显式Store、HostContext和预算。正常运行由`msplatform.workflows.ideal_field_diagnostic`经ArtifactStore管理，只准备一次实际消费的隔离SIMION runtime，并通过`verify_geometry_contract.ps1 -PreparedRuntime`核对该runtime的IOB、Program、几何、优先级与场。四种.NET随机母群、六个原生开关组合、24次SIMION argv、detector census、粒子CSV和Gaussian proxy定义保持；`formal_revalidation_pending`仍在物化前拒绝。局部runtime核对不授予Formal资格。完整CAD、COMSOL与历史Formal资格仍由`workflows/formal_reference/verify_geometry_contract.ps1`默认显式入口验证。

重分析使用原入口的`-AnalyzeOnly -SourceRunPath <成功封存诊断run> -StoreRoot <Store> -ReserveBytes <预算>`，由`msplatform.workflows.historical_field_diagnostic.analyze_recorded_ideal_field_matrix`发布新Store run。它在历史只读guard内按父manifest核对并冻结实际24份日志、4份ION及父控制，继承父N和seed，只做日志分析；不生成ION、不准入SIMION、不物化PA，也不要求当前Formal、CAD、MPH或SIMION安装存在。缺日志或源身份不匹配明确失败。两条路径都不重新授予Formal资格；分析沿既有出生相对时钟、母群和Gaussian proxy定义。

`mass_spectrum_candidate`仅把原纯几何新鲜度移到正常新run的实际prepare：原Formal可读guard先执行，pending仍拒绝；guard允许后冻结原纯resolver及实际输入并检查同snapshot的resolved。Resume／ReanalyzeOnly继续消费该run记录的冻结输入，不重新绑定今天baseline。未调用sync、跨求解器资格、GUI或CAD，也未解锁Formal；本次软件回归不能替代该入口缺少的科学验收。其新run仍沿公共workspace resolver和原NewRunPackage传递同一PathContext，科学结果合并进原包配置；本条不适用于已迁入Store的理想场矩阵。

质量谱封存记录的后继分析与恢复，见[质量谱封存记录重分析](#质量谱封存记录重分析)。

### 完整软件验证分片

项目软件验证从公共`tools/repository/verify.ps1 -Scope Owner -Owner single_reflection_oa_tof_mass_analyzer`进入。源码／fixture／Owner／Repository范围沿公共GetGateRepositoryTestPartitions使用4个计权分片；原发布新鲜度、几何检查与理论前置执行一次，分片依赖此前置通过，保留实际测试的PS／Lua及公共owner接线责任。原Candidate／Formal物理与发布动作保持，拒绝混入软件分片参数。direct SelectedTestModules默认先跑原前置；内部PreflightValidated只供已完成同轮前置的调度。

Candidate后处理CLI夹具按现有科学资源、提供者实现声明、公共源码枚举及小型项目身份记录构建隔离author，
不再复制全仓文本；每场景7463文件／117,512,304字节降至361文件／约4.88MB。
同机同工作树两原方法公开墙钟124.797→102.587秒，全部原故障、CSV后继与Resume断言保持；
该工作树含既有差异，另在8f14404e已提交源码隔离树验证最强冷导出方法63.286秒通过，未回退活动源码。
本项只减少软件夹具复制，不代表完整Owner／Repository提速或新的原生、科学资格。

20261031终态旧完整范围为PASS：公开summary833.605112秒，SFI stage750.056879秒／execution736.4489991秒。69个原analysis模块已计时测试合计727.917333秒；权重来自该轮完整test_durations，不把stage或并行耗时相加。热点candidate_design259.299669、managed_candidate_pa145.080768、radial_compaction_campaign66.727523、compensation_powershell_adapter57.008262秒。分片只是相同职责的调度，尚未实测新完整Owner公墙，不能据规划时间宣称达到5分钟。

完整测试集合统一按tests递归，显式纳入原discover tests/analysis漏掉的根直属与simion各1个既有模块，加本主题薄接线测试；模块union随实际文件派生、不硬编码数量。纯Changed仅现存测试模块仍保已验证快路径，fixture／删除／未知范围不静默减为小测试。原单次顺序discover实现被同一模块集合／显式分片调用替代，不删有效测试或另建scheduler。

当前1c9f9f1c源码包含analysis69＋原根／simion各1，加本主题薄test为72模块，集合始终动态发现。先前5756ca42独立闭包曾为70模块；初始三片旧权重规划259.299669／232.138514／232.138435秒仅记录历史规划，不是当前模块时长预测。candidate模块后来增加legacy正例（另有Root36.360／27.225秒单独补验）及负例，旧259秒不能精确预测当前成本；不强改权重制造达标。完整Owner公墙及资源等待仍待实测，实际CPU预算可能只允许两个分片同时运行。原漏simion模块会通过SIMION官方CLI仅执行pure Lua回调（无PA／Refine／Fly），后续完整运行须单列该进程事实，不称零SIMION启动。

本主题独立闭包小回归：真实项目PS入口与公共selector／partition薄4项通过9.267秒；原角色选择／失败释放及纵向解析理论代表2项通过4.303秒（逐项4.294660／0.008015）；显式false资格参数拒绝扩充后仅受影响方法再验5.816秒。公共GATE自然释放；未执行新完整Owner或商业／Lua原生验证，完整性能目标尚待实测。

2026-10-31 新完整Owner轮仍为FAIL：外层公开命令486.585582秒，643条逐测试计时；前置与两个分片通过，分片02的一项observer故障注入失败。三个分片execution分别452.315889／372.154132／411.919764秒，资源等待约2.1秒／片。真实SIMION只执行一次既有官方Lua合同测试（0.093274秒），没有Refine或Fly。原失败轮不被定向修复追认为PASS；该fixture实际误导入正式observer的问题已独立复现并修复，仍需最终联合回归。旧833.605112秒轮与新轮覆盖不同且有并行背景任务，不计算加速倍数；当前公开Owner仍超过5分钟目标，candidate重复完整准备与新增mass恢复测试权重失衡继续处理。原summary、逐测试、外层wall与日志位于本主题`agent4/rebase_1c9/root_owner_r2*`，不以规划权重代替实测。

候选旧资产8类拒绝回归继续保留；7类改为同一真实冻结准备上的严格projector负例，unknown writer仍经完整公共owner失败传播。完整失败执行8→1、子准备8→2；该方法旧完整Owner中76.437936秒，修后定向40.990342秒通过，背景负载不同不宣称公平倍速。原完整owner正例与cache正例不变，最终Owner预算仍待联合实测。

2026-10-31 四分区完整Owner已PASS：643条逐测试计时，公开墙钟304.537123秒，summary302.817740秒；仍超5分钟目标4.537123秒，性能未达标。各片execution275.144611／255.513878／249.077378／261.496516秒，前置7.089548秒。正常公共GATE自然释放，既有SIMION仅一次pure Lua合同检查，0 Refine／Fly。随后只按该PASS轮74个模块的实际方法耗时更新既有catalog权重，测试和资源预算不变；新权重规划约255.45秒／片，不是新的实测墙钟。原失败486.585582秒轮保留，背景负载和单项修复不同，不计算公平提速倍数。完整证据为该主题`agent4/root_owner_r3_summary.json`及`root_owner_r3_wall.json`。

相同74模块／643测试、四片各2 CPU／2 GiB预算的重权复测已PASS：公开墙钟289.686529秒（4分49.69秒），summary288.056752秒；四片execution257.655101／260.978308／258.380666／263.218780秒，资源等待约1.87秒／片。本机16逻辑CPU参考环境达到代表性Owner不超过5分钟的目标；仅权重变化的前轮304.537123秒同为PASS，减少14.850594秒。此结论只针对本Owner软件范围，不代表宽范围／完整Repository预算或科学资格。两轮完整记录在该主题`agent4/root_owner_r3*`、`root_owner_r4*`，失败r2轮仍保持FAIL。

### 质量谱封存记录重分析

新安装包提供 `msplatform.workflows.historical_mass_analysis.analyze_recorded_mass_spectrum`：调用方显式提供 ExecutionContext、历史 `run_manifest.json`、新 run ID、ArtifactStore 和预算。来源只读保护覆盖分析、原始数据 SHA 校验与 Store 发布；历史质量谱以结果模块解析并计算既有校准和峰形，不执行 COMSOL 求解或 SIMION 飞行。仅接受成功且完成发布的历史 v1 来源。旧 CLI、checkpoint 接续及旧最终化入口均已退役；证据原字节保留。深路径 observer 的软件回归记录在当前迁移日志中，不构成商业原生或整机资格。

<details>
<summary>旧重分析与原生生命周期历史记录（已退役）</summary>

### 质量谱封存记录重分析

`mass_spectrum_candidate -ReanalyzeOnly`使用显式`-SourceRunPath`和新的`-RunId`创建后继分析run；父run的输入、CSV、报告、配置、summary与manifest只读，不再执行原位预检或重新发布。其准入先核对实际消费的小记录和原容量owner的ready封存；checkpoint还须`-SourceStoppedReceiptPath`指向原owner已生成的停止receipt。只有运行中的interrupted标记、未知writer、writing范围、缺失或篡改记录均拒绝，并要求回原owner补齐收尾／封存，不由分析入口伪造停写证明。跨根来源沿公共SourceReferences绑定明确manifest与原owner，不猜父根。

The installed spectrum records the actual Python version through the existing execution-context owner; its scientific workflow does not probe the host directly. API, CLI and saved JSON retain the same version value.

重分析直接调用`msplatform.workflows.single_reflection_mass_spectrum.analyze_mass_spectrum`，保留每物种COMSOL完整检测、SIMION全母群检测、精确ID／物种／电荷及原峰形、校准和绘图规则。冻结Python闭包，并显式消费父manifest绑定的resolved几何；结果输入登记该几何的SHA，不能换用今天默认值。原CSV受保护引用；PA、MPH及ION不复制、不重新物化、无求场或Fly，也不读取未消费的今日Formal资产，今日Formal不可用不阻断充分封存记录的分析。原`ResumeAfterComsol`仍是既有执行续跑，不属于这条新分析路径。

原入口示例（从仓库根执行；8MiB是本次显式小代码／metadata／图表／收尾承诺示例，按实际输入与余量选择，不是隐藏默认或父求解预算）：

```powershell
$PythonExe = (Get-Command python).Path
.\src\msplatform\workflows\resources\run_mass_spectrum_candidate.ps1 `
  -ReanalyzeOnly -SourceRunPath 'D:\artifacts\projects\single_reflection_oa_tof_mass_analyzer\runs\<sealed-parent>' `
  -RunId '<new-analysis-run-id>' -AnalysisNewBytes 8388608 -PythonExe $PythonExe
```

分析进程的argv文件、cwd、环境和日志沿运行包的`Get-RunNativeExecutionContext`投影；Python支持的持久深源码import root保持原冻结身份，临时alias由公共owner收尾，不复制源码根。公共GATE普通轻量策略负责CPU／内存准入；分析Python进程沿现有observer记录真实PID、启动、退出及host释放。该调度承诺不是新增硬进程内存帽；现有物理危险监测仍适用。小Result默认在项目`scratch/workflow_results/<RunId>/result.json`。收尾中断使用同CLI的`-ResumeFinalization -RunId <analysis-id> [-ResultPath <原Result>]`，只恢复公共owner收尾，不重分析、不启动求解器；显式Result绑定原冻结根，不随今日根改变。分析本身失败则用原充分父记录创建另一个新分析run。主异常、收尾异常和未确认释放分别保留，不把host释放未知当作粒子或科学结论。

产物仍为六项质量谱CSV／metrics／PNG及本run公共summary、manifest、Result；原有candidate边界、`resolution_claim_allowed=false`及未资格化的时钟说明保持，软件成功不授予新的Formal或全链资格。旧host-role矩阵中缺少封存父输入的伪分析case由`test_mass_spectrum_input_admission`实际公开CLI→分析→公共GATE释放和恢复测试替代；普通mass/SIMION角色case保留。

### 质量谱正常原生生命周期的公共owner接线

正常五质量入口现在先建立现有公共容量会话和PowerShell run-artifact owner，再进入原生工作。每物种COMSOL调用保留 launcher completion、真实进程／host release、CSV与报告身份；`ResumeAfterComsol`只在原checkpoint、原容量会话仍active且Result明确确认所有writer已停止时，复用哈希核验成功的物种。未知writer／`inspect_writer_completion`在归档或重启任何物种前拒绝，旧run与已封存run不得重新打开或补造资格。混合物种SIMION保持原科学argv与母群，改由公共受观测进程边界执行。

成功、科学失败和基础设施失败统一经公共finalizer发布；未知writer保留容量与运行保护。`-ResumeFinalization -RunId <id> [-ResultPath <原Result>]`同时覆盖正常与重分析owner，只补收尾，不新增原生工作。原CLI惰性原生回归保留正常argv／环境、认证复用、篡改拒绝、不完整物种重跑、失败终态、未知writer零重复启动与既有零原生重分析。独立审查发现的未知writer可重复启动缺口已补前置guard及Result／容量hold／run config字节不变回归，并复核关闭。修后完整14项原CLI／准入模块在627.963秒内全部通过，targeted未知writer与合法replay分别77.851／97.063秒通过；Ruff、PowerShell语法及diff检查通过。此软件迁移不授予新的COMSOL／SIMION、GUI、科学或Formal资格。


</details>

### Candidate测试职责与分片边界

Candidate 工作流测试的直接执行入口位于全部测试类之后，与模块方式均可发现因果阶段测试；same／changed authority 用例按实际两种行为命名，不声称覆盖缺失 authority。测试集合及生产阶段证据检查保持。

same／changed authority 两案共用一次只读 producer，分别冻结独立 child；保留真实分析0／1调用、零原生调用、各自run／manifest／复用来源proof及父全文件集合和字节不变。直接engine夹具不产生公共owner的小Result或容量row，现有公开CLI／owner回归另保留。三种solver文本篡改及modified／extra两案各组只prepare一次，每案finally恢复原字节／删除extra，仍拒绝原错误且不产生run或materialized staging；完整99方法及五种拒绝场景保持。
同环境三方法单轮对照45.711→30.684秒，完整pwsh调用50.3916507→34.9877647秒；最终方法逆序及两单案另通过，证明共享准备不依赖顺序。首轮新增断言误把public-owner Result要求加到直接engine而失败的记录保留，修正未放宽生产合同。详细原始计时、覆盖与已排除的CLOC重叠观测见[成本记录](../../../../../../artifacts/projects/instrument_assembly/scratch/20261101__gate-cost-closeout/agent3/READOUT.md)；这是有界软件夹具去重复，不代表完整Owner／Repository预算达成或新增科学资格。

原candidate88个测试按相同class／method名迁至设计20、工作流64、legacy复用4；完整test ID的module前缀相应改变，不伪称旧完整字符串未变。原12个非test helper及inline legacy freezer仅由不继承TestCase的fixture mixin共享，支持模块没有test_方法，消费者不导入／继承任何旧TestCase。保留最新legacy8→2准备优化及所有原断言、故障／母群／源身份行为。公共发现自然枚举3模块，单独软件runner／并发器没有增加。

4片计权沿现catalog和GetGateRepositoryTestPartitions；新3模块权重来自既存643timing对原88case的分组聚合：设计2.165402、workflow280.454321、legacy164.302084秒。该轮早于最新legacy去重复，背景负载不同，权重仅历史调度提示，不称当前精确预测。旧643轮全部已计时测试1219.428485秒，理想4路均分仍约304.857秒，未计前置／启动／准入；拆模块消除446.9秒单模块瓶颈，不单凭规划宣称Owner≤5分钟。现本机16logicalCPU与每GATE2CPU／2GiB原则上可准入4片，但实际可用CPU／内存／互斥与CI环境仍由原公共机制决定；未擅自降低预算或套用跨环境速度。后续仅以安静环境完整Owner真实墙钟验收。

catalog所有模块权重现统一来自同一643轮完整test_durations；原单模块candidate权重替换为88方法的分组总和，未把不同负载的新定向结果混为精确预测。软件迁移证据为88原方法AST／12helper AST一致、unittest真实discovery及全限定module load均88唯一，完整old→newID映射一对一。拆分代表设计1项1.115214秒、工作流及原8类legacy拒绝的3项65.291秒（7.910438／40.598032／16.782589）通过；纯fixture位于已分类test_support。初始隔离闭包缺原声明小文档导致3ERROR，补该原Git文档后通过，候选源码未改。两个现公共consumer薄回归保动态count／完整union／父依赖／纯Changed：partition方法0.981284秒通过，公共Planner在单项目实际route fixture中5.944760秒通过。完整catalog库存检查因隔离树不复制大PA而未在该薄fixture冒通过；原失败日志保留，Root最终完整环境另验。未重跑完整Owner／商业工具，不据此宣称性能目标已达。

### Candidate COMSOL 后处理恢复

正常复用统一由 `execute_reused_comsol_phases` 执行已冻结的 native／export／analysis／sync 判断；旧的无生产消费者分析刷新 helper 及其专属测试已退役。实际入口的同／异分析权威、分析实现变化、CSV-only 后继和旧父证据拒绝回归保留，不放宽阶段完成证据。

正常结构 Candidate 在完整 `sol2` 保存后记录实际解标签、输出时间、母群及冻结科学输入的后处理 context；正常与冷提取使用同一 MATLAB 后处理实现，原事件窗口与全部100粒子命中要求保持。`FieldDesignOnly` 不构成粒子完成证据；质量谱及 Formal 的独立 retrace 不属于此入口。

原 `run_candidate.py --postprocess-from <封存父run> --run-id <新identity>` 创建仅 COMSOL 后处理子run。充分封存CSV可直接运行原Python分析；缺CSV但完整保存解、原生停止、manifest、冻结输入及context充分时，冷开父MPH只提取，不求场、不重飞、不另存父模型。父模型只通过公共 SourceReferences 保护引用；子run只发布实际小CSV、PNG和分析结果，不宣称完整 Candidate 或后继复用 READY。缺依赖、未知writer或保存尺寸/解时间/母群不符均拒绝，不自动求解。

冷提取完成而分析失败的封存后处理子run也可作为同一入口的显式父：仅消费充分CSV，直接绑定原science owner与实际CSV exporter的一跳manifest及原母群ION，不递归寻找模型、不要求原MPH仍存在、不借今日默认补物理。新child沿SourceReferences或Store claim/guard同时保护实际父、science与export owner，原父全记录只读。新Store child的收尾使用其run ID和stage asset ID，不重分析、不启动原生进程；旧子run仅保留历史证据。

该模式冻结本次明确分析合同和父绑定的几何资源，沿 `msplatform.workflows.oa_tof_design.comsol_detector_events` 分析，不使用今日几何补旧输入。正常完整stage复用时还比较原实际分析权威：相同才复用旧分析；改变或旧authority缺失但事件充分时只重分析，保原native结果，不重飞。现COMSOL context按实际native、export、analysis与sync依赖分别判断；完整来源仍冻结，完整请求仍须通过各实际后继与科学接受门。软件接线与实际原生保存／冷开验收分开报告。

跨根保护使用公共 `capacity.source_references`；仅需冷模型时声明 `prepared.native_input_paths`，实际MATLAB输入从公共source execution context唯一投影，持久request/results保持原canonical身份，输出保持child执行表示。项目不另建alias或复制模型；公共源运输的软件接线不等于真实深路径COMSOL冷开已经验收。新字节承诺来自显式父 Candidate runtime 的 `artifact_capacity.evidence_bytes`，既有CPU/内存准入仍适用；这不是新增COMSOL硬时间/RSS帽。失败保原数据身份与unknown有效性，不因后处理异常宣称物理数据无效。

普通与冷后处理现沿同一公共helper对原提取时间向量作两遍有界API读取，保留跨窗相邻状态与完整母群统计，检测分类由同一项目reducer实现。实际COMSOL分窗、模型冷开、源身份与零求解仍需相称原生验收；软件测试不授予精度、完整传输或Formal资格。

冷提取的完整 detector CSV／request 经原全母群检查及公共 stopped-writer／release 验证后，先记入本次 evidence，再进入 Python 分析；分析失败不丢失已完成导出事实。恢复提示引用本失败 child 的 CSV，而非再次冷开原 MPH；须先完成该 child 的公共封存，原 CLI 的 ResumeFinalization 仍只收尾。未知 writer 不给出可重开提示，保留原保护。此接线以明确软件替身的冷边界、真实公共 owner／原 CLI 分析与父只读回归验证，不是 COMSOL 冷开或科学资格证据。


2026-10-31 当前公共源路径运输与OA恢复提示整合后，Root在正常权限／独立任务TEMP运行两项实际CLI恢复回归通过：测试64.754秒，公开墙钟68.7278秒，GATE正常释放。覆盖软件替身冷边界后的分析故障→公共failed封存→按提示从本child的CSV新建零原生分析→Resume，以及未知writer提示。此前最终重复轮265.617秒FAIL保留：第二CLI容量已满足，启动调用返回0xC0000005，prepared未启动，随后超时／临时清理失败；该轮不被本次PASS改写。PID33388的退出尚未确认，原运行及公共保护不擅自清理。此为软件恢复证据，不是新的COMSOL求解或科学资格。

A first run beneath a previously absent component `runs/` directory exposed an owner-launch cwd defect: the Candidate workflow selected that nonexistent parent before the public owner could create the run. The owner now starts from the required HostContext's existing `workspace` until its actual execution directory exists; it does not pre-create the run or require a custom request to duplicate a source-root field. The cold-export failure regression reads both new children from canonical `components/<project>/runs/`, while retaining its historical parent fixture, failed evidence, zero-COMSOL/model-read, original-CLI analysis, Resume and parent-byte assertions. The exact method passed in 113.581 seconds after this repair, and the complete 21-method postprocess module passed in 386.313 seconds (388.125 seconds including the isolated interpreter setup); no native solver or model read was added.


### COMSOL已解数据的两遍有界读取

正常／冷提取共用后处理沿原exact extract_times向量分成256行API窗，并以同一项目科学reducer两遍处理。首遍保留全母群全局转向点、有效范围／缺口、最终XYZ及128ULP坐标尺度；次遍累计末端suffix、零点后负侧确认的最早穿越及原接近段，最后沿原优先级及8ULP时间界分类。原oatof_extract_detector_arrivals成为同一实现的薄数组adapter，原检测半径、冻结容差、0.5mm接近窗及事件／状态语义不变，未知不推断物理损失。逐ID事件行号仍指向原查询向量。

客户端不再分配M×N的三坐标矩阵或MAT spool；仅保留单API窗、O(N)统计及原始前min(N,50)列XZ绘图，全部粒子仍参与检测、穿透深度和原细窗口门。W256／N5000的257行三坐标数值载荷约30.84MB，不等于进程RSS预算或自动内存优化。两遍约2*ceil(M/256)次API调用，可能增加读取成本；这是有界性改造，不宣称提速。原数据集、源、查询时刻binary64值和精度、求解与接受条件保持，不触发重求或降低采样。

原33项检测事件物理矩阵经薄adapter／唯一reducer通过（MCP外层1.2701544秒）；该首轮尚未覆盖分窗及大N helper。原owner随后以MCP验证完整两类46项（36项检测／10项绘图与真实共享helper，包括N100／1000／5000按请求窗生成），0 Failed／0 Incomplete，外层13.4216991秒；全部母群事件和50列绘图检查通过，公共GATE自然释放。CodeAnalyzer的helper／adapter／两测试无问题，reducer仅未用survey局部t赋值，随后机械删除，不改算法。实际COMSOL保存解冷读及进程RSS仍待相称验收，未据纯夹具授予数值、完整传输或Formal资格。


Root补充在实际公共freezer生成的150源闭包中，以冻结comsol目录作为MATLAB当前目录，执行前后确认postprocess／array adapter／reducer三个生产函数均来自冻结树：两类46项PASS，公开MCP墙钟11.8644秒；现有Python冻结依赖薄回归1项PASS1.595秒，GATE均已释放。独立一次性旧HEAD oracle对120个小矩阵／240条轨迹作942次完整result比较（多窗及重叠），全相等、1.6579秒；旧函数仅供scratch对照，不进入生产或建立第二分类器。此为软件语义与冻结接线验收，真实COMSOL API时间窗／RSS仍未验证，也不宣称两遍读取提速。

Candidate 编译器可显式接收 solver_numerics_contract（编译 CLI 为 --solver-numerics-contract）；省略时仍使用原项目数值合同。选择的纯 JSON 原字节只冻结一次到 candidate_solver_numerics.json，现 resolved 输入身份及实际消费者继续绑定该副本，后续不重读外部源或默认值；物理 baseline、源、粒子数及现 profile 支持域不因此改变。唯一数值层校验检查原 role／顶层键／求解采样 policy，并拒绝非真实整数1的版本及现五个网格／时间步键的非有限、非正数和 bool。粗网格属于明确功能验收配置，不授予精度、收敛或 Formal 资格；正常 workflow 的公开参数运输随其真实 consumer 接线验证，不能仅凭编译器 API 宣称完整原生链已通过。

差异报告的 provenance.reference_solver_numerics 是原 Formal 数值比较基准，provenance.solver_numerics 才是本次选入的实际数值源；执行仍绑定冻结副本。zero_change_reference_reproduction 仅在物理设计未变且实际冻结数值身份也等于该比较基准时为 true，显式粗网格不能误标为原数值复现。

Root 验证显式数值编译主题：正式 common/verify.ps1 对完整 test_candidate_design 模块及必要前置 PASS，25 项测试 4.269 秒；冻结外部字节、默认物理不变、真实编译 CLI、非法版本和网格／采样值拒绝均覆盖。该范围不代表完整 Owner／Repository 或原生求解验收；最新 1a428 CI 的五项 Candidate 失败仍独立处理。

### 二区独立计算

已批准的设计请求、相邻提案和显式数值合同可经 `oa_tof_design.design_inputs` 编译成实际材料。计算端接收解析设计、单份 N=100 出生表、出生表验证记录和显式 seed。SIMION 另外核对基线和已登记的 IOB／CON 模板，保持 Q8。显式数值选择记入解析设计的来源，原有只允许提案更改中间反射栅电压的条件由授权输入边界检查。

从已安装的环境运行以下命令。部署配置为三项原生操作分别声明真实工具、`solve_oa_two_zone`、`evaluate_oa_two_zone_simion`、`export_saved_oa_cad` 的预算和保留角色。两项粒子计算可提交同一份出生文件与验证记录。

```powershell
$oaDeployment = @('--execution-environment', '<deployment.json>', '--environment-profile', 'oa',
  '--workspace', '<workspace>', '--artifact-root', '<store>')
$oaSource = @('--resolved-contract', '<resolved.json>', '--source-ion', '<start.ion>',
  '--source-validation', '<source-validation.json>', '--particle-seed', '20260720')
$savedModel = msplatform oa-two-zone solve-comsol @oaDeployment @oaSource `
  --analysis-contract '<analysis-contract.json>'
$oaComsolExit = $LASTEXITCODE
if ($savedModel) {
  $savedModel | Set-Content -LiteralPath 'saved-model-reference.json' -Encoding utf8
}
msplatform oa-two-zone evaluate-simion @oaDeployment @oaSource --baseline '<baseline.json>' `
  --template-iob '<registered.iob>' --template-con '<registered.con>' `
  --template-registration '<template-registration.json>'
if ($oaComsolExit -eq 0) {
  msplatform oa-two-zone export-cad @oaDeployment --saved-model-reference 'saved-model-reference.json'
}
```

三项调用分别发布自己的 Store 清单。CAD 显式消费已完成同步的模型引用；失败的保存模型可保留原始完成证据供冷读。旧总控、预览计划和总体执行 profile 已退役，原封存运行、原始失败和独立径向研究按其合同保留。实际商业求解、重开与科学资格以[迁移验收记录](../../../../../docs/development/architecture-migration.md)中对应提交的证据为准。


### Candidate 原生保存与后处理实现边界

完整 COMSOL core 的几何／求场／粒子及早期 raw-save 前缀原样迁入唯一 oatof_build_saved_particle_solution；save 与 context 两个既有局部函数也迁为唯一 helper。normal core 仍实际调用该实现，GeometryOnly／FieldDesignOnly 早返与原保存次序不变；后处理后同路径更新 GUI 的行为仍保留。此拆分不单独证明阶段因果复用已闭合，尤其不能忽略 GUI 尾部的实际科学状态及再次保存。

正常 Candidate task 与已准入的冷提取共用原有的100粒子／全命中、环数、六段时间 token 及 pdset1→sol2只读检查。六token检查同时修复原scalar contains多pattern只需任一匹配的实现缺陷，逐项缺失仍拒绝；物理要求没有放宽。新纯测试由原正式MATLAB测试runner默认发现。命名入口只以canonical OutputModelPath校验允许根，实际写入保留公共owner提供的执行表示。

Root纯MATLAB首轮28项为22PASS／6FAIL（29.484秒）：五项夹具误期望非空assert identifier，另一个时间token用例揭示上述真实缺陷。修后仅重跑validator，12项PASS（外层3.809秒）；前轮ArtifactContext11项与PlotView10项已PASS，distinct覆盖合计33项，不将两轮误称同轮全绿。相对9ba的929行前缀除两个helper调用名外全文相同，原数值／物理及保存顺序保持。尚未执行本实现的真实COMSOL求解／保存冷重开或GUI验收；这些软件证据不授精度、完整Candidate、Formal或整个Goal资格。

整合后原正式 MATLAB 软件测试 runner 实跑82／82 PASS，MCP外层19.523秒，包含新validator默认接线；它是软件runner，不是Formal科学资格。实际冻结闭包回归PASS2.128秒、冷任务运输回归PASS3.643秒；首次第二方法误用类名导致发现错误，修正类名后仅补跑该方法，不计原错误为通过。新core与validator Code Analyzer无问题，搬移builder仅有输出初始化的未用赋值提示。


### Candidate COMSOL 原生临时目录与冷提取容量

只需已有CSV的后处理仍仅承诺原冻结runtime的evidence_bytes（当前合同64MiB），不启动COMSOL、不把父MPH算作新复制。确需冷开时，沿同一现有容量请求额外保留父已冻结的comsol_bytes工程余量（当前合同4GiB），用于实际原生temporary／recovery写入；这是沿已有预算的保守工程承诺，不是已测冷开峰值，不保证任意模型都可容纳。模型记录本身超过该余量时在商业启动前拒绝，要求明确重新评估请求，不能以无另存父MPH推断零临时写。原输入与parent manifest不改写，生产minimum free、物理资格与CPU／内存策略不变。

normal build／sync、CAD的COMSOL打开及cold后处理均向既有launcher传入公共owner提供的执行run目录作为RunDir，使实际temporary／recovery归本run并进入runtime_storage观测；项目不新建临时目录平台或alias。公共路径运输的其余边界仍按正常owner负责，此处不以运输软件测试冒充COMSOL已开模型。

独立HEAD闭包经公共GATE 2CPU／2GiB定向3方法PASS14.535秒（预算9.064／normal1.910／cold运输3.561），随后仅追加真实CAD命令边界sentinel断言的normal方法复验PASS1.935秒；无商业启动。测试使用明确opaque3B元数据载荷，验证原预算／拒绝不足余量、CSV轻量分支、完整请求冻结、父字节不变和真实argv，不代表有效MPH或求解。首轮FAIL5.652秒保留：隔离源码缺已提交reducer及cold fixture错误compact保留类；补真实声明依赖、首次fixture发布前使用原solver_review类后通过，未放宽生产政策。真实native临时峰值与硬资源限制仍以正常入口实际观测／显式请求为准。


### 2026-10-31 候选分析合同测试接线

候选计划和发布测试核对实际冻结的 `candidate_analysis_contract.json`、来源闭包与 manifest 身份。
原锁定 MATLAB core 内导出调用位置的字符串测试退役；Python 指标与非法 metric owner 拒绝行为保留，
保存模型验证另由现有 MATLAB 行为套件承担。两项候选测试及整个 detector 分析模块共4项通过（8.741秒），
公开命令墙钟14.938秒；这是软件定向验证，不代表最终 CI、原生求解或科学资格完成。


### Candidate 原生执行路径运输

正常与冷后处理请求从实际冻结源码清单、任务及模型输出派生本child相对路径，交同一公共运行包在准入前自动选择执行表示；CSV-only后处理不声明原生路径。原生argv、cwd、环境、日志和transport-only配置沿现公共映射，正式run_config及源身份保留canonical。冷开外部模型与context继续消费已准入SourceReferences对应的source_execution_context，不新造alias。实际writer停止后只将本child小JSON长期引用归回canonical；未知writer保留原保护。

隔离HEAD闭包软件验证：冷导出成功后分析失败的原CLI新child CSV恢复/Resume通过48.067秒，冷调用运输通过3.505秒；真实公共owner深路径与原生输入transport-only配置、已停止Python惰性边界及alias清理通过6.062秒。首轮缺隔离测试support和后续callback变量冲突失败记录均保留。未运行COMSOL、求解、模型保存/冷重开或GUI；软件运输通过不授予这些资格。


2026-10-31 正常原生失败诊断中的日志位置映射回本 run 持久路径；实际 argv、cwd 与日志写入仍使用执行表示。
公共 owner 删除临时 alias 后，真实非零子进程的原退出码仍传播，报告所指日志仍可读取（既有深路径用例补验6.402秒）。
首次粗网格 COMSOL 启动在输出路径授权处拒绝，未建模、求解或保存；MATLAB junction 身份边界另行修复，不能把此软件诊断通过当作原生验收。


### Candidate 因果阶段与已解 checkpoint

正常入口仍用原 `--reuse-parent`／`--reuse-through`，实际COMSOL依赖分为native、export、analysis、sync：分析实现或分析合同改变且CSV充分时只调用原Python分析；导出改变需消费原保存模型及context，冷读不求场／不推进；sync只执行原只读校核。原始母群、源、几何、时钟、数值及科学接受规则保持。报告／cleanup实现不作为native科学输入；真实field生成、参数或任务科学输入改变仍拒绝旧native复用。整个COMSOL及原五主阶段未完成仍FAIL，不把native保存成功称完整Candidate、GUI、CAD或Formal资格。

已确认原生writer停止、原source／contract、实际保存context和模型身份充分时，正常producer可发布具名comsol_native receipt；保存后导出失败仍保原失败并留下待完成phase。只从实际完成事实派生，不凭MPH存在推断解完成，unknown writer保持原保护。raw checkpoint与之后同路径GUI保存是两项事实：core／postprocessor尾仍属于export保存／交付依赖，不能因native输入未变就承诺新GUI交付适用。

后继run按每阶段原owner保留扁平manifest／proof和受保护引用，不复制MPH或伪造child为原生producer；Formal现消费者复制并验证各stage明确proof及原owner。真实同调用FileIdentityGuard覆盖公共receipt、复用与后继消费，producer原生／完整receipt共用一次模型身份；软件计读包括独立terminal manifest边界为两次，不声称跨prepared进程只读一次。progress仅发布小summary，不在writer未确认时扫描大原生输出。

两份已知旧b35／1a producer与当前ES初始化修复后的native科学实现不同，本轮不再保留无合法接受分支的整旧core／GUI／array renderer和合成monolithic接受fixture。原manifest／资产保持只读；无可比较native阶段事实给出必要新native动作，充分封存CSV仍可用原 `--postprocess-from` 零COMSOL分析，不要求旧native与今日实现等价。其他既有owner、原bytecode／来源验证与封存恢复机制不因此退役。

本主题隔离软件9项PASS94.313秒（公共GATE 2CPU／2GiB），覆盖四阶段原owner复用、真实Python CSV分析、原CLI CSV-only／Resume、注册Python writer后的保存故障、模型计读、实际command／env及跨根Formal proof消费。均为明确软件夹具，不是COMSOL求解、真实MPH或完整Formal科学验收。此前两项因误删共享receipt检查ERROR25.009秒及Formal首轮FAIL1.087秒保留；修后受影响三项PASS29.025秒。真实新author保存后故障／冷开零求解与最终GUI／CAD适用验收仍待Root按原预算执行。


GUI同路径保存的开始／完成事实沿现小context记录：唯一初始raw-save调用使用writer的raw_complete默认，core在GUI save之前持久gui_update_started，成功写入并更新最后bytes后才持久gui_update_complete。producer与需要MPH的冷准入均拒绝明确未完成状态，不因旧sidecar与同尺寸文件并存就发布native receipt；该保存失败为data_validity=unknown／无科学决定，保原异常与检查保存／recovery数据的动作。独立manifest绑定的充分CSV仍可只分析。旧sidecar不补写新标记；缺字段仅沿原绑定最终task PASS及实际停止、返回0的原native事实准入，不为旧失败raw wrapper伪造完成。

本边界实际Mcore／context writer的纯MATLAB两项PASS1.3798925秒，含GUI save前标记已持久、同尺寸BAD覆盖后抛错仍保持started，以及成功后complete；三M CodeAnalyzer[]。明确供应商边界stub，无COMSOL调用。Python三项PASS38.582秒；随后仅GUI未知科学决定字段补充的受影响一项PASS15.027秒。原提取前raw保存失败仍能经现public validator复用其具名native receipt；没有扩大runAll或部分求解的接受域。真实新author保存／冷开零求解验收仍待执行。

正常粗网格N100运行 `20261031_215019__sim__comsol__candidate-save-fault` 实际保存129,857,881字节真实场MPH后，在提取前触发明确的一次性验收故障；外层113.971秒，公共owner111.077秒，终态、容量、租约与alias清理完成且无收尾附加错误。原父run保持失败、只读；其6,934项原解时间库存含一个分段区间端点精确重复，不能把库存等同于严格递增的提取查询向量。恢复保留库存全文及原解编号，要求有限、非递减且至少两个不同时间；冷开仍逐项核对原库存，并在导出前用官方 `mphgetu(soltag,solnum,matrix='on')` 精确比较重复时刻的完整解状态，异态或不可用状态拒绝。提取查询、母群和物理判据不放宽；六项小MATLAB行为回归通过4.591秒，真实边界以下述后继run记录为准。官方COMSOL6.4接口见[解向量读取](https://doc.comsol.com/6.4/doc/com.comsol.help.llmatlab/llmatlab_ug_ref.9.31.html)，查阅2026-10-31；此处只读状态，不重新求解或保存父模型。

正常producer可能以多个输入键绑定同一文件；冷准入只在所有同路径记录存在且bytes／SHA一致时共享一次身份验证，冲突仍拒绝。通用执行或准备失败不再自动给出 `candidate_rejected`；在没有独立结构化科学拒绝事实时保留 `no_candidate_decision`、原失败阶段与原因。成功仍仅代表声明的结构构建合同接受，不授予性能或Formal资格；历史父summary不回写。

后继 `20261031_222630__sim__comsol__candidate-cold-recovery` 已从移除原alias后的保存模型冷开，原解时间库存与重复时刻完整状态检查通过，进入实际分窗提取；没有调用新场／粒子求解或父模型保存。整体仍因原 `Event-window gate` 未满足而失败，公共owner70.356秒、外层74.419秒，封存、容量、租约及所有本次alias收尾完成，无附加错误。该轮证明冷读取与零求解路径，不证明事件完整或科学资格；目前断言位于CSV输出前，负结果观测的提前持久化及后续纯分析仍待收口。此前两次冷请求分别在同文件多key绑定和超过82,000字符的会话argv运输上停止，另一次因冷plan遗漏run_root而在原生启动前停止；均保留原失败证据，未重算场。公共源解析现沿既有UTF-8 stdin传JSON，准备期拒绝不再伪造原生writer记录；未知的已启动writer仍保留保护。


### 2026-10-31 Candidate 软件夹具合同迁移

当前软件夹具使用完整phase及analysis运输合同，原命令运输测试只替换managed owner边界；真实停止writer、未知writer和来源完整性测试保留。旧CI的15个失败方法及显式旧analysis-authority用例分轮取得有效通过证据：3项46.116秒；中间轮9PASS／3FAIL／1ERROR保留；仅4个受影响失败复验68.251秒。不称同轮16项全绿或最终CI通过；生产科学校验未弱化，未运行商业工具。


### 2026-10-31 Detached handoff 夹具减负

三场景软件测试通过项目公开resolver生成私有2+3环合法夹具，保留四组件、全部响应、真实受管worker及原复用／错误／身份断言；独立重复发布故障测试保留默认夹具。公共GATE2CPU／2GiB同环境串行对照，方法93.095→64.270秒（减少31.0%），实际惰性回调87→57；公开墙钟103.286→67.563秒，租约释放时间差不归因于夹具。纯resolve／render／plan、Ruff及开发标准通过；没有商业Refine／Fly，不代表完整验证预算达成。


### 2026-10-31 科学门槛失败保留原始观测

正常和冷读共用提取器在完整母群归约后、原科学窗口断言前写入既有CSV及分析请求；科学门槛保持不变。反射器出口事实还要求同粒子已进入反射器，防止未进入者被初始下游位置误记出口。只有公共owner确认writer停止且本child请求和完整100-ID CSV有效，才记录可恢复原始数据；原异常及附加导出错误分别保留。既有CSV-only后处理不要求全命中，正常完整Candidate仍要求原100-ID／全命中接受规则。重复manifest别名仅在全部身份一致时共享现有验证。

实际冷读224500保留100行：85命中、15缺接近段证据，整体仍失败；未知不是物理损失。后继原CLI分析225000成功，native启动0、求场／粒子推进0，data_validity=valid而全Candidate未评价；父失败不改写。Python三项回归PASS56.936秒；MATLAB缺母群负例通过，新负例揭示出口误记后修正，其单项复验PASS0.834秒，之后存储时刻主题29项联合行为回归也通过。软件与独立分析成功不授予完整Candidate／Formal或精度资格。


### 2026-10-31 保留已解模型的完整存储时间观测

正常和冷读共享提取器将原solution_times_s与旧均匀／到达窗查询精确合并，不舍弃任一旧查询或不同存储时刻；两遍、每窗256新行加一邻接行、完整母群及最多50列绘图保持。重复时刻完整状态一致性检查由冷入口迁入唯一共享提取器，正常路径也执行一次；冷入口仍先核对原模型时间库存和dataset绑定。没有新求解、时间舍入、容差或物理门槛变更。

同模型6934项库存／6933不同时间中，旧查询至少漏查4851个已存不同点。新冷读231000外层91.161秒／公共owner86.215秒（其中prepared后处理69.985秒），场／粒子求解0、父保存0，保留完整100-ID CSV；原科学门槛仍失败，73命中、7缺接近段、20冻结外推超出区间。相对旧85命中：65保持、8原未知获得证据、20转为未知；共同65命中ToF最大差3.4693ns。增加采样可提前发现冻结平台而收紧原外推时间区间，故命中数不保证递增；未证明实际20例的具体成因，不作物理损失或精度资格结论。原CLI后继232000独立CSV分析成功（外层28.903秒、原生启动0），失败父记录不变。

冻结候选MATLAB行为套件29／29通过，用例合计23.861秒／MCP外层27.8秒：含全部旧查询和存储点、256边界两侧的穿面与冻结、N100／1000／5000母群、无效库存及重复异态拒绝。实际默认Code Analyzer因旧用户设置不可读先给CFERR；仅以-config=factory重试后两正式M文件均无问题，未改用户配置。该证据证明读取与恢复接线，不等于完整Candidate、GUI／CAD或最终Repository验收。

### P3 完整 TOF 与真实几何例子

`msplatform.components.single_reflection_oa_tof` 维护纯物理几何、电气、科学拓扑、
组件接口及真实三区布局编译的唯一实现。布局数学从真实作者实现提升；原测试 support
只调用规范实现并补其旧数值投影。项目文件入口继续负责原配置读取，旧 native 投影
委托 `msplatform.backends.simion`，组件不反向导入 backend。

当时 `rf_oatof_functional_v1` 提供已提交 RF 机械请求与
原真实三区设计参数整理的自包含作者输入；不依赖历史 run、用户绝对路径、PA 或伪造 receipt。
完整 TOF 保留加速器、flight-tube shield、reflectron 各环/网格/背板与 detector，
侧孔为原 3 × 2.8 mm。新纯 provider 不带 solver runtime；geometry numerics 显式交给 backend。
源设计包络仅参与原理论和几何编译，不产生粒子、release 或时钟。

当前装配由 `load_example("rf_split_oatof_native_small_v1")` 读取独立组件。
原例和 composite provider 已退出新提交，冻结记录保留。

最终相邻十模块公共 GATE 93 项通过（10.420 秒、无 skip），含原数值/GEM 金标准、
真实展开输入、完整科学组和树外 `-I` 无仓库/backend/host 导入。初轮真实例子中 ground
实体数误当 pointer 数的断言失败、以及资源迁移期间旧 GEM 路径失败均保留；最终对应断言已通过。
该结果不是普通 wheel/sdist、原生执行、Formal 或整个 P3 的验收，后续由统一安装/API 链验证。

### Detector callback contract fixture

The callback-neutral Lua fixture now supplies the canonical 1.0-mm detector body
and its explicit PA coverage: at 0.05 mm pitch, 21 back cells plus four front
cells give 26 nodes and a -1.05 mm instance origin. The two-/three-zone drive,
clock and detector-event assertions remain; missing physical coverage fields and
an insufficient physical domain are rejected. This test correction changes no
production geometry or historical detector asset and grants no field or flight
qualification.

### Installed batching dependency

Batch partitioning uses `msplatform.execution.partitioning`. SIMION CSV and
summary handling uses `msplatform.adapters.simion.particle_batch_io`, preserving
global particle IDs and native emission order.


### Candidate COMSOL phase source projection

The native/sync task identities now come from one freshly verified source-text
snapshot and one parse within each synchronous `candidate_comsol_source_phases`
operation. The independent `project_comsol_dispatch` call still validates its own
current closure; no result is cached across operations, copies, stages or runs.
All original source/interpreter hashes, full-member containment, missing/extra
checks and before/after materialization/success checks remain. Actual task AST
identity serialization is unchanged; this implementation has a new source epoch.

Private software validation on `8e504715` plus this change retained all original
methods and assertions. Five actual focused parents passed in the initial round,
including the unchanged five-variant parent (81.547 seconds), current peak-source
projection and start/stage/finalization tamper negatives; one wrong-class test
selector produced a loader error and is retained separately. Only that original
causal-phase parent was then rerun using its correct class and passed. The added
regression confirms identical native/sync identities, one fresh snapshot per
operation, and rejection of unrelated-member tampering by both public projection
paths. These are software fixtures, not COMSOL execution or scientific qualification.
The earlier 100.450-second diagnostic used profiling and a different pinned epoch;
no controlled speedup or whole-Repository budget result is claimed.
On the composed successor, all six intended parents passed together in 124.961
seconds (eight successful records), with the original reuse/identity and
start/stage/finalization tamper controls retained. This is validation of the
single-operation simplification, not a controlled performance comparison.


## Standalone Lua software fixtures

The paired-field adapter and physical-geometry software fixtures discover standalone `lua`, then `lua5.1`, on PATH before the unchanged local SIMION Lua fallback. They retain the same real resources, inert PA API, negative builder checks, GEM projections and original assertions. Historical-snapshot availability remains a separate explicit condition; this selector change grants no native or scientific qualification.

The three affected RF/TOF modules passed in one private public-GATE invocation: 15 parent tests in 3.135 seconds, with one unchanged optional historical-snapshot skip. The typed-argv observer recorded 18 calls to the pinned standalone Lua executable and no commercial SIMION invocation. Original tests, numerical assertions and loaded production resources remain unchanged. This is not native or full-Repository acceptance.

### Shared field-sample comparison owner

The pure complete-sample pairing and scale-aware RMS diagnostics are provided by `msplatform.analysis.field_comparison`. Axis, vector and longitudinal saved-data consumers use that one implementation. Their CSV contracts, original coordinate checks, plots and output status semantics remain unchanged; diagnostics do not grant numerical equivalence or scientific qualification.


## Canonical exported-axis local transport

`msplatform.analysis.axis_field_transport` owns the original total-axis CSV
reader and local RK4 plane propagation. The root implementation is retired;
both square/cylindrical and C3/J3 reference analyzers call that canonical module.
The API explicitly takes unsigned mass_to_charge_th and integer charge_sign
(-1 or +1); multiply charged ions are represented by m/z and sign, without
another charge-magnitude factor. Its existing unit-charge-representative q/m
calculation preserves arithmetic order and does not reconstruct physical mass.

Original interpolation, adjacent-endpoint tolerance, timestep/horizon defaults
and local-crossing semantics are unchanged. The final RK4 step is shortened to
the remaining declared horizon; a crossing beyond that horizon is rejected.
This repairs the former nonintegral-step overshoot without changing the requested
time limit or imposing a new scientific criterion. Negative charge with reversed field
and 200 u / z=2 represented as 100 Th reuse the original constant-acceleration
oracle. Candidate/source/cohort guards and the consumers' original one/five-percent
research criteria remain with those analyzers. No PA, native export, solver
process or historical record is changed. Ordinary installation and native
qualification are separate acceptance boundaries.

The reflectron axis-basis exporter is a SIMION backend resource frozen into each compensation run. A predecessor basis is reused only when its declared frozen exporter bytes match the current exporter; historical project-path source identities remain explicit in their original records.

The mass-spectrum scientific consumer and shared particle-table reader now have installed
owners. The runner passes its frozen resolved geometry, and reanalysis uses its verified
selected parent geometry; this intentionally removes the live checkout geometry lookup.
Single, recording, comparison, truncation and detector-event consumers now use
`msplatform.workflows.oa_tof_design.single_reflection_analysis` and
`msplatform.workflows.oa_tof_design.comsol_detector_events`; their former Candidate modules are retired. Both ordinary distribution arms exercised the captured spectrum inputs, exact
scientific and CSV comparisons, explicit geometry identity, Excel large-ID handling and
missing-owner refusals. The same-epoch source comparison also preserved the CSV and PNG
bytes; installed PNG identities are recorded separately. Native, complete Repository and
scientific qualification remain separate acceptance boundaries.

Radial continuation compares the declared non-analysis source records as a set and by
hash, excluding the canonical detector-census analyzer from flight identity. The campaign
driver, scientific inputs and native sources remain separately bound; this source-map
change does not authorize reuse of a predecessor with a different campaign driver.


The static vector comparison accepts an explicit comparison authority for the
shared descriptive sample comparison. Existing diagnostic metrics remain; this
software interface is not native or scientific qualification.

The existing vector-field CLI selects this explicit static path with
`--static-comparison-authority <json>`; the JSON must supply both sides'
metadata, transforms, point statuses and coordinate tolerance. Its ordinary
legacy comparison remains available and has not yet been retired.

The internal three-zone OA uses canonical OA construction and side-wall opening validation. Its physical TOF opening may extend beyond the standalone first-gap study acceptance; provenance and actual mechanical dimensions remain explicit.


## 组件几何验证职责

纯几何推导由 `msplatform.components.single_reflection_oa_tof.geometry_derivation.verify_geometry_derivation`
持有；`verify_geometry_contract.ps1` 直接调用该函数并保持既有公式与工程舍入。旧
`prepare_formal_promotion` 只是自行授予总等级的transaction，已退役；历史已封存资产及身份不改。
新正负例与输入不变验证3项通过（0.025秒），属于纯科学软件证据。


## 历史失败 detector CSV 的独立读取

原 `20261031_231000__sim__comsol__candidate-cold-recovery` 为 failed；其冻结 selection 指向
原 failed producer `20261031_215019__sim__comsol__candidate-save-fault`。现通过两个历史
停写 guard 验证精确来源，读取其原 100 行 CSV 与原保存 context，并以 Store 发布独立分析
`b513ec359e714f5f91919359fe0ccf76`。原 context 声明母群 100；原 CSV 有 100 个不同 ID，
73 条 detector_hit，7 条 freeze_without_approach_segment，20 条
freeze_extrapolation_outside_interval。后两类共 27 条未确认探测，不能推断为物理丢失，
不补造终态；原始 CSV 与 context 保存在新报告。新分析 PASS 只指观测数据分析，来源
执行状态仍为 failed，不代表整机或求解通过。上述 CSV 报告未读取或重哈原 MPH，也未启动 COMSOL。
旧独立 `--postprocess-from` CLI 及其旧 postprocess request/执行体已删除；已封存旧运行的
finalization 恢复继续保留。旧 Candidate 全工作流内部的 COMSOL phase 复用调用仍待迁移，
不能把独立入口删除描述成旧 Candidate 全部退役。
随后为单独验证冷读取的原模型来源，按 guard 原位读取并核验一次 129857881-byte MPH，
包括小证据与 SHA 校验共 0.460 秒；未复制、修改模型或启动 COMSOL。这仅证明来源文件身份。


## 原生 detector 事件的独立峰形分析

`msplatform.applications.native_detector_analysis.publish_native_detector_peak` 消费受保护的
COMSOL `trajectory_result`，从冻结 plan 确认 detector surface，并以每个已核验 native birth
到 detector event 的相对时间计算飞行时间；它不把旧 CSV 的绝对时钟假称为同一时间基准。
仅在 detector observation 完整时报告计数；有效零命中或少于三个事件时不计算峰形，
而返回 unavailable。来源 Store native asset 被记录为必要依赖；外部来源明确标记为不归
Store 管理。纯数学正反例 4 项和真实 Store 小型 SCI 惰性 fixture 2 项通过；这些测试
未运行商业 COMSOL，不证明旧 Candidate 整体阶段已经迁移。`publish_public_run_detector_peak`
读取最终 SCI run 的受保护 detector plan/contract；受控 Store fixture 经实际 plan 归档 helper
发布后回收原 native cache，再对最终 run 冷读分析通过。多 batch 当前明确拒绝。


## OA 与下游作者投影

`project_split_component_requests` 从明确的三段 OA-TOF resolved geometry 与机械侧开口
投影出 `orthogonal_accelerator` 和 `single_reflection_tof` 两份组件作者。既有冻结
`oa_split_tof_native_small_v1` 的两份组件作者完整对照一致；侧开口缺失时拒绝，物理
detector 半径修改只进入下游作者。该纯投影不构造 Study，不选择源、时钟、脉冲、位姿、
数值或求解器；旧 Candidate 全控制器尚未因此退役。对应 Study 物理检查只验证两份
组件作者及每个电极的开启工作点；off、pulse、clock、release、numerics 均明确未验证，
不能将该检查当作原完整实验等价。3 项组件、工作点及物理更改测试通过。

## Candidate／radial 退出旧容量来源保护桥

Candidate 与 radial 的新生产请求不再运输 `legacy_artifact_root`，也不再创建或释放
`legacy_capacity_session.json`。Store ready 来源在整个科学消费和外层发布期间持有 verified claim，
failed 来源沿用 stopped-writer evidence guard；历史外部 run 则由其终态 manifest 绑定 config、
本地 inputs／outputs 的精确只读文件句柄，缺件或字节改变均失败关闭，原资产不复制、不改写，
也不运行旧 GC。PA producer handoff 的冻结 request 不再伪造旧 lease 授权，而是核验当前 Store
stage；Fast Adjust 的 Store 事务分支只改变这项准入，既有 PA 字节、原生验证、电压投影和
receipt 保持不变。其他调用方的旧 Fast Adjust 事务校验未扩大为本工作流依赖。

原有 Candidate／radial 容量预算、PA／MPH／IOB 科学输入、原生 argv、writer completion、失败恢复和
父产物只读边界保持。本次验证使用明确软件／惰性原生夹具，未启动商业 SIMION、COMSOL 或
SolidWorks，不授予真实 PA、Fly、CAD、整机或科学资格。

独立 worktree 软件验证为 Candidate 82 项（2253.362 秒）、radial 56 项（445.919 秒）、
managed Candidate PA 8 项（248.599 秒）、host resource／Fast Adjust 9 项（40.863 秒），
共 155 个 parent tests；最新 detached-builder 单项另复验通过（22.293 秒）。四份修改的
PowerShell AST 解析、定向 Ruff、`git diff --check` 和文档 StructureOnly（323 Markdown、0 错误）
均通过。规范 CLOC 2.10 相对 `71df416f`：total 614591→614518（-73），production
302681→302628（-53），tests 311910→311890（-20）；PowerShell -24、Python -49，
其余语言均为 0。早期旧参数夹具错误及已取消的过期测试进程不计入通过证据。
