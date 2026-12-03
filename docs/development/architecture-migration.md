# 架构迁移执行记录

本页是架构迁移的唯一进度入口，最新接续见[当前批次 D 检查点](#当前批次-d-检查点)。批次 A/B/C 的既有通过不自动覆盖 D 新查缺口。D 输入为用户提供的
`simulation_architecture_D-r4` 全包；C 的输入、评阅和证据保持原义，技术实施选择不回写为原表批准。

## 当前批次 D 检查点

2026-12-02 用户授权 Codex 接手完整 D0–D6，按 DA01–DA24 逐项验收。Kimi 当时的 D0/D1 范围仅适用于原交接。完整 M06–M08 留待后续。D0 基线为 `d904f3a56fcc0191838a639eab54d9f9cfc80026`。接手时本地 HEAD、本地跟踪引用和 `git ls-remote origin refs/heads/task/architecture-migration-20261202` 均为 `9a61e17dfbdd7c35e419331fa7b2fca4fa2259b1`，工作区只有原有未跟踪 `.worktrees/` 与 `artifacts/`。该基线的公开 CI 分别为 master run 46668738857 FAIL 与旧 C 分支 run 46659421242 PASS。

仓库外交接位于 `C:/Users/Liao/mass_spectrometry/artifacts/architecture-d-20261202`。原 `changed-d904-to-9a61e17df.log` 是显式基线范围的 FAIL，保留其原始日志、失败 JSON 和诊断树。该结果包含阶段和 parent/subtest 嵌套，不能用日志记录数表示唯一检查数。当前只做已知失败的定向复验；普通双发行、最终门禁和真实 native 证据待最终候选。

### D5 EI 与 Wehnelt 仓库工具

EI 和 Wehnelt 的静态门禁从安装资源移至 `tools/repository`。两条命令保留原科学解析、项目内测试发现与失败传播。
旧路径物理删除。受控 PowerShell 正负例以及变更选测证据见 `stage-ei-wehnelt-gates/` 和 `ei-wehnelt-repository-gates/`。
未运行 Repository 或商业计算。

### D4 OA 截断诊断规范表

`oa-truncation` 发布单份 18 列 typed Parquet，摘要版本 3 引用该表，保留原科学阈值与两个图。
`msplatform results export-csv --kind oa-truncation --reference PATH/truncation_summary.json --output PATH.csv` 校验后显式导出。
已有输出不会被覆盖。原表数值与两张 PNG 对账见仓库外 `oa-truncation-parquet-roles-evidence.json`。
隔离软件检查在 `stage-oa-truncation-canonical/`。旧 CSV 出版不进入现行选择。未执行 Repository 或商业计算。

### D4 RF 三来源质量响应阶段提交

`msplatform rf-response-comparison` 根据三个明确选定的 Store manifest 生成轻量响应表、指标与图。
同求解器数值比较共用便携输入与来源身份检查。原比较模块和 PowerShell worker 已移除。
隔离阶段检出 12 个方法通过（37.857 s），包括 CLI 离仓发布、来源冲突拒绝和同求解器发布。
证据在 `stage-rf-response/`。该阶段质量过滤理论及两个求解器生产入口仍须迁移。未执行 Repository 或商业计算。

### D4 原生探测峰的只读分析

`applications.native_detector_analysis` 提供两条发布分析 API，共用原峰形算法、Store 和结果合同。旧模块删除。
隔离阶段检出五个唯一方法最终通过，覆盖源持权、原生缓存回收后冷读、时钟不符、零命中及不可观测拒绝。
最初有一项夹具用了尚未进入本阶段的 tracing 路径（2.737 s），接入本阶段真实 producer 后原项通过（1.631 s）。
Ruff、定向 Changed 计划及离仓旧模块拒绝证据见 `stage-native-detector/`。未运行商业或 Repository。

### D4 RF 同求解器数值比较

`msplatform rf-numerical-convergence` 使用同一个受管 Store 和普通进程观察，保留原科学比较和独立逐 ID census。
详细判据只在规范报告中，摘要声明决策与结果路径。四个科学输入各只冻结一次。
原轻量记录由同一 `execution/resources` helper 冻结并可独立冷读。旧比较 Python、PowerShell 执行入口删除。
隔离阶段检出四项通过（40.375 s），含实际离仓 CLI 发布、科学失败发布、缺父及封存中断的两次恢复。
另四个唯一软件方法最终通过。首轮其中一项误用了尚未进入阶段提交的独立质量过滤测试断言，恢复该断言的基线范围后原项通过。
单文件 Changed 计划选择实际四极 Core 及其前置，没有运行其它阶段。
根第一次复验的未声明角色错误在 `managed-rf-convergence-current/` 保留。修正进入本提交前测试，无商业求解。
证据 `stage-rf-convergence/`、`managed-rf-convergence-v2/` 与 `agent5-rf-numerical-release.json`。

### D4 OA 已记录探测结果的截断诊断

`msplatform oa-truncation` 用显式两表、解析几何及当前截断设置走原阈值与峰形算法。
旧执行模块删除。原混合质量谱作者文件按原字节移入历史，当前只读取专用截断设置。
诊断表只写 `truncation_metrics.csv`，schema 2 的汇总记录实际输入身份及表的字节和 SHA。
隔离阶段检出 7 个方法通过（2.120 s）。首次测试导入因历史夹具路径常量声明顺序失败，更正后复验。
离仓三次真实 CLI 调用验证 N30 的八条指标、源硬链接保护及退役模块不可启动。Ruff 和单文件 Changed 计划通过。
见仓库外 `stage-oa-truncation/`。计划未执行其它门禁，无商业求解。

### D4 RF 相位诊断与接口评估

`msplatform rf-phase-diagnostics` 使用显式两轨迹、诊断设计和接口记录，保留原统计、图和观测范围。
`msplatform rf-interface-assessment` 消费两份现行比较，接口结果的原模式 SHA 必须与明确目标一致；应用用单一组件判据写三份原报告。
旧两个模块均删除，无转发，来源别名／篡改拒绝。正式阶段固定源码离仓 20 方法通过（5.130 s），含两个实际公开命令、旧命令负例和原现行比较见证。
首个阶段检出证实旧下游拒绝现行 schema 3（10 方法通过，1 失败，4.598 s）。现行正例与错目标负例覆盖实际下游。
独立原新见证证明相位标量和 PNG、接口三份 JSON 及五种原决定逐字相同。Changed 精确选中接口集成测试，证据 `stage-rf-phase-integration/`。
首次失败保留在 `stage-rf-phase-diagnostics/`；本主题未开启受管进程、商业或 Repository。普通双发行仍待正式候选。

### D2 RF 粒子源的应用准入和技术转换

GitHub Changed 46987544159 保留为 FAIL，Repository 跳过。Ruff 报事件见证的两个未使用导入；已启动的安装夹具在 OA 组件整个文件 SHA 处失败。
旧预期与阶段代码所选几何 profile 均为同一 448 字节规范对象，SHA `08ea7dd4e8bbf84755eb2ce32be2e462f3dc469b695b1286eca595107b5024a4`；整文件变化来自其它运行依赖路径。
修复移除未用导入，安装见证固定实际几何 profile，并单独验证本次读取的原文件 FileRecord。独立离仓夹具、两实际软件方法（0.900 s）和 Ruff 通过。
原日志和四个原文件／物理 profile 对照见 `stage-rf-cross-solver/`。此次只复验原失败边界，未重跑完整双发行或 Repository。

有限三维、接口和质量过滤的实际 SIMION 参数切换到 `applications.rf_simion_source`。纯组件负责数据准入与数值域，技术适配器消费显式数值和源行，
以原 FLY2/Lua 形式输出。两套旧可执行模块删除。普通离仓隔离源码 12 次子进程确认原新 canonical N100、ION11 N100、21–40 批次逐字相同，
两旧入口和四种源／输出别名拒绝，原输入不变，零原生求解。两个现行准备路径保持完整批次续跑，旧 generation 名称和旧配置只读。
隔离源码首轮 14 个方法、13 通过，两个子例因误选尚未提交的资源路径失败；按该提交的实际资源入口复验原方法及两个子例通过（7.288 s）。
实际命令、时间、完整 SHA 和定向选测见 `stage-rf-simion-source/`。普通双发行、真实 SIMION 和 Repository 仍待正式候选。

### D4 RF 跨求解器记录比较

`msplatform rf-cross-solver` 接收明确的两份 Store 清单。`applications.rf_cross_solver` 使用公共 managed owner，
`results.rf_cross_solver` 校验来源，组件 `transport_comparison` 执行原判据。独立旧 `cross-solver` 分派、旧模块、
`compare_cross_solver.ps1` 及两套其专用辅助资源删除。现行项目 profile 指明两个来源清单及实际公开命令。
离仓隔离源码真实公开命令在惰性同批 N100 上发布 80 个配对，输出拒绝覆盖原输入。相同科学算法对两个原见证通过。
实际 writer 未停止、冻结实现缺失或篡改仍明确拒绝。Changed 选择实际 Store、组件判据和软件测试。
证据见 `stage-rf-cross-solver/`。两种普通发行的早期整合诊断 `b6d73338db89596e2e61683e71fe4e9999c643a1`
亦通过实际 CLI、两种原见证和旧入口缺席。该诊断是独立的固定范围，本阶段源码与最终整轮发行分别验收。

### D4 RF 退出诊断图

有限三维 COMSOL、有限三维 SIMION 和现行 RF 记录比较使用 `msplatform.applications.rf_exit_diagnostic`。
`results.rf_exit_state` 读取绑定的源表，`analysis.particles.rf_exit_figures` 核对群体并使用原坐标和直方图。应用负责发布图和回执，旧模块删除。
源表在有出口／无出口两条路径都受写入别名保护。无出口只保留原 not_applicable 回执。
离仓隔离源码 28 个方法通过（12.953 s），包含真实 finite PowerShell 观测片段、群体拒绝、无出口描述和失败回滚。
真实离仓命令另有五个进程验证，原／现正常图及回执逐字一致，原覆盖缺陷可复现，现行及旧入口反例通过。
证据见 `stage-rf-exit-diagnostic/{targeted.json,offcheckout-parity.json}`。RF 比较前置的实际科学和产物选择仍继续收口。

GitHub Changed 46981165420 在文档阶段失败，两条原粒子源链接仍指向退役 SIMION 模块，Repository 作业跳过。
旧入口日志保存在 `stage-rf-exit-diagnostic/remote-changed-failed.log`。两处说明改指拥有
`project_direct_velocity` 的 `adapters.simion.particle_source_wire`。干净分支检出 `verify_documentation.ps1 -StructureOnly`
针对这两页复验，323 份规范文档链接零错误。证据见 `stage-particle-source-links/structure.log`。纯文档，CLOC_DELTA=N/A。

### D4 RF 输运判定

有限三维 COMSOL 和 SIMION 的现用 PowerShell 调用 `python -m msplatform.applications.rf_transport_evidence`。
`analysis.rf_transport_evidence.evaluate` 使用原指标、阈值及配对 schema，应用只读显式来源并写判定，旧模块删除。
旧命令在临时有效输入上可覆盖指标，现行命令拒绝与指标或判据指向同一文件的输出。正常 PASS/FAIL 的 JSON、退出码与验证顺序保持。
阶段离仓源码测试 6 项通过，实际参数和原失败证明见 `stage-rf-transport-evidence/targeted.json`、
`agent5-rf-evidence-validation/`。两条真实 PowerShell 参数的旧新对照与输入保护共 19 个离仓子进程检查通过（26.547 s），
这些使用隔离源码。最终同代码普通双发行和商业求解仍待验收。

### D4 RF 事件校验与原输入保护

现行验证命令为 `python -m msplatform.applications.rf_event_validation`。输入合同和表格复验由
`results.rf_event_validation` 读取，原组件校验与 SIMION ION11 转换保持。六个 PowerShell 消费者已核对，
直接验证调用切至新入口，普通比较只移除未实际使用的导入。删除旧 Python 入口。
原命令可以覆盖源表，当前拒绝 state、particles、contract 的同路径、解析路径和硬链接，原字节保留。

阶段检出以 `f6d69b8d54a5669c1cb2b1bcb47884af3fc730e6` 为父。离仓实际命令和日志见
`stage-rf-event-validation/targeted.json`、`targeted.log`，16 个方法全通过（30.999 s）。
其中有 32 个历史 API/CLI 对照、真实旧 PowerShell 比较路径的冻结执行源、一致的科学状态和原入口缺席。
这些是软件和冻结执行证据，普通安装及商业原生门禁留待固定候选。

### D4 MR 历史报告输入写保护

`msplatform mr-recorded-event-report` 的合法临时夹具复现了输出覆盖日志；同一应用 API 也可覆盖声明的事件 CSV。
当前历史读者交给报告应用 manifest、实际绑定合同和所选 FLY2 路径。应用在发布前一处核对解析路径及文件身份，
覆盖原生日志、三份来源及可选 CSV，拒绝同文件并用现有原子 JSON 写入发布独立报告。
离仓 CLI 验证独立输出、四个直接同路径、`..`、硬链接、Windows 大小写别名及原文件字节；API 验证合法 CSV 及拒绝覆盖。
保留原始复现 `current-mr-recorded-input-alias-reproduction.log`，三个定向方法通过（4.096 s），含缺 completion 的原失败报告和旧入口拒绝，
见 `current-mr-recorded-input-alias.log`。普通安装两臂留待固定候选，原生求解器未启动。

### D0/D1 接手后的定向复验

- `tests.contracts.test_scientific_core_boundaries` 的原失败已复现。问题来自两个可审计的纯依赖：能力查询复用既有参考预检，OA 二段理想模型构造中性的 `FieldRegion` 与 `PiecewiseUniformField`。边界测试只允许这两条具名依赖，并验证反向及无关依赖仍拒绝。生产导入与科学参数未改。
- `tests.contracts.test_ip_mr_model` 通过 8 项（11.802 s）。公共场绑定负例已提供合法 `continuous_assembly`，因此到达所需的缺场检查。另验证旧 `state_relaunch` 和 `HandoffResult` 均在缺场之前被拒绝。
- 主 Agent 使用 `.venv/Scripts/python.exe -m unittest -v` 联跑边界组和 `tests.contracts.test_generic_dynamic_model` 时，边界 16 项、动态场 2 项通过（合并 13.539 s），另 1 项因命令误写能力测试类名产生 loader 错误。更正后 `tests.contracts.test_platform_capabilities.ComponentCapabilityViewTests.test_reference_field_tracer_particle_combination_uses_real_preflight` 通过（0.219 s）。动态场用本机 `SIMION_LUA_EXE=C:/Program Files/SIMION-2020/lua.exe`，仅验证 plain Lua 与软件合同。

五个交接时缺 Lua 的采样追踪、重命名/排序、连接消费、neutral 场和多 IP schedule 方法，配置本机 Lua 与独立 host SQLite 后串行通过（792.088 s）。原始命令、方法名与 stdout 见外部 `agent3-tracing-targeted.log`，仅为受管惰性过程与 plain Lua，不授真实求解器资格。

D0 唯一机器附件为 [architecture-migration-d0-inventory.json](architecture-migration-d0-inventory.json)，由 `tools/repository/build_architecture_inventory.py` 从当前受管及非忽略的新源码、AST 导入、执行 profile 和实际 setuptools package-data 展开生成。普通项使用经审查的领域/依赖规则分派，D0 种子另做调用链语义复核；每项含真实路径、职责、消费者、科学/运行/数据 owner、目标、处置、例外和验证。D0 不把文件枚举或静态导入检查冒充全部科学语义已验证。

成本基线只转录 C 原始记录：Repository 4904.069 s、FullScope Changed 6307.230 s、双发行 638.474 s、RF→OA→TOF native 2422.579 s，均绑定原科学代码 `34a316d37`；本轮未重跑重型集合。D0 已登记 C-F01–04 到实际修改单元，其中常量与跨组件重释在 D1 关闭，composite 在 D2、OA 旧主干在 D3；D1 的实现和定向证据在完成前不标 PASS。

### D1.1 常量、气体与三类粒子

新生产不再导出 `LEGACY_OA_TOF_ATOMIC_MASS_CONSTANT_KG`，`thomson_to_kg_per_c`也不再接受另一质量常量。OA/反射器/纵向预测以及 MR 事件、实场、exact-K、SIMION 物化均直接使用 `contracts.particle_physics` 的公共 `AMU_KG/ELEMENTARY_CHARGE_C`。科学数值由 OA 旧 `u=1.66053906892e-27 kg` 改为公共 `1.66053906660e-27 kg`；公共 `reference.json` 的版本和值未换，历史科学记录不改写。受影响理想时间、根和缓存身份须按新值重建，旧 PASS 不转移为 native 资格。

MATLAB 六条活动链只调用由上述 JSON 确定性生成、含版本/单位/来源 SHA 的 `repository_particle_physics.m`；生成器为 `tools/repository/build_physics_resources.py`。Lua 没有自有常量副本，继续使用 SIMION 原生 u/e 边界。气体和三类粒子合同未退化；参考测试保留 signed charge、电子 `m_e/q=-e`、权重和完整母群。

定向结果：公共物理/资源/参考/物种 26 tests PASS；OA 48 tests PASS；MR 86 tests PASS、14 项因本机无指定冻结证据而 skip。科学修正后的 OA 根 `315.0764409817767 V`、焦面 `47.55095540322624 mm` 及两组峰值均值按公共常量重算，原容差未放宽。未运行 MATLAB/COMSOL/SIMION native；生成资源和静态调用检查不代替这些验证。

交接后的当前 OA 回归已按公共 u 对账。通过现有 `render_campaign_authorities` 刷新活动 funnel v2 的实现身份，作者科学字段不变；Arm8 中心到达时间为 `31.17087043066573 us`，原 `1e-9 us` 容差不变。固定源及几何下用公共 u 重解接受度参考，前三阶系数残差小于 `3e-13 ns/mm^n`，同步高阶、速度灵敏度参考。旧常量的冻结数值结果严格拒绝作为当前科学缓存，原字节保留。

`.venv/Scripts/python.exe -m unittest -v` 定向运行 axial、acceptance、paper1 mapping 共 17 项（7.498 s），three-zone campaign 与旧常量复用拒绝 18 项（19.041 s），均通过。现有 `source_comparison` 仅复验原失败方法。Ruff/diff-check 通过。软件和解析证据不授予 native 能力。

### D1.2 真实能力视图与 OA 理想场

现有 `capabilities()` 直接调用真实 resolver/compiler/planner，并新增由当次验证结果生成的 `component_views` 与 `combination`。视图保留 provider、project、接口 variant、科学结构参数和 model；参考追踪新增 `trace_reference` 查询，明确 field source、tracer、species、碰撞、时变和数值选项。环境可用性、执行准备、已有验证和 native 资格仍分开；非法组合由原 validator 拒绝，没有新增手工布尔能力表或第二注册表。EI/Wehnelt build-only、双锥气场、Assembly 与独立 Component 均走相应真实 validator。

OA 新增唯一 `ideal_field.two_zone_ideal_field()`，将既有二区理论投影为公共 `PiecewiseUniformField`，并注入同一 `ScipyParticleTracer`。模型 `orthogonal_accelerator.two_zone_piecewise_uniform.v1` 明确 SI、局部 frame、静态 E/B、非重叠区间及显式区外场；没有另造积分器或删除 uniform/native 能力。公共参考电子用例另验证 `q=-e`、版本化质量和独立轨道。

实际低成本案例为 +1、100 u，100/50/0 V，4/6 mm 二区加 2 mm 漂移。公共 DOP853 穿过两个观察面并在检测面正常终止；独立匀加速/能量守恒 oracle 给答案。实测终态时间误差约 1.87e-13 s、速度误差约 3.86e-6 m/s，完整粒子 ID 和 6D 状态保留。能力组 17 tests、理想场/参考组合 27 tests 及后续电子 8 tests 均 PASS；不支持模式、来源不一致和空区域负例通过。该结果不授予 RF、任意几何、原生、碰撞、GUI/CAD 或收集率资格。详见 [TRACING](../TRACING.md)。

### D1.3 跨组件重释实际退出

通用 SIMION `HandoffResult/state_relaunch` 的新 source、plan、Store stage、来源重读、序列化和 Fly 生产体已删除；`project_handoff_source`、`prepare_plane_handoff_states` 一并退出。OA–MR 的 measured-source 状态覆盖、时钟/ID 改道、运行时资源、sidecar producer 和 measured-only 合并函数已删除；通用四角色 IOB builder 的 measured/overlay 分支也实际移除，不以 guard 代替退役。

通用 `prepare_handoff_states` 与入口的旧 `source_reference` 关键字均已删除；SIMION 源投影只接受完整原始出生。历史快照使用既有母群选择器与 `execution_particle_ids` 读取，保存的历史产品不重发。7 项旧写手专用测试退役，原独立时钟算术断言迁入时钟组。历史分析使用明示非 native 的原有小型快照数据，检查真实母群、时钟及抽取身份。

定向实际准入/协议 9 项（120.673 s）、历史分析 8 项（1.388 s）、原 pre-pulse 冷读 9 项（19.238 s）和时钟 5 项（0.146 s）通过。收敛公有参数后，实际执行协议、连续飞行/旧请求拒绝及嵌入安装探针共 6 项通过（12.892 s）；探针重读发布的历史比较并检查新签名与已删模块缺席。商业 native 和双发行安装未在此单元运行。

现行连接 profile、`assembly.assemble` 与文件作者入口均拒绝 `state_handoff`。现行作者只在既有结构 schema 上多一条新对象准入；原 recipe、resolved 及 composition plan 的版本结构保持原字节供精确冷读。`oa_two_three_geometric_v1` 使用原有 recipe v1 的独立布局功能，只撤除旧运输边，原位置、姿态、世界坐标几何逐项相等，输出仍为 plan 5 `layout_only`。原含边文件完整保存在只读夹具 `oa_two_three_geometric_v1__read_only_layout_witness.json`（SHA256 `98d670d7b3ef8e5d590a6548c8a7f38e01da1e4380b0b719c1ffcd2e1b119d7d`）。未改成联合求场，保留原 CAD 和选定几何范围。

现行连接 36、作者／历史／几何 4、OA 编译 8、通用几何 9、provider 4、独立静态场准备 11 项通过，共 72 个唯一方法。已检查原计划冷读和新作者拒绝、错误原生结构种子拒绝、两个组件的全世界几何一致。发行探针共享名称检查通过，并增加现行布局与旧边拒绝检查。商业求解和普通双发行未在本单元运行。

IP→局部 Prism 的 distance/v6 contour 新 source、GEM/FLY2、场复用生产、Store native 注册、PowerShell 调度及 `combined/build/fly` 已删除。保留历史精确冷读、孔径数学比较、recorded analysis、assembly-only replay、同一模拟的合法 checkpoint、完整原始出生分批和 `segmented_upstream` 观测/数学分区。旧请求在运行/Store 登记前拒绝，不保留别名或转发壳。

Agent 3 的最终合并回归 85/85 PASS（219.411 s），另有 tracing 19/19、RF/连续/split 13/13；安装资源 93 项可解析且已删资源明确拒绝。主 Agent 独立复验 43 项时 42 项通过，唯一缺 `MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH` 的环境错误在补隔离参数后由原用例 6.660 s PASS；IP 历史/重放 29/29 PASS。通用 builder 的 plain-Lua 正向 companion-copy 通过，两个 native opt-in 用例明确 skip。以上均为软件、plain-Lua 或 inert 证据，未启动商业求解器，不构成科学/native 资格。

门禁目录中的 6 处已删资源/测试引用同步移除，MR/RF 当前文档区分历史生产记录与现行只读能力。D0 附件加入跨语言文件名引用，注册表现实消费者包括 `design_request`、RF profile、OA 科学路径、执行编译器及 PowerShell；该修正回应独立复核，不再把注册表调用方列为空。

IP standalone 中实际从另一组件机械出口读取并重新释放的生产分支已删，覆盖公共 CLI `--injected-source`、functional/SIMION PowerShell、注入准入模块和 schema。已无活动执行调用的 `ip_exit` 写手同样删除；`results.ip_source` 接管原释放记录读取，`results.component_exit_history` 仍解码历史冻结出口。已验证的本地独立释放、同一 IP 完整及 partial 批次复用、显式旧场路径保护及连续装配保留。历史 predecessor 的注入状态若在封存记录内，仍由保护路径覆盖。

MR 的 IP 准备-only 需求提案和主动 Lua 电压查询有实际用途。其原依赖配置保留两个有效时序资源，schema 2 删去旧 producer/callable、状态 schema 及旧 API 版本；当前电压投影要求明确版本和身份。旧产物不回写，需求提案不构造新源或执行飞行。11 项集成复核通过（13.820 s），含当前 Lua 电压、当前及历史准备引用、三项选测与公开选项拒绝；IP 来源 reader 选测另 1 项通过（5.809 s）。原开发切面曾对现已退役写手验证一组 Parquet 读取，在查明无当前执行者后未交付该增强。

定向 `unittest` 原冻结来源 2、准备 10、物种 6、实际本地准备 1（12.023 s）、完整批重分析 1（1.991 s）、partial 批 2（4.295 s）、连续 IP schedule 1（10.683 s）、历史出口 reader 2（0.734 s）通过。受管恢复 5 个方法均有通过证据，其中一个 Windows live writer 首次从 stdin 启动失败，按真实 `-m unittest` 重跑通过（0.630 s）。Ruff、PowerShell 解析及 diff 检查通过。未重跑真实商业 Fly 或最终双发行；供应商 wire 及本仓 Lua 科学表的保留原因仍见 D4。

### D0/D5 盘点与物性选测去重

盘点与生成物性校验由现有 `machine_contracts` owner 各执行一次。目录保留原触发条件和 locked 模式。盘点触发可补入所需检查，但未知/删除源仍触发完整 owner fallback。

`tests.contracts.test_verify_changed` 定向组合 14 项（含 Kimi 原 9 项失败方法）82.511 s 通过，补充 frozen-input/reference/Store/native 排除及完整分片 7 项 22.704 s 通过。均为实际 PlanOnly 或选测夹具，未执行完整 Changed/Repository。独立盘点/物性/常数组共 13 项，12 项通过，1 项盘点 freshness 失败：已提交附件为 2543 tracked/1426 项，并行工作树生成 2545/1427。待在集成候选重生唯一附件并重跑 freshness。Ruff 与 diff-check 通过。

集成后通过 `.venv/Scripts/python.exe -m tools.repository.build_architecture_inventory` 重生唯一附件。范围含 2,610 个受检文件、1,464 项（804 个 Python、332 个 PowerShell/Lua/MATLAB、273 个 JSON、6 个作者 TOML），两项普通研究作者路径与真实参考配方消费边登记。`.venv/Scripts/python.exe -m unittest -v tests.contracts.test_architecture_inventory` 5 项均通过（28.545 s），随后 `--check` 确认 1,464 项当前内容。另对发行探针及内嵌子程序扫描旧模块消息，发现一条仍指已移走 SIMION HS1 的真实输入物化导入，改用适配器后缺失活动导入 0，探针共有名称检查通过（0.106 s）。这仍是安装前的静态和源码检验。

原显式 Changed JSON 在 `C:/c/Users/Liao/mass_spectrometry/artifacts/architecture-d-20261202/changed-d904-to-9a61e17df.json`，4406.356077 s，8 outer workers／16 logical CPUs，Python 3.11.0，PowerShell 7.6.10。原两独立阶段各重复了合同分片中的 5+8 个方法，原两阶段合计 wall 60.881111 s。删除 13 次重复方法与两个阶段调度；关键路径节省尚未同口径实测。交接目录另一个 14.440198 s 的空 diff 结果不计入验收。

从该 JSON 实算出 33 个选中阶段（18 PASS、6 FAIL、9 BLOCKED），另 22 个 NOT_APPLICABLE。Python 回执的 16 个实际 invocation 均结束，4,196 次方法执行对应 4,171 个唯一方法、25 次重复，含 27 项 skip、21 项 failure、18 项 error。另有 5,231 个 subtest 回执、977 个唯一键及 8 项 subtest failure，单列于父方法。外部 `audit-d-gate-outcomes.py` 和 `d0-explicit-baseline-gate-counts.json` 保留算法及结果。阶段与 Python 方法统计属于不同粒度。

CA01 原件已独立重读。交叉验证冻结点 SHA 与两件结果相同，五点×OFF/ON 共十行及十个有效支持记录。逐分量重新计算 SIMION−COMSOL，OFF 全零，最大绝对残差依次为 `0.16526093241736817 V`、`5.701606175017332`、`33.001305745218815`、`55.00354663125472 V/m`。两原 run manifest 可读，SHA 与记录吻合，COMSOL owner 保持 failed，SIMION owner 保持 success。按用户决定仅报告残差，无阈值及仪器精度资格。未重跑求解器。

DA14 确认现有 Store 准入正确。高低水位仅触发回收，提交前按物理可用容量与未写预算重新核算。原保护测试 8 项（2.155 s）通过；临时目录额外 3 个用例（0.499 s）验证无可回收缓存/GC 锁竞争仍可准入，并用控制的磁盘读数验证真实缺容量拒绝，保全 active writer、claim、pin、必要引用和历史数据。

后续 D5 显式路径核查修复 10 条旧 SIMION 资源选测输入、现有时钟 authority 路由、反射器作者资源的父阶段漏选，以及 paired mesh 指向不存在测试的问题。当前三个 IOB/drive Lua 资源真实触发 joint 几何、工作台、IP 模型消费者。paired mesh 同时选当前 Store 操作回归及集成冻结依赖。删除旧谱模块与 Candidate 之间已无调用的正向路由；保留旧入口缺席检查。目录所有显式测试依赖均存在。

原两个 composer/joint 目标方法复现失败（4.290 s）；路径更新后又发现 joint 叶路由与 reflectron 父阶段缺失，按真实依赖修复。6 个定向选择方法最终有通过证据，其中原 6 项组 5 通过、1 失败（67.686 s），更正后原 reflectron 与 joint 两项（19.974 s）通过。另 3 个 mesh 定向选测（22.116 s）通过。实际四路径 Changed PlanOnly 输出 191 个 module 义务，唯一 191，缺失 0；只表示选择范围，尚未运行这 191 个检查。仓库外 `gate-d5-readonly-census.json` 与 `gate-d5-explicit-plan.json` 保留核查现状。本单元未执行宽门禁或商业求解。

### D2 分体 STEP 准入与冷读（C-F07）

`capabilities(export_cad)`、公开导出准入和实际 STEP writer 共用同一投影。非 RF 成员名取既有规范成员 ID，RF 杆及分段标签保持原义。校验开放形状、实例/成员名、实体选择与根名碰撞，并在 Store 准入或 CAD 导入前拒绝无效请求。

命令为 `.venv/Scripts/python.exe -m unittest -v tests.contracts.test_platform_capabilities`，18 项通过（9.109 s）。另用同一 unittest 入口各运行 `tests.contracts.test_step_export` 中的分体探测器导出冷读、根名碰撞及成员标签方法，3 项通过（8.416 s）；分体纯投影 1 项通过（2.537 s），77 个成员名。真实 CAD 输出限一个下游 detector 实体，独立进程重读并检查成员路径、实体有效性和体积界。完整分体 STEP 与双发行未跑。后续 D2 继续切换旧 composite 的当前消费者。Ruff 与 diff-check 通过。

分体示例加载器直接读取包内独立 RF/OA/TOF 作者输入与显式场网格域。公共能力/STEP 夹具由三个当前组件直接装配；增加对 composite provider 不被调用的拒绝桩。capabilities、退役边界、分体模型、分体投影和单实体冷读共 24 项通过（14.384 s）。当时旧示例、注册和 plan5 producer 尚在。

STEP 与 CAD 几何投影归 `adapters/cadquery/{step,geometry}.py`。`components.cad_geometry` 留纯形状校验，公共导出与 worker 指向同一适配器。旧 `exporters.step` 已删除。SIMION 接触验证冻结真实适配器源码，保留原始科学数据、形状校验及防篡改。适配器测试定向 24 项（8.751 s），单实体导出冷读与 IP overlap 拒绝 2 项（5.732 s），选测 1 项，均通过。并行搬移曾触发一次 IP import error，完成后原方法通过。普通安装待总候选。

SolidWorks 的 COM、原生保存、模型查看进程与 MATLAB/PowerShell 资源归 `adapters/solidworks`，旧 package、worker 与活动资源路径删除。MR 数学与几何语义归组件 `cad_parts`、`cad_pose`、`cad_semantics`，交付和发布留原公开动作。工具发现、包数据、冻结源码及原进程合同均切换。首次 94 项有一方法的五个子断言及另一 mock method 失败（162.394 s）；两处过期路径修正后的 7 个原相关测试通过（93.603 s）。真实源码保护验证 5 项文件、原字节复制校验和临时篡改拒绝；证据见外部 `solidworks-adapter-evidence.json`。零商业 GUI/COM 启动，普通安装及 MATLAB/COMSOL CAD 联跑待测。

COMSOL LiveLink 资源和 launcher 已从旧 backend 路径迁至 `adapters/comsol`，包括 114 个 MATLAB 文件、5 个 PowerShell 文件及 resolver。实际启动器、执行冻结位置、打包和门禁一起切换。RF 封存读取先验证 inventory，再按其唯一声明的历史或当前路径定位，拒绝混装、篡改和缺件。原 artifact 布局与字节保留。

定向 12 项（46.911 s）及 RF 读回 3 项（12.252 s，其中实际 reader 覆盖十种输入）通过。另 4 项 MATLAB 软件 PASS（2.952 s），验证迁移后的三类 RF 终态测试入口。外部 `comsol-resource-move-baseline.json` 记录原位置、SHA 和移动验证。历史读回/原生动作由惰性或 stub 验证，未运行 COMSOL 求解器。29 个其余 Python 模块及实际物理 owner 继续单独核对。

四项实际 PlanOnly 选测通过。全域边界复核发现 RF stationary 的新 resolver 依赖未登记，补具名依赖后原扫描通过（9.946 s）。`verify_documentation.ps1 -StructureOnly` 首次检出一处旧联合理论文件链接，修正后 323 个当前链接文件、0 错误。

编译器、prepared model、native plan、探测器、场工作台及 Store worker 定向八模块，合计 58 项通过（223.586 s）。carrier identity binder 接受 plan6 分体装配，绑定物理语义不变，原旧 plan5 拒绝。RF 分体 scalar-world 实际执行仍由公共预检拒绝。carrier/refinement 17 项（27.049 s）、身份边界 1 项（2.418 s）及追踪 5 项（8.657 s）通过。旧 plan5 比较使用两次捕获一致的只读 fixture，规范数据 SHA `9eb2ae1c3dc0d8f9a559f125b0a55aab3a662fe6fc037d30d63feaeb6a04ff77`，读取时不生产 plan5。

已删除旧 composite 作者 JSON、provider、registration 和 installed compiler/prepared-model 的 plan5 生产分支。当前几何、装配、能力及追踪 fixture 切至独立组件，COMSOL 投影保留 77 个 member，新电极合同按 OA25、TOF18、RF8 各自归属。旧模型 hash `53243d68d7a5bb6f07564707903c063ca38b5e48d7bb5de57fc5a07403d947c1` 由只读 fixture 验证。原项目留有真实联合科学函数、配置和历史接口验证，另有旧 `geometry.compile_frontend_geometry` 供既有旧 workflow 测试，后者待单独处理。

复验公共/capabilities/退役 49 项通过（19.139 s），prepared/current split 22 项通过（13.570 s），边界+退役 20 项通过（10.221 s）。旧宽组 27（433.501 s）失败证据保留：部分 full 100 样本假设转换遗漏、两例缺 host DB；正确样本数以及独立 host SQLite 下复跑追踪 alias 与原 COMSOL 两个恢复方法均通过（150.808 s），未启动 COMSOL 或 SIMION 商业求解器。普通发行尚待。

paired static-field 当前只编译已验证的局部 OA GEM，使用原开口栅格化、理想网格和电极映射，移除整机旧编译调用及无关 PA 描述。canonical split compiler 共用纯 GEM 域操作。原局部 GEM 4248B 与冻结 SHA `6a7aaf100dacf3008458824d3afc9955b73063bdd419bbb8de9bab961963d920` 完全相同，COMSOL 边值问题整个文档相等。旧 plan3/5 父输入仍经精确来源验证。paired 预检 21 项（16.430 s）和 split/Store 惰性整合 7 项（218.560 s）通过。该证据未启动商业求解器；paired 作者接口仍引用历史父输入，不能推及全部新分体作者。

联合 OA–反射器理想匹配归 `assembly/models/oa_tof/accelerator_reflectron.py`，独立反射器归 `components/single_reflection_tof/reflectron_theory.py`。旧两模块无转发。二区 `AcceleratorState` 与三区显式导数各有合同；冻结 worker 切换到真实数学依赖，活动 funnel 权威按同工具刷新身份，历史 witness 不改。曾只导入模块的预检命令现运行真实数学。76 项定向通过；实际合同生成 101 个样本。零商业调用。仍有其他联合科学消费者在原项目包，继续按实际依赖迁移。

旧 Program/IOB 回归用五份具名记录共用一份验证 fixture，加载器仅验证 SHA 并返回记录。真实 callback、渲染、IOB 及失败保护断言仍执行。原 60 项中 2 项还在调用旧 fine 域编译，切换已记录输入后全 60 PASS（22.417 s）。记录新增 435849B，payload SHA `ca8861f2f1ab29264b676bad1325357025810e98d08e96de3b5e038280dbc132`；D2 留待清理旧 geometry、zero-gap 和 field 编译测试调用。

随后迁移 field 和 zero-gap 两条测试链。17 个 field 方法以已记录的 22 个私有几何案例运行实际 field/sample 运算（1.978 s 全通过），记录域顺序、稀疏共享对象和 SHA。6 个 zero-gap 方法改走实际组件面、接触判断和当前 RF 映射（2.174 s 全通过）；新增共面精度断言按现有几何 12 位小数精度复验。两组均无商业工具。旧私有 geometry 生产体仍有最后一组测试消费者。

### D2 COMSOL Python 入口和 RF 提取归属

21 个 COMSOL Python 技术模块及 7 个原有技术操作集中至 `adapters/comsol`，真实装配、场导出、粒子观测、EI、Wehnelt、历史 detector 与 RF 调用随之切换。原 Python 模块没有转发。电势样本到 SIMION PA、MR 场绑定和配对 BVP 仍各有尚待收敛的混合依赖，具名列在边界合同中。冻结的 `comsol/` 产物角色不改。paired saved-model 只读验证补齐历史工程、旧 backend MATLAB 与现 adapter 三个封存布局，必须恰有一个清单绑定的完整位置，混合、缺失及篡改均拒绝。

运行 `.venv/Scripts/python.exe -m unittest` 的接续用例，27 项（3.918 s）、历史和资源 12 项（14.928 s）、CLI 原错误的 3 个方法（16.525 s）、受管模型/物理 BVP/RF 共 13 项（73.104 s）通过。原 40 项一轮（44.738 s）记录 7 个错误观察，分属 CLI 的漏改导入和旧冻结夹具的本机复制路径；两组受影响方法已按上述范围复验。四项 `test_verify_changed.ChangedGateContractTests` 实际选测通过（66.526 s），包括静态求场、源模型、配对脉冲、RF 选测。在隔离暂存树 `2a8f9c93a601494a87283c83ee0d068a4f3cb3e2` 执行 `python -m unittest tests.contracts.test_scientific_core_boundaries -q`，16 项通过（15.019 s）。Ruff、6 个 PowerShell 脚本语法、diff 检查通过。逐命令、重复和失败明细在仓库外 `comsol-python-adapter-evidence.json`。安装探针现要求新模块均由发行包加载，旧入口均缺失；双发行尚未执行。

RF 科学提取投影归 `components/rf_multipole/finite_extraction.py`，与 `1e8a785b1` 源码字节相同。正常、保存解两条真实 PowerShell 调用和冻结的 projector 来源切换，native 数据集标签和源键未变。4 个纯合同通过，`test_comsol_analysis_recovery` 的唯一惰性冷读方法通过（21.613 s），真实冻结模块缺失拒绝从宿主补齐。该单元没有运行 COMSOL/SIMION 商业求解。

### D2 SIMION 原生资源入口

唯一资源解析器为 `adapters/simion/resources.py`。157 个已登记资源移入同一技术包，150 个与原文件字节相同，7 个文本因当前自引用路径更新而变化。setuptools 资源、20 个受控 IOB/PA 文件的忽略例外和卫生 SHA、冻结选择、当前 CLI/PowerShell 及真实消费者同步。原 resolver 和资源树无转发。RF 历史精确来源匹配识别旧 transport 路径；不重写既有 receipt。native 请求现在将应用代码及技术资源一并纳入实现身份，技术资源缺失在启动前拒绝。

源测试以本机 Lua 运行 7 项（2.201 s），另 1 项选择器更正后单项通过（0.020 s），种子及 plan 2 项（1.345 s），OA 输入 3 项（0.067 s），实现身份的源变化和缺资源拒绝 1 项（0.018 s）。24 个 PowerShell 文件语法和 257 个 Python 文件 Ruff 通过。工作台、scalar adapter、detector 三项真实选测通过（27.369 s）。隔离暂存快照载入 93 个具名 native 资源、10 个 seed 描述。暂存入口首次漏选公共物性 JSON，并发现 Git 忽略了单实例 PA 占位文件；已补快照范围和精确 Git 例外。全域边界复核通过 16 项（9.164 s），包含禁止从 resolver 扩张访问可执行兄弟模块。资源字节与精确作用范围见仓库外 `simion-resource-phaseA-byte-result.json` 和 `simion-resource-phaseA-owned-paths.json`。此处是源码、资源及 Lua 合同；普通双发行和商业 Fly 另待同码验收。

### D2 原生编解码、GEM 及导体内部分类

SIMION 技术模块 `native_io`、`workbench_seed`、`lua_serialization`、`native_surface_state`、`standalone_pa_composition`、`ion_table`、`gem_primitives`、`gem_domain`、`rf_electrode_mapping`、`tof_electrode_mapping` 现由同一技术适配器实际使用，无旧转发。9 个模块保持字节，`gem_domain` 只变同包导入。当前编译、候选冻结代码、独立 IP 功能、PA、IOB 及 detector 消费更新；原装配物理策略仍归其原领域。定向 PA、Lua、argv、种子 33 项（2.980 s），ION/census 2 项（0.070 s），GEM、电极和几何 14 项（2.481 s），更正测试选择器后实际 Lua 非等距 IOB 1 项（1.508 s），均通过。B/C 文件与字节对账见仓库外 `simion-python-B-owned-paths.json`、`simion-python-C-owned-paths.json`、`simion-python-C-byte-result.json`。

COMSOL 表面支持的唯一纯导体内点判据归 `assembly.scalar_interiors`，PA 填充归 `adapters.simion.scalar_fill`。原混合 `backends/comsol/assembly_scalar_fill.py` 删除。COMSOL 保留样本和结果发布；当前有序源码身份冻结分类、填充、形状/变换、PA codec 和 collision overlay 共六个来源。正负例覆盖真实 PA bits、边界/薄片、重叠、异电压冲突、晚失败与私有临时输出。39 项通过（9.756 s）；首次套件遇到并行移动期间的导入缺件，稳定后已复验。旧源码身份保持留存，新 prepared support 以当前有序源码身份区分。普通安装探针新增两个当前来源独立缺失拒绝；实际双发行尚未运行。

工作台与 scalar support 选测 2 项（14.708 s）、GEM 选测两项（6.030 s）通过。边界暂存扫描发现导体类的精确依赖声明缺失，另外 15 项已通过；补具名类依赖后原扫描在隔离暂存树 `9ef4a3ac516e959bc8b8f352ce441423f34af4e8` 通过（9.138 s）。Ruff、diff 检查通过，未运行商业 solver。SIMION 其他混合规划、追踪及恢复模块继续按实际依赖拆分。

### D2 退役旧整机几何生成

已删除 `backends/simion/geometry.py` 中的旧 `compile_frontend_geometry`、仅属旧生成分支的导入和控制逻辑。IP、MR、RF–OA 及 native plan 四调用改用已有 `gem_domain` 数学投影。现用三 RF、分体 RF/OA/TOF、TOF 下游探测面、GEM 端盖和细域限界内核仍有实际调用。当前分体细域生产仍明确 unsupported，原场验证保留在只读输入上的实际数值检查。AST 核对无旧生成函数定义、导入、调用。

`legacy_field_geometry.json` 现含 22 个共享历史场案例和 5 个封存 audit plan，760065 B，payload SHA `9f80d562d38c6e91aba6171e416d862ab528ebf077eda118fe59550273d74d37`。读取部分无生成逻辑。定向 geometry/fields/audit/pulse/zero-gap 48 项通过（17.348 s），增补当前 downstream 面单项通过（0.009 s）。IP/MR 两个原编译方法通过；RF–OA 旧 fixture 首次仍把分体三实例解包为两实例，改用当前两件 RF–OA 输入后原三方法通过（2.997 s）。两种历史检验 fixture 的真实 PlanOnly 均只各选 field 与 audit 方法所在模块一次，无商业资源调用。旧 25 个私有几何测试的已退役便利入口撤出门禁，当前计算、Lua 验证及前述 60 个 Program/IOB 回归保留。

### D2 原生完成观测与 MR 候选电压来源

SIMION Fly 完成观测移至 `adapters.simion.native_completion`，算法原字节保持。更新真实 PowerShell 内嵌读取、合规发布、冻结来源及离仓探针，不再从通用 backend 地址进入。进程事实、Store 和保留控制仍由原执行 owner 负责。14 个解析、事实/回执、真实回调及惰性 Store 成败方法通过（3.973 s）；76 个 Python Ruff、22 个 PowerShell 解析通过。边界与当前资源选测共 17 项（14.420 s）通过。旧封存文件不改。

MR 完整候选电压计算由 `components.multi_reflection_tof.candidate_voltage` 拥有，manifest 所选小型来源由 `results.mr_reference.derive_candidate_authority` 查验。`io.manifest_records` 复用原成功封存且唯一的记录选择，在原来只校验存在和大小的位置维持原检查，避免新读或重哈希大体积 MPH。原完整绑定的祖先记录、缓存范围和执行保护保留；原 `backends.comsol.candidate_authority` 删除。COMSOL corridor、SIMION provider 和三个真实 PowerShell 调用使用同一来源。当前 native 入口冻结计算、来源及共享 seal helper 的三份源码。旧相关定向组最初暴露 patch 和代理导入仍指旧址，修正后 47 个唯一测试结果含 42 PASS、5 个缺外部历史夹具的 SKIP。另 MR 来源真实定向选测通过（2.548 s），新旧普通安装探针待最终执行。未启动商业求解。

### D2 / D3 CAD 独立计算与原导出根退出

`calculate(CadExportRequest(...), context=..., artifact_store=...)` 与 `calculate(CadInspectionRequest(...))` 分别发布 STEP 与独立冷读已有引用。能力查询、导出使用同一分体装配投影；导出 worker 归 `applications.cad_execution`，真实 CadQuery 读取与写入仍归其技术适配器。MR CAD 的实际 PowerShell 调用选择 `compute.mr_cad_delivery`，封存交付校验/发布归 `results.mr_cad_delivery`，冻结并保护两个执行源码及原 SolidWorks/物理来源。五个迁移函数体保持原文。整个已安装 `exporters` 根、旧 STEP 和 MR 别名删除。安装探针要求实际计算、worker 和交付模块来自发行路径，并拒绝旧根。

定向 CAD/STEP 28 项首轮 27 通过、1 错误（40.892 s）。旧夹具曾把断开的第二个 IP 当作合法装配；改为真实连接装配的两次整体平移，并保留断开拒绝后，原科学检查通过（2.714 s）。实际软件回归包括单实体 CadQuery 冷读、开放/实体探针、冻结原输入和管理边界；无需启动 SolidWorks。两个旧根缺席及 SDK 阻断子进程通过（0.426 s）。MR 交付 51 项通过（137.473 s），含旧包逐字节保全、篡改拒绝和 9 个实际惰性 PowerShell 来源子情形。两份真实选测覆盖对应运行/发布与安装（8.044 s 外层）。隔离暂存树 `9a3700620931746211120c8d8fc2b9896d9e472c` 的边界 16 项通过（18.350 s）。普通双发行、商业 SolidWorks GUI 未验。

OA 原 saved-MPH 到 SolidWorks 交付，仍使用原 saved model、原实体清单、SW2022 版本/计数/保存复核和既有 owner。`adapters.solidworks.saved_comsol_model.export_saved_model` 接收明确文件记录与受管执行 callback，实际生成 MATLAB task。共享 SolidWorks exporter 唯一持有 native 输出及完成检查，旧 Python `candidate_cad_stage.py`、`run_candidate_cad_sync.m` 及三个重复 COMSOL CAD 资源删除。原 sealed closure 的旧来源 ID 只留在精确历史读取条件；当前冻结实际 CAD 导出、转接与清单资源。此能力独立于 Assembly→STEP 数学/文件合同。

9 个定向软件方法通过，含新 adapter 3 项（31.714 s）、真实任务/工作目录别名、原 source role 与桥接，均使用惰性提交或精确历史读取。主 Agent 的真实门禁路由及发行探针共享名称 2 项（1.782 s）、隔离暂存树边界 1 项（12.818 s）通过。两次实际 Store 复用定向均保留为失败：49.559 s 时来源保护检出同期修改 `run_candidate_workflow.py`，129.979 s 时阶段快照仍引用 PA response 旧路径。集成后在固定 `edb108079` 的外部 worktree 执行原方法 `test_orchestration_only_change_reuses_all_stages_but_generator_change_rejects`，1 项通过（276.710 s），原再执行/拒绝语义均有证据。命令使用 `.venv/Scripts/python.exe -B -m unittest discover -s tests/components/single_reflection_oa_tof_mass_analyzer/analysis -p test_candidate_workflow.py -k test_orchestration_only_change_reuses_all_stages_but_generator_change_rejects -v`，设置该 worktree 的 `PYTHONPATH` 与独立 host SQLite。日志为外部 `edb108079-cad-store-reuse.log`。未开启商业 LiveLink/SolidWorks GUI，OA 总控仍有活动生产。

### D2 IP–MR 标量基与历史匹配

连续装配的 IP–MR 标量基和有序电压投影归 `assembly.ip_mr_scalar_basis`，原 COMSOL 请求验证和原生投影入口归 `adapters.comsol.ip_mr_scalar_basis`。真实 SIMION 标量绑定使用同一结果，电压时序、单位响应顺序和科学数值维持原定义。组装暂时使用具名的现有连续模型和 IP 端口解析，通用层禁止其他技术反向依赖。原 `backends.comsol.ip_mr_scalar_basis` 路径已退出。10 项原软件方法通过（100.914 s），另 1 项实模型纯投影通过（11.637 s），均未启动商业求解。

旧 IP–MR 匹配写手、活动作者模板和专用 schema 删除。原测量能量比较继续实际读取旧字节见证，当前原生出生和连续路径维持，历史选择不获得新源授权。定向历史身份、能量比较和门禁路由 9 项通过（2.187 s）；已退役写手独有的测试不再进入门禁。共享历史冷读和当前路径后续继续整合；离仓测试待最终候选。

配对静电准备属于原配对计算接线，已移出 `backends.comsol.paired_static_field`。COMSOL/SIMION 共用的局部 OA 电极、电压、BVP 和采样点判据归 `assembly.models.oa_tof.paired_static_field`。MR sheet 物理投影、电压及 operator 适用性判据归 `assembly.models.mr_static_field`，工作点控制和原 binding decoder 消费相同函数；原 SIMION launcher 对该来源实际冻结。12 个迁移物理函数 AST 等价，网格 pitch helper 改用具名调用。原 `static_field_binding.py` 仍处理封存/缓存 lineage、跨原生解码、递归响应和 Lua 序列化，尚待继续拆分。

定向配对准备、物理、保存模型与静态绑定 34 项通过（16.587 s），另 4 项 MR 运行布局/PA 物化（1.736 s）。三个现有受管惰性方法通过（218.804 s），覆盖新执行、已有完成采样复用和已失败 prepared-model 的后续提交，保存来源和原失败字节保持。选测指向真实模块，发行探针验证旧模块不可导入并预计重算相同 plan；探针共享名称检查通过。本单元未运行普通双发行或商用求解器。

三个 SIMION Refine 策略身份/参数函数移至 `adapters.simion.refine_numerics`，原函数 AST 等价。现有静态 binding 仍负责读取封存合同，计划与原生启动统一注入该技术规则。真实 native field provider 冻结该精确源码；原技术策略符号从 COMSOL 混合入口移除。首轮小验收 6 PASS、1 ERROR 来自夹具误用仅许白名单的资源查找器，改用该已打包 launcher 的实际读取后 7 项通过（1.133 s）。原 Candidate chain 的 stopping 预检 1 项（0.986 s）、发行探针共享名称检查（0.127 s）均通过。兼容保留已封存数值身份；商业求解和双发行仍待验。

静态场封存的 COMSOL Study、网格、求解及普通/参数化/已保存输入解码移至 `adapters.comsol.static_field_source`。对原文件记录的认证由原 `_record` 作为明确 callback 提供，保全每次加载的 cache、retired ancestry 与大 MPH 的既有大小检查。通过准入的数据由 `assembly.models.mr_static_field.scalar_binding_problem_from_admitted_sources` 作原离散/物理族判定。真实 MR 工作点、原 binding reader 和两个 native 冻结来源同时更新。保留混合 reader 的递归 operator/response/overlay 与封存 lineage，继续拆分其余角色。

SIMION `pa_identity`、`scalar_pa_payload`、`standalone_pa_response_set` 和 `standalone_pa_family_cli` 四个原 backend 路径退出；PA 碰撞头与 NOTREFINABLE 码归 `adapters.simion.collision_pa`，placement 判据留原科学调用。两份主体逐字保持、其余技术函数 AST 保持。真实 PowerShell 模块调用、COMSOL scalar 源记录、MR 固定现场及现行释放工作台用新路径。安装探针检测当前技术源和旧模块缺席。

COMSOL 来源及响应、纯族投影和 per-load 记录范围最终 29 项通过。首次 source 测试 22 通过、2 项因旧候选/走廊嵌入导入未通过，更正后原 24 项通过（1.187 s），补充纯数学和来源 5 项也有通过证据。PA 定向 37 项（6.883 s）、实际冻结 package 无源码 fallback 和头校验 5 项（39.269 s）通过。门禁模块与发行探针名称 2 项通过（1.915 s）。隔离 AST 首次发现现行 OA-focus MR 历史回执的三条具名访问，登记该真实只读边后原检查通过（13.047 s）。本单元没有商业求解或双发行安装。

### D2 SIMION 原生阶段调用与资源物化

HS1 Lua 适配、RF 完成判定、运行包物化、GEM 几何执行和场 worker 均在 `adapters.simion` 唯一入口。原五个 backend 模块删除，三个实现体逐字保持，另外两个只变更真实导入路径。IP 准备、RF 正式批完成、记录重分析、两份 PowerShell launcher 和真实 Python 子进程跟随同一入口。场/几何仍调用原有编译数据、审计和计划校验，混合编译职责尚待收敛。

22 个定向解析/平台方法通过（7.845 s）。`StoreFieldWorkerTests.test_miss_hit_missing_member_rebuilds_and_releases` 实际运行 `-I -B -X utf8 -m msplatform.adapters.simion.field_worker`，在独立数据库上覆盖六种缓存/缺件/原字节失效情形，共 12 个惰性原生动作，方法通过（141.545 s）。对应命令与过程事实见仓库外 `simion-stage-adapters-worker-context.json`。初次暂存隔离边界暴露真实 IP HS1 导入，约束到唯一调用后隔离边界 16 项通过（15.383 s）。四条当前 worker 路由与安装探针编译通过；探针约束新模块为发行路径且旧路径缺席，普通双发行及真实 SIMION 未执行。

SIMION 未求解模型的原生文件物化由 `adapters.simion.model_execution` 执行。唯一 IP 联合时序零仪器纪元规则由 `components.ion_processor.timing.require_zero_schedule_epoch` 判定，原独立 IP 任意纪元数学保持。原 backend 模块删除，四个主执行/保护函数 AST 等价，准备函数仅改委托导入名。公共 model owner、真实场/追踪、第三阶段分体物化和原 Store 仍共用原运输/源保护与记录版本。

模型执行、真实 Store 保护及 plain Lua 共 13 项通过（24.864 s）；四种独立解释器导入顺序通过（4.120 s）。主 Agent 的两组当前接线、门禁选测及探针导入 4 项通过（5.906 s），隔离暂存树边界 16 项通过（13.965 s）。对应证据见外部 `simion-model-transport-*.json` 和 `simion-model-transport-focused.log`。商业 native 与最终发行仍待验。

### D2 / D4 公共探测器归档角色

原生 COMSOL 轨迹的公开探测器归档由当前追踪 writer 生成 schema 2，仅以 `particle_tracer` 表示技术角色。`results.public_detector_contract` 先认证发布的文件清单，再按精确版本读取；旧 schema 1 的 `backend` 只从封存证据读取，两个版本的混用和未知版本拒绝。plan、原生事实以及历史清单均保留原字节。

归档、版本拒绝和从实际 Store 回收原生缓存后重分析共 6 项通过（4.818 s）。嵌入发行探针的当前归档、Store 冷读和已发布角色检查已在源码环境执行，结果 `2 comsol`；发行探针共享导入测试通过（0.120 s）。本单元尚无普通双发行或新商业重飞，其他产品中的通用 `backend` 字段继续按实际技术角色逐个核对。

三个当前 trajectory owner（COMSOL、SIMION 及双锥 Fly）发布 `trajectory_result` 版本 2，仅以 `particle_tracer` 标记追踪技术。`results.trajectory_product` 按通用读取器认证的版本选角色。旧版本 1 有原 `backend` 标记时按原文冷读，无标记历史只供通用资料读取；混用、缺标、未知版本拒绝授予技术角色。已打开对象的角色复验只查原 manifest 和终态日志状态，实际数据读取各自核验所用成员，角色检查不重哈希大 payload。其他产物版本与既有 wire 不变。

四组 53 个唯一软件方法通过（32 项 6.516 s、15 项 7.267 s、2 项 0.927 s、4 项 32.807 s），含当前 SIMION/双锥动作、原/新跨版本比较、真实 Store 保护及停止恢复；COMSOL 私有整个原生动作未跑，覆盖其软件观测与合同。主 Agent 实际执行嵌入发行探针对同一已发表数据的旧／新版本冷读、交叉比较及当前分析，连共享名称检查共 2 项（1.313 s）通过，仍属源码环境。

### D2 RF 终态观测字段（C-F08）

RF COMSOL 原生提取器的自有字段改为 `finite_samples_ceased`，表示已观察到有限状态后样本停止。既有未知原生损失原因、完整终态和接受统计逻辑不变。新 GUI MAT 快照标记 schema 2；只读诊断在加载旧无版本快照后精确转换旧字段，拒绝旧名标为新版本或未知版本。历史文件不回写。下文 C 关于此字段为第三方固定名称的判断在此更正。

MATLAB MCP `runtests` 的首次三类（70 个发现结果）因三处测试使用迁移前的目录，在 setup 失败且未进入科学断言。将夹具指向真实仓库 COMSOL MATLAB 资源后，从同三个测试类定向选择终态原因、导出、末样本和 GUI 快照合同共 12 项，12 PASS（11.423 s），含旧 MAT 冷读前后字节一致、诊断等价和两项版本拒绝。COMSOL 求解器未启动；该证据为 MATLAB 与 stub。

### D3 直接计算的首批真实调用

`msplatform.compute.api.calculate` 接受现场使用的独立 OA 设计、OA transport 产品验收、解析场追踪。参考 CLI 的 TOML 路径通过一次读取后的同一快照提交，直接 Python 调用可提供 SI 声明而无需文件或装配，由同一 FieldProvider、DOP853、Store 和冷读路径发布。旧 `workflows/reference_tracing.py` 已删除。无作者文件时 provenance 留 null，不生成虚构 TOML。原 native 入口及共同历史重读仍在迁移范围。

原生 schema 2 直接科学请求由 `compute.native_trace.NativeTraceRequest` 持有，旧 `workflows.native_tracing` 的请求类型导出退出。公共 CLI 和两个真实 Store 追踪测试改用同一 `calculate` 提交，原 native 生命周期和资源/科学身份保持。已解析快照可独立提交，实际作者字节只在适配器曾读取时归档，无作者时 SHA 为空。定向 3 项（2.895 s）通过，含移走原作者及资源文件后的现场快照、实际 Store 失败收尾和错误类型拒绝。隔离暂存树依赖检查通过（13.016 s）。发行探针检查新类型和旧导出缺席，普通安装及待定真实原生范围另验。

OA 设计直接编译已有组件依赖，现存 Candidate 授权消费者与 radial 编译调整到对应入口，旧独立 `compile_candidate_design.py` 模块及命令已删除。已有设计结果可直接进入静态输入生成器；失败与重试保持原产品。原二区与分体三区之间的科学差异仍需独立处理。OA finite-transport 由组件唯一校验完整群体、Q8、来源身份和接受量，原 Candidate 的两个调用统一。SIMION 准入复用身份同步，COMSOL/CAD 身份不变。Candidate 总控及三个原生阶段仍活。

OA N100 传输的专用 `run_n100_transport.ps1` 已删除。当前接线直接调用同一个受保护 `run_candidate_flight.ps1`，保持 N100/Q8 参数、工作目录别名、运行清单与受管完成回执；冻结子进程用 `calculate(SimionDetectorAnalysisRequest(...))` 执行原探测器统计。技术解码唯一归 `adapters.simion.detector_census`，实现 4721 B 逐字保持；独立分析与 radial、历史场诊断同步切换。原输出 CSV 与数值字典实测相等，新 JSON 的序列化空白可不同。已封存回执不改写。

配对静电由 `calculate(PairedStaticFieldRequest(...), ...)` 和 `msplatform paired-static-field` 提交同一个边值问题与显式 COMSOL 来源。保留 fresh、已保存解、已完成采样和受保护的 failed prepared 四种原能力。现行请求只改变明确选择的来源，失配直接拒绝。旧公开 `run_paired_static_comparison` 实际移除，原 action/Store 及终态恢复继续位于既有 owner，新增执行所用 caller 源码冻结。

定向准入/真 action 5 项（7.116 s）、原来源保护及终态恢复 8 项（15.498 s）通过。受管已完成采样复用用例通过（47.911 s）：只启动 SIMION 惰性操作和分析，归档直接 caller 源码，来源 asset 保护保持。离仓目录发出的现行 CLI 的三项拒绝通过，非法请求未创建 Store；此为源码环境。发行探针共享导入及隔离暂存树依赖扫描（15.428 s）通过，最终双发行及真实商业计算未在此单元执行。

两轮共 36 个唯一软件方法通过，含原生 action 在不可信运行包时拒绝、真实冻结分析及缺／重／混合／篡改来源拒绝、径向复用。主 Agent 的三来源 PlanOnly 与发行探针共享导入两项通过（9.878 s）。隔离 AST 首轮识别前一配对单元对 MR 明示 P/S 分组常量的两条实际边，约束到该具名科学 owner 后原方法通过（8.138 s）。发行探针使用旧记录逐字验证原 CSV，同时检查现行公开请求与旧脚本/模块缺席。商业 Fly、最终成套安装未验；完整 OA 总控及原 saved-MPH 到 SolidWorks 原生交付仍在迁移范围。

定向命令 `.venv/Scripts/python.exe -m unittest -v tests.contracts.test_reference_workflow tests.contracts.test_reference_species tests.contracts.test_public_recipe_entry` 14 项通过（12.214 s），含可独立求解的轨道、作者字节、直接输入冻结后改外部对象、缓存重用和三类粒子。OA Candidate 设计与接受度两测试模块 28 项通过（4.254 s）；原定向接受度 10 项通过，含冻结源篡改及惰性整合发布（其中两项 89.283 s），部分方法与 28 项重复。普通双发行、真实 native 和全部 D3 工作未完成。

OA 静态 SIMION 输入使用 `SimionInputsRequest` 的显式 resolved design、seed 和输出目录。旧 `prepare_candidate_consumers.py` 与 CLI 删除；原有冻结子进程、radial 及机器路由改用同一 app，SIMION adapter 渲染 wire，组件负责覆盖约束。31 个定向测试通过，覆盖不同设计逐字节相同的 Lua/Fly2、冻结源及 seed、拒绝无效输入和旧入口缺席。MPH→SolidWorks 的既有交付合同仍单独验证。

两个普通 TOML 研究分别比较电场和注入条件，复用同一基础作者与 `calculate_many`。`compute.inputs` 先读取并冻结全批，`compute.sampling` 按 product、zip 或显式 pairs 展开。每次 Run 保存基础与参数作者 SHA、模式及顺序，科学身份独立于研究组织。以 `.venv/Scripts/python.exe -m msplatform run-batch <参数文件> --artifact-root <临时目录>` 从仓库外对两题各跑两次真实参考计算，4 个 Run 均 succeeded。电场题检测计数 1/1，注入题 0/0，均使用现有 Store。此为开发安装源码运行，普通发行待测。

独立场请求与追踪内部生成共用场实现和资产 key。若追踪显式引用已有场，当前验证资产 ID、内容、frame 与实现，持 claim 全程；不存在或不兼容则在 begin_run 前拒绝。上游独立发布可跨 B 失败、重试及合格缓存回收保留。测试覆盖两条来源同身份/复用、错误引用防回退、失败保护。参考项目与 OA 解析场既有回归 11 PASS（1.668 s）。代码抽取改变实现源码 SHA，旧版本计算缓存会按原身份机制重建；物理输入无变化。

研究展开、独立场/下游、参考完整发布与实际选测在同一次定向复验中 16 PASS（13.439 s）。

原生 schema2 现可冻结为 `NativeTraceRequest` 直接经 `calculate` 进入同一 native 执行 owner。外部 TOML 适配仍只读取一次并保留原始 bytes。直接输入没有 author 文件，SHA 为 null；完整资源快照、来源校验和原失败发布保持。定向 4 项通过（3.044 s），覆盖删除外部作者/JSON后相同原生合同、惰性子步失败收尾和来源篡改；另验证 discovery/intervention/mass-scan 三项 planner（4.272 s）。正式 native 待验，`workflows/native_tracing.py` 中现有总编排与内层 schema2 字段仍待继续拆。

MR 理想 L1 模型归 `components/multi_reflection_tof/mirror_l1.py`，算法 23536B 原样移动（SHA `4f7ac0e5f4a5cb30a41f241779ae814ba97a06fd7ea248b71b6b326d9fc794c3`）。旧工作流模块删除，exact-K、硬件候选、五个冻结源消费者改接同一科学模块。16 个数值、来源和 exact-K 合同（16.299 s），4 个 runner 接线（0.003 s）通过。此切面未改 pending、锚点、Jacobian 或预算；工作点迭代策略仍有待解耦。

候选步的纯接受决策另归 MR `workpoint_controller_state.assess_candidate_prediction`。现有工作流验证来源后投影残差并调用该函数，保持改善门槛、拓扑例外、恢复首步判定和 S 阶段限制。原 checkpoint、已耗预算、锚点、Jacobian 和子步骤登记不变。46 项定向通过，涵盖恢复、拒绝及来源/身份反例；未运行 native。preclosure 和剩余决策编排仍在工作流。

MR staged 模型预测也归现有组件 controller。应用层继续核对已执行结果、重放身份、实际事件、已编译边界及原冻结政策，组件用实际执行的半步或阻尼电压分别评估 P、联合 P/S 和局部 S 的 Jacobian 与可信度。原 pending、锚点、已耗预算及状态编码没有更改。独立 P 测试使用 5000/−4000 V 且无 S profile，确认本切面沿用原边界。定向 42 个唯一方法通过，组件 36 项（6.578 s）、实际半步/边界 3 项（0.006 s）、真实 PowerShell pending 重放与身份负例 3 项（23.655 s）。保留一次成功子步仅消耗一次、失败与损坏拒绝的原业务断言。未启动 solver。

双锥轴对称气场的新公共入口为 `calculate(GasFlowRequest(...), context=..., artifact_store=...)` 和已安装 `msplatform gas-flow`。五份输入由组件唯一 resolver 校验，能力查询和技术求解共用。原发布引用、显式旧 solved model 重导出及完整冻结 profile 仍可读取；旧 COMSOL 模块 CLI 已删。计算仍使用同一高马赫数 approximation、原有压力 continuation 和 Store，工具许可未运行。三个气场/工程模块中 20 个方法通过（104.370 s），同命令另有 1 个 loader 错误，已用正确 compiler 方法复验（0.052 s）。独立准入 12 项（12.231 s）、最终 CLI 3 项（1.054 s）通过，含 实际 owner 惰性发布、失败导出的可信源和重导出；逐项记录见仓库外 `gas-flow-d3-evidence.json`。新 CLI 与 API 使用同一计算，未引入另一个 runner。

OA COMSOL detector 的冻结子进程改调 `calculate(DetectorAnalysisRequest(...))`，旧 `comsol_detector_events.py` 和它的 CLI 删除。单文件文件/图形接线归 `compute.oa_peak_analysis`，分析定义和结果读写、候选父 Store 各沿用真实 owner。历史精确源与当前两文件/共享调用源分开校验，混用、缺件及重复拒绝；历史原代码只作为惰性 2330 B 用例输入，当前运行不导入。19 个唯一方法通过，含真实冻结子进程、独立候选后处理、精确配置哈希、历史冷读、峰协议和输入/产物字节复算；最终五项（19.409 s），轻量类型导入子进程（0.127 s）。无 solver 启动，OA Candidate 总控及另有实质能力的原生阶段仍有当前使用者。

两份新入口的真实 Changed PlanOnly 都选到原实际 owner 和普通安装探针一次。OA 初次仅选到局部模块规则，补完整 owner 的实际依赖后复验通过。隔离暂存树 `93c97fa80b1b400df6e3899cd1cb7efdf727a7b8` 的全科学边界 16 项（14.671 s）通过。双锥能力/明确参数与三条真实 detector 观测调用的安装探针片段已在源码环境执行通过（3.306 s 外层）。双发行和商业实测继续留待同码验收。

Wehnelt 的独立 build-only 请求走 `calculate(WehneltBuildRequest(...), context=..., artifact_store=...)`。已注册 CLI 先校验原四个冻结输入和 canonical freshness，再送同一请求。组件唯一 resolver 与能力查询同步，原技术 builder 沿用 COMSOL 三份未求解模型和冷验证、真实发布/失败控制；技术模块去除应用编译读取及科学 resolver 的旧导入入口。生产物仍只说明未求解模型与明确电子入口数量。

原四输入准入和保护 6 项（2.955 s）、明确入口数合同 1 项（0.002 s）、实际惰性 EI/Wehnelt Store 成败、CLI 参数和 stale 拒绝及能力一致性 5 项（14.838 s）通过。新组件 resolver 和 compute 入口的两份真实 PlanOnly 均选中实际 owner 和普通安装探针，三种行为 module 各一次，无商业资源启动。安装探针的当前输入预检片段在开发源码环境通过（2.254 s 外层）。完整证据见仓库外 `wehnelt-d3-evidence.json`；实际 COMSOL 三阶段商业操作及普通双发行仍待验。

### D4 历史谱重分析的当前产品

OA 峰分析和历史 COMSOL 报告默认不再输出 `particles_normalized.csv`。默认保留统计、谱产品与图。显式 `export_detected_observations=True` 或 `--export-detected-observations` 写单份 typed Parquet，记录选中行的原 source SHA、原表覆盖/缺项、ID 依据、原列、观测身份与检测器实际坐标变换。冷读使用已归一的局部坐标，拒绝用外部列或事件覆盖，也不会重复扣中心。该视图只含选中检测者，原始数据与完整母群证据保持。

31 个唯一软件方法通过，含 5 项导出/守护（7.663 s）与 14 项原输入（0.694 s），覆盖重新哈希的 19 个坏元数据子例、精确 int64、显式中心和实际 CLI。受管历史报告默认发布 3 个文件，显式导出 4 个；源字节保持。与 `e2bbf6130` 对照，原统计、谱及图字节保持，新增导出引用和归一化元数据单列。主 Agent 实际运行嵌入发行探针的默认、导出和冷读片段，源码环境通过；最终双发行仍待验。

记录源成对比较只发布一张 `source_mapping_particles.parquet`，`comparison_metrics.json` 保留小型引用。当前 producer、受保护的 `--arrivals comparison_metrics.json` 和比较 API 均验证同一引用；保留原始 int64 粒子 ID、binary64 数据、单位、标签和完整发布身份。该产品只含两侧确切配对的选中检测者，TOF 与记录初始坐标的原科学资格不变。旧默认 `source_mapping_particles.csv` 的写读链均移除，历史字节不变。独立比较的其他曲线、拟合、轨迹采样与图各有具体消费者和科学用途。

受控旧版对照的统计字典（除新增文件引用）、三张 PNG、曲线/拟合/采样文件完全相同。现行生产保留原 binary64，任意历史十进制 CSV 重新解析仍可能差 1 ULP。codec/真实 producer、API/CLI 3 项（3.216 s），配对回归 4 项（2.335 s），真实诊断 Store 发布及冷读 2 项（85.357 s）通过。收紧版本类型、行数及母群声明后 3 项 codec/分析及探针导入共 4 项通过（4.404 s）。发行探针包含超出 IEEE 754 整数精确范围的 ID 冷读与旧 CSV 缺席；普通双发行和商业求解未在此单元运行。

`analysis.mass_spectrum` 写三种独立表，各一份 Parquet：粒子数据、物种统计和峰形比较。JSON schema 3 只保存摘要与表的路径、行数、字节和 SHA。现行 reader 支持列投影并验证表身份。整数 ID 保持 int64，科学值为 binary64，未知观测保持 null。冻结输入 CSV 与原 witness 留在历史证据，绘图和标定算法保持原义。

旧夹具经现行 writer 和 cold reader 对比，表统计等于旧 JSON，数值等于旧 CSV，两张 PNG 的 SHA 与旧记录相同。所用为安装探针中的对账片段在源码环境执行（8.284 s 外层），普通双发行尚未运行。定向谱测试 8 项（18.697 s）、标定 5 项（0.354 s，1 项重复）及产品 codec 1 项（0.059 s）通过。该切面关闭本谱产品的默认表副本。其他分析归属及 D4 全仓数据消费者继续迁移。

`.venv/Scripts/python.exe -m unittest -v tests.contracts.test_historical_mass_analysis` 6 项通过（123.801 s），包括真实受管子进程、独立 observer、冻结源拒绝及 Store 重读。

共享谱算法归 `analysis/spectra`，affine sqrt(m/z) 与名义峰相对质量映射保留各自定义。直接插值 FWHM、Gaussian proxy 与 histogram bin-span 各有显式含义；Gaussian 因子归同一实现。native detector 直接使用共享名义峰算法。定向 69 项通过，覆盖共同峰/宽度、native 软件、RF、OA 标定和数值 oracle。全域依赖扫描还发现谱应用对结果 writer 的反向依赖，仍需拆开科学内核、图形与发布。

随后删除混装的 `analysis/mass_spectrum.py`。`analysis.spectra.mass_spectrum` 只计算内存表、拟合、统计和图用质心，`compute.mass_spectrum` 接线记录选择、规范写入，`visualization.mass_spectrum` 只消费计算结果。原历史 worker 绑定新源码并调用同一应用。13 个唯一测试、16 次定向执行通过，冻结 witness 的统计、峰形、标定精确相同。受管 Python 子进程和 Store 重读通过（124.133 s，实测 solver 调用为 0）；其后仅抽取图用质心，复验两个纯内核及真实 writer，主 Agent 重放安装探针的源码对账片段（7.353 s），两张图的 SHA 也与旧 witness 相同。最终安装待测。

当前 OA detector 谱网格的三个实际发布方统一使用 `results.peak_spectrum`。`compute.oa_peak_analysis`、受保护原生轨迹/公共 detector 报告及从旧导出生成的新历史分析报告均只保存一张六列 binary64 `spectra.parquet`。原曲线仍在内存；JSON 新增 schema 1 引用、行数、字节和 SHA，保留原 scalar schema 3/4。无可计算曲线时引用为 null，发布不造空网格。规范列声明 µs、Da 和密度单位，记录原方法、质量映射和时钟。旧 CSV 数据和历史 manifest 不改；不同访问目的的 `comparison_spectra.csv`、`particles_normalized.csv`、`source_mapping_bins.csv` 仍各有独立产品，不计入本切面关闭。

定向 22 个唯一用例通过，含 14 个产品和 Store（12.176 s）、4 个直接 detector API（7.757 s）、2 个 scalar/metadata、冻结当前流程及历史来源投影。真实冻结子进程完成 4001 行产品并拒绝缺失/受污染来源（33.785 s）；历史投影复验（19.899 s）。首次缺源夹具保留了源码 payload，较早触发闭包保护，随后移除整个夹具来源并验证专用缺件。原 scalar report（除新增引用）、峰 PNG、规范粒子 CSV 和源在基线 `837c5a923` 对照中逐字节一致。安装探针片段的 4001 行单列冷读在开发源码通过（4.413 s 外层）。真实 PlanOnly 选中三实际发布方测试和安装各一次；普通双发行、商业 solver 未运行。

### D4 IP functional 的截面与生命周期产品（C-F06 部分）

新 functional 与 GUI replay 写入唯一 `results/particle_state.parquet`，规范列由 `contracts/particle_events.py` 定义。保留 int64 ID、binary64、工程单位、局部轴对应、绝对时钟、species 与实际分母。冻结声明选择当前产品。缺件、双表示、未知版本、错误单位或破损文件明确拒绝；旧完整列 CSV 由只读分支打开。分析/诊断、GUI 回放和来源记录已切换。

较早功能组 43 项含 1 项既有 skip，其余通过（175.696 s）；最后变更后同组有 1 项跨主题源码搬移竞态，该方法随后在稳定源码通过（13.747 s）。产品 10、RF witness 5、诊断 17、GUI 5、particle-state 合同 7、后提取 5、section 9 均有定向通过；GUI-plan 的旧 CSV mock 首次 3/56 未通过，修到当前 typed writer 后复验原 3 项通过（21.231 s），另验证当前声明与冻结历史保持。真实 native 未运行。

此表是 IP 工程截面与事件观测，尚无通用 SI 追踪产物所需的全部出生、终态与 detector 资格。vendor events/samples、分批归并、场审计、释放/注入、component-exit 的 CSV 仍在审计。C-F06、DA12、DA24 在全链闭合前保持部分实现。

IP 主 diagnostics 的离散事件现只读规范表，保留顺序、reason、时钟、轴和速度；`samples.csv` 仍提供独立采样轨迹。原生 events/samples 的 CSV 由本仓 Lua 写手定义。batch merge、复用、ZIP 封存读取、GUI replay 与恢复仍需要该 wire，故保留其数据及资源。诊断组 20 项通过（7.991 s），包括历史/当前等价、原 raw events 缺失、当前规范表损坏不回退、旋转帧及加权母群。

截面及 post-extraction 诊断也改读规范观测解码。terminal 分组、接受面排除、z=0、负 vz 和原时钟条件保留；来源只记录实际输入。codec 11、主诊断 20、截面 10、后提取 5 均通过。保留 raw 消费方包括 batch、GUI replay、恢复与 IP exit。

RF 输运的有限过面计数、出口 RMS、能量均值/样本标准差和最大路径观测移至 `analysis/particles/transport.py`。RF 保留原专用 acceptance、未知终态、缺失损失记录及杆区解释。粒子纯统计 4 项、实际 RF 分析 7 项通过，三种完整结果与原实现逐值相同，无 native；RF 策略与 CLI 暂在原应用路径。

RF case 政策随后归组件 `transport_metrics`，CSV 解码归 `results.rf_transport`，当前应用归 `compute.rf_transport_metrics`，旧 COMSOL backend 模块删除。原 PowerShell 现对版本化冻结源码调用同一应用。15 个定向测试通过，含 69.779 s 在冻结源码副本上的实际受管 Python 分析，native 实测 0，原母群、未知终态、父 manifest 字节保留。

### D6 当前导航与开发标准

README 连接当前分体 TOF、两项普通参考研究及公共 tracing。开发标准明确 `research/`、预设、`compute/`、领域方法、独立产物依赖和科学耦合之间的职责。操作指南分开描述 Run/stage 记录与现有 Store 的实际目录，并使用 CAD 结果引用读取，不再使用旧研究目录作为输出位置。AGENTS 只同步开发标准的导航锚点。迁移执行及未闭合边界仍以本页为唯一进度。

`pwsh -NoLogo -NoProfile -File tools/repository/verify_documentation.ps1 -StructureOnly` 首次检出 16 个旧路径或锚点。更新当前 SIMION 文档、组件入口和规范导航后通过，当前链接文件 323、错误 0。历史源记录保持原字节；结构验证不授予安装、物理或商业工具资格。

### D6 集成候选实际验证

已固定代码 `af31311cc2ea7d46d1d6658e0dd5565602e5334a`，源树 `931ad8394c9a3c3779d09fe2d733c07b9865dbbe`。在 `D:/msplatform-d-validation/af31311cc-integrated` 建立干净的脱离分支快照，3,452 个受管文件。任务工作区与远端已对齐到该提交，原 `.worktrees/`、`artifacts/` 未跟踪目录保留。候选的运行、脚本和 CLOC 证据在仓库外同一 D 目录，`af31311cc-freeze.json` 记录来源及环境。

已实际启动 `pwsh -NoLogo -NoProfile -File tools/repository/verify.ps1 -Scope Repository -PythonExe <锁定 Python 3.11.0> -SummaryPath <D 证据目录>/af31311cc-repository.json -MaxConcurrency 4`。进入 `FULL_SCOPE`，16 个逻辑 CPU、PowerShell 7.6.10、独立 host SQLite 与本机 SIMION Lua。在启动时约 17.5 GiB RAM 可用，选择 4 个 outer workers。普通 wheel 与 sdist 重建 wheel 证据目标是外部 `af31311cc-repository-distributions`。实际门禁由 `af31311cc-repository.log` 记录，当前运行中。D0 原 8 workers Changed 失败记录和本次不同范围、并发的 wall 分开。

该固定候选运行中发现两处已移动 HS1 模块的 Markdown 链接，以及 OA 选测夹具缺少真实预检新增的 longitudinal 测试和源码。链接改至当前适配器后 StructureOnly 通过（323 个当前文件、0 错误）。预检夹具补上原理论、物性、实际作者配置与断言，保持原 `oatof_verify.ps1` 的真调用。第一次修复定向已执行 3 个原理论方法，随后暴露夹具缺 `expected_values` 导入。补齐后原方法 1 项通过（20.750 s），包含接受和故意失败的真实路由。原固定候选的失败日志仍保持，未用复验改写。SolidWorks 2022 实际部署解析找到 `D:/SW2022/SOLIDWORKS Corp2022/SOLIDWORKS/SLDWORKS.exe`，仅校验可执行文件，原生 COM 或许可证尚未启动验证。

同一固定候选的普通 wheel、sdist 和重建 wheel 均已构建，离仓探针在准备 IP–MR 样本场时失败（306.471 s），两个已安装消费进程未进入完整验收。样本场发布和采样追踪准入各另有一次相同错误。三个调用均到达 `execute_ip_mr_sampled_fields`，其延迟导入仍指向已删除的 `backends.simion.native_surface_state`。直接导入 `adapters.simion.native_surface_state` 后继续冻结所用实际源码。针对 D0 移除的 76 个模块检查了 790 个活动 Python 源的绝对、相对和常量动态导入，未发现同类导入。独立 host SQLite 下复跑原 `SampledFieldExecutionTests.test_owner_publication_failure_and_source_guards`，1 项通过（572.692 s）。经过真 Store 发布、失败和源码保护，命中完整碰撞产品时记录 `native_operations=0`、`store_state=ready`，逻辑文件 1,250,464 B。该复验使用惰性子进程。原失败目录、双发行文件和门禁日志保持原样，当前仍需离仓复验与下游追踪对账。

SIMION 标量 transport 将六个 Lua/plan 格式函数原样迁入 `adapters.simion.scalar_binding_transport`。MR 来源准入和递归 lineage 仍在原绑定 loader，现有 CLI、materialized 冷读和 OA–MR prism 消费新的 transport，原 Python 符号消失。native 脚本的实际源码冻结指向新文件。20 个唯一软件方法通过，其中首次一项因 Lua 环境跳过，显式使用本机 Lua 后通过。嵌入的双发行探针现对账安装位置和源码 SHA，结合真选测两项通过（2.735 s）。`operating_pa_cache` 仍提供原科学身份和密封记录，未扩张均匀场或 materialization 能力。

同一 SIMION 技术适配器现在拥有 RF GEM 生成和数值步距输入合同。有限输运 PowerShell 直接用 `adapters.simion.rf_geometry` 产生原 GEM，删除旧 `rf_geometry`、`rf_finite_geometry` 和 `numerics` 三个 backend 模块。26 个渲染函数 AST 相同，步距代码原字节，三项库/CLI 实例的 GEM 字节相同（523/782/768 bytes）。15 项定向几何/CLI 测试通过（2.168 s）。附加的 18 项装配和模型测试及安装探针 lint 通过，RF 选测断言复现固定候选已有的一条遗漏，`rf_drive.lua` 尚缺 `instrument_assembly` 路由。该次共 20 项、17.113 s、1 FAIL，继续按实际消费者复验。文档 StructureOnly 323 个当前文件、0 错误。原生 GEM 资源数据、求场和 Fly 仍按原行为，尚无本切换的真实商业 Fly 证据。

已按实际消费者修复固定候选的七项选测问题。SIMION `compose_standalone_pa.lua`、`iob_core.lua` 和 `rf_drive.lua` 进入实际 Assembly owner，后两项保留对应模型、程序及几何侦测测试。配对导出 Lua 进入当前 paired Store/OA owner。SolidWorks owner 采用等价前缀以参与真实源文件枚举。六处 IP–MR 夹具现在给出适配器实际路径，NativeTraceRequest 合同交由已有 machine owner。真实定向共 7 项通过（5 项 32.411 s、2 项 67.940 s），`gate-d5-repository-followup` 保存前置失败及复验。原 Repository 候选另记。

OA Candidate 的当前 `static_inputs` 生产阶段与配置/CLI 路由已删除。已冻结的准备子进程调用 `particle_release.dotnet_gaussian_box_ion11.write_particle_source` 和原 OA 验证器，生成既有三份控制及同一粒子表、原验证角色的报告。源文件 100 行、CRLF，SHA-256 `6287A54475008111A7F8AF87329F8AD08911066A564C508CFD424577D693229E`。预览和准入绑定实际生成器、原 seed/count、源 SHA，错配拒绝。复验初次暴露 Windows 新生成 baseline 的 CRLF 与直接编译器 LF 哈希不符，当前写手改用正确 LF。冻结 baseline 未修改，物理量保持。源码缺件、原字节、篡改和接受四个用例通过（37.702、15.193、0.075、19.794 s），原失败耗时 1.912 s。当前二区 COMSOL、全 N100/Q8 SIMION、saved-MPH SolidWorks 和结构接受四个工作阶段仍有实际消费者。

定向合入检查移除 `-I` 子进程已经忽略的 `PYTHONPATH`，同一普通执行入口消费完成预览的方法再次通过（20.662 s），父执行 mock 及其 scope 维持。真实源准备仍在受验证的冻结路径，用到的 `msplatform` 源全部在闭包内。

配对静电和记录出生诊断的向量比较只发布一张 `accelerator_vector_field_comparison.parquet`。真实两条进程入口改用 `compute.vector_field_samples`，保留的科学计算归 `analysis.vector_comparison`，绘图归 `visualization.vector_field_samples`，格式与冷读归 `results.vector_field_comparison`。旧分析 CLI 模块与默认比较 CSV writer 均已删除，两个 native 采样源 CSV 继续作为实际证据。产品版本 1 保留采样合同、int64 身份、binary64 值、mm/us/V/m 和独立原采样身份。匹配 `44c6aae25` 基线的静点和轨迹表值/顺序、指标及 PNG 字节，指标只新增产品引用。具名权威的描述型 JSON 路径和输出字节保持。16 项定向通过，其中实际 `calculate` → 惰性 SIMION → 比较子进程 → Store 与冷读 1 项（56.362 s），未启动 COMSOL，另两个昂贵来源变体待 Repository 对账。

物理删除旧 CLI 模块后，场比较与产品/authority 的 15 项复验通过（25.556 s）。四路径实际选测 1 项通过（5.174 s），公用 plan 选中 9 个唯一实际模块、0 重复。原生产端的两份原生 CSV 和未来完整 COMSOL 证据分别对账。

针对真实门禁后续发现，MR 三个 Lua 夹具的 13 处加载路径转向现行适配器。复跑原 MR/OA PowerShell 入口的 PATH、显式选择、缺件及退出证据，1 项通过（11.624 s，实际 Lua，无商用求解）。manifest 测试及两份诊断脚本改用 `adapters.simion.native_completion`。首次只修模块级 import 的 34 项复验仍报 14 项失败，发现同一旧路径在子进程代码中，修完后原 34 个 manifest 检查和标量源路径 1 项合计 35 项通过（12.273 s），两份 native 夹具脚本解析通过。安装 generic geometry 的两处埋入资源导入也转向适配器，仍待真双发行。对应固定候选错误保持原样。

两项原装配夹具已按 D2 的真实语义复验（2 项，9.717 s）。RF 独立请求无连接，移除过时的 `connections[0]` 写入后实际执行原 16 个 Lua 程序/clock/preload 断言。扰动 IP 的第一份投影继续使用物理相连 RF–IP。追加未连接实例的负例明确拒绝，第二个原 500 mm/90° 位姿走独立单实例；两份各 15 个实体保持实际来源及轮廓比较。未更改代码准入或新增虚假物理连接。

以上修复与切换作为 `e6fcdce931e1c20e356568d18976e7243b29e3fd` 提交，并普通推送任务分支。`git rev-parse HEAD '@{upstream}'` 和 `git ls-remote origin` 三处实际 SHA 一致。通过提交前开发标准。原有未跟踪目录未纳入提交。从 stage index 取独立副本重新生成 1,467 项归属盘点并通过 `--check`。首次直接脚本入口缺 `tools` 模块，改用其现有 `-m tools.repository.build_architecture_inventory` 入口后通过。

### 求场和冷读轨迹角色

COMSOL 的普通稳态、单稳态冷恢复、同 MPH OFF/ON 及其冷恢复四个当前 writer 写 `field_solution` v2 的 `field_solver='comsol'`。通用结果保持历史 v1 的原 metadata 字节，具体求场消费者按产品版本认证显式 solver。混用字段、未知版本、错 solver 和不实 authority 拒绝，旧无角色通用资料仍可查看。原执行 summary、prepared model、geometry、field bundle、标量样本和 vendor 记录保持各自合同。SIMION 读小 manifest、COMSOL grid/模型消费与 Store 来源守卫调用同一规则。选中的实际读写模块继续进入现有源码冻结闭包。

现场回调软件检查覆盖四个当前 writer 和历史冷读。48 个唯一轻量方法通过（9.001 s），另 1 个原真 Store 惰性导出方法四种分支通过（68.230 s）。固定候选的 tamper 夹具曾向不存在的旧文件名追加而制造未登记文件。当前夹具选择实际唯一冻结的源码，原不可变保护及错误断言复现。增强小 manifest 桥的 6 项复验通过（1.404 s）。没有商用求解或用户原件改写。

封存 SIMION 轨迹从 `calculate(TrajectoryAnalysisRequest(...))` 和 `calculate(TrajectoryComparisonRequest(...))` 直接进入现有核。`results.simion_trajectory` 认证真实母群原钟、采样、分类来源及原场引用，`contracts.particle_source_provenance` 统一原数值 ID 和来源规则。旧 `backends.simion` 两个分析模块及 `analyze` 导出已删除。规范 v1/v2 轨迹仍按各自版本读取，同一支持范围的 10 个提取辅助函数 AST 保持。18 个方法通过（4.180 s），独立冷导入阻断 SIMION adapter 和 COM 后仍可读取和计算。现有 COMSOL 轨迹 collection 不在该分析支持范围。

隔离复查发现初次 Repository 的 Python 3.11.0 执行器已有宿主可编辑 `.pth`。父模块来自固定 checkout，若干 `-I` 子进程可解析到活动工作区。以 `python -I -c 'import msplatform; print(msplatform.__file__)'` 确认。实例为 old snapshot 配对测试试图运行其当时仍存在的分析模块，宿主却已加载新路径并失败。保留该原始 Repository 日志和状态，同时记录子进程证据的隔离限制。配对动作夹具现显式绑定自身实际源码并断言生产命令的隔离参数，仍跑真实比较。下一轮 Repository 使用独立预装锁定依赖的 Python 和单一固定 source root，最后两份普通发行各在自己的非 editable 环境中测试。

发行探针的 v1/v2 求场角色读回片段已在源码环境执行，核对源字节、准确版本和混用拒绝。新轨迹请求已接入实际嵌入比较探针，合用旧版和新版产品。首次抽取运行遗漏仍被同段旧参数拒绝断言使用的 `simion_api` 夹具，3 项中 1 ERROR，补齐后探针和配对真比较 3 项通过（9.545 s）。两个新结果入口的实际选测也通过。上述属于软件片段，普通与重建发行仍待离仓运行。

独立 Python 3.11.0 已与活动工作区脱钩，环境位于 `D:/msplatform-d-validation/repository-gate-python311`。沿用冻结双发行轮库建立锁定环境，原轮库缺少 Repository 才需要的 `pywin32==312` 和 `ruff==0.15.22`，补齐精确发行后 `pip check` 通过。此前两次离线准备的缺件日志留存。用 `-I` 实查该 Python 尚无 `msplatform` 可解析位置，待绑定最终干净 checkout。补轮及 SHA 在仓库外验证目录。

物理程序集成原有三项 fixture 误用 schema2 装配无连接独立布局。保持原完整物理器件和位姿，先复验 schema2 真仪器拒绝，再用受支持的 schema1 空间布局得到 plan5。两份连续编译仍明确拒绝缺真实连接。三个原方法通过（2.809 s）。

第二份 index 副本的全源码 AST 首次发现 18 条诊断，集中于标量组装的 PA 身份依赖、prism 的 Lua 序列化、RF 运行数值与生成发布归属，以及 compute 冷读对 Assembly 母群类型的反向依赖。原日志 `d-published-products-index-boundaries-full.log` 留存。compute 现直接复用已由结果读手认证的原母群，后续继续拆除实际反向边，完整复验之前保持未闭合。

PA 运行身份和内容密封归既有 `adapters.simion.pa_identity`，格式函数归既有 `adapters.simion.lua_serialization`。保留 `operating_pa_cache` 真实 Store 组合与回收；旧身份名及 scalar adapter 的格式函数不再重导出。16 个身份定义及 3 个格式定义 AST 保持，原缓存命中/缺件再算及拒绝通过。30 项软件检查通过（3.436 s），实际适配器来源登记 1 项补验通过（0.003 s）。原 launcher 冻结用到的真实源码。

RF 数值输入规则归既有 `contracts.transport_interface`，GEM 发布工具移除旧 workflow 并由 `adapters.simion.rf_reference_geometry` 供真实 gate 使用。替代证据包括 13 项几何/数值方法（1.918 s）、真实 `verify_project.ps1` 当前 caller（1 项 36.748 s）及离开源码入口的 `-I --check`。两份规范数值函数及四个发布函数 AST 保持，现有 GEM 输出与资源原字节未改。冻结归档更严格的旧数值解码继续适用。

使用无可编辑安装的干净 Python 定向执行轨迹和配对分析及嵌入比较共 19 项通过（14.060 s），包含真实显式来源比较子进程。对 D 轮普通发行的最终离仓证据继续单独记录。

同一干净环境复验 RF 生成发布/中立数值、PA 身份、求场/轨迹产品及嵌入探针的实际门禁路由，共 4 项通过（7.544 s）。

重新导出仅包含本提交内容的干净 index 副本，使用独立锁定 Python 复验全源码科学边界。原 18 条诊断涉及的依赖边均已修复，1 项通过（12.229 s）。归属盘点 1,468 项重新生成并通过 `--check`。这次源码边界复验独立于未结束的首次 Repository 门禁。

求场、轨迹、RF 和 PA 的上述切换提交为 `bd4b872b7e4c0e420f279f9b8699fb8a5ea8a269`。本地 HEAD、本地 tracking 引用及远端实查一致，提交前开发标准通过。

### OA 接受发布与 COMSOL 阶段快照

移除当前 OA `structural_acceptance` 可执行阶段、配置和分派。实际发布仍在第三个原生阶段 CAD 之后，复验已复用输出、原粒子源身份和必要原生证据，由 `calculate(TransportAcceptanceRequest(...))` 计算相同 N100/Q8 判据。`candidate_acceptance.json` 仍为同一角色、scope 和序列化，发布校验直接要求该文件。接受失败保持原 overall failure 诊断和 `no_candidate_decision`，此前成功的三个原生阶段及回执可继续按原规则复用。当前三阶段及二区 COMSOL 保存和失败恢复仍由实际旧总控接线。

COMSOL 阶段源投影一次认证闭包并同时选择实际 dispatch 和峰谱组装源码。保持旧闭包已有读取路径和各原生关联身份。原 Repository 发现每次投影验证两次，复验保持一次调用、各 phase AST、真实来源及篡改拒绝。另一个 CAD 夹具现在核对由 SolidWorks owner 生成的运行绑定脚本留在 run inputs，launcher、共享 exporter 和 MATLAB 实现仍绑定实际源码闭包。

6 个唯一软件方法通过（0.533、0.016、19.029、24.781、20.975、34.691 s），覆盖真实源读回、原粒子源一致、接受 JSON 原字节、失败留证、CAD 准备文件归属和已完成预览。主 Agent 将来源与阶段声明校验放在接受文件生成之前，原接受方法在独立环境补验 1 项通过（0.707 s），两个当前源码的方向检查及 Ruff 通过。campaign 的全 Store 变体仍随必要 Repository 对账。未启动商用工具。

该 OA 提交 `d707ef72741e205047dca14db402e5dd6a9cb42c` 已进行普通推送，本地、tracking 和 `ls-remote` 一致。独立 checkout tree `0b567b841a7877e303a425328fe3e8e449c4f5d1`，3,458 个跟踪路径、干净。`verify_documentation.ps1 -StructureOnly` 通过（323 个当前文件、0 错误）。同一 CLOC 2.10 分类器与基线执行 `report_cloc_delta.ps1 -Base d904f3a56fcc0191838a639eab54d9f9cfc80026 -Current d707ef72741e205047dca14db402e5dd6a9cb42c` 通过。全口径总行 593,598→687,503（+93,905），生产 291,674→331,950（+40,276），测试 301,924→355,553（+53,629），未分类 0。JSON +93,506 行，运行编排 −1,647，科学分析 −306，求解模型 −393。逐语言和 files/blank/comment/code 全表在 `cloc-d707ef727.log`，此为阶段提交测量。

同候选 CLOC 2.10 已通过。命令为 `tools/repository/report_cloc_delta.ps1 -Base d904f3a56fcc0191838a639eab54d9f9cfc80026 -Current af31311cc2ea7d46d1d6658e0dd5565602e5334a`，`LC_ALL=C`、`LANG=C`。完整逐语言 files、blank、comment、code、函数分类及过滤清单见 `cloc-af31311cc.log`。

| CLOC 口径 | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| Total | 2,374 → 2,443 | 35,153 → 35,375 | 41,876 → 42,245 | 593,598 → 686,542（+92,944） |
| Production | 1,391 → 1,433 | 18,963 → 19,104 | 14,663 → 14,807 | 291,674 → 331,447（+39,773） |
| Tests | 983 → 1,010 | 16,190 → 16,271 | 27,213 → 27,438 | 301,924 → 355,095（+53,171） |
| Unclassified | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |

全口径含生成盘点与原始回归快照，JSON 共增加 93,163 行。功能口径按原分类器得到 runtime/orchestration −1,539、scientific analysis −215、solver models −393、contracts/configuration +40,329 行。完整日志同时记录分类器、语言定义和两端文件输入 SHA，未将行数变化当作性能结果。

### 配对场采样身份与 OA 冻结来源

当前 MATLAB COMSOL、SIMION Lua 配对采样回执采用 `schema_version=2`、`role=paired_accelerator_field_sample_facts`、`field_sampler=comsol|simion`。两读手位于各自 adapter，具名执行操作从已验证来源读回之前保护其确切源码，写入承诺身份和 action `inputs/sample_fact_decoders/`。`compute.paired_static_field` 保留类型、预算准入和单一执行接线。旧无版本回执由已验证冷读和缓存路径读取。新执行拒绝旧形状、重复字段及混合角色。原样本行、求解回执、PA 物理缓存键均保持原义。17 项定向软件方法通过（10.104 s），覆盖新旧准入、PA 复用及来源字节。首次夹具预期仍为六条，修正为八条并校验新增实际文件；全源码集成检查随后两次指出计算入口与技术读手的反向依赖，最终由既有执行层统一保护和接线。原说明、失败与取舍保留。

`.venv/Scripts/python.exe -m unittest -v` 全源码依赖方向、配对动作原方法及实际解码来源闭包共 7 项通过（20.319 s）；脉冲准备与闭包共 12 项通过（17.287 s）。两解码路径的显式 Changed `-PlanOnly -PlanPath` 选择锁定合同、OA adapter 和实际 instrument consumer，后两者按模块选择而未触发完整 owner 分片。首次 shell 参数和随后读取错误输出路径的 PlanOnly 调用失败，纠正后选测 JSON 留在 `paired-sample-decoder-changed-plan.json`。两个发行的安装探针已同步。尚需执行同版双发行、Store 全变体及商业采样。

OA 三份分析来源从各自实际实现冻结到 run `inputs/code` 并写入 manifest 哈希。该变更修复独立 D 盘代码与 C 盘产物发生的 `os.path.relpath` 失败。跨卷四方法通过（2.360 s），两个原模块 14 项通过（8.813 s）。原父来源、分析结果和故障语义保持。

OA source-comparison 的独立冻结分析包补入真实 `components/multi_reflection_tof/__init__.py`。启动时 `assembly.accelerator_interface` 的资源路径实际需要该包入口。原失败/恢复/篡改整方法在与当前源码绑定的 Python 中通过（98.772 s），同时核对冻结入口原字节及 manifest 承诺。此前使用当前尚未绑定源树的独立 Python 运行，托管启动握手失败（42.846 s）；该次 Store `590e582b016c47b892ec43eb54ea0279` 与证据保留。另一个世界标量合同的篡改夹具选用了旧文件名，现从冻结输入精确识别并篡改真实唯一源码；原生产、失败、真实篡改和导出验证方法 68.230 s 通过。这些均为软件检查，商用执行仍在 D6 排程。

RF `CrossSolverLifecycleTests.test_source_pair_discards_manifest_verifier_stdout` 的原夹具在写入当前 `adapters/simion` stub 前建了旧包目录。用当前源码独立复现 0.012 s，改为实际目录后同方法 1.823 s 通过，保留双来源、丢弃 stdout 与 verifier exit 7 的断言。OA `test_oa_installed_paths` 的复制包隔离探针改用当前两计算 owner，既保留旧模块缺席检查，又确认 11 个模块均从指定包导入。同测试发现过期 `reference.load_contract` 后改到 `compute.oa_peak_analysis`，原方法 6.327 s 通过。该复制包检查与真正双发行验收分别记录。

以上提交 `8e373952a062dfaa4f06ab8aff31e78de1db9ad3` 的 index 快照盘点 1,470 项，生成与 `--check` 都通过，提交开发标准 0 errors。第一次 shell 传错 `checkout-index --prefix` 参数，改用单独变量后生成成功。提交已普通推送，本地 HEAD、tracking 与 `ls-remote` 一致。

首轮 OA 门禁 `23_...__tests_04.log` 的四次冻结 source-comparison worker 失败都已逐个读取 stderr，均缺相同 MR 包入口。前一提交已修实际闭包，四个完整变体随最终检查安排。另两项旧来源负例的原夹具曾被生产导入迁移误改两个字符串。恢复 Git `03eafc1e4^` 的同一冻件字节，SHA-256 `007a1946b6fe7e7839e9df5445a4a415b0471bfcea60b387e8e310879d947e17`，保持固有断言及原证据。初次仅配置 SQLite 缺 `MASS_SPECTROMETRY_HOST_CONTEXT_JSON`，按 OA 验证器构造真实隔离上下文后两原负例 6.968 s 通过。

OA 已保存资产诊断的 SIMION 原始采样回执在子进程前登记，Python 子操作将其明确结果目录登记进现有发布记录。失败后的登记保留已有结果并保全原子进程异常。原宽门禁日志只证明旧向量子程序入口失败，未保存其内部异常到该日志；当前向量计算入口与 Store 整方法现已通过（99.503 s）。两个失败保全小检查通过（0.232 s），覆盖原报告和部分结果，不运行商业程序。

`123397322b634134d03bcaef26ba5e85092eec04` 已普通推送，任务分支本地、tracking 和远端一致。

### OA 原生二区准入与唯一冻结释放

二区现行受管任务原调用 `run_oatof_model` 的已退役全飞行分支，启动到实际建模之前便会被拒绝。`run_candidate_contract_build.m` 现由既有受管入口使用冻结 resolved 合同及 N=100 释放表提交到 `matlab/private/oatof_execute_model.m`。私有原生建模仅在该受管调用验证二区、N=100 和显式运行输出后继续。`run_oatof_model` 仍服务明确的几何或场准备。旧可见 `oatof_build_model_core.m` 与根目录原始求解实现已删除，原始求解转入 MATLAB 私有范围，保存尾部由 `oatof_finalize_saved_solution` 供同一路径后处理。

以 `123397322` 对照，原始模型和求解正文的 57,749 字节、GUI 保存尾部的 1,355 字节在换行归一后相同，证明文件 `oa-private-matlab-body-identity.json`。原 `sol2/pdset1` 及先保存全母群、后原位更新 GUI 的顺序保持。新尝试绑定新入口、真实实现及原生任务来源。旧 closure 从原清单读取原有标识，不把新实现回填旧资产。普通 wheel/sdist 均配置打包私有文件；离仓检查等待固定提交实跑。

实际 R2025b `matlab.unittest` Cartesian 8 项（3.9103 s）、保存完成/同尺寸失败 2 项（1.7641 s）、准备路径 3 项（44.995、13.409、13.237 s）及 managed 任务到达私有计算边界 1 项（14.314 s）通过。该 managed 叶在临时冻结代码中显式替身，首次匿名 `run` 因 MATLAB 静态工作区失败，改由普通函数调用后复验。MATLAB Code Analyzer 检查五个生产文件无语法错误，报告三个旧 suppression 信息及一项原有未使用赋值。`.venv/Scripts/python.exe -m unittest -v` 的相位来源选择和原生任务输入各通过一项，物性三项通过（0.014 s），最初资源测试把含子目录字符串传给 `Path.with_name` 后失败，已修。真实 OA `oatof_verify.ps1 -PreflightOnly -PythonExe <venv>` 通过（9.568 s），保全 host lease 释放；还执行了三份 MR plain Lua 夹具，覆盖原失败移动路径，无 SIMION 飞行。新二区模型尚未运行商业求解，原聚合三阶段仍活动，C-F01 尚未闭合。

OA Candidate 与 radial 运行时均消费同一 public release provider 预先生成且校验的 ION。构建器通过现有 `Copy-ComponentFrozenIon` 保留字节，缺件或篡改在启动前拒绝。删除 `generate_comsol_consistent_particles.ps1` 及构建器再生成分支。径向 seed `20260729` 的 N100 和 N1000 SHA-256 分别为 `3BD65B6CD43C5C122708D98BBD0BC0D9BD599D9FBBF17C5BB76B469613ECF26D`、`D300469758FED94E2771C1C9CA36AFF38128F42163523F3611D65990D5587179`，N100 为精确 CRLF 前缀。8 个唯一聚焦方法通过，涉及冻结 worker 的实际公共控制面、来源校验和原失败分支；最后 3 方法为 47.901 s，前两组 1.953、45.355 s 有重叠。旧路径 AST 和首次中间失败如实保留在原证据，未启动商业工具。

OA 明确两路径 Changed `-PlanOnly -PlanPath` 选择当前三模块、径向、安装与物性合同。当前广匹配也选出其它 COMSOL 资源相关 owner；计划未执行这些阶段。原记录见 `oa-private-comsol-and-delivery-plan.json`。入口驱动、原生资源与已冻结释放之外的其他 D3/D4 条目仍逐项见下表。

OA 原 `test_analysis_implementation_change_runs_only_frozen_csv_analysis` 改为修改实际首选分析源码 `compute.oa_peak_analysis`，全方法通过（223.430 s）。仅 CSV 分析阶段重跑、原生/导出/同步复用以及下一代全复用的原断言保持。生成盘点 1,470 项，`--check` 与原完整及当前 owner 方法均通过（9.318 s）；Ruff 和暂存差异检查通过。

该主题已普通推送 `c34a1aa895a04f83481c3bc1ea73f2a4b64edadd`，本地、tracking 和 `ls-remote` 一致。独立预验目录 `C:/Users/Liao/msd6/c34a1aa8` 为此 SHA 的干净副本，tree `3770cf81240936e6309a49cbd48b5cc092612870`。最终候选还需纳入下面的诊断产物收口。

### 首次 Repository 实测原件

首份完整范围 `af31311cc2ea7d46d1d6658e0dd5565602e5334a` 的 `tools/repository/verify.ps1 -Scope Repository -PythonExe <workspace .venv> -MaxConcurrency 4 -SummaryPath <evidence>` 最终 FAIL，门禁 6,491.719941 s、外层 6,495.5853839 s，exit 1。4 workers／16 logical CPUs，Python 3.11.0，PowerShell 7.6.10。51 个选中阶段为 33 PASS、14 FAIL、4 BLOCKED，另 12 NOT_APPLICABLE。四个 MR 子阶段被旧 plain-Lua 路径闸阻塞，当前原三份 Lua 已另有定向证据。

门禁报 5,900 项，含 5,899 个具方法键的实际检查、5,650 唯一键、249 次重复、15 skip、15 failure、42 error，以及 1 loader error。35 个记录化调用均结束。另有 7,269 条 subtest 回执，唯一显示标签 7,146、123 次精确标签重复，父方法计数不叠加，含 6 subtest failure 和 6 subtest error。原 `af31311cc-repository.log`、`.json`、`-process.json`、临时阶段日志与机器统计 `af31311cc-repository-counts.json` 保留。

该次父进程在 D 盘固定源码启动，部分 `-I` 子进程由 `.venv` 的已有 editable 入口解析当前 C 盘代码，已实证且单列。该回执用于故障来源审计和实际成本账，不能为固定候选或双发行授予 PASS。后续用全新锁定 Python 只绑定一个干净候选源树，真实发行子进程各用新虚拟环境，再跑必要 Repository。两个环境的耗时不作加速比。独立 native 工作环境已安装锁定主依赖与 `cad-step`，`pip check` 通过，Python 3.11.0、CadQuery 2.8.0；其 `-I` 仍无 msplatform，待安装同版普通 wheel。

### OA 区域理想化诊断的默认单份记录

现行 `field_idealization_sweep` 和基于已存来源的 `historical_field_diagnostic` 都以 `summary.json` 保存 case 行，停止写相同的 `sweep_summary.csv`。当前生产每个 case 直接读取并发布 `RunSession` 的原 stdout/stderr，删除到同一 run 具名日志的两份字节镜像。当前 config 声明 `case_log_layout=run_session_operations_v1`，冷读按原冻结 case 顺序及 manifest 输出记录定位实际 stdout。没有该字段的旧来源继续使用它声明的 `logs/<case>.log`，未知布局拒绝。已有封存字节、独立粒子表、24-case 矩阵的唯一科学结果表均保留。

当前 producer + cold Store 夹具、失败收尾、发布恢复以及独立历史模块共 10 项通过（58.769 s）。回读实际 N=2、两 case 输入核对、原处保护、单份日志与摘要、冻结母群和原数据字节一致均验证。上一更窄生产摘要切面的方法另为 18.480 s，含一个重复方法；未使用商用原生工具。

首轮 `test_bound_pilot_selection_and_missing_or_mismatched_evidence` 的旧测试替身绕过现行轨迹产品实读。夹具改为真实发布 `particle_tracer` v2 并用新封存运行表达缺证/不完整，保留原科学准入与拒绝。与原 v1 冷读/篡改方法合跑 2 项通过（2.511 s），模型求值仍为原定向软件夹具。IP 独立合成诊断三项原错误为旧 `staticmethod` 绑定，恢复当前 Parquet 夹具实例方法后 3 项通过（0.628 s），生产科学与状态断言未改。

该主题 `0690c22aaf16035147433badc36425d454f3a7d1` 已正常推送，任务分支本地与远端一致。

### RF 静态采样与 IP 冷读收口

当前 `msplatform rf-stationary simion-sample` 不再重复合并落盘 `stationary_field_samples.csv`。两份原生差分/静态 CSV 是唯一字段数据，原字节保留。`stationary_field_sample_validation.json` v2 绑定精确 case、列、单位、点数、相对文件名、字节和 SHA-256。当前 CLI `validate`/`compare` 以该 JSON 作为输入，冷读期间保护成员，并拒绝缺件、越界、错 case 和篡改。历史合并 CSV 和 COMSOL 原有单表仍有其原有效读取路径；有比较授权时无支持行按原判据排除，常规严格数值输入仍拒绝它们。

首组 7 定向方法通过（6.393 s），含两个真实公共比较入口的同结果及两份原生字节。集成复验 22 个唯一方法，首轮 20 PASS、1 ERROR（原测试预期旧验证异常类型）、1 skip（Lua 不在 PATH），耗时 19.826 s。两项分别改用实际守卫报错和本机 plain Lua，补验 2/2 通过（0.335 s）；全源码依赖 10.402 s 通过。原失败、skip 与重复方法单列，无真实商业采样。

首次提交门禁拒绝两个 RF 测试子进程缺 `cwd`。补齐独立目录和 `-I` 后，实际四个公共命令随原授权方法通过（1.880 s），提交复查同一源码。暂存投影重新生成和校验 1,470 项。

IP 当前 extraction phase-space 比较通过真实 `ip_event_parquet_v1` `particle_state.parquet` 及 manifest 身份读取工程状态。缺件、冲突或篡改不回退原始 events。原历史输入仍按原 CSV 解码；几何 loss forensic 显式请求原终态字节、行与哈希证据。现行普通状态分析可在无原始事件 CSV 时运行，取证请求在该场景明确拒绝。原始 unit/汇总 events/samples 继续用于 `ip_batching`、原样重放、完整/partial 续跑和力预算，samples 含独立采样轨迹。本单元未删除原始文件，未授通用 SI 追踪产物资格。

IP 同结果、缺件、篡改、未登记、冲突和历史保留共 34 项（最终 2.652 s），既有原始 loss 证据和几何导出相关 4 项（13.053 s）通过，Ruff 与 `diff --check` 通过。现行前缀继续覆盖真实 IP Owner。

2026-12-02 独立评审要求先退役仍运行的 OA Candidate 聚合、分离装配求场和推进 IP 规范边界，再用干净检出的目标版本定向复验原红项与选测。首次 Repository 仅用于问题定位；最终范围等待生产路径和红项收敛后冻结。OA 当前进一步实施独立 COMSOL 已存模型产物、SIMION 同母群受管求值与 saved-MPH CAD 接线。最新阶段没有再次启动 Repository。

RF/IP `5f712e21cdc8ab2e8b5bd0a7d8ac788ec4d74a4e` 已普通推送，本地、tracking 和 `ls-remote` 一致。相同 SHA 独立检出在 `C:/Users/Liao/msd6/5f712e21`，tree `16cb855a60f350d4f6ad4f3180ed8506e84919e9`。`run-d-red-methods.ps1` 启动四个原配对场失败相关方法，先验证 `D:/msplatform-d-validation/targeted-red-python311/Scripts/python.exe -I` 只从此检出导入项目，无 editable 安装；独立上下文、进程命令与 stdout 在 `5f712e21-targeted-red-paired`。前两方法通过，后续见下方进程观察记录。整仓等待上述退役和定向复验。

在同一干净检出用两条显式 RF 改动路径执行 `verify.ps1 -Scope Changed -PlanOnly -PlanPath .../5f712e21-rf-selected-plan.json -ChangedPath ...`。实际 `rf_multipole_domain_tests` 只选采样与现有求场两个模块，`static_field_comparison_tests` 选共享静态比较消费者。保守变更规则仍选其他 RF/装配阶段，本次仅生成计划。不得把选测计划或旧混合 Repository 当成通过。

### SIMION 装配求场生产分工

现有公共 `backends.simion.solve_fields` 的实际生产调用切到 `applications.assembly_fields`。该层准入 canonical model 和复用引用、持有源保护、管理已掌握的 lineage 并发布 `field_bundle`。`adapters.simion.assembly_fields` 只投影厂商操作与已准入复制的回执；同一 `adapters.simion.field_worker` 执行实际 rebias、workbench、既有命令与 marker。已删除 `backends/simion/field_execution.py`，无活动转发。能力查询、追踪预检与安装探针使用同一真实 planner。源保护覆盖实际 planner 与执行器来源字节，并登记到原子动作。现有 `backends` 中仍有具体 model、source guard、下游、RF 和补偿读手，保留用途见具名依赖。

原 57 条审计诊断提示首切仍把 canonical 读写放在 adapter。已移到真实应用层，后续窄边由准确的调用函数/资源定义约束。12 项聚焦软件方法通过（8.434 s），6 个实际 owner 的依赖检查通过，3 条无关边明确拒绝；真实图方法 0.186 s 通过。原 native 计划、复制、rebias 与 workbench 运算 AST 对账未变。对同一物理字段/缓存引用的完整 Store 冷读复用验证在独立检出排程，原方法 456.465 s，仅使用惰性子过程及实际发布。

独立 field 特定候选为 `4ad5fba6f1ab2592b2a8971970759d7cd56660c1`，tree `c8aae51f7e173a42274c388c6eead4f653ec9d56`，本地临时 detached 检出。`run-d-red-methods.ps1` 对三个真实方向/图方法通过（17.056 s）。同一树的 Changed `-PlanOnly` 选中现行求场动作、计划、worker、补偿与安装检查，并继续对未知装配范围保守选取。

`5f712e21` 配对组第三方法在实际 `process_owner.ps1` 中等待进程采样。原处理进程的已绑定创建时刻为 `639318122747039535` ticks，系统查询已无此实例，外层仍列一项 Chrome 活动进程。其父 Chrome 创建于 `639318102133778960` ticks，早于本次绑定 root。实际创建身份及进程树复核后，仅结束了本轮的 unittest Python 及该轮 supervisor，浏览器及父进程在取消后以相同出生身份继续运行。原夹具、运行目录及观测保留。`5f712e21-targeted-red-paired/cancel-owned-diagnostic.json` 记录受控取消范围，外层用时 1204.881 s，exit −1，两项观察到 PASS，第三项中断，第四项尚未执行。首次误收轮询未保留，现有快照可证明该实例被继续错误保留。

进程采样修复位于 `execution/resources/resource_process_support.ps1`。用现场快照分别调用旧/现实现，旧判定 `[63196]` 且失败，现实现确定受管集合为空。外来排除绑定实际子进程创建身份和早于全部绑定根的可证父系，逐级只沿已认证边传播。实际活根、真实孤儿以及缺失、重用或未能确认的父进程仍保留保护。`paired-foreign-lineage/implementation-evidence.json` 记录六个进程族方法（7.905 s）、三个真实托管 worker 回执方法（15.231 s）及两个实 OS 资源保护方法（18.835 s）均通过，使用独立 host SQLite。无主动缩短现有超时、无商业许可证调用。

以独立冻结快照 `86ae3b1b56f419ceabb0c9823b73ce290e0165a3`（tree `44e5dadd19e40f0073fffa50c18742c0e04b2ef1`）串行复验两个未完成的配对方法和装配场公开 Store 冷启动／显式发布复用。`run-d-red-methods.ps1` 的确切命令和 `-I` 实际解释器绑定见外部 `86ae3b1b-targeted-red-paired-and-assembly/deployment.json`。已完成采样进入 Store、失败 prepared 模型恢复并新运行，及装配场 action 共 3/3 PASS，0 skip（unittest 580.525 s，外层 584.953 s）。装配场冷启动 8 个实际受管操作，包括 9 个 frontend 与 24 个 downstream 惰性子进程；分别显式复用当前和旧版已发表场时，各完成 8 个操作且两类求场子进程均为 0。两个已有 PASS 的原配对方法没有重跑。本组含真实 Store、受保护子进程、独立 host SQLite 及完整场清单，受控求场叶用惰性过程。最终 Repository 尚未启动。

该主题生产与测试内容按上述快照整合为 `4afec4993d92cd95a803bd09bdd2aa8b75cd9052` 并普通推送，本地、tracking 和 `ls-remote` 一致。后续同一独立快照串行执行原 IP–MR `test_published_field_and_hs1_reach_real_preflight_without_native` 与 `test_owner_publication_failure_and_source_guards`（追踪生产），2/2 PASS、0 skip（unittest 593.409 s，外层 596.082 s），外部目录 `86ae3b1b-targeted-red-ip-mr`。覆盖实际公开预检、原生场输入绑定、Store 发布及惰性追踪失败／来源保护。旧真实商业端到端的证据等级保持原样。

载波 RF/pulse scalar 原失败方法在单一代码根 `-I` 解释器重现，旧夹具从已迁移后的 `backends/simion/resources` 路径读取 `build_tracing_iob.lua`，2.495 s 失败。该方法现在直接读取现用 SIMION adapter 资源，同一方法 2.641 s PASS，生产代码未改，外部证据 `carrier-scalar-resource-fixture/evidence.json`。

OA 专用冷读校验归 `results.oa_two_zone_products`。通用 `open_artifact` 继续认证清单、终态、声明成员与实际哈希，再调用对应产物的版本约束。N=100/Q8、`sol2/pdset1` 及 SolidWorks revision 30 分别属于现有 OA 运算或适配器身份。真实终态发布的小型夹具验证失败保存模型可读、数据篡改和错误阶段状态均拒绝，另验证 SIMION/CAD 专用约束，连同三项 CLI 到真实 typed 请求的单一出生表映射共 3/3 PASS（1.403 s）。原 4 个 stage 回执函数 AST 保持，迁到 `execution.completion`，共 11 个原回执与历史冷读方法通过（0.483 s）。以上是软件合同。三条独立计算的固定快照原生受控接线、现行已发布模型 CAD 消费和离仓发行仍分别对账。

独立 OA 与装配下游 worker 的受控复验冻结在 `2f8f6c2b736a4d637963ac0b6b371fa4a4f117ba`，tree `0c82ee945ee3c8676795d6e464864d24338037ae`。外部 `2f8f6c2b-targeted-oa-and-downstream/deployment.json` 保存确切解释器和三个串行方法。2 PASS、1 ERROR、0 skip（395.773 s，外层 399.608 s）。独立 COMSOL action 经现行 Store 实际发布、重开，受控原生叶不调用商用求解。新 `adapters.simion.downstream_fields_worker` 子进程实际认证 raw surface 闭包及单一外层释放。独立 SIMION 的首次受控发布到冷读时，由 `component_pa_plan` 产品记录未与发布清单绑定而失败；保留原错误，按 canonical 记录纠正，待只复验原失败方法。

独立 SIMION writer 对全部 18 个已声明产品成员写入实际 canonical 位置和一致的保留角色。强制短路径 junction 的真实清单／终态发布定向通过；删除执行别名后冷读仍以原文件哈希成功。再次冻结于 `6d3d778e140c0b99ed12194b01595cd4edcd26d9`（tree `f85dd0118c93630f956e93cd5a9260a2a1c84610`），只复验前组失败的 SIMION 方法，并串行运行 RF 字段真实 owner 与二次复用方法。两个方法 2/2 PASS、0 skip（184.949 s，外层 188.542 s），外部目录 `6d3d778e-targeted-oa-simion-and-rf-reuse`。两法均运行真实 Store／受管过程和隔离读取，原生求解叶受控。

同一冻结代码另串行复验原 OA 四个理想场／接受度方法及宿主策略身份方法。5/5 PASS、0 skip（225.995 s，外层 228.277 s），外部 `6d3d778e-targeted-red-oa-ideal`。复验包括长路径下实际冻结 Python worker、不同工程策略保持数值身份、外部标量回执及完整母群。该组无需商用求解。新 OA 路由、真实 Changed 计划、历史报告与退役 CLI 缺席均已定向通过；最终固定提交之后运行普通双发行和必要全仓范围。

装配 RF 和静态 operating-world 的求场、发布与失败归 `applications.rf_fields`，数值构造、工作点身份、原生表面核对及命令归 `adapters.simion.rf_fields` 与现有 `field_worker`。原场产品读者转入实际 `field_closure`，真实 claim 归现有 `native_source_guard`，追踪与求场共用。旧 `backends/simion/rf_field_execution.py` 与 `downstream_fields_worker.py` 模块退出。原动态身份、静态 operating 身份、可用产品及历史 manifest 按原值校验；已登记的运行原源码维持字节。43 个纯软件／plain Lua／惰性定向通过，另上段两个固定代码证据。外部 `simion-rf-fields-body-proof.json` 与 `simion-downstream-worker-proof.json` 保存操作、计划、读者及精确 AST 对照。静态场的其他混合编译、数据读取保持实际具名关系，商业计算仍按最终选定范围验证。

已删除 OA 总控、三个旧阶段及相关执行 profile 与旧 MATLAB 启动器的活动源。当前授权材料由 `workflows.oa_tof_design.design_inputs` 解析，三项独立计算由 `calculate` 提交；历史失败提取继续走实际只读 guard 和报告 API。原历史 v1 campaign 字节 SHA-256 `34E14B4C5C18D9CCFB5DD729FF7325087D1CD42CD50B9B68CB9BE680A6B68ABE`。v2 普通作者表拒绝原 profile 和 stage graph 键。现行 `--selection-id` 只写普通原子回执与冻结输入，逐计算由实际 Store owner 发布。原 `--receipt` 保持历史只读，当前用 `--selection-receipt` 核对真实记录，缺失、失败、取消和篡改保留真实状态。25 个定向方法通过（35.293 s），另 1 个同组方法增补状态和篡改断言复验通过（2.797 s），共同覆盖现行三产物直接接线、先前产物保护与一次失败后停止剩余行。项目注册表 `--check` 通过。发行探针将实测旧命令不可启动。

CAD 公开请求须有已成功同步且实际 GUI 保存完成的上游模型。失败的 raw 模型仍可由只读产品接口打开，CAD 在调用其执行 owner 前拒绝。CAD writer 将报告和部件清单声明为证据，将原生模型和零件按实际角色绑定单一 canonical 记录。固定 `632b4652cfe38c19ec55eff8746f6304f6902845`（tree `c746de0cbd797ae6993e20da699a2608b0bb392e`）通过公开 `calculate`、已发布 Store 源、实际短路径受管 writer 及离开执行上下文后的严格冷读，1/1 PASS（78.136 s，外层 80.591 s）。前一私有快照 `a87c1fe8` 漏纳入 COMSOL 测试夹具而在加载阶段报错，原日志保留；补入已验证夹具后两次的生产文件一致。本次原生导出叶用明确的惰性文件，实际 SolidWorks 重开待最终证据。

IP–MR sampled 装配场的五项来源／Store／复用／发布职责归 `applications.ip_mr_fields`，真实碰撞、背景、IOB 物化和共享 priority 投影归 `adapters.simion.ip_mr_field_transport`。追踪与场生产调用同一 projection，旧 `backends/simion/ip_mr_field_execution.py` 删除。原 native preparation 操作和规范发布尾部 AST 比对等价，冻结记录保存两项现行真正源码。三个 fail-closed 小方法、隔离导入、实际选测和 AST 对账通过。已经验证的 3 个长 IP–MR 方法由最终同版发行／整仓覆盖迁移入口，不单独重复。外部 `simion-ip-mr-fields-proof.json` 保存具体条目。责任清单生成 1477 条。

D6 集成版本 `9a49323fe55738fc4a3b9f402cdd440100178cf6`，tree `1bbece601b007d1f3a986511344d153c50f670a4`，当时本地、tracking 与远端一致。Repository 在干净检出 `C:/Users/Liao/msd6/9a49323f` 启动，4 worker／16 logical，解释器 `D:/msplatform-d-validation/repository-gate-python311/Scripts/python.exe`。外部 `9a49323f-isolated-repository/deployment.json` 保存验证命令与冻结路径。该版本已出现 OA 选测的四个失败方法。按评审将整仓运行受控取消，保存 `before-cancellation/`、原日志和 `cancellation-verification.json`。观察快照为 6 PASS、4 RUNNING、41 PENDING、12 NOT_APPLICABLE，两种离仓发行均无验收终态。取消后核对已登记进程实例及实际启动路径，无残留进程。独立诊断账本的历史记录保留。安装路径／依赖方向 17/17 PASS（18.635 s），IP–MR 选测／安装片段／实际冻结依赖 23/23 PASS（208.200 s），责任清单 1477 条通过，均归该集成范围。

OA 三个现行 campaign 选测失败方法定向复验通过（28.527 s）。三个 detector census 源路径的实际消费选测在同一方法复验通过（9.824 s）。现行 OA 项目说明更新为三个独立计算；旧聚合测试和旧 owner 从现行选择预期去除。

用户追加的 D 轮阻断条件覆盖所有仍能执行的旧架构、名称及近似变体。按 DA06、DA07、DA08、DA09、DA19 审查 actual callers、动态子进程、安装模块和资源、配置分支、门禁与现行文档。历史冻结字节和第三方固定标识只允许精确隔离读取；每项列证据。参考 `recipes/reference` 四个 TOML 只是作者配置，`run` 与 `run-batch` 均进入公共 `calculate`，`validate` 只解析、预检。MR study、OA radial、配对已接入的旧职责、静态场及 SIMION 技术路径、OA 本机 Candidate 命名和其它仍在运行的控制器有实际消费者，继续按科学、执行、适配和读写职责收口。正式全仓前先提交固定 SHA、迁移账、双发行内容账和新旧入口正反例供独立复核；复核后再启正式 Repository。

### D2 RF ION11 解析器阶段提交

独立阶段从 `8484ba564` 的固定检出整理 RF 的 ION11 原生格式读取。`adapters.simion.rf_ion11_source` 接管原文件，SHA-256 `84f44f86dfc78ae5accf23dfb2fe698bc125caa0e310c728c560a8f93a8266f0`，解析实现原字节一致。实际活动 PowerShell 冻结和 Python 消费者引用同一当前模块，旧 `backends.simion.rf_ion11_source` 无法导入。只读历史输出和 witness 保留。

在独立来源环境执行 `python -I -B -X utf8 tools/repository/gate_unittest.py --stage RFION11Stage tests.contracts.test_particle_state tests.components.rf_multipole_ion_optics.analysis.test_rf_event_original_witness`，12 个唯一方法和 36 条子记录全通过，21.201 s，零跳过。涵盖独立 6D 对照、冻结 PowerShell 来源、原正反例和隔离执行。原始输出在外部证据目录 `architecture-d-20261202/stage-ion11/targeted.log`，结构化收据 `outcomes.json`。此提交保留原科学调用，剩余 RF 应用执行和来源准入继续迁移。未运行商业软件与 Repository 门禁。

### D2 COMSOL 追踪投影与阶段接线

独立阶段从 `c28c6872` 调整 COMSOL 通道。`adapters.comsol.assembly_trace_inputs` 投影原装配、粒子和脉冲输入，`applications.comsol_tracing` 负责现有阶段编排，旧 `workflows/comsol_tracing.py` 删除。现行原生调用保留具体 COMSOL 接线的实现 SHA，所选应用变化使对应阶段失效。

固定检出以 `python -I -B -X utf8 tools/repository/gate_unittest.py --stage ComsolTraceStage tests.contracts.test_comsol_workflow tests.contracts.test_comsol_native_example` 实测 6 个方法、5 条子记录全通过，2.230 s，零跳过。原输入与 10 条实际阶段缓存项保持，见 `comsol-tracing-seam/parity.json`。此阶段外部证据在 `stage-comsol-tracing/`。未运行商业软件与 Repository 门禁。

### D2 粒子释放、SIMION wire 与历史初态读取阶段提交

本阶段在 `51d1cf4061d17fc5ca59777f68973bc8cad5a3e4` 的独立检出处理原 `backends.simion.source`。
原始出生母群、时钟和坐标由 `particle_release.source_rows` 处理。
`adapters.simion.particle_source_wire` 呈现 FLY2、Lua 时钟、单位转换和原生源行，
`adapters.simion.lua_serialization` 提供确定性 Lua 数字/值。
`results.recorded_source_state` 冷读真实旧初态表，不启动新运行。
11 个保留函数的 AST 与阶段基线一致，RF checkpoint PowerShell 及冻结源引用同步，旧模块缺席。
未使用的旧列定义删除，保留现行实际列定义及原始数据。

在干净父检出的独立 Python 依赖环境运行
`python -I -B -X utf8 tools/repository/gate_unittest.py --stage SourceWireStage tests.simion.test_particle_source tests.contracts.test_dual_cone_particle_data tests.contracts.test_simion_trajectory_analysis tests.workflows.single_reflection.test_single_reflection_program.SingleReflectionProgramTests.test_installed_serializers_and_neutral_lua_validator_keep_exact_legacy_protocol tests.contracts.test_installed_scientific_core.InstalledScientificCoreTests.test_installed_sections_resolve_shared_imports`。
24 个唯一方法、26 条子记录全通过，11.181 s，零跳过。
原始命令、收据和来源在仓库外 `architecture-d-20261202/stage-particle-source-wire/`。
旧装配阶段、通用 PA 缓存及 OA 整合留给各自主题。未运行商业软件与 Repository 门禁。

### D2 运行依赖声明与 SIMION 飞行资源

当前冻结依赖由 `execution/resources/runtime_dependencies.json` 和既有冻结机制承接。声明 schema 4
采用 `runtime_dependencies` 角色，旧声明不进入新冻结。原已冻结记录保持原字节。
SIMION 前端飞行资源位于 `adapters/simion/resources/frontend_flight_support.ps1`，
移除两个原路径，现有消费者读同一声明，实际飞行和观察协议沿用原实现。

独立检出 `stage-runtime-declaration` 的 `targeted.log` 记录 4 项（9.495 s）通过，
涵盖声明重复字段、旧 schema、来源边界及实际两个消费方的冻结入口。原 `frontend-support.log`
一项通过，另一个方法的两个子例受测试脚本查找旧资源深度影响而失败；修正真实测试调用后，
`frontend-support-route-fix.log` 记录三个继续执行与重放方法复验通过。
本段仅含资源及声明切换；配对和 OA–MR 的生产入口退役由对应条目记账。

### 已切换链的四列索引

以下索引定位当前 owner 及仍在用的遗留边。发行证明以 Repository 所保留的双安装结果对账。

| 原职责 | 实际新入口与 owner | 已实际退役 | 仍有引用及原因 |
|---|---|---|---|
| 参考追踪配方 workflow | `compute.reference_trace`、现有 DOP853 与 Store，CLI 和两份普通参数研究共用 | 旧 `workflows/reference_tracing.py` | 域 schema 和冻结输入适配保留，历史运行按原数据读取 |
| 原生 trace 公开请求/技术角色 | `compute.native_trace.NativeTraceRequest`、原执行 owner、`results.trajectory_product` | 旧 workflow 类型导出、三个当前轨迹 writer 的 `backend` 字段 | 旧 v1 冷读原 `backend`；field bundle、solver、wire 分角色，有些尚需迁移 |
| 跨组件末态变新源 | 原出生 `particle_release`、连续装配、合法完整粒子批和冻结历史观察读取 | 通用 `HandoffResult`/writer、旧 source 参数、独立 IP 注入、IP–MR 匹配 writer 及现行 `state_handoff` | 历史母群、时钟、导出只读；同一批重放及有真实身份的模型前驱继续支持 |
| OA/TOF 复合 provider 与整机编译 | 当前独立 OA、TOF 实例及 Assembly，几何/理想科学/STEP 同一成员来源 | 旧 composite 注册、作者和关联编译分支，旧 `compile_frontend_geometry` | 封存 plan3/5 输入用于精确旧验证；活动分体 scalar-world 支持另有边界 |
| OA 候选独立编译、探测、N100、CAD 与接受 | 共享 OA 设计与原出生输入，三个独立 `calculate` 请求发布实际产品；现行作者选择回执引用产品 | 旧 aggregate、三段专用生产、外层 campaign Run 和总体 profile；前面列出的独立旧脚本及重复资源 | 独立径向研究、封存 detector、旧 v1 作者表和回执只按各自合同读用；SW SLDASM 与 Assembly STEP 分属真实产物 |
| 外部几何、求解资源及 PA | `adapters/cadquery`、`adapters/solidworks`、`adapters/comsol`、`adapters/simion` 的真实操作和冻结来源 | 整个 `exporters` 根，多批已列明的旧 COMSOL、SIMION 技术模块与资源 | 剩余 `backends/simion` 和 COMSOL binding 中仍混有装配/调度/lineage，需继续拆分 |
| 装配求场与已发布场复用 | `applications.assembly_fields`、`rf_fields`、`ip_mr_fields` 负责真实 Store 发布；SIMION 计划与 native worker 分离 | 旧 `field_execution`、`downstream_fields_worker`、`rf_field_execution`、`ip_mr_field_execution` 四个 backend 模块 | 实际模型、场来源认证、PA 计划与部分追踪仍调用账内旧组件；保留的历史记录不重新发布 |
| 双锥气场及 paired 静电 | `GasFlowRequest` 与 `PairedStaticFieldRequest`，现行共享入口和同一 Store owner | 双锥 adapter CLI、旧配对 COMSOL 准备入口与配对直接 wrapper | 已完成样本、保存/失败 prepared 原生文件使用其独立精确冷读与恢复，不继承未验证资格 |
| 工程粒子与分析表 | IP 规范粒子表、谱网格/混合谱/配对观察 Parquet，显式选中观察导出 | 默认粒子 CSV/整表 JSON 镜像中的已列明写手与当前消费 | 原生 Lua/COMSOL 输入和必要的可恢复 wire、轨迹采样、完整归档及独立图因真实用途保留 |

### D 逐项核对（集成中）

下表区分已取得的证据和仍需完成的验收。最终 D6 运行以一个固定代码提交绑定，不合并不同提交的通过记录。

| 编号 | 取得的证据 | 尚需对账 |
|---|---|---|
| DA01 | C0 真实点位原件、两份 manifest、逐分量实算及深路径原 observer 回执重读。C-F02、03、04、07、08 已有定向实修证据。 | C-F01 的完整 OA 旧主干、C-F05 当前文档与 C-F06 IP vendor wire/规范产品边界。原 C FAIL、SKIP 按原范围留存。 |
| DA02 | 公共 AMU/e 跨语言来源、N₂ 身份裁决、OA 数值重算、现行三物种解析/冷读及源合同。 | 以最终发行和适用 native 配置确认。 |
| DA03 | 在真实 Component 预检及 STEP 准入调用上验证支持与拒绝。 | 各已存在求解域仍按实现分别列出环境、能力和验证范围，未知模式不授资格。 |
| DA04 | OA 二区实际公共 `PiecewiseUniformField` 和 DOP853 与独立运动学结果对账。 | 最终发行复验；任意几何、RF 理想推广和商业精度仍未验证。 |
| DA05 | 分体 RF/OA/TOF 的几何、几何求场投影、追踪准入、真实 detector STEP；联合理论及 MR 适用性已归具名科学 owner。 | 完整同版装配的 native 场与追踪、分体 scalar-world 未支持范围。 |
| DA06 | COMSOL/SIMION/CAD 资源和多条真执行路径归技术适配器，旧 `exporters` 根删除，公开探测器角色 v2 独立于历史 v1。 | `backends` 中真正混合的 SIMION 编译/执行和 COMSOL `static_field_binding` 尚在；其余自有 `backend` 字段按字段语义迁移。 |
| DA07 | 公共 `calculate` 可真实提交参考/原生追踪、解析场、CAD、OA 设计与探测器、双锥气场、Wehnelt 等，两项普通作者研究共用参考内核。 | 仍活动的专用请求/父容器逐链退出，已有能力继续验证。 |
| DA08 | 联合 OA/反射器模型、MR 科学策略、静态场适用性、数据解码/分析及现行 AST 具名边已有证据。 | 所有剩余混合 owner 的实际依赖及调用审计，尤其 OA aggregate、RF–IP 与静态场 lineage。 |
| DA09 | 旧 composite、OA 总控及外层 campaign Run、四个装配求场旧模块及列明的生成器、旧阶段和入口已实际删除。 | 以最终发行实测旧入口不可启动，并对照仍留用的独立研究、其他生产路径及历史冷读。 |
| DA10 | 通用重释 writer、公开旧参数、IP 注入和 MR 旧匹配退出，当前作者拒绝旧边；合法分批/历史冷读保留。 | 最终安装负例和同版连续 native 抽查。 |
| DA11 | `particle_release`、公共追踪动词、MATLAB RF 自有字段、配对 `field_sampler`、静电 `field_solver` 及探测器归档角色已有定向证据。 | 剩余活动名称以具体域角色为单位核对，真实第三方 ABI 与封存字节保留。 |
| DA12 | 公共粒子产品冷读、规范谱及配对观察单份 Parquet、IP 生命周期规范表和诊断消费。 | 完整 native wire、结果源和局部工程观测的格式逐项账；未移除仍参与恢复的真实文件。 |
| DA13 | 共享峰宽/校准，谱、RF 输运、配对统计、粒子解码与图拆分已有实际调用及对照。 | 剩余具体研究分析 owner、产物选择及缺失观测范围。 |
| DA14 | 单 Store，真实 worker 保护与回收、缺件局部重建，合法剩余预算和失败保留已有软件证据。 | 最终集成范围验证。 |
| DA15 | Kimi 原显式失败保留，选测定向复验；移除 13 个重复义务及两个重复阶段，无关键路径加速结论。 | 同版必要 Repository 的实际调用、唯一检查、重复、skip、wall 与范围。 |
| DA16 | 两类发行所需正反向探针已持续补接，嵌入片段、真实源行为与隔离导入已有小验收。 | 普通 wheel 与 sdist 重建 wheel 的同代码离仓真执行尚未完成。 |
| DA17 | 本机实际 SIMION、MATLAB、COMSOL 可定位；已有真实单实体 STEP、plain Lua、MATLAB 软件以及真实惰性子进程证据。 | 同版真实小 N Fly、CAD 冷读及适用商用环境边界。历史和 stub 不能授新资格。 |
| DA18 | 当前开发标准与 README、Store 布局和操作指南已更新，并通过导航结构检查。 | 活动能力、命令、数据说明随最后消费者和最终文档复验。 |
| DA19 | 上述主题逐项记录入口、删除、所有权和保留消费者。 | 最终完整四列表须与安装证据、剩余实际旧路径一一对应。 |
| DA20 | 主题提交逐步普通推送，保护 Kimi 原目录与证据。 | 最终 CLOC 全口径、代码和文档提交及实际远端校验。完整 M06–M08 留待后续。 |
| DA21 | 产品积/zip/显式对、固定/冻结参数；MR Jacobian/回退、气场前解及现有批 replay 有各自定向。 | 其余仍活研究的真实适用范围、停止和结果选择证据。 |
| DA22 | 参考场的既有 P 与生成规格可走同一计算，另有多类直接能力及已存模型/样本接线。 | 按最终代码重验代表性交叉衔接，未验证的原生组合单列。 |
| DA23 | 既有 claim/Store 保留，已有 P、失败恢复、实际完整批复用和缺件重建定向证明；重分析可在已回收原生资产后进行。 | 绑定最终候选并明确缓存失效与技术失败范围。 |
| DA24 | 已移除多条默认 CSV 镜像并保留唯一科学产品引用，原记录维持。 | 其余 active writer、外部 wire、历史原尺寸资产与 active 恢复用途的逐项保留账。 |

### C 独立验收逐项接续

以 `acceptance_report_C.md` 第五节的状态为起点。D 当前补证不改写 C 的原始结论。

| C 条目 | D 当前证据边界 |
|---|---|
| CA01 | 五点 OFF/ON 十行原件、支持域与 manifest 已独立重读，报告四分量残差。原 COMSOL owner 失败状态及无误差阈值决定维持。 |
| CA02 | 原 bind/ACK 未启动结束与中断状态证据保留，D 复验受管失败发布及已有 Store 保护机制。 |
| CA03 | 原 remaining 预算及实际 Store 独立定向有证据。C 独立审查中未跑的 5 个 Windows 用例仍按该审查范围记录。 |
| CA04 | 原深路径修复后 observer、Store 和来源身份已另读；D 的真实冻结谱重分析补充可观察执行证据。 |
| CA05 | D 消除旧 OA `u` 选择及手抄活跃常量，公共 N₂、单位与科学输入依据保持。见 C-F04、DA02。 |
| CA06 | 原 MR/IP/双锥规范名保留，旧 composite provider 退役。OA 旧专用入口与自有产品角色仍分开核对。 |
| CA07 | 共享独立计算现已接入多条真实链，OA 总控和原生能力边界仍列 DA07/DA09。 |
| CA08 | 通用、独立 IP 与 MR 的旧重释放生产、参数和现行作者边退役。追踪仍保全原出生粒子、时钟、母群与合法分批。 |
| CA09 | 公共初态、事件、终态与轨迹的已有冷读证据和现行局部 typed 产品；工程观测与整套粒子链资格区分。 |
| CA10 | 实际生命周期、worker 来源锁、claim、回收、缺件与失败保护已有定向回归。 |
| CA11 | 普通 candidate 科学分支保留，原全仓 Candidate/Formal 等级退出；OA 旧总控按实际执行继续核对。 |
| CA12 | 旧发射、composite 和多条旧生产路径已删，OA 剩余工作按 DA09/DA19 对账。 |
| CA13 | 原门禁记录保持原范围。D 通用选测已定向复验；最终 Repository 尚未执行。 |
| CA14 | D 发行探针涵盖新行为与旧包/模块/参数/资源缺席；等待固定代码两种发行实际执行。 |
| CA15 | 当前 README、开发标准、部署/装配/迁移导航已重对账。最后活动入口及文档交付仍需检查。 |
| CA16 | 原 C 与 D0 的 CLOC 记录保持原代码范围；D 最终同口径统计待固定提交。 |
| CA17 | D 主题提交与远端正常同步记录独立于已结束的 C 交付分支；交付时复核真实远端、工作区及版本。 |
| CA18 | 保留正离子、负离子、电子的 signed charge、身份、质量、权重及独立 E oracle。未支持的 native/碰撞组合不授资格。 |
| CA19 | D 按主题实际开刀，最终四列包含已删除和仍活的旧入口、原因与安装证明。 |

| 原发现 | 本轮接续 |
|---|---|
| C-F01 | OA 旧总控、三段执行、外层 campaign Run 及原专用执行入口已退出。三个独立公开请求和历史回执已定向，最终商业接线与离仓待验。 |
| C-F02 | D1 代码及定向闭合，最终检查普通发行拒绝和连续追踪。 |
| C-F03 | 当前 composite 注册和生产删除，原历史父数据只读。 |
| C-F04 | 单一常量权威和可复核的数值变更已验证。 |
| C-F05 | 当前文档已更新，最终命令、状态和导航继续据实复核。 |
| C-F06 | 规范 IP 后处理已切换，现有 raw Lua wire、回收和原生范围另列。 |
| C-F07 | 实际分体 STEP 准入、命名及单实体 CAD 冷读已通过，适用最终装配继续实测。 |
| C-F08 | 自有 RF 终态字段版本化迁移，严格旧 MAT 冷读。MATLAB 首次有效定向 12 项，资源移动后另运行 4 项。 |

## 当前批次 C 检查点

C 已按用户 2026-11-27 指令实际启动；用户随后更新整个执行包并清除原Goal，现已用新版`goal_prompt_C.md`原文重新设置同一C任务Goal，绑定完整`implementation_plan_C.md`和新增`architecture_convergence_C.md`。当前合同为C-r2、C0–C7/CA01–CA19。追加决定`user_decisions_C.md`（D-C01–04）优先于冻结附件旧建议；用户本会话的C0“报告残差即可，不设置阈值”决定继续优先。A/B正文保留为当时执行记录；本包独立验收对B的结论是带整改项接收，不能沿用下文旧交付的无条件BA闭合措辞。

- 开工 HEAD 与包审计相同：`78144e456f6141374853233e958b2b91723ea54f`；B代码`90d6d5e8`。分支`task/architecture-migration-20261126`跟踪同名origin任务分支，远端为Bibibabibobi96/mass_spectrometry。无审计后代码增量，不reset；21个已有tracked M实际diff为空，原未跟踪artifacts保留。
- Agent 0集成/共享合同/命名/迁移页/Git；Agent 1 C0-01真实仪器V/E；Agent 2 particle_release与三类Species/参考冷读；Agent 3 C0-02/03；Agent 4 C0-04；Agent 5气体冲突/唯一数据导出；Agent 6不可达旧生产体退役。共享文件单owner，Git串行。C0-02/03闭合前不扩大native并发。
- C0正在实施；两个原存储probe只作旧缺陷证据，新复现另存外部C证据根，不覆盖recorded结果。B0四项不重做。真实点验只复用已求OFF/ON资产，不重算整场、不改pulse/birth追命中。
- 气体统一允许有依据的科学输入修正，独立版本/缓存影响与纯改名分开；IP proxy不能证明独立物种，HS1示例截面不冒充N2标定。正/负离子与电子身份独立，不靠电荷符号或小质量猜类型。
- C0-02/03/04已实修并定向验证；C0-01按用户后续“报告残差即可，不设置阈值”决定交付实测，不授场精度资格。其余CA继续按实际实施/证据闭合，尚不称C全部完成。未启动M06–M08或大型研究，不合并主线。

### C-r2 更新接续与实际工作区

已重读更新后的所有根文档、三份冻结审计、probe源码及证据说明；全部26文件只读加载，JSON/日志程序化核对，manifest列出的25件bytes/SHA均相符。外部读取凭据为`C:/Users/Liao/msplatform-artifacts/architecture-c-20261127/c-r2-package-reread.json`；Goal SHA `df877b996e68660d82d0b531975bcaeb1833b562046b2075cd5f6633f59df7e2`、主计划SHA `dd9a131f82571265bbb6eabe3fec281c58cc64d2d744e7f2c366bb37aee782aa`、新退出细则SHA `27ae4fe2220732d854be5d08a40919fb5e4ede0e8a50434abaaa322cfe056f24`。旧175次调用/22skip仍只属于B独立验收；两个旧probe未覆盖、未当修复PASS、未原地执行。

此次更新时HEAD为已普通push的`095f9a05`，此前C提交依次为`1b77f612`（guard后死体）、`6ba108fd`（C0软件）、`a3681dfc`（两失效PS退出）、`b407afcf`（修正提交边界）、`095f9a05`（host完成验证归owner及C0点验记录）。`a3681dfc`暂存时误夹带在途sweep的两处测试路径，`b407afcf`已恢复已提交旧路径；工作树新版路径完整保留供其完整主题提交，不reset或覆盖在途实现。C-r2生效后这些早期拒绝壳/旧owner过渡保护均不得称最终退役。

当前在途代码包括：particle_release/三类Species及参考schema3、native schema2显式registry；唯一电子/N2/HS1/SDS数据与GasEnvironment/IP消费者；project/request/profile/plan v2退出总等级；Store原位native stage与真实进程保护；recorded v13及IP/MR旧支路收口；诊断source认证拆入execution。各自已有定向软件证据，但尚无C最终普通发行/Repository/新整合native证据，不能写全C验收通过。原有研究资产、冻结历史及其他工作全部保留。

### C-r2 旧职责接管与删除状态（滚动对账）

| 旧位置/表面与实际能力 | 唯一目标职责/实际新入口 | 当前切换与已删除项 | 仍有引用及理由/退出条件 | 证据边界与状态 |
|---|---|---|---|---|
| ion_release包/函数/role/schema/资源；源采样与身份 | particle_release、contracts.species、规范结果reader | 物理包与tests已移；外部完整imports、精确动作符号/NAME token、作者spec及schema/资源在途切换；无旧活动包别名 | 精确schema1 receipt/原CSV只读decoder，不能调用旧sampler；部分当前fixture/冻结资源仍待同步 | 三类非零E独立解析/冷读及源定向已测；双发行尚未测，未闭合 |
| single_reflection_flight总包；recorded源认证/追踪与后端序列化 | particle_release源、Recipe冻结、backend适配、公共native_tracing | v13显式kind仅过渡；Agent4开始直接接公共Recipe，不调用旧包 | prepare/recorded_birth及registry/PS仍活，成熟源码须拆给真实owner后整包/脚本退出 | v13与旧版本软件测试不是CA19；未闭合 |
| prepared_joint/FullJoint/accelerator_interface；准备、局部源、连续演化/分析 | Assembly/场准备、particle_release局部源、tracing、results/analysis | 跨组件终态重释支路已在途删除/拒绝；已有原出生IP/MR后端为实际复用基础 | 旧PS/profile、准备/研究/import仍活；不以guard、prepare-only或历史标签豁免 | 公共Recipe观察/HS1/原出生接线正在实做，未闭合 |
| oa_candidate/oa_formal；局部whole-Fly、响应/补偿、验证/发布/恢复 | OA领域算法、公共Study/tracing、analysis、Store/execution | grade v2合同在途完成；diagnostic source认证已拆到execution.diagnostic_inputs，两个PS直接使用 | 其余旧controller、runtime/validator/publisher、命令/profile仍活；Agent1/6分职责拆并删除，不能整体换名 | 旧Verify/Publish/Recover软件通过仅表能力保持，不是新owner接管；未闭合 |
| execution旧native容量/产物管理及source桥；登记/发布/回收/恢复 | ArtifactStore与保留的通用execution进程/host机制 | 新scope稳定路径原位stage、claim/binding/真实短OS进程；历史sourceguard已移除旧ledger调用，纯原manifest及OS文件句柄只读保护 | 默认旧owner/ledger/retention/恢复仍活；21生产模块调用需切换后删管理体，只保留精确历史文件读取 | 基础原位crash续发已测，真实native产品闭包/全部caller未整合；未闭合 |
| tests中两坏producer与有用场诊断sweep | 公共Study；analysis诊断+execution认证/当前Store | 两坏PS已删；有用sweep/旧矩阵共用新source认证，不复制第二算法 | normal native仍待当前Store接线、旧runtime私有引用必须退出；不能为拒绝测试复活已删脚本 | AnalyzeOnly正反/0hit null软件证据已测，normal/native未测；未闭合 |

表中目标不是一对一新包装；所有CLI/API、schema/registry/profile、动态资源/生成器、安装包、测试与当前文档均须同步。精确历史/第三方例外只解释/返回数据，不得启动旧producer、调度或旧登记/发布/恢复/GC。当前任何未解释的旧活动路径均为未通过CA19；上述在途表不代替实际整改。

### C3 原位 native stage 与历史只读保护基础

`ArtifactStore.inplace_asset`在最终稳定asset路径登记publishing并持writer/claim，原生manifest内绝对路径不因发布重命名失效。现有`execution.owner.managed_native_store`作用域将每个stage claim与父run原claim/reservation一起交既有进程binding；不为此新建host调度或第二GC。Store scope下RunSession不取得旧容量lease，PowerShell仍逐条独立核验immutable_input_records并持OS不可改/删句柄。真实落盘后沿C0同一account回调减少remaining；成功/失败分别seal，未知writer保持publishing且不可当成功缓存。

失联恢复只通过同一execution owner验证原request/config/terminal/完成回执与binding，取得writer OS锁后重放Store原子终态；成功不降级、真实失败保留原因并非缓存，两次无新增副作用。仅父锁释放但无绑定/原生完成事实不允许猜停止。已删除任意reason直接标失败的试制恢复入口，避免成功terminal到seal之间崩溃后回退。

历史`native_source_guard`不再调用`capacity_decision_lock`/`resolve_consumed_run_capacity_owner`，不创建历史根锁；先持原manifest的精确OS句柄，再逐config/product原record取得并验证句柄，最后验证terminal/product。缺件、篡改或删除竞争失败关闭，读取前后原目录字节/清单不变。Store产品使用唯一claim；明确`ground_source_reference`外借payload须逐路径/bytes/SHA等于已保护来源，未知外借闭包拒绝。

实际软件验证：Store+历史sourceguard完整29 PASS/7.885s；必要成功/失败terminal到seal崩溃与活/未知writer4 PASS/2.546s（有重复方法，不另当全新覆盖）；真实Windows短child+OS输入不可写保护PASS/10.272s，真实invalid-image未启动→failed证据PASS/6.483s；四项stage/source组合PASS/17.583s；显式旧源借用保护PASS/1.159s。命令结果来自本轮工具记录，没有虚构独立stdout日志。Ruff/diff PASS；未新增商业原生运行。默认旧owner、旧retention执行及全部生产caller仍待接管/删除，C3/CA19未完成；此基础提交不是最终退役结论。

### C1 唯一物性数据与电子质量修正基础

数据唯一权威为`physics/data/{reference,electron,nitrogen,hs1_example_assumption,sds_model}.json`，中性导出在`contracts.particle_physics/gas_species/gas_environment`，`physics`公开同一对象；旧`physics/reference.py`实际删除，无同义species壳。N₂采用NIST WebBook相对分子质量28.0134，kg/mol由现有u和精确Avogadro常量推导。IP proxy指压力场，归同一`n2`身份；0.370/0.364 nm均实际用于有效气体直径近似，不能以COMSOL/SDS名字不同豁免，统一选NIST-hosted来源的0.364 nm。旧0.370→0.364的Kn/MFP比例变化为(0.370/0.364)^2，属授权科学输入变化，须数据版本/SHA改变缓存；气体真实消费者仍逐个接线，尚不称全部统一已验。

HS1的2.27e-18 m²保留为原SIMION helium/~200u例子的未标定粒子对假设，不再命名为N₂固有截面；不是N₂/524u或电子碰撞资格。电子kg值沿用CODATA2022，u由仓库冻结2018u推导，0.0005485799090441→0.0005485799098091511 u；电子枪作者、profile和resolved实际修正并更新来源版本，原run不改。独立科学输入改变与纯软件改名分别记录。完整来源notes外部`gas-unification/source-notes-working.md`，机器JSON含直接来源与适用限定，最近电子枪PROJECT写入该修正。

新数据加载必须闭合真实冻结运行：`execution.inputs.enumerate_python_sources`静态读取各模块literal `FROZEN_PACKAGE_RESOURCES`，将其唯一JSON加入原source closure，不执行模块、不建第二数据表；冷隔离导入、缺件与篡改负例已覆盖。reference数据SHA由同次捕获bytes导出`REFERENCE_DATASET_SHA256`，不改B的CONSTANTS序列化/版本；后续消费者须校冻结record与实际导入数据身份，不能把第二次读取的新源与旧内存值混绑。IP/双锥环境与native views不在此基础验收内；当前WIP尚未最终安装/原生验证。 本单元按独立暂存源码树`756722d39dc0a397d384be8dc055f302f2968de1`验证，实际从仓库外源码快照运行：物性/数据/冻结/电子枪48 PASS（35.091s），注册表/科学边界35 PASS（14.815s），未夹带C4 schema2与组件命名WIP；这是源码测试而非普通发行安装。

### C-r2 OA 跨求解器历史验证器实际退出

原`workflows/oa_formal/verify_formal_validation.py`已删除，不保留CLI/转发。精确v1–v5历史格式由`results.cross_solver_history.read_cross_solver_record(config_path, artifact_root)`校验原输入/来源身份；逐字段metric一致性比较真实拆入`analysis.cross_solver_validation.validate_cross_solver_metrics`。既有`verify_reference_analysis.ps1`直接调用新reader，结果仅证明历史记录一致，不重新授Candidate/Formal总等级或仪器误差资格。未知schema失败关闭，原1e-10/1e-12只用于记录内metric表示一致，未改变C0不设阈值决定。

Agent1定向新旧消费者16 PASS（11.302s），最后未知版本拒绝补验3 PASS；新模块无producer/owner调度。安装副本检查不等于最终普通wheel/sdist；旧OA其他publisher、recovery、补偿与大型资产暂未因此被宣称退役。新增依赖绑定复用现有machine-contract职责，不增另一阶段。

`78144e45→00c6d23c`规范CLOC 2.10已完成：total code 618524→618732（+208），production 303823→303458（-365），tests 314701→315274（+573），unclassified 0；完整各语言files/blank/comment/code、功能表和过滤口径在外部`c3-store-cloc-C-locale.log`。首轮Perl因继承的C.UTF-8 locale产生warning而失败，未算PASS；第二次仅对子进程设C locale重跑相同口径PASS，未改过滤或实现。

### C-r2 组件规范身份与公共运行职责拆分（WORKTREE）

规范命名主题采用`2823fa42`的独立源码快照，仅抽取命名/路径/安装声明/生成registry及历史身份必要变更；未把工作区的气体science v2、粒子schema3、旧工作流分解和各Agent其它在途补丁混入。实际原样移动3个component与其component/assembly测试共8目录；当前作者请求另存`ip_mr_current_requests.json`，原LP60历史夹具不改。独立快照48项合同初次47 PASS/1 FAIL：漏更新包内new-run identity派生JSON；用现有生成函数更新后该唯一失败方法PASS（0.028s），不改物理校验；新增IP历史选择方法PASS（0.015s），默认当前continuation不借用旧身份、显式history只读原字节。完整普通安装留到最终必要节点，此命名单元不称CA19退休完成。 随后Changed selector两方法中一项暴露已提交C1删除`physics/reference.py`后遗留的过期测试路径；改为实际中性常量owner并补同一catalog精确依赖后，两项针对性检查PASS（2.377s），未恢复旧wrapper。独立源码快照文档gate初次因无Git metadata无法枚举，补临时验证库metadata/longpaths后StructureOnly PASS（322 files，0 errors）；该临时库不属于任务tracking分支、无remote。

三组件与对应测试目录已实际迁到`multi_reflection_tof`、`ion_processor`、`dual_cone_tandem_quadrupole`；当前源码、跨语言资源、配置、机器registry/profile、打包和文档的完整旧ID按精确映射切换。原生模型的实际双压力区、平行镜双条带等结构未删除或捏造为新variant。3份原`00c6d23c`之前的版本化project描述符以原字节冻结到`docs/history/projects/<规范名>/retired_projects/<原ID>/config/project.json`，当前描述符严格绑定原commit/bytes/SHA；原旧history与研究资产不搬动。旧身份仅可历史读取，不注册能力、不作为新run别名。历史README仅修可变导航链接，冻结报告/manifest/old_witness/原LP60请求字节未改。外部精确改动备份与映射为`component-names/mapping.json`。

公共`recipes.__init__`现在独占`SimulationRecipe/load_recipe/validate_recipe/assembly_name`与一次外部TOML读取；`recipes.reference`只负责编译/核验参考科学输入，不再兼任native总路由。公共`workflows.tracing.run_recipe/inspect_results`接同一已捕获author bytes，按实际schema选择native或reference实现；`reference_tracing.run_loaded_recipe`只保参考缓存/数值工作，跨backend批结果合并体实际移到已有`results.model.merge_trace_batches`。CLI及当前调用方同步，不留旧通用函数转发壳。

真实验证：project registry生成成功，8个当前项目；registry/历史身份/科学边界联合47 PASS（17.183s），新增3组件当前发现/旧包不可import/旧身份新run拒绝同一方法PASS（3.623s）；公共入口拆分后的参考作者/参考运行/三类Species/科学边界32 PASS（22.104s），含单次author读取后外部改变、独立解析数值与冷读既有反例。文档StructureOnly首次发现9个导航断链，修可变索引后PASS（322 current files，0 errors）；失败不改写为首次通过。Ruff/diff-check PASS。普通wheel/sdist和新组合native尚未执行；这些WORKTREE结果不是CA19完成。共同冻结后再进行必要发行和Repository，避免每阶段重跑。

C3基础已提交并普通push`00c6d23c`（后续OA reader退出`a7c1e018`、唯一物性/电子修正基础`2823fa42`也均已推同任务分支）；其最终复验Store/历史guard29 PASS（8.454s）、终态seal成功/失败恢复2 PASS（1.745s），与之前方法有重复。其后新增formal v1精确OS只读保护覆盖材料化复制，软件fixture通过；仍未把真实大PA重新hash或启动商业native。Agent1继续OA数值/历史reader和response编译实际拆分，Agent2补粒子自有名/发行probe，Agent3迁旧发布恢复能力到Store，Agent4整合recorded/IPMR/diagnostic公共链，Agent5双锥唯一环境消费者，Agent6历史mass分析与旧执行退役；以上各单元未完成不得等同全C完成。

### 2b82237e 后的恢复接续（在途，不是最终交付）

当前已提交/普通push HEAD=`2b82237e492fbd36fee34a5444f4609282778b72`，local/remote同一任务分支已核对；Git index已清空，全部其余工作区改动保留。规范命名主题以独立暂存源码快照验证，未夹带科学输入/公共schema/Store下一单元。`78144e45→2b82237e`规范CLOC 2.10：total code 618524→622121（+3597），production 303823→303844（+21），tests 314701→318277（+3576），unclassified=0；完整各语言files/blank/comment/code与过滤口径见外部`canonical-components-cloc.log`。测试口径包括新增当前作者JSON及原历史夹具，不用排除静态夹具掩盖增长。

- Agent 0：已完成新版26文件只读核对与C-r2唯一Goal；当前集成、Git与catalog/唯一迁移页继续由0负责。公共Recipe/参考运行实拆32项与native分派7项通过；Agent2独立公共入口检查已增加旧公共名不可导入与当前包资源一致性反例。最终普通wheel/sdist、完整必要Repository及同码native尚未开始，不授CA18/19完成。
- Agent 1：纯反射器拟合/比较归analysis，历史跨solver reader已提交；当前`reflectron_response_binding`、独立response生产/审计、`sample_response_axis`与`axis_response_samples`、新Study作者/已发布run比较在途。实际tiny SIMION为11×11×1、两电极、一次Refine后逐个native_copy导出独立PA，冷读242节点最大差0 V/金属mask差0，证据`reflectron-standalone-probe/`；Store父run succeeded、4绑定complete/exit0/正式host release、reservations/claims/writers均0。它不证明OA仪器场/补偿效果。19响应的原owner+inert worker定向151.663s PASS；最初未冻结完整field-action失败原因仍未单独定位。新API多组23项左右定向存在重复，以外部逐命令日志为准；真实新axis stage/新model完整FieldBundle/补偿Fly未验。前端仍依赖旧PA cache，是实际阻断；旧controller/CLI不能据纯规划删除，0/1 hit比较已明确unavailable与null gain。
- Agent 2：particle_release/Species/安装probe继续；IP/MR连接、几何与历史读取实拆。首次将IP凸体算法放assembly导致反向依赖FAIL，已按真实职责分为`assembly.geometry_primitives`、`components.ion_processor.assembly_geometry`、`components.multi_reflection_tof.interface_clearance`及SIMION IO，错误assembly模块删除；边界16 PASS、几何/局部研究+namespace41 PASS。三旧profile已移出registry，但`prepared_joint.source/trial/flight`与两PS、downstream Prepared iteration仍活，必须接显式原出生单MR后实际删除。单MR当前只有真实Assembly+显式birth与neutral SI采集fixture，未有受认证场/真实轨迹；旧OA混species伪realization测试已FAIL，须两明确species批次保原总母群，不能弱化Species合同。
- Agent 3：当前`standalone_native_store`复用既有Store run/writer/预算/binding/发布，已接COMSOL geometry/EI/Wehnelt model、SIMION geometry和CAD的显式Store/父scope准入；无Store不静默回退。COMSOL prepared/field小manifest与原geometry/model完整闭包递归持权，缺件不得浅guard或误cache。failed MPH恢复保持failed源状态，不复制大MPH、不伪ready；稳定源码下真实短inert进程失败→新run恢复→冷读/错state/活绑定/缺completion/源篡改定向37.030s PASS，sourceguard8项PASS。多数source型caller及无Store旧分支仍待迁；原default capacity/retention/cache管理体尚未全删，C3/CA19未完成。握手前错误现在保留原stderr/cause与未绑定语义，未把未验证receipt当停止证明。
- Agent 4：公共recorded出生已接SIMION native与原有COMSOL→SIMION scalar分支，严格重构冻结cohort并比较；Store字段引用/缺源局部miss及气体数据SHA进入trace key。IPMR285.389s inert field/preflight发生在最后gas键修正前，只作链定位；当前定向25项及gas/cache小检查通过，不混称同码全链。诊断单case与多case已进同公共Recipe：每case独立SI子目录，collection重读核原cohort/species/frame/clock，不合并重复particle_id；真实Store/inert叶子正反通过，尚无Fly。scalar renderer曾先替理想场后被完整采样值覆盖，已改先采样再替换，真实Lua四/五槽数值开关4例通过；此前字符串测试不作为物理生效证据。单MR/双锥dispatch仍与2/5协作，normal sweep PS未退役。
- Agent 5：IP唯一作者→typed环境→native view已核实际Lua回调；双锥统一environment、N₂/transport/constants数据SHA与CFD/SDS views，正离子SDS范围显式拒负离子/电子，125/0 Pa prototype能力保留。新增300K N₂输运数据保原数值/常数近似，其他温度不授资格；baseline/environment按捕获bytes解析/归档，源后变不偷换本run。COMSOL完整8项、共享source记录/owner7项、CFD→SDS惰性消费等相称软件通过；旧历史schema1只读不改字节。两套重复transport测试已收组件唯一测试+test_support，公开Recipe仅pure helper开始，真实CFD→GasEnvironment/源与五资源冻结/Store stage/SI尚未闭合；不冒称旧workflow已被替代，公共预检仍须失败关闭。
- Agent 6：新`historical_mass_analysis`、analysis/results/中性signed charge与execution worker已接Store；旧mass study/worker/PS/SIMION fly/COMSOL retrace及MATLAB资源已删除，旧专属测试迁实际新边界。112.742s真实深路径observer曾PASS，之后worker版本来源、immutable输入和Store父生命周期已改，最终安装必须重验。历史sweep新`historical_field_diagnostic.analyze_recorded_field_sweep`只读成功封存源，精确OS guard/冻结manifest/config/共享ION/log，发布冷读/0hit null/篡改/预算失败相称测试通过；failed/interrupted明确拒绝并保留源。旧PS AnalyzeOnly分支真删，normal仍由4迁。mass与sweep实际PASS/FAIL/中止/重复及未验见外部`retirement/historical-*-software-evidence.json`，不是最终两发行证明。6现在独占frontend `field_worker/pa_family_cache/field_audit/capacity_maintenance`迁现有Store cache，与1/3协调；旧legacy缓存/容量支路阻断真实field producer，不能加字段骗过门禁。

后续优先：Store前端PA缓存与COMSOL恢复/剩余caller→单MR真实原出生与旧重释控制删除→双锥公共数据/结果/owner→多case真实native与normal PS退出→补偿新FieldBundle实际生产与旧controller退出。新公共安装probe已把历史mass/sweep、三类粒子、旧模块缺席与资源边界纳同一wheel/sdist两臂；目前只语法/共享import/摘取软件段通过，尚未重建发行。所有代码/fixture在测试开始前冻结，执行中源码有变的长测只作定位，不重复无关全矩阵。最终CA01–CA19、真实总调用/重复/skip/wall及完整CLOC仍待同码验收；当前任何一项未完不标Goal complete。

### C3 Store 身份、剩余预算与历史发布单元

在`e61322dd`之后完成本单元，未夹带各链在途科学/schema改动。`execution.owner.standalone_native_store`统一父run/writer/reservation/发布，`run_managed_stage`复用同一协议；`store_growth_accountant`按实际解析路径高水位去重，RunSession在进程完成/失败及回执落盘边界扣减remaining。未知未来预算不归零，不新增实时扫描平台；原异常优先于清理/记账二次异常。Store的`asset_status`提供只读状态，native stage原run ID跨并发、失败和GC仍不可重用。旧数据库只在首次新native写入时持既有GC/原writer锁升级，冲突回滚并保留原证据；未留下证据的旧已删身份不能凭空恢复。

`guard_formal_v1`仅精确读取既有v1角色/bytes/SHA并持OS只读句柄；`guard_failed_store_evidence`核failed状态、原完成/进程/host释放证据，不提升为ready。`publish_historical_release_evidence`/`read_historical_release_evidence`由唯一execution owner发布小引用并在冷读时重新取得源保护，格式decoder归`results.release_evidence`。递归来源的真实Store资产闭包进入required refs；未被选择的历史大载荷不全量复制或重新读取。这里不新增全仓等级，也不恢复旧producer。

Agent0从暂存树`cbd0bb74ee48e11beb9af0939bc1863efa7ce432`导出离仓源码快照，运行`python -m unittest tests.contracts.test_artifact_store tests.contracts.test_store_run_identity tests.contracts.test_release_evidence tests.execution.test_native_source_guard -q`：39 PASS、0 skip、9.997s；本单元全部Python Ruff PASS。这是源码/真实OS文件锁合同，不是普通wheel安装或商业求解。Agent3另有短Python子进程的别名去重、两个worker完成/失败、其他reservation不变、父run失败和standalone成功/失败/中断证据，见外部逐命令记录；不把这些重复覆盖再计作独立完整矩阵。

尚未退休的默认旧capacity/retention/cache分支及其调用仍为C3/CA19欠项；Agent6正迁operating/paired/OA缓存，Agent3继续合法COMSOL源消费者，Agent1/4闭合新补偿公开链。新补偿field是可回收缓存，GC后只要求原required源与最终自含SI/summary仍可读；不能以测试要求永久pin所有中间场。最终同码双发行、Repository、native和CLOC总对账仍待收敛。

本单元最终代码`71e7ae1f8e778ea8dbc1fba5a83c45f4f2e9f56f`已普通push，local/tracking HEAD相同。首次commit hook指出新身份测试的短子进程缺显式cwd，未创建提交；补cwd后该4项复验PASS（0.966s）、development standard PASS再提交。文档工作区首轮5个断锚失败由当前ASSEMBLY职责导航修复后StructureOnly PASS（322 current files、0 error）；独立源码文档检查两次启动分别缺参数文件/缺Git库存，不能计通过。`78144e45→71e7ae1f`规范CLOC 2.10 PASS：total code 618524→623232（+4708）、production 303823→304390（+567）、tests 314701→318842（+4141）、unclassified=0；完整语言files/blank/comment/code、功能表和固定过滤在外部`store-owner-core-cloc.log`，未混入在途工作树。

Agent0已补现有catalog中的Store owner/identity/accounting/release与公共CLI/Recipe实际依赖，并修正几何职责拆分后的路径；定向选测正反例与既有reference选测2 PASS（3.616s），无重复module、无关peak_metrics不触发新增覆盖，Ruff PASS。该catalog仍随旧链退役继续更新，未将Changed空范围或过期计划当最终Repository。

### OA 工程派生核验与旧等级授权退出（WORKTREE）

Agent0核对剩余`oa_formal`两叶职责：`verify_geometry_derivation`的实际耦合公式/工程舍入校验迁入`components.single_reflection_oa_tof.geometry_derivation.verify_geometry_derivation(contract)`，返回核验数值，不再以Formal workflow或另CLI拥有科学算法。既有`verify_geometry_contract.ps1`直接调用该纯API，原几何、电压、能量与工程位数一致性条件原样保留，不是新增仪器误差预算。旧`prepare_formal_promotion`仅由两项旧测试调用，生成Candidate/Formal自授权事务、没有实际原生生产消费者，按C-r2退出总等级决定实际删除，未把它包装成新权限入口；这两项旧等级专属测试同步删除，其他科学设计/路由断言保留。

新组件3项正反例PASS（0.025s）：当前baseline通过且输入不变、几何/电压/能量metadata冲突拒绝、两旧叶模块缺席；既有candidate_design剩余22项PASS（5.984s），Ruff与PS parser PASS，无求解器。`oa_formal`其余staging/publisher删除与当前reader/materialization仍在其它待整合单元，暂未将整个包标已退役；最终发行还需断言两旧模块缺席及新科学入口确实来自安装包。

本单元最终代码`6a597017`已普通push；独立暂存树`ff859b6f3264c6f8cee55a5b0a044f33a569e2e8`离仓源码25项PASS（5.821s），不依赖在途新schema/新producer。迁移后的PS调用保持既有入口，无另建CLI。Agent1继续同步最近OA正文，完整最终发行与跨链验收仍待共同冻结。

### 历史质量谱职责接管（WORKTREE）

历史v1源选择、completion/原母群/ID/原geometry认证归`results.historical_mass_spectrum`；校准、峰形/传输统计与绘图完整归已有`analysis.mass_spectrum`，不在reader中隐藏分析执行体。`execution.historical_mass_spectrum_worker`只执行已冻结分析源码/geometry、核输入与原始source哈希和实际Python版本；`workflows.historical_mass_analysis.analyze_recorded_mass_spectrum`通过现有RunSession/Store/OS source guard编排。没有retrace/Fly或旧容量owner调用，原大型MPH/PA与历史bytes不改。signed integer charge词法解析实移中性`contracts.particle_identity`，旧ION文件reader直接复用同一实现，不因历史ion字段推断electron。

Agent0发现reader仍有分析/绘图主体后按上述实际职责再次拆分；未改公式/容差。定向11项PASS（7.105s），覆盖独立解析校准、原polyfit结果、退化/非法输入、完整分析输出、显式geometry、超母群/未知物种、源缺件/篡改/失败/非终态、冻结源码/geometry身份和failed parent不发布成功；Ruff PASS。原112.742s深路径结果早于worker relocation等后续变化，只作历史定位；最终两发行节点须实际重验当前深路径，不能沿用旧结果标最终PASS。

本单元提交`cfd6b848`已普通push。独立暂存树`210f2a8e7aafe512c099349d90363d1557a1198c`离仓源码15项PASS（8.781s），是上述11项与原执行退役定向补集，存在重复覆盖，不另作15项全新能力。旧owner专属13方法与旧study模拟夹具退出，其源篡改/母群/实际geometry/原始ID/冻结实现/失败收尾断言分别在当前历史reader/worker、peak metrics、Store owner与安装probe继续；没有恢复旧PS凑测试。

### C3 已发布 scalar 样本的原位派生（WORKTREE）

`backends.comsol.assembly_field_export.derive_world_scalar_support`现在要求显式Store或现有父scope，持续持原场与可选prepared support保护直到派生stage结束；合法派生不再落旧容量owner。精确原始sample lineage校验实移`results.scalar_sample_lineage`，SIMION边界复用实际校验，execution guard不反向导入backend。只允许已知`original_samples_reference`和COMSOL raw→field→model→geometry闭包；原始bytes/SHA/role及实际路径逐字段相同，缺件/篡改拒绝。借用大payload原地保留，通过required refs保护，不全量复制或新增GC。

Agent3实际惰性原样本→派生→再派生→prepared support复用与错身份拒绝1项PASS（48.982s），真实OS句柄阻删4次、原源不变，无商业COMSOL；随后修raw guard局部变量遮蔽，source guard全9项PASS（2.791s）、prepared scalar全11项PASS（5.059s）、Ruff PASS，未无理由重跑49秒链。两个原始COMSOL采样公开入口仍待显式Store接管，这里只完成原样本派生，不能写全部scalar生产已迁。

本单元提交`47409f1b`已普通push；Agent0独立暂存树`1b3f20f3eb94b4ff2579f23c5c4f7c08f5706e61`离仓源码20项PASS（7.573s）与Ruff PASS，覆盖与前述20项重复，非另一次商业链。

### C3 指定 run 发布恢复（WORKTREE）

`ArtifactStore.recover_run_publication(run_id)`复用同一发布状态机，仅处理指定run；先GC锁、原writer token OS锁，再短事务核对发布状态/原records及native绑定。活writer/active binding/缺锁证据/双份或改动payload失败关闭；ready重读后幂等False。publishing保留原token直到可证明收尾，原failed/cancelled状态与reason不被manifest成功覆写；全Store管理恢复同步使用同一payload实现，不新增owner或全库自动扫描。该接口供新补偿等明确阶段恢复使用，不恢复旧Result/producer，不启动分析/Fly。

Agent3真实短子进程活writer拒绝→强制结束→恢复→再恢复，以及failed原因/active binding/缺证据与原admin覆盖4项PASS（1.526s）；受影响Store全28项PASS（10.305s）、Ruff PASS。两次测试进程因夹具在强杀后错误通知Event卡住，由创建Agent停止；删除该测试通知后通过，生产代码未因此放宽退出证明。尚无商业求解新增，该单元不代替全C生命周期交付。

### 3eb5e8fc 后接续检查点（WORKTREE，非最终交付）

最后已提交并普通push代码为`3eb5e8fca35b8ecc69f8f570937545389116841d`，local/tracking HEAD相同；其后工作区增量全部保留，没有reset。新版26文件/25件manifest核对与唯一C-r2 Goal继续有效，退出表仍为CA01–CA19，C0只报残差不设阈值。下述软件证据不等于商业数值资格；最终普通wheel/sdist重建wheel、离仓参考及必要Repository仍未开始。B0四项未重做，没有启动完整2D/3D、AMR、自洽或新调度平台。

- Agent0：质量谱再次纠正职责边界，`results.historical_mass_spectrum.read_mass_spectrum_inputs`只解码文件/归一表及源hash；`analysis.mass_spectrum.analyze_mass_spectrum`只接规范表，不再反向导入results，worker显式连接两者。数学/geometry/原母群/冻结源11项PASS（6.200s），与前轮重复；原全域边界16项1 FAIL/11.452s只剩历史COMSOL报告的2个Store类型注解反向引用，已由1删，2定点扫描四个原错文件为空，尚未当新全域PASS。RF旧workflow parser/main已实移唯一`msplatform.cli`，两个workflow不保CLI别名，实际PS caller同步；17项PASS、1原有skip（1.384s），原BVP冲突仍以CLI退出2/原错误文本拒绝。原生producer CLI真实status=failed不会转成功（CLI注入/错误边界3项PASS1.772s）；新工程tracking_execution CLI承载尚在集成。catalog仍由0更新，旧已删测试映射已清，但新增选择测试误把“父预检+完整分片”当仅预检，原失败保留，必须补核分片真实全集而非改门禁为空范围。
- Agent1：新OA proposal纯体归组件；CSV reader/峰形/图像分别归results/analysis，历史COMSOL CSV Store报告已有原v4 metrics完全一致/spectra字节一致和OS阻写测试。当前正保留原0-solve MPH冷提取能力，新增精确`historical_detector_export`和backend初稿仅有模拟Session正反0.161s，真实managed/旧无save_state但有完整completion分支未验，不能删旧postprocess或称完成。`run_compensation`/旧PS/optimizer CLI及两旧controller专属测试已真删，原fit数学和新三case/源/恢复/安装资源29项PASS14.868s；full ideal与Ez selector分开，未改原轴向语义。三臂商业Fly未验。
- Agent2：particle_release/Species/参考三类及系统映射继续；clock纯合同与IO分离，execution旧clock模块真删；历史完整6D/母群/clock只读归results，prepared_joint.source/flight、测量重释/centroid产粒体真删，部分trial/accelerator旧入口还暂拒，不能把拒绝壳标退休。原历史analysis21项PASS4.500s、diagnostics19 PASS/1 native opt-in skip72.363s，fixture改用冻结bytes和标明INERT元数据，没有调用旧producer造历史；首次诊断7个夹具缺件错误保留。MR信赖域/状态/SVD/Jacobian/棱镜纯体已实迁组件/analysis并改真实调用，旧PS/controller与若干旧producer测试仍待迁，单MR尚无当前模型FieldBundle/真实Fly。RF-IP原出生renderer、每原ID独立seed、单unit显式ordinal子集与最终完整母群验收已有真实Lua/collector/SI软件证据，不是商业RNG等价。installed probe持续更新而未重装，不能称已安装验收通过。
- Agent3：COMSOL scalar两个原始采样入口也已接显式Store/源guard，单grid四情形真实惰性owner59.779s PASS；multi-grid仅入口/参数seam，商业未验。scope来源保留区分standalone必要源与可回收native cache，guard成功后才登记真实闭包，GC/缺源局部重算定向通过，不一律pin中间PA。RF stationary三个合法API已迁Store，CLI由0接；旧未登记RF失败run缺证明不可自动接管。RF-IP model/field/track实际复现旧ledger误认Store路径，逐个改为同一真实claim/OS guard；原family借用要求原producer/全部成员/Refine物理证据，未知外借不放宽。新增`guard_stopped_store_evidence`精确支持真实owner可产生的failed/interrupted封存状态，单ExitStack先持index再持manifest唯一绑定记录；failed9.639s、interrupted及缺件/活binding/checkpoint等负例8.888s PASS，unit语义仍由inspector核。旧failed-only接口语义保留。
- Agent4/5：SDS公共Recipe→真实CFD解析/guard→四现有owner→规范SI/Store发布冷读及repeat全复用已通过真实public dispatch惰性测试23.862s，独立guard复核及未列路径/篡改负例合并重跑22.195s；版本/供应商进程叶替身，非商业求解。actual_callback_samples如实保存实际时刻，不冒充均匀/指定点；无detector不造命中。RF-IP统一GasEnvironment含原有显式outer_state，request只含空间域，去掉第二P/T作者；真实Study/model、原出生+clock、Store四owner首跑/repeat0新调用以及unit_size=1/N3真实OS组正式public dispatch60.004s PASS，非商业或RNG逐位资格。原family reference正在无seam整链复验；partial failed-unit恢复需新stopped guard，尚未完整验。execution unit_size/recovery/dispatch控不塞Study，runtime字典/归档/严格适用范围已接，CLI待0；scalar/discovery/SDS等未接组合早拒。旧multipole_ip连续producer/PS仍待完整恢复与映射后删。
- Agent6：paired旧静态PS/runtime与镜像旧owner测试已真删，科学电压/一ULP样点/BVP和pulse合同保留；新Store fresh/saved/已完成sample及可信failed/interrupted prepared分别通过受管惰性软件测试，旧failed资产不转成功、不复制大MPH。77.803s failed接续和10.052s interrupted小例、96.238s原位saved与51.236s无MPH samples各自适用版本见外部`retirement/paired-saved-model-evidence.json`，不拼成商业验收。成功flat历史借用链逐源OS guard、未知/循环/不可信失败来源拒绝；实际235338 failed旧run缺writer证明，约6.7GB MPH未重hash/改动。registry独占旧consumer/11资源由2删，共享保留，新资源以实际Store owner冻结为准不造假registry。当前focus只有controller Store叶和小策略修复，旧flight/workflow/fast-adjust/contrast/cache交易仍活；须公共standalone OA源/exit/focus/terminal完整事件链接通后退，不另建producer。

气体审计完整SHA/来源/各消费及限制在外部`gas-unification/active-gas-audit-working.json/.md`；唯一数据还包括`physics/data/nitrogen_transport_300k.json`，保原300K黏度/热导/cp/gamma常数近似，其他温度不授资格。未发现新的活动28u/0.370nm独立赋值；HS1 He/~200u未标定粒子对假设与EI电离截面是不同物理过程，未假并入N2固有量。原旧source bytes保留。

已完成规范CLOC 2.10：`78144e45→6a597017` total code618524→623147(+4623)、production303823→304319(+496)、tests314701→318828(+4127)；`→cfd6b848` total621542(+3018)、production303647(-176)、tests317895(+3194)，两者unclassified0。完整各语言files/blank/comment/code、用途分表及固定过滤分别在外部`oa-geometry-owner-cloc.log`、`historical-mass-owner-cloc.log`，不代表后续未提交代码；最终全口径与调用/唯一检查/重复/skip/wall仍待归并。恢复后从本检查点继续：0先完成质量谱边界修正提交、CLI/cost-catalog与完成主题整合；1冷提取、2旧MR/controller及安装probe、3停止单位恢复/源guard、4/5 RF-IP恢复/原field与standalone OA、6 focus实际迁移。C7前全体共同冻结，再一次必要发行与Repository，不因微小局部变化重复全库或大模拟。

### 57e36e7b 后接续：停止证据与仍未闭合链（WORKTREE）

`57e36e7b0adde952ff34ca76e77a380035084710` 已普通push任务tracking分支；其质量谱单元仅规范表分析/reader/worker边界，未宣称全部C完成。新版包全部26文件的既有重读/manifest收据与C-r2唯一Goal继续适用，退出表CA01–CA19，C0按用户决定只报残差。原审计后增量与所有科研资产保留。

Agent3 将group attempt/member/host验证从Store提交方法抽为同一只读 `execution.native_artifact_controls.validate_native_group_completion`，提交和失败证据读取共用；停止guard逐组验证完整attempt集，选每operation最终attempt，再严格比对原manifest writer completion和唯一host release。保留真实失败RF-IP资产 `rf-ip-recovery-16uzeopm` 的原index仍为 `[true,true,false]`，新guard只读通过；缺/重attempt负例及原真实quick/mixed组合同PASS38.366s。Agent0独立暂存树 `4c93108fd4202762c7df7ae17fe389dba1d01995` 验证16项PASS52.440s，包含因fixture TestCase顶层导入而额外发现的13项原Owner重复测试；已将测试import改成module限定以免后续隐含扩大范围，此次额外调用如实保留。该事实不等于partial恢复通过。worker仍有旧ledger来源保护调用，3/4正迁同一个中立持权helper，未跳过检查；5前轮实际replay失败记录保留，不覆盖旧probe为修复PASS。

Agent0 的工程tracking CLI明确读取一次严格JSON并交公共dispatch，重复键/非object/NaN在启动前拒绝；单CLI→中立io方向允许、io→CLI仍拒绝。定向5项PASS1.611s，Ruff PASS，仅软件派发边界；公开算法仍判定适用组合，不把engineering controls塞科学作者。catalog新增实际反射补偿选择方法已核父预检加完整owner分片，1 PASS17.192s；先前误把合法分片当空检查的失败保留，未改中央verifier或缩空范围。

Agent1 冷COMSOL成功历史/Store提取/报告17项PASS15.900s（启动器completion替身及真实Python进程，不是商业COMSOL）；发现历史detector不足仍有完整100-ID CSV的合法失败分析，正在保留failure outputs及可信停写验证，旧caller未贸然删除。Agent2/6 核实focus旧场为mirror-X半域/surface=none，与当前full-domain/fractional不同；将明确原数值设置、编译mode和缓存身份，不把旧controller包装成等值FieldBundle。原负向首次穿越、焦点主动终止和正电荷理想对照各按真实范围迁移；此时公共focus链与商业验证仍未完成。最终安装/Repository/全口径成本和CLOC仍待真正完成集成后一次必要验证。 新停止证据主题已提交并普通push `9fe3caef`；规范CLOC2.10按审计 `78144e45→9fe3caef` PASS：total618524→621973(+3449)、production303823→303802(-21)、tests314701→318171(+3470)、unclassified0，完整各语言/用途/files/blank/comment/code及过滤在外部 `stopped-core-cloc.log`。当前科学域全16项PASS10.182s，含CLI→IO允许及反向禁止；不是安装或商业native验收。

### C3 原始标量导出与必要来源保留（独立暂存验收）

`backends/comsol/assembly_field_export.export_world_scalar` / `export_world_scalar_grids` 公开入口要求显式ArtifactStore或同Store父scope，先真实claim/OS guard持field_solution及prepared support完整来源，再进入既有导出执行体；没有新owner或商业采样体。standalone发布将已成功guard的真实必要source闭包登记required refs；普通native cache scope默认不强pin全部PA，失败guard不污染保留集。大MPH/PA原位读取，未知源/错Store/缺原件明确拒绝，既有source lineage与有资格cache的GC/缺件局部重算维持。

Agent0隔离暂存树 `8353030928dbf7966c16f14d52dba921a0e10b93`（`scalar-retention-index-check-04328a88`）9项source guard正反例PASS3.986s、Ruff PASS；同树真实managed owner单方法四种惰性导出情形PASS61.191s。原Agent3同软件范围59.779s属重复验证，次数/时间分别保留，不以不同范围计算加速。供应商MATLAB/COMSOL导出叶由惰性Python替代，非商业场采样资格；multi-grid只有公开参数与guard入口接线，不冒充多grid原生验证。独立提交只包含该导出/retention闭包，不混未完成focus/cold/MR或RF worker。

RF-IP public partial replay另已PASS194.901s：实际失败index `[true,true,false]`、第三unit exit7，后续新run只启动1个Fly group member，前2单位实际复用，最终succeeded与完整N3冷读。证据外部 `rf-ip-recovery-bjcr1mj3`；原失败资产、前轮160.094s ERROR及旧probe原状态保持。真实IOB/Fly为Python惰性子进程，非SIMION数值或RNG逐位资格；原field复用/partial恢复软件合同已闭合，可据此退旧consumer，当前未把C2/C3/CA19整阶段写PASS。

### C3 显式模型查看：退出旧容量 owner（Agent0）

实际依赖审计发现 `applications.operations.open_model` 的SIMION/SolidWorks查看仍消费旧capacity owner；本单元公开API要求显式ArtifactStore或匹配的父scope，同一 `run_managed_stage` 管理私有副本、原进程和发布。`applications/model_execution.py` 在读STEP/report前持 `guard_native_source`；`backends/simion/model_view_preparation.py` 在解码/准备原model前持同一真实product guard，不再调用旧 `_protected_source` / `run_capacity_lifecycle`。公开查看图、模板设置/恢复、零粒子、禁止隐式Compute/Refine/Fly/保存及GUI生命周期均不改变；历史自定义路径resolver仍可只读解码，不能凭伪lease执行新view。

工作区实际受管软件证据：SolidWorks惰性文档两情形1方法PASS40.652s（有/无限定检查，真实Python子进程），SIMION惰性4操作与GUI前hook拒绝1方法PASS66.335s；原模板/STEP或模型、副本OS保护、原PID终态与正式host release保留，角色为GATE，绝不称真实供应商GUI。日志分别外部 `viewer-store-inert.log` / `simion-viewer-store-inert.log`。公开dispatch两项PASS2.137s、missing/不同Store拒绝PASS0.288s、只读relocation与无owner执行拒绝PASS2.071s；属于同范围追加/重复验证，不与不同环境算加速比。

独立暂存树 `97badb93c68a222ada62a41219d32266c5246716` / `viewer-store-index-check-96174402` 的上述4项低成本API/解码合同PASS3.185s及Ruff PASS；选择性暂存排除 `test_platform_api.py` 中尚未整体提交的particle/其他consumer迁移。受管惰性执行证据来自当时工作区同一三个view实现，未为该暂存树重复107秒完整惰性流程；最终发行/离仓/GUI验收边界保持未完成，未借源码证据冒称installed通过。最近 `docs/SOLIDWORKS.md` 与操作示例同步实际Store要求。

此前标量导出主题已普通push `0df3adaa5150b0b54694d153e261208492f5c92d`；规范CLOC2.10 `78144e45→0df3adaa` PASS：total618524→622059(+3535)、production303823→303841(+18)、tests314701→318218(+3517)、unclassified0，完整各语言用途/blank/comment/code及过滤见外部 `scalar-retention-cloc.log`。

### fc6eb8bb 后工作区接续检查点（非最终验收）

最后普通push代码为 `fc6eb8bb4d5c6ce9ab2910927133588c07c8ec18`，对应显式viewer Store迁移；后续工作区与原科研artifacts保留，无reset/force/主线合并。规范CLOC2.10 `78144e45→fc6eb8bb` PASS：total618524→622083(+3559)、production303823→303847(+24)、tests314701→318236(+3535)、unclassified0，完整各语言/用途/files/blank/comment/code/过滤在外部 `viewer-store-cloc.log`。C-r2 Goal持续active，仍CA01–CA19；已有26文件重读和manifest证据沿用，不另设任务。

- Agent0：viewer主题已推；CLI strict engineering JSON/失败与interrupted返回非零仍在工作区（5项PASS0.473s；先前interrupted反例真实FAIL0.098s保留）。catalog正迁实际公共RF/IP测试与删除旧continuous后的完整owner回退；修正测试误读deleted路径，1 PASS6.288s，原NoneType ERROR2.177s保留，不改中央verifier。精确移除旧continuous registry/dependency条目，保其他旧prepare consumer直到合法能力接管；能力视图1 PASS1.328s。CAD export显式Store接口为既有WIP，尚未本主题独立整合。
- Agent1：真实failed OA `215019→231000` 双guard与新报告已实际读原100行，73 detector_hit、7 freeze_without_approach_segment、20 freeze_extrapolation_outside_interval；27未确认探测不当物理损失。新run `b513ec359e714f5f91919359fe0ccf76` 保expected100/raw100/observed73/unobserved27与原source failed。原129857881B MPH唯一必要受锁SHA验证PASS0.460s，未打开COMSOL、未复制/改写。新 extraction 与报告分开记录原failed/新success，内层launcher退出/host release用公共内核，真实owner惰性两链2 PASS26.334s；历史0/1/2 hit发布null/unavailable、保原文，报告7 PASS7.213s。direct postprocess CLI/旧直接owner已实际删除，whole Candidate/phase/CAD/SIMION复用仍未退。新标准SI detector峰及final-run小plan/contract归档→GC删native stage→冷读分析由1/4接通惰性fixture；仅单batch，非商业资格。旧resolved→两组件物理投影及开启工作点校验3 PASS1.348s，明确不认证waveform/clock/release/numerics、不猜新Study。精确历史legacy_projection保留为只读物理转换，不是生产owner。
- Agent2/4/6：focus镜像模式保原半域/none surface和原作者电压，真实GEM独立几何对照已有软件证据；TestPlane来自显式SIMION相邻官方example，原bytes/key/immutable冻结，实际Lua库定步1 PASS0.107s，不是Fly。同步stop candidate→真实terminate endpoint/bracket→collector→SI冷读、首action/同面/反向/回滚/篡改等软件合同通过，TestPlane/Fly多数为INERT；负ion可load/sample/planner，电子在load_recipe的native `_build` 拒绝，原文 `SIMION native electron tracing is not yet validated`，不是已执行preflight，也不影响reference电子。4的真实Store隔离整链首轮92.711s FAIL（worker重复planner拒自己派生面，已修并精确重入/伪面短例通过），次轮110.336s FAIL（测试harness未declare，被生产守卫正确拒），修fixture外置后待复验。readiness gate仍关，不宣称public/native通过。6的Store SI焦点分析已真实出版/冷读/强制发布中断恢复两次及packet/母群篡改负例通过，纯构造SI含1/100有两面事件；fast-adjust数学/残差实迁component，原13项PASS1.661s。旧flight/workflow/fast-adjust/contrast/MRreceipt仍需真实consumer替代后删除；单独历史receipt reader只读，不能将历史candidate状态变资格。
- Agent3：MR历史数学/文件读取正实际拆职责：`analysis.mr_trajectory_diagnostics`、`analysis.mr_population`、`analysis.peak_metrics` 与 `results.historical_joint_source` / `mr_peak_output` 承接原母群/时钟/权重/KDE/峰与流式轨迹/图形，无第二实现。原measured/event 69项PASS5.979s、原diagnostics20项/1既有skip69.266s、loss8项PASS1.180s及后续精确小反例通过；各轮迁移错误与重复调用保留，不合并成未运行总矩阵。一次误切唯一文件后以5的损坏前snapshot4逐函数AST核保既有WIP：9个未迁函数一致，4个迁出计算经命名归一一致，reader只读record角色更严；21项PASS4.370s。严格历史writer guard有真实短GATE原PID/creation/host证明9.029s PASS；实际20261030跨run旧batch祖先缺完成证明，明确拒绝，不凭旧ledger/年龄认停止。尚无新完整historical joint Store API，旧PS与分析编排仍在，不称退役。
- Agent5：RF-IP完整partial194.901s已PASS（INERT vendor叶），连续旧CLI/PS/schema/专属测试已真删，隐式test/probe caller迁现public操作，registry精确删除由0执行；旧segmented prepare仍在核真实非法handoff producer与合法history职责。neutral Store整链暴露真实旧source guard，field/generic tracking/IP-MR/RF入口逐个接完整product/manifest闭包；63 products/405 records的hash绑定不等于完整语义guard，补全COMSOL geometry→prepared→solution→sample及field guard短链PASS12.198s。完整尝试依次保留296.837s（1三组件preflight PASS、neutral无scope ERROR）、134.273s（旧production guard ERROR）、134.967s（fixture缺stationary source ERROR）、212.779s（fixture同Species混mass/charge FAIL）、255.536s（fixture clock basename ERROR），均未冒充tracking成功。原负离子200u/-2/ID91/weight4另建显式typed packet实际planner/collector1 PASS1.822s；新同种100u/+1 fixture不宣称原混排等价、不改原实验。现已对保留真实field执行完整纯admission/clock/packet/vacuum+HS1 planner短验证，不再百秒跑到下一个格式缺口；后续tracking复验未完成。全部用隔离快照，主树无全局冻结。

恢复后先读本节并核最新HEAD/工作区与各owner消息：0整合成熟主题/公共C1大原子改名依赖；1whole Candidate职责逐链退、2/4focus真实Store与必要native、3historical joint真实Store及旧执行删除、5neutral/旧multipole prepare、6focus/MR原birth consumer。新包是执行合同，不复制为长期规范；C7普通wheel及sdist重建wheel、离源码公共链、必要Repository、最终CA逐条/总调用与唯一重复skip/wall全口径仍未完成。不把软件实现/未验native写为全部通过。

### CAD 导出显式 Store（独立索引主题）

`exporters.export_cad`现把调用者选定的ArtifactStore交给既有managed-stage owner；无显式Store且没有受保护父scope时，在启动owner前拒绝。STEP作者、几何来源、命名/保留规则及原CLI不变；这是公共生命周期接线，不是真实CAD/GUI资格。代码提交`9dc8a87e`只含四个索引文件；索引与隔离快照`cad-store-index-check-69f21ce5`逐字节一致，34 tests／84回执PASS（13.514s），含Store转发与无owner拒绝。其他未暂存/未跟踪在途内容未混入。

### RF–IP 连续接管后的测试与路由退役（WORKTREE）

只读调用链复核确认：当前 RF–IP 从 `msplatform run` 经公共 Recipe、`native_tracing` 和 SIMION operations 执行，旧 `multipole_ip` continuous/prepare Python、PowerShell、schema 与专属 registry 路由已删除；独立 IP 的 `-InjectedSource` 只读消费历史 MP→IP 包，不是旧跨组件 producer。没有恢复 segmented 重释放，也没有新增转发壳。

本单元把仍有真实验证对象的 `test_ip_compiler`、`test_selected_ip_provider` 原样迁到 `tests/assembly/rf_ip`，同步全部当前 imports、安装夹具和 owner 映射；删除 continuous/managed/prepare 三个已失去验证对象的测试文件。`pyproject.toml` 删除不存在包的 package-data；catalog 删除已删 prepare 测试及计时，IP preparation 改选真实 `test_upstream_admission`，RF event_table 改选直接 `test_rf_event_original_witness`。注册表移除 `multipole_ip_continuous`、`rf_ip_mr_continuous` 和旧 segmented `ip_mr_chain`；runtime dependencies 不再登记 multipole_ip 或其脚本。仅测试使用的 `multipole_ip_mr_y_minus55_plan.json` 原字节移到 `tests/contracts/fixtures/rf_ip_mr_y_minus55_plan.json`，不作为生产配置发行。现行 INTEGRATION/ROADMAP/IP PROJECT 的“segmented 尚须保留”表述已改成当前公共原出生链，历史日志与迁移时点记录不改写。

首轮 36 个父测试共 60 条回执：57 success、1 failure、2 error；32 个迁移装配/上游准入父测试全部成功。失败为 event/axis 门禁仍期待已删 prepare/compensation 测试，修正到实际 RF witness 与当前补偿合同后，6 个受影响选择器父测试／12 条回执全部成功（50.658s）。新增公共 Recipe、场引用、Store、HS1 与恢复七模块共11个父测试／19条回执PASS（213.833s），迁为测试 fixture 的 RF–IP–MR 装配计划经真实冻结闭包1个父测试／7条回执PASS（18.196s）。Ruff、JSON、`git diff --check` 和文档 StructureOnly（321 files、0 errors）通过。此前 11 文件组合轮在 300s 工具预算中止，其中 Store fixture 的 3 个既有错误及 OA 路由失败不冒充本单元 PASS；本单元不是普通双安装、真实耦合场/HS1 Fly 或 CA14/CA19 最终验收。

Agent 7 将几何和场两个原 Store 错误修到定向 PASS；组合用例随后暴露恢复 manifest 对同一记录 inputs+outputs 双登记的误拒。`guard_tracking_recovery` 现接受 `(1,1)` 的相同身份，同时拒绝重复登记及同路径 bytes/SHA/retention 冲突，原路径和防写保护不变。原 RF 恢复方法PASS（38.608s），guard 2父测试／7回执PASS（27.805s）；`test_platform_api` 的真实几何分派夹具补显式 Store 后27父测试／71回执PASS（10.407s）。这些都是 inert/软件生命周期证据，不是原生 Fly。两个完整选择器模块并行复验均在300s工具预算中止：实际已出25个成功父测试（选择器）和55成功／1失败（Changed合同），没有把它们记成完整通过；唯一失败为另一在途 SFI/paired 路由对账，留对应主题继续。

候选索引快照 `C:/Users/Liao/msplatform-artifacts/architecture-c-20261127/rf-ip-index-check-20261128T012347` 完成同一72个父测试：160条记录为158 success／2个既有Lua环境skip，discovery 72/72、无漏回执，runner 318.029s／命令323.716s。此前多轮索引失败均保留为定位证据；本轮通过依赖闭包补齐，不删除失败断言。这是候选定向软件验收，不是最终Repository、双安装或真实native签收。

RF–IP 候选代码提交为 `0ff4a4b1b200f616f6c06c2b8fea9198d6ec2c0a`。规范 CLOC 2.10 `1ca24c23→0ff4a4b1` PASS：total code 622096→626537（+4441），production 303852→307111（+3259），tests 318244→319426（+1182），unclassified=0；各语言 files/blank/comment/code 与完整过滤口径在外部 `rf-ip-0ff4a4b1-cloc.log`，其 WORKTREE_DIRTY=true 仅描述运行报告时仍有其他在途文件，不污染以两个提交快照计算的差值。

### OA Formal 空包最终退出（WORKTREE）

`oa_formal` 的科学派生核验、历史跨 solver reader、运行时物化和历史发布证据已分别归组件、results、SIMION runtime_materialization 与 execution owner；本单元只删除最后剩下的 `workflows/oa_formal/__init__.py` 空包说明及生成 `__pycache__`，不删除仍有真实消费者的 oa_candidate 或 focus 链。退休测试现直接断言父包不可导入，不再让缺失父包在子模块 `find_spec` 中变成异常；安装探针同时检查父包及两个旧子模块，并纠正先前误写成 backends.simion 的两条旧命名空间。

`test_cross_solver_validation`、`test_geometry_derivation`、`test_stage_formal_simion_runtime` 共16个父测试／22条回执PASS（0.892s），保留几何冲突、未知历史版本、运行时缺件/篡改和仓外物化检查。首次删除仅移除 `__init__.py` 后两例因目录残留形成 namespace package 而FAIL，清除生成缓存并移除空目录后复验通过；没有商业求解或Candidate/Formal资格授予。

OA代码提交为 `3cafdf7db7b9b0267d3a3382807aa6ed1e3948cb`；精确索引快照 `oa-formal-index-check-20261128T013658` 复验同一16父测试／22回执PASS（1.092s）。CLOC 2.10 `a5d10669→3cafdf7d` PASS：total code -1155、production -1208、tests +53、unclassified=0；完整各语言基线/结果/差值和过滤口径在外部 `oa-formal-3cafdf7d-cloc.log`。这些提交仍不构成C最终验收。

变更选择器对账另修复一项真实旧期望：`test_field_plan_dependency_uses_actual_selected_consumers_without_duplicates` 对已删除的 `test_paired_accelerator_static_field_execute.py` 现要求完整 Assembly owner 回退，而不是把已删路径加入窄集合；原其他来源、混合变更、Owner/Repository 断言保留。定向1父测试／9条回执PASS（25.398s），未扩大为完整模块通过或原生证据。

### 当前 Assembly 导航与远端首错

公开 Changed `7878647c`（run 46044367921）在文档阶段报告两条旧 `multipole_ip*.ps1` 坏链，22.477s，后续功能测试未执行。现行 `docs/ASSEMBLY.md` 已收敛到 `msplatform run`/公共 Recipe，删除旧 FullJoint、SFI、paired-static 和 multipole_ip 的活动命令；历史语义只读保留。这里不把文档通过当作真实 native 或完整 Repository 通过。后续 `8f9559a8`（run 46045620021）仍有一处指向尚未入库 Store 模块的链接，现改为 INTEGRATION 的现有锚点；不把该模块提前提交或把文档修复当作其功能验收。

完整 Changed 合同复验实际得到108个成功父测试、1个路由失败，无 error。`build_and_export_paired_accelerator_field.m`、`oatof_build_accelerator_geometry.m`、`oatof_build_grid_geometry.m` 在 paired-static 退役后只选择实际 TOF owner，不再错误要求 Assembly；其余七个登记路径仍必须选择 Assembly。定向1父测试／12条回执PASS（25.085s）。该结果不替代后续同一SHA完整门禁。

C5 对账中曾试改“删除源仍沿用映射”，但既有真实负例证明这会复用失效叶；该过宽改动已撤回，继续保留删除权限的完整 owner 回退。实际修复是移除已删 `prepared_joint/source.py` 的活动消费者断言、按全部 MR/TOF 分片对账，并移除已删 mass-spectrum admission 测试；现存 Candidate/peak 消费者保持。相关定向2父测试／11回执PASS（27.631s），SFI 正常入口1父测试／5回执PASS（1.522s），反射拟合的现存直接消费者与删除旧 optimizer 的完整 owner 回退分别核对。完整选择器轮实际75成功、2 failure、2 error；其中 Prepared 语法错误由其在途 owner 修复，其余逐项定位，不把该轮写成通过。

修正后完整 Changed 合同109父测试／460条记录全部成功（687.375s），完整选择器67父测试／322条记录全部成功（536.488s），均无 skip、无漏回执。公开 `8a12f424` Changed（run 46048308486）也已成功。上述是不同的中间代码身份和软件范围，不拼接为最终同一 SHA 验收。

### Prepared 旧飞行与重释放链退出（WORKTREE）

Agent 8 将 prepared_joint_execute 的完整 Flight 参数、两种 source mode、SIMION 参数和不可达旧 Flight 主体实际删除；仅保留 `-AnalyzeRunPath` 历史分析与 `-ResumeFinalization` 原 run 收尾。下游 workpoint 迭代移除 Prepared/centroid 获取、重锚和专用恢复，真实 trial runner 只选当前 OA–MR 入口。`prepared_joint/trial.py` 删除 prepare/materialize/protection producer 与 CLI，保留轨迹等价和历史 probe 分析；新飞行仍由公共 `msplatform run`／`native_tracing` 原出生链承担，没有恢复跨组件重释放。

直接消费者同步删除已删 API 的调用，历史 component-exit 原 ID/clock/母群及篡改负例保留，Assembly prepare-only 与 finalization 保留。MR SIMION 文档移除 Prepared P/S 新运行命令。定向结果：退役首错3 PASS、legacy 同类8 PASS、trial+iteration 104 PASS、iteration runner 111 PASS（214.164s）、prepared execute 8 PASS（399.001s）、历史 component-exit 2 PASS、accelerator interface 13 PASS（51.430s），均0 skip；公共 IP–MR preflight 在补私有 host-state 后PASS（195.585s），退役 PowerShell 负例3 PASS。无商业求解或最终 Repository/双安装声明。

### C1 particle_release 收口与参考三类物种（候选索引）

现行作者、原生/参考消费者、安装探针与 gate catalog 已统一切换到既有 `particle_release` 和显式 `contracts.species`；旧 `ion_release` 生产包及其重复测试命名空间删除，不保留导入别名。源生成 PowerShell、双锥源配置和 RF 冻结快照按同一新所有者同步；历史科学 ID、原冻结字节与只读历史证据不改写。参考 Recipe 升级为 schema 3，物种表提供质量/电荷，初始粒子引用规范物种；公共 Recipe/追踪继续独立持有通用入口，reference 模块不再兼任通用调度。

同时完成已实拆的 IP–MR 连接与几何来源收口：`assembly.ip_mr_connection` 只负责选定 Assembly 连接，`assembly.geometry_primitives`、组件几何和 SIMION IO 各保留实际职责；旧 `prepared_joint.ip_mr_connection`、`prepared_joint.ion_processor_assembly` 与 `accelerator_interface.geometry` 删除。该删除不代替剩余 Prepared/OA 活跃职责退役。

首次精确索引只含旧包差异，4 个新增合同测试未被收入而产生4个收集 error；补齐后逐轮暴露参考 schema、通用追踪与 Assembly 新文件依赖并纳入同一候选。`c1-index-check-20261128T031610` 的56父测试／107回执全部成功（3.511s），含三类独立参考解析、负粒子/电子身份、源采样与旧模块缺席。RF 源预检另发现回执读取仍期待 schema 1、当前测试仍作者旧 role，已分别改为实际 schema 2/`repository_particle_release` 并显式 `species_kind=ion`；`c1-rf-index-check-20261128T032640` 的16父测试／31回执全部成功。SFI 当前 prepare/zero-gap 新粒子请求在 `c1-sfi-index-check-20261128T034344` 为52父测试、240 success／1既有环境skip（60.478s），只证明当前输入合同，不宣称旧 SFI 包已退役。补齐组件 v2 描述符、当前 schema、OA 诊断与 recorded-birth 反例后，`c1-combined-index-check-20261128T042129` 合并147父测试，425 success／1既有skip（80.858s）。双锥组件迁移另由 Agent 1 完成：组件目录109父测试、合同目录53父测试中，除两个明确要求正式公共 GATE 的宿主上下文用例外均通过；这两例及合并范围由后续正式门禁复验，不将裸跑环境错误算作生产 FAIL 或 PASS。最终组件索引 `c1-components-final-index-check-20261128T042407` 的187父测试／381回执全部成功（321.748s），Ruff 与 diff-check 通过。公共双锥 Changed 首轮因未配置 Lua 在安装预检失败；以实际 `C:/Program Files/SIMION-2020/lua.exe` 重跑后，安装夹具又暴露重复气体字段删除后的 `species_id` 读取，现改从唯一 `NITROGEN` 数据集取身份/质量，等待复验。后续安装夹具补齐实际 API 所需的环境/几何及记录，不再传独立 composition；公共 `c1-dual-public-gate-final.log` 仍FAIL，安装分片在 MR fixture 固定 SHA 断言停止，另一分片66父测试为200 success／7 failure／1 error，含旧 Store 作用域与 IP–MR 错误文本夹具；这些真实失败保持未关闭，不用前置索引绿灯覆盖。上述均不是商业 native、普通双安装或全 C 验收；完整变更测试索引复验及最终同 SHA 门禁继续执行。C1 候选提交/普通 push 为 `0b5a472d12cca3dc3610afaeb503ab3875b0ddc5`，local/remote 相同；规范 CLOC 2.10 `667f62db→0b5a472d` PASS：total code +1150、production +896、tests +254，unclassified=0，完整各语言 files/blank/comment/code 与过滤在外部 `c1-0b5a472d-cloc.log`。

### Prepared 控制器传输职责退出（WORKTREE）

旧 `prepared_joint.controller_state` 仅是 MR 纯组件的 stdio/CLI 适配，已移为 `workflows.mr_design.workpoint_controller`；原科学计算仍唯一来自 `components.multi_reflection_tof.workpoint_controller_state`，没有复制算法或旧名转发。实际 PowerShell 调用、测试、catalog 和 SIMION 文档同步切换，旧模块路径零现行引用。

直接模块30父测试／72回执全部成功（5.010s）；同命令中 path::method 写法不被 runner 支持，另以点分方法名复验路由。首次路由复验因新位置命中既有 `mr_design` 前缀而暴露5个额外实际测试，已更新对账而非缩范围；修正后1父测试／6回执PASS。精确索引首轮31父测试为77 success／1 failure；非法参数用例沿实际 import 发现 `prism_trial` 仍从旧 OA workflow 取已迁移函数，同步到组件 owner 后复验31父测试／78回执全PASS（11.968s），没有改错误门槛。该单元保留最终门禁欠项，不代表 Prepared 其他容器已经退役。提交/普通 push 为 `c734366a`；规范 CLOC 2.10 `0b5a472d→c734366a` PASS：total code +4、production +0、tests +4，unclassified=0，完整口径在外部 `mr-controller-c734366a-cloc.log`。

### Store 输入前置与离仓宿主边界（WORKTREE）

公共双锥 Changed 的失败已逐项定位：实际 Lua 5.1.5 通过 `SIMION_LUA_EXE` 显式选择；安装夹具改用唯一气体/环境/几何来源及记录；MR 当前组件和轴响应资源绑定实际字节；错误文本中的乱码统一恢复为规范 IP–MR/OA–MR/RF–IP/OA–TOF。`execute_fields` 在任何 Store/文件/进程操作前完成预算、I/O、materializer 与 artifact-reference 结构校验，保持原错误语义。

离仓历史质量谱曾因父级 token 泄漏而无法取得非继承 owner。公共进程适配现在仅清除 token、owner PID 和 role，保留显式状态库与 Python，原保护握手仍严格要求独立 owner；回归同时核原宿主错误/退出码保留。相关 Store/IPMR 正反例、原生资产与完整响应绑定模块均PASS；独立索引4父测试／9回执全PASS。公共离仓运行中历史质量谱/场读取、参考三类物种和记录出生已PASS；最终仍在历史 IP 旧 source schema 处失败，需只读事件解码，不能重新采样冒充历史，故未标最终通过。该单元提交/普通 push 为 `c43a0220`；CLOC 2.10 `c734366a→c43a0220` PASS：total code +409、production +6、tests +403，unclassified=0，完整口径在外部 `store-preflight-c43a0220-cloc.log`。

### 历史 IP 与 paired-static Store 接管（候选）

`particle_release._history.read_legacy_event_release_states` 只对历史 analyzer 的精确 schema1/旧 role 读取冻结 source 事件，恢复原ID、出生/质量/电荷、位置与速度单位；当前运行仍走正常 generator。10个冻结IP旧见证的返回/异常及全部输出SHA均保持，40个particle测试与18个上游准入测试通过，无 sampler 回调或历史字节改写。

paired-static 的实际 workflow、模型/样本来源、PA身份、投影与Store实现连同测试/夹具纳入包；独立索引首轮暴露的支持模块/字段缺失逐个补齐，19父测试最终只余一处 saved-model 夹具缺 `source_stage`，按真实 guard 补 `solved_saved` 后原用例通过。没有商业求解或新的科学资格。

本主题提交/普通 push 为 `065d4863`；CLOC 2.10 `c43a0220→065d4863` PASS：total code +1741、production +888、tests +853，unclassified=0，完整口径在外部 `history-paired-065d4863-cloc.log`。公共门禁中文档/卫生/文本已PASS，但一次后续运行因另一线正在迁移 event_analysis 导致源文件消失而失效并主动停止；这不是科学失败或有效完成证据，后续必须用冻结快照重跑。

### Prepared 历史分析准入退出旧容量台账（候选）

`prepared_joint.analysis_inputs` 不再读取 `execution.capacity_ledger` 或 `capacity_ledger_lifecycle`；现有 `guard_historical_measured_flight` 在准入、校验和冻结期间持原 manifest/config 的只读 OS 保护，并核 execution request、completion、终态和停止 writer。原科学ID、路径、完整 original-ID merge、母群数量和失败阶段检查保留，不读取/哈希大型原始 log/FLY2，也不创建第二 owner。

直接准入3父测试在精确索引全部通过，覆盖成功/失败、错误 owner、不完整 merge、未停止 writer、缺件与同长度篡改；安装探针直接段/CLI4场景和真实 PowerShell 公共消费者十场景均通过。原迁移页之外，MR PROJECT 的旧 canonical ledger 描述已改为当前历史 guard。最终普通发行、完整 Repository 和真实大载荷/native仍待同 SHA 验收。该主题提交/普通 push 为 `1e88f65f`；CLOC 2.10 `065d4863→1e88f65f` PASS：total code +350、production +274、tests +76，unclassified=0，完整口径在外部 `prepared-admission-1e88f65f-cloc.log`。

### MR 事件/观察/相位职责退出旧容器（候选）

`prepared_joint.event_analysis` 的实际事件完整性、冻结源解析和 CLI 已唯一迁至 `analysis.mr_event_analysis`；MR observation 读取/碰撞/相空间归 `analysis.mr_observations`，原生完成解析归 `analysis.native_completion`，相位科学合同归 `contracts.drift_phase_contract`，中立多边形判定归 Assembly。`CandidateContractError` 的唯一定义归公共机器合同，原组件导入与公共导入保持同一个类型对象，无第二实现。

旧 `prepared_joint/event_analysis.py`、旧组件 drift 模块和只剩重导出的 backend observation 模块均删除，无别名或 lazy-import 豁免。实际 Python/PowerShell、冻结资源、测试与文档同步；catalog 对 `native_completion` 同时选择自身和实际批次/tracking 消费者，新增正反路由用例，不以空选择通过。

原直接分析/CLI 180测试、生产消费者174测试通过；其他相关套件78（1既有skip）、116（14 skip）、26测试均通过，科学边界16/16 PASS。公共选择器在完整 Git 元数据下67父测试／322回执全PASS，Changed 合同109父测试／460回执全PASS。共享测试仍报告旧 gas 字段、Prepared AST和 host-context 等其他在途欠项，不能写成全仓通过；普通双安装、Repository 和商业 native 留待最终同 SHA。

本主题已提交并普通 push `3b0b348444974119f0fdcdbdef14d4d0e36c211e`，local/remote 一致。规范 CLOC 2.10 `1e88f65f→3b0b3484` PASS：total code 624972→627172（+2200）、production 305884→307497（+1613）、tests 319088→319675（+587），unclassified=0；逐语言 files/blank/comment/code、输入快照和完整过滤口径在外部 `C:/Users/Liao/msplatform-artifacts/architecture-c-20261127/mr-event-3b0b3484-cloc.log`。该计数是中间候选差值，不代替 C 最终基线对账。

### C 迁移后回归夹具复验

在 `3b0b3484` 干净跟踪树上以实际 `unittest` 重跑两个已知欠项：IP batching 为33父测试／10 ERROR（15.610s），OA–MR 为52父测试／2个子例FAIL（125.717s）。前者是手工 resolved fixture 未经过当前 `project_ip_baseline`，后者仍 AST 抽取已删除的 Prepared 飞行调度分支；均不是商业求解结果。

IP fixture 现从唯一 `gas_environment` 和 baseline 生成规范原生视图，worker HS1 期望值也从该已投影配置及 numerics 派生，不恢复重复气体权威或旧质量常数；33父测试全PASS（15.431s），0 skip。OA–MR 保留当前真实 owner 的覆盖/不足资源profile、原500/2500/2000固定分区和最大缺失单元观察断言，仅删除已退役 Prepared owner 的两个无效子例；定向1父测试／2子例PASS，完整52父测试全PASS（116.829s），0 skip。当前 Prepared 历史分析/恢复职责及其专门测试不因这次删减免除。Ruff 与文档 StructureOnly PASS（323 files，0 error）；外部日志为 `fix-ion-batching-unittest-r2.log`、`fix-oa-mr-unittest.log` 和 `regression-doc-structure.log`。未运行原生、完整 Changed/Repository 或双安装。

代码与本记录候选已提交并普通 push `6c0d0be7432ad1361c1fa1c76874cbe1870bcc9e`。规范 CLOC 2.10 `3b0b3484→6c0d0be7` PASS：total code +4、production +0、tests +4，unclassified=0；完整逐语言及过滤证据在外部 `regression-fixtures-6c0d0be7-cloc.log`。仍未关闭 CA19 或整批验收。

### C2 记录型 Joint 分析职责迁移（候选）

旧职责→新入口：`prepared_joint.analysis_contract` 的后验科学合同校验迁至 `analysis.joint_analysis_contract`；`prepared_joint.diagnostics` 的临时 CLI 删除，实际分析统一由 `workflows.historical_joint_analysis` 的 `analyze_recorded_joint_flight`、`main` 和既有 Store `publish_joint_analysis` 承接。旧 `analysis_inputs` 与 PowerShell 分析 owner 仍是下一条退役边界，本单元不声称整个 `prepared_joint` 包已消失。冻结证据中的 `prepared_joint_trial.json`、历史 role/mode 与原始字节不改写。

测试定位同步为 `test_recorded_joint_diagnostics.py`／`RecordedJointDiagnosticsTests`；这是有界旧→新路径映射，不继承原 PASS。迁移后20父测试实跑64.346s，19通过、1个既有显式 native-97 复验 skip；实际 CLI 两次输出 `RECORDED_JOINT_ANALYSIS=PASS`。准备侧合同消费者8父测试全PASS（27.646s），Changed 路由定向1父测试PASS。Ruff 与 diff-check 通过。外部日志为 `recorded-joint-diagnostics.log`、`recorded-joint-preparation-consumer.log`、`recorded-joint-selection.log`。

补充 `test_execution_compiler` 45父测试发现2 FAIL／1 ERROR（39.635s）：`single_reflection_flight` 旧注册已删而测试仍编译它、OA 设计 blocker 预期失效、普通 profile 数11≠12；这些对象不在本单元 diff，保留为后续对账，不记为当前迁移回归通过。Prepared PowerShell 全场景首轮因临时 installed 夹具仍写旧 diagnostics 路径而无效，已停止重复失败并修正为真实新模块；修正后真实公共入口1父测试／10场景全PASS（376.781s），覆盖原合同修改/删除、冻结 admission/诊断缺件、分析失败、错误 owner、不完整 native、容量与 seal 失败，原源字节不变且无原生飞行；其余8个 admission/恢复/历史身份父测试亦全PASS（26.034s）。日志为 `recorded-joint-prepared-consumer-r2.log` 和 `recorded-joint-prepared-remainder.log`。文档 StructureOnly PASS；未执行商业 native、完整门禁或双安装。

本单元已提交并普通 push `2db14205f51713effde159ac2f50ed9a703fea0a`。CLOC 2.10 `dda2ad61→2db14205` PASS：total code -5、production -2、tests -3，unclassified=0；完整逐语言和过滤口径在外部 `recorded-joint-2db14205-cloc.log`。

### C4 执行编译合同测试收口

上节保留的3个执行编译欠项已按当前机器合同逐项处理：Python owner 测试删除对已退役 `single_reflection_flight` Assembly workflow 的多余调用，继续实测成功、失败、缺失和不可用解释器；六组件当前实际11个 profiles，逐 profile 编译断言由旧12改为11；OA 示例的 `single_reflection_mass_analysis/mass_spectrum` 无当前执行 profile，现明确断言 NEEDS_IMPLEMENTATION、unsafe 且零命令，不再期待旧 profile 才能产生的 objectives/constraints/outputs 文本。没有修改生产编译器、执行准入或科学参数。

完整 `tests.contracts.test_execution_compiler` 45父测试全PASS（34.380s），0 skip；日志 `execution-compiler-current-contracts.log`。Ruff 与 diff-check PASS。该结果只关闭上述测试合同欠项，不表示 Prepared 容器、CA19、完整门禁或原生验收已经完成。

本单元提交并普通 push `cf3e398e`；CLOC 2.10 `14f34b06→cf3e398e` PASS：total code -3、production +0、tests -3，unclassified=0。逐语言和过滤口径在外部 `execution-compiler-cf3e398e-cloc.log`。

### C2/C4 FullJoint 特殊总控退出（候选）

`accelerator_interface.ps1` 删除 `FullJoint`、`ResumeFinalization`、`ResultPath` 及其 Prepared 恢复转发、`Invoke-JointOwnerStage` 和旧拒绝分支；保留现有 OA/IP 接口准备、显式 Python、冻结依赖、容量与发布链。`runtime_dependencies.json` 中 Prepared 执行脚本不再登记为 accelerator_interface 的依赖。历史 FullJoint 运行、原始记录与只读身份不改写；当前文档不再把该模式列为运行方式。

旧 finalization 转发测试和只服务于该转发的 context 测试随实现删除；新增统一 PowerShell 参数边界的真实负例，传 `-FullJoint` 时在创建 owner/artifacts 前失败。接口与旧跨组件重释放套件13父测试全PASS（49.975s），新增 FullJoint 负例另1父测试PASS，均无 skip；日志 `fulljoint-retirement-interface.log` 与 `fulljoint-option-absent.log`。

完整依赖套件20父测试首轮18通过／2 FAIL（169.141s）：accelerator closure 仍要求已脱钩的 Prepared 脚本，删除该过时断言后定向1父测试PASS；另一个失败是 SFI 仍用 `single_reflection_flight` consumer 冻结当前准备，不能靠删测试消除，列入下一条 SFI 实修。文档 StructureOnly、Ruff 与 diff-check PASS。本项不表示 Prepared 分析 owner、SFI 或 CA19 已全部退出。

本单元已提交并普通 push `11188671`。CLOC 2.10 `569b66b9→11188671` PASS：total code -53、production -24、tests -29，unclassified=0；完整逐语言和过滤口径在外部 `fulljoint-11188671-cloc.log`。

### C2 SFI 脉冲职责去重（候选）

旧 `single_reflection_flight/pulse.py` 实际混合三种职责：`select_discovery_pulse` 与 `_capture_bounds` 已由 `analysis.pulse_selection` 唯一承接，删除旧重复实现；`resolve_phase_flight` 原样迁到 `workflows.pulse_execution`，继续调用同一 `validate_native_flight`。runtime、collect、prepare 和对应测试改用真实 owner；未改变 discovery/full-instrument 分支、时钟、候选脉冲、几何或物理参数。

脉冲、收集和准备共78父测试全PASS（72.595s），0 skip；日志 `sfi-pulse-migration.log`。runtime 54父测试中53通过，唯一 ERROR 仍是旧 `single_reflection_flight` consumer 无法冻结当前准备，不能归因于新函数，也不能删该测试；`test_cold_runtime_uses_actual_frozen_consumer_and_rejects_missing_inputs` 留待整条 SFI 准备迁移。新 owner 已加入 owner 与安装 Changed 路由，定向1父测试／2路径全PASS；日志 `sfi-pulse-selection.log`。Ruff/diff PASS，未运行商业 native。

本单元已提交并普通 push `ae3ff03f`。CLOC 2.10 `9f53e231→ae3ff03f` PASS：total code -83、production -86、tests +3，unclassified=0；完整逐语言与过滤口径在外部 `sfi-pulse-ae3ff03f-cloc.log`。

### C2 SFI 场证据与请求合同迁移（候选）

旧职责→新 owner：`field_evidence`、`field_plan`、`frontend_fields`、`downstream_fields` 分别迁至同名 `backends.simion` 模块，继续负责原生资产证据、场规划、成员生产和命令适配；请求版本校验归 `contracts.single_reflection_preparation`，五份版本化 schema 迁至 `contracts/schemas/single_reflection_request_v*.json`。原旧包四个场模块及私有校验器删除，调用、测试、当前文档和 Changed 路径同步；schema `$id` 和冻结历史记录不改写。迁移中发现的 downstream→workflow 反向导入已切到合同 owner，没有以保留旧依赖消错。

场规划/生产/准备100父测试中99通过（86.409s）；唯一 `test_plain_lua_audit_reads_real_properties_and_rejects_bad_grid` FAIL 为 `response_paths=None`。在前一提交 `d7aeafed` 的独立工作树上同例以相同方式FAIL（1.969s），确认不是本次路径迁移引入；原失败保留，不据此宣称全绿。请求版本5父测试中4项纯合同PASS，唯一 freezer ERROR 仍是旧 consumer 不存在；完整依赖20父测试19通过，唯一 FAIL 同为旧 consumer。Changed 三个计划/缺失/更名用例全PASS（27.432s）。日志为 `sfi-field-backend-migration-r2.log`、`sfi-request-contracts.log`、`sfi-field-backend-dependencies-utf8.log`、`sfi-plain-lua-base-d7aeafed.log`、`sfi-field-backend-verify-changed-r4.log`。文档/Ruff/diff PASS；未运行商业 native。

本单元已提交并普通 push `206c760c`。CLOC 2.10 `d7aeafed→206c760c` PASS：total code +15、production +12、tests +3，unclassified=0；逐语言和过滤口径在外部 `sfi-fields-206c760c-cloc.log`。

### C2 Prepared 中 MR 数学职责退出（候选）

旧 `prepared_joint.joint_mirror_stripe_l0` 与 `prism_handoff` 归 `components.multi_reflection_tof` 同名模块：前者保留固定几何 Mirror–Stripe L0 算法，后者保留 P1/P2→Stripe 相空间交接；二者不再是流程容器成员。MR design、trial/workpoint、运行资源、全部测试和安装/Changed 路由改用组件 owner，原模块实际删除，无别名。公式、几何、工作点与参数未改。

相关8个测试模块共169父测试全PASS（121.427s），0 skip；安装 Mirror–L0 路由定向1父测试PASS。日志为 `prepared-mr-domain-migration.log` 与 `prepared-mr-domain-selection.log`。Ruff/diff PASS；未执行原生。Prepared 其余运行/恢复职责仍未关闭，本项不是 CA19 完成。

本单元已提交并普通 push `428cb06e`。CLOC 2.10 `12b46917→428cb06e` PASS：total、production、tests 的 code 均为0净变化，unclassified=0；完整逐语言 files/blank/comment/code 与过滤口径在外部 `prepared-mr-domain-428cb06e-cloc.log`。

### C2 fixed-grid 工作点归入 MR design（候选）

旧 `prepared_joint.fixed_grid_workpoint` 的固定网格有限3D工作点审计、Jacobian传输与恢复校验归 `workflows.mr_design.fixed_grid_workpoint`；真实 PS/Python/CLI、测试和路由同步，旧模块删除且无别名。算法、工作点、证据和恢复合同未改。

三套件172父测试首轮169通过、2 FAIL／1 ERROR（402.462s）：补齐测试的 `from mr_design import ...`、历史 manifest 的当前 run_config 投影，以及当前 `artifacts/components/multi_reflection_tof/runs` 根后，相关定向均通过。两个 `binding=None` FAIL 在 `d7aeafed` 独立工作树原样复现（2.154s），不是本次迁移引入，保留待后续定位。原生消费者修正后103父测试最终102通过／1既有历史资产 skip（74.039s）；无商业原生执行。日志为 `prepared-fixed-grid-migration.log`、`prepared-fixed-grid-native-consumers-r3.log`、`static-workpoint-base-d7.log`、`fixed-grid-provider-fixture-current-root.log`。Ruff/diff PASS。本项不代替完整同 SHA 验收。

本单元已提交并普通 push `c72226ec`。CLOC 2.10 `e1ae73e4→c72226ec` PASS：total code +7、production +0、tests +7，unclassified=0；完整逐语言与过滤口径在外部 `fixed-grid-c72226ec-cloc.log`。

### C2 downstream 工作点控制器退出 Prepared（候选）

旧 `prepared_joint.downstream_workpoint` 的有限状态控制器、实测观察评估、bounded step、checkpoint/恢复决策归 `workflows.mr_design.downstream_workpoint`，与同 owner 的 fixed-grid 审计和公共组件数学实现组合。真实 CLI、PowerShell、合同测试、当前文档与路由全部切换；旧模块删除，无转发。物理参数、终止理由、原始ID和恢复判据未改。

控制器/恢复/历史准备共260父测试全PASS（423.856s），0 skip；独立历史 owner 负例PASS。真实原生消费者 PowerShell 链103父测试102通过／1既有历史资产 skip（87.686s）。日志为 `prepared-workpoint-owner-migration.log`、`prepared-workpoint-native-consumers.log`、`prepared-workpoint-admission-target.log`。Ruff/diff PASS；未执行商业 native。Prepared 的 trial/source/准备/admission 容器仍未全部退出。

本单元已提交并普通 push `06514b6c`。CLOC 2.10 `a2a979b2→06514b6c` PASS：total、production、tests 的 code 均为0净变化，unclassified=0；逐语言与过滤口径在外部 `workpoint-06514b6c-cloc.log`。

### C2 MR 整批恢复适配器退出 Prepared（候选）

旧 `prepared_joint.continuation` 归 `workflows.mr_design.batch_continuation`，继续组合公共 whole-unit planner、原生完成解析与来源保护；并非 checkpoint 重建器的重复实现。公共函数改为 `build_joint_whole_unit_plan`，CLI 参数改为 `--current-preparation`，不留旧别名。真实 OA–MR、runtime support、测试和冻结路径同步，历史 `mode=prepared_joint`、角色和 manifest 证据仍按原版本只读识别。

首轮41父测试出现2 ERROR／2个既有 SIMION_EXE skip：一个为遗漏的包级导入，另一个仍调用随旧飞行退役的 `_continuation_waveforms`。前者修正；后者删除，因为当前 `test_prepared_joint_rejects_program_source_and_waveform_drift...` 已对 waveform 等角色分别执行缺失与 SHA 漂移负例，未减少现行覆盖。最终40父测试38通过／2既有显式原生 skip（23.754s），OA–MR 52父测试全PASS（128.651s），冻结导入定向1 PASS。日志为 `prepared-batch-continuation-r2.log`、`prepared-batch-continuation-oa-mr.log`、`prepared-batch-continuation-freeze.log`。Ruff/diff PASS，无商业原生执行。

本单元已提交并普通 push `f0822e12`。CLOC 2.10 `c86a9e8f→f0822e12` PASS：total code -20、production +0、tests -20，unclassified=0；完整逐语言和过滤口径在外部 `batch-continuation-f0822e12-cloc.log`。

### C2 记录型 Joint trial 归分析层（候选）

旧 `prepared_joint.trial` 只保留历史等价冻结、轨迹表示比较和 centroid/probe 分析，实际迁至 `analysis.recorded_joint_trial`；测试同步为 `test_recorded_joint_trial.py`／`RecordedJointBatchTests`。原 CLI 消费者、安装探针和 Changed 路由改用新 owner，旧模块删除，无别名。历史 `prepared_joint_trial.json`、role、ID、时钟和冻结字节不改写。

8个记录/历史准备父测试全PASS（20.469s），2个直接 CLI/等价消费者PASS，新路径的 Changed 路由1父测试PASS。日志为 `recorded-joint-trial-owner.log`、`recorded-joint-trial-consumers-r2.log`、`recorded-joint-trial-selection.log`。Ruff/diff PASS；未执行商业 native。Prepared 的原生准备、handoff 和 admission 仍未全部退出。

本单元已提交并普通 push `bd0ed648`。CLOC 2.10 `22aab80c→bd0ed648` PASS：total、production、tests 的 code 均为0净变化，unclassified=0；完整逐语言和过滤口径在外部 `recorded-trial-bd0ed648-cloc.log`。

### C2 Prepared 通用准备模块拆分（候选）

旧 `prepared_joint.preparation` 的 manifest 绑定 MR 证据读取归 `results.mr_reference`；执行合同／受控预算校验归 `workflows.mr_design.execution_contract`，继续调用 `analysis.joint_analysis_contract` 与同 owner 的 bounded-resume 校验。原生准备、handoff、接口和 prism 研究消费者全部改用真实 owner；旧模块删除，无兼容导出。

六组实际消费者共82父测试全PASS（112.939s），0 skip；日志 `prepared-preparation-owner.log`。新增两个新模块的 Changed 路由，分别验证6个直接消费者及 execution→downstream 的5个额外实际消费者，定向1父测试／2路径PASS；日志 `prepared-preparation-selection-r3.log`。Ruff/diff PASS；未执行商业 native。旧 `native_preparation`、`ip_mr_handoff` 和 `analysis_inputs` 仍待各自迁移，不以本次拆分宣称容器已退出。

本单元已提交并普通 push `e5817702`。CLOC 2.10 `c4d1a7c2→e5817702` PASS：total code +30、production +13、tests +17，unclassified=0；完整逐语言和过滤口径在外部 `prepared-preparation-e5817702-cloc.log`。

### C2 Prism 原生 trial 归 OA–MR 工作流（候选）

旧 `prepared_joint.prism_trial` 的实际 P1/P2 有限3D trial 物化、观察、终止与分析归 `workflows.oa_mr.prism_trial`，由真实 OA–MR 公共入口消费；MR design、fixed-grid、记录分析与安装探针同步，旧模块删除，无别名。几何、数值、粒子 ID、终止原因和物理参数未改。

直接 prism 测试70父测试全PASS（10.352s）；真实离仓 provider 与 provider transport 定向全PASS，Changed 路由1父测试PASS。259项 OA–MR／控制器长回归中，唯一失败来自该轮开始前的旧快照仍导入旧包；修正后当前离仓探针实际通过，该历史失败不删除。另两个既有 PowerShell `binding=None` 失败仍不冒充通过。日志为 `prepared-prism-trial-direct-r2.log`、`prepared-prism-trial-detached.log`、`prepared-prism-trial-consumers.log`、`prepared-prism-trial-selection.log`。Ruff/diff PASS；未执行商业 native，最终同 SHA 门禁仍待跑。

本单元已提交并普通 push `7a9fc3ca`。CLOC 2.10 `e8ea4767→7a9fc3ca` PASS：total、production、tests 的 code 均为0净变化，unclassified=0；完整逐语言与过滤口径在外部 `prism-trial-7a9fc3ca-cloc.log`。

### C2 MR 原生场审计拆分（候选）

旧 `prepared_joint.native_preparation` 的场输入／原生查询、操作点渲染和证据冻结归 `backends.simion.mr_field_audit`；纯接口残差与事件能量汇总归 `analysis.mr_field_audit`。旧模块实际删除，没有同义 workflow 容器；查询仍不启动求解器，分析仍不授予匹配或性能资格。来源、时钟、6D、单位和输入身份校验未改。

最终场审计与四路径 Changed 路由共13父测试全PASS（6.079s），0 skip；日志 `prepared-field-audit-final.log`。Ruff/diff PASS，未执行商业 native。Prepared 仅剩 handoff 与旧分析 admission/owner 等待后续实修，本项不是 CA19 完成。

本单元已提交并普通 push `3283e2a7`。CLOC 2.10 `844ac30c→3283e2a7` PASS：total code +19、production +15、tests +4，unclassified=0；逐语言和过滤口径在外部 `field-audit-3283e2a7-cloc.log`。

### C2 IP–MR handoff 职责拆分（候选）

旧 `prepared_joint.ip_mr_handoff` 的连接校验、位姿转换和完整母群状态写出归 `assembly.ip_mr_handoff`；实测 IP／参考 MR 能量分布比较归 `analysis.mr_exit_energy`。共同 JSON／文件身份读取复用 `results.mr_reference`，没有复制第二套实现。版本化 matching schema 归 `contracts/schemas/ion_processor_matching_request.schema.json` 并通过安装资源定位；首次迁移暴露的全局 schema 注册缺 `$id` 已补稳定标识，字段和校验规则不变。原模块删除，无别名。

handoff、能量比较、接口准备、场审计与7条新路径路由共47父测试全PASS（10.965s），0 skip；日志 `prepared-handoff-split-r2.log`。Ruff/diff PASS，无商业原生执行，不是 C 最终验收。本单元已提交并普通 push `7584e8f897802c1a988728bd47c090ffb28dcbf8`。至此 Prepared 只剩旧分析 admission／PowerShell owner，下一步切到现有 Store 后删除，不保留容器壳。

CLOC 2.10 `d995a2e77c52406426d131286900ebccef0fdea4→7584e8f897802c1a988728bd47c090ffb28dcbf8` PASS；规范输出 `handoff-7584e8f8-cloc.log`，分类器 SHA-256 `d3abfc94e920066445561b696c76131b43eab9713a0cbcb9e2c1270ba7136952`，语言定义 SHA-256 `985e60f06bd8981c36966a0895cccfccd182fd625c79eb6ae94b65a12c5508a6`。下表为 files／blank／comment／code 的基线→结果（delta）；完整逐语言结果与过滤口径在原日志，unclassified=0。

| 类别 | files | blank | comment | code |
|---|---:|---:|---:|---:|
| total | 2415→2416 (+1) | 36956→36971 (+15) | 45472→45473 (+1) | 627083→627115 (+32) |
| production | 1417→1418 (+1) | 19574→19589 (+15) | 15583→15584 (+1) | 307425→307453 (+28) |
| tests | 998→998 (+0) | 17382→17382 (+0) | 29889→29889 (+0) | 319658→319662 (+4) |

非零代码变化为 total JSON +14、Python +18；production JSON +14、Python +14；tests Python +4。`WORKTREE_TRACKED_DIRTY_COUNT=0`，未跟踪产物不属于本提交。

### C2 历史联合分析准入与 Store owner 收口（候选）

旧职责→新入口：历史 run／上游来源准入、完整原 ID／时钟／停写核对由 `workflows.historical_joint_analysis.publish_joint_analysis` 直接承担；外部 post-hoc 合同先取得写排除保护，再由公共 `freeze_file` 冻结到本次 Store run，分析器只接收该副本。发布、容量和失败恢复使用既有 `run_managed_stage`／Store，不再有第二套生命周期。

实际删除 `workflows/prepared_joint/analysis_inputs.py`、`workflows/prepared_joint/__init__.py`、`workflows/resources/prepared_joint_execute.ps1` 和 `tests/test_prepared_joint_execute.py`；无别名或转发壳。有效 CLI／owner／等价性测试迁至 MR 分析 owner，准入正负例迁至 `tests/execution/test_historical_joint_publication.py`。runtime dependency 的 prepared consumer、旧脚本和当前旧名资源 ID 删除；历史 `mode=prepared_joint`、manifest 输入名与只读 continuation reader 不改写。负例覆盖错误 owner、未完成、未停 writer、缺件、篡改及缺观察预算，均在创建 Store 前拒绝且原字节不变。

真实 Store 测试连续完成无显式合同和有显式合同两次发布；第二次删除原合同后，发布清单中的冻结副本仍逐字节一致。定向48父测试全PASS（121.636s），0 skip；日志 `prepared-retirement-targeted-final.log`。依赖键与 Changed 路由3项PASS，修正后的两个实际冻结消费者用例2项PASS（18.375s）；文档 StructureOnly PASS（321文件、0错误）。完整依赖模块首轮9项失败、第二轮剩2项 Prepared 路由／夹具失败及1项 SFI 旧 consumer；前两项已复验通过，SFI 由独立提交整合，不能据中间轮次称全模块或最终门禁通过。Ruff、JSON 和 diff 检查通过；安装探针语法 PASS，尚未重跑双发行离仓或商业 native。

本单元已提交并普通 push `1db5b72615aa5de1924861c8dde82ba9406becf8`。CLOC 2.10 `f103032d255abd5a2a907e99117d1d01688075a3→1db5b72615aa5de1924861c8dde82ba9406becf8` PASS，日志 `prepared-retirement-1db5b726-cloc.log`；分类器／语言定义 SHA 与上单元相同，完整过滤口径见原日志，unclassified=0。

| 类别 | files | blank | comment | code |
|---|---:|---:|---:|---:|
| total | 2416→2412 (-4) | 36971→36937 (-34) | 45473→45281 (-192) | 627115→626522 (-593) |
| production | 1418→1415 (-3) | 19589→19572 (-17) | 15584→15574 (-10) | 307453→307147 (-306) |
| tests | 998→997 (-1) | 17382→17365 (-17) | 29889→29707 (-182) | 319662→319375 (-287) |

total 代码变化为 JSON -69、PowerShell -170、Python -354；production 为 JSON -69、PowerShell -170、Python -67；tests 仅 Python -287。`WORKTREE_TRACKED_DIRTY_COUNT=0`，未跟踪产物不计入。

### C2 MR 新场 provider binding 修复（候选）

`run_downstream_workpoint_iteration.ps1` 的新执行分支在容量续期和 trial 前读取实际 `summary.json`，要求 `status=success` 且存在 `field_binding`，再把该值传给现有 trial；不再让新场分支以空 binding 继续。已完成 provider 的匹配分支继续使用公共 resolver 验证的 binding，不虚构一次新求解或要求不存在的 summary。

`PowerShellTrialBoundaryTest` 12/12 PASS（13.206s），0 skip；覆盖普通新场、completed match/nonmatch/invalid、同场复用、镜像变化、预检和 provider 失败、native 旁路等；日志 `mr-provider-binding-fix-r2.log`。首轮 completed-match 负例发现 summary 读取误覆盖复用分支，已收窄到新执行路径后全组复验。无商业 native 或最终门禁声明。

已提交并普通 push `d5f6821ca8e8ee2ed4fbbffb4d31f09ee6e54117`。CLOC 2.10 `1b365703→d5f6821c` PASS：total 与 production 均 files/blank/comment 不变、code +7，tests 全项不变，unclassified=0；逐语言和过滤口径在 `mr-provider-binding-d5f6821c-cloc.log`。

### C2 SFI 旧包初次整合与覆盖复审（候选，未闭合）

Agent 1 的独立提交 `e96ddc4954353bff231e24f42a2604bd199af896` 删除旧 `workflows/single_reflection_flight` 的 `__init__`、prepare、collect、continuation、runtime，无别名或转发；主线普通 cherry-pick 为 `6b61442c58ffb4fb23df289e43c4141ab8b7d086`。源／clock 和 release 由公共 Recipe／particle_release 承接，实际 Program／tracking／结果归现有 backend／results。保留历史 schema、科学 ID 和只读证据。

Agent 1 的保留目录 discovery 为117/117 PASS（34.969s），0 skip。主 Agent 将通用 dependency freezer 用例改到现有 Assembly consumer，以当前 backend 冻结导入、容量 lease 和缺模块负例替换旧 SFI producer 探针；完整 `tests.execution.test_dependencies` 20/20 PASS（177.016s），0 skip，日志 `sfi-integrated-dependencies.log`。门禁删除已不存在的模块、计时和旧路由，并加入当前 tracking／`test_single_reflection_iob_verifier.py`；现行 INTEGRATION 改用公共 Recipe／tracing，旧数字明确只属历史。

独立 Agent 2 复审结论为 **request changes**：旧 producer 专属准备／固定分段测试可退役，新 IOB 的20项迁移有效；但仍有当前 `tracking_program` observer、`fields.py` 输入矩阵、真实 Lua field verifier、shared-time parser 和容量恢复负例被误删，外部 installed/platform 消费者亦待迁移。因此暂停 orphan production 删除，由 Agent 1 补回并迁移覆盖，Agent 3 处理外部消费者。当前不得把局部117项、依赖20项或旧测试数字称为 SFI／CA19 完成。未运行商业 native 或双发行最终验收。

路由／依赖整合已提交并普通 push `0455d0fe2bf34b7f1645a178dad6bc52a99e1627`。CLOC 2.10 `912c4a49→0455d0fe` PASS：total files 2397不变、blank -1、comment -43、code -130；production files 1410不变、blank +1、comment不变、code -111；tests files 987不变、blank -2、comment -43、code -19；unclassified=0。逐语言与过滤口径见 `sfi-routing-0455d0fe-cloc.log`。

另发现工作区顶层 `common/`、`projects/`、`integrations/` 是 Git 未跟踪的忽略残留，共1860个文件；其中1858个为 `__pycache__/pyc`，两个非缓存文件已在外部 `retired-root-noncache/` 保存字节、SHA-256和来源清单。common IOB 与当前包资源逐字节相同，projects 的 processed GEM 无消费者，integrations 无非缓存文件。三棵物理旧根已删除，路径检查全部 ABSENT；这属于工作树清理，不伪造 Git 删除记录。

### C2 SFI 覆盖回补、外部消费者与 orphan 删除（候选）

Agent 1 以 `319415b4c95f82eec17eed227f8448666fed7a7d` 补回实际 observer、field-design、真实 Lua verifier、shared-time parser 和 stopped-source 负例；主线 cherry-pick 为 `6acc9b6badd25d2bffdc4675b29f8ea360aed89b`。Agent 3 以 `ff56e70fe8465730af12065ee240f2c1126230c1` 迁移 installed/platform／field-workbench 等外部消费者，主线为 `6dc473b651575c2c0d75f6bba4237e1e2bf66dd7`。没有恢复旧 producer 包或容器。

覆盖映射保留四个 Program observer、14个 field-design 父方法、5个真实 verifier／cache identity 方法、shared-time 三个正负例及 stopped-source 负例。主线 SFI discovery 140/140 PASS（51.846s），tracking／恢复9项 PASS（0.268s）；日志 `sfi-coverage-main-6acc9b6b.log`、`sfi-coverage-execution-6acc9b6b.log`。外部 API／workbench／recorded-birth／parser 48项 PASS（23.359s），日志 `sfi-external-consumers-main.log`。

随后把仍在使用的 `preflight_frontend_resources` 原算法及数值依据迁到 `backends.simion.native_plans`，实际删除孤儿 `downstream_fields.py`、`frontend_fields.py`、`field_plan.py`、`workflows/pulse_execution.py`、`contracts/single_reflection_preparation.py` 和当前 contracts 下五份旧 request schema；`results/historical_schemas/`、历史请求 fixture 和 migration map 保持原字节。安装探针改用真实 Recipe→prepared model→`plan_solve_fields`，删除原 producer 依赖，并加入旧模块缺席断言。路由加入公共 recorded-birth 与新 `test_native_field_verifier.py`，修正 regex／exact 及真实附加消费者对账。

最终该工作树 SFI 140/140 PASS（44.267s），外部及公共入口52/52 PASS（22.975s），日志 `sfi-orphan-retirement-main.log`、`sfi-orphan-external-main.log`；Ruff、安装探针语法和 diff PASS。依赖／路由24项首轮仅旧 `frontend_fields.py` 子案失败，改测实际 `field_validation.py` 后1项复验 PASS（4.095s），其余23项 PASS（207.308s）；日志 `sfi-orphan-dependencies-routing.log`、`sfi-current-field-route.log`。合并后完整 finalization／stopped-source 与 field-observation 再跑14/14 PASS（39.629s），日志 `sfi-cross-suite-recovery-main.log`。未执行商业 native 或双发行最终验收，不能据此标记 CA19。

本单元已提交并普通 push `ece6ae76910a4e302161461d5ed264f2d3eb538f`。CLOC 2.10 `c44cc1d2→ece6ae76` PASS：total files -10、blank -81、comment -55、code -2666；production files -10、blank -81、comment -57、code -2676；tests files/blank 不变、comment +2、code +10；unclassified=0。逐语言与过滤口径见 `sfi-orphan-ece6ae76-cloc.log`。后续文档门将旧 request9/10 链接改到 `results/historical_schemas/` 并明确只读边界，StructureOnly PASS（321文件、0错误），日志 `current-c2-documentation-r2.log`。

### C5 当前 wheel 离仓冒烟（WORKTREE，非最终验收）

以当前工作树实际构建直接 wheel。首次本机增量构建误收 `build/lib` 中已删除 SFI／Prepared 的旧副本，安装探针据此拒绝；确认正式 harness 从 Git 文件重建源码后，仅删除可重建的 `build/lib` 缓存并重建。第二份 wheel SHA-256 为 `be24c858595569ec275178ddc9d7a52d76563970111a44de72914ca6f33f99f7`，大小5,868,333 B；旧包缺席。没有修改生产清单来掩盖缓存污染。

随后在仓库外带空格路径创建普通非 editable consumer，安装该 wheel 及 `requirements-lock.txt` 中声明的依赖，使用 `-I` 从安装包资源实际执行 `python -m msplatform validate <oa_split_tof_native_small_v1.toml>`，成功返回 `implemented=true`、`native_verified=false`、`verification_scope=scientific_compilation_only`。日志为 `wheel-smoke-worktree-r2.log`、`wheel-smoke-all-dependencies-r2.log`、`wheel-smoke-validate-all-r2.log`。中间缺 `referencing`／`h5py` 的失败已保留；没有声称无网络初始安装、源码不可访问负例、sdist 重建或 native 通过。本项不替代最终同干净 SHA 双发行验收。

### C2 OA Candidate 重复别名首片（候选，整包未闭合）

Agent 4 的 `5c1eb131f312e4b0a2391671c7052cac7720e044`／主线 `c44cc1d2d18c22519aeafe7fb761d20806081eaf` 删除 compile／geometry／sync 中无独立职责的别名和包装，测试直接核 Component／backend 真 owner；没有新建 `oa_candidate_v2`，`oa_formal` 继续缺席。保留仍被真实消费者使用的文件绑定生成、局部研究、历史读取和原生执行能力，不把它们改标历史或 prepare-only 来退役。

该定向范围58 PASS／1 FAIL／1 SKIP（7.295s），另有冻结隔离 PASS（15.873s）和3个 managed-PA 子案 PASS（167.234s）；失败为基线同样存在的 runtime-authority 刷新用例，skip 为显式历史快照缺席，均保留不消红。Ruff、AST 无旧符号导入和 diff PASS。CLOC 2.10 `0455d0fe→5c1eb131`：total code -24、production -21、tests -3，unclassified=0，完整结果在 `oa-candidate-5c1eb131-cloc.log`。整包 Recipe／Store 迁移、私有 owner 和总等级退出仍待后续，不是 OA 完成或 native 验收。

后续 `2facabb8ad8f03c7e3c26605e33b994634bf8c18`／主线 `84bd38dcaaa7de95bf2921abb092c32e7b12e63a` 修正漂移夹具：退役 campaign 的保持旧字节行为不变，活动 authority 漂移改用实际授权 campaign。`truncation_diagnostics` 直接使用 `results.single_reflection_particle_table.read_particle_table`，跨求解器 PowerShell 直接调用 `reference_analysis_core`；后续退役已将 `reference_analysis_core` 和 `analyze_comsol_detector_events` 分别迁至 `msplatform.analysis.single_reflection_analysis` 与 `msplatform.analysis.comsol_detector_events`，全部真实消费者、冻结source ID及安装探针同步切换。作者范围125项 PASS／0 skip（51.995s），主线相关模块108/108 PASS（39.976s），日志 `oa-analysis-owner-main.log`；Ruff、PowerShell parser 和 diff PASS。其 CLOC 2.10 为 total/tests code +2、production不变、unclassified=0，详见 `oa-candidate-2facabb8-cloc.log`。无商业 native。

源生成单元 `f65f64f6b2bc9895e21c83f3c41301968137f10f`／主线 `1fafcd078b5e20d2c1afb34392a9056b080ed87e` 将 Candidate static_inputs 改为直接调用 `particle_release.dotnet_gaussian_box_ion11.write_particle_source`，删除私有 PowerShell 命令执行和脚本 entrypoint／闭包项；保留共享脚本给其他真实消费者。新 API 独占创建并复验确定性来源，原 N100 字节 SHA-256 为 `6287A54475008111A7F8AF87329F8AD08911066A564C508CFD424577D693229E`，不改种子顺序、几何、能量或 CRLF 序列化。作者 Candidate84、radial58、相关30项均 PASS；Ruff/diff PASS。CLOC 2.10 为 total +64、production +30、tests +34，unclassified=0，详见 `oa-candidate-f65f64f6-cloc.log`。主线对应测试正在执行，结果另记；整包和 native 资格仍未闭合。

### C2 当前依赖身份的旧架构命名清退（候选）

现行 `workflows/config/runtime_dependencies.json` 中以 common／projects／local_frontend 命名的当前 ID 全部改为实际 execution、Component、COMSOL／SIMION backend 身份，包括嵌在 accelerator 前缀中的配置和 IOB seed。对应 gate reason 的 `common_comsol`／`common_simion` 改为 `comsol_backend`／`simion_backend`。资源路径、consumer 集合、科学参数和哈希语义不变；不保留旧 ID 别名。

`test_dependency_json_keys`、真实 provider 边界、完整 schema/资源冻结、当前 seed 闭包和公共 adapter owner 共6项 PASS（25.887s），0 skip；日志 `current-dependency-identity-renaming.log`。无 native；本项不是完整依赖或 CA19 验收。

已提交并普通 push `0ef1b487456a22011038ad8dd1ed5ed426773fd4`。CLOC 2.10 `90a9be59→0ef1b487` PASS：total、production、tests 的 files／blank／comment／code 全部 delta=0，unclassified=0；日志 `dependency-identities-0ef1b487-cloc.log` 保留逐语言和完整过滤口径。

门禁存在性补充：静态解析 catalog 的所有 modules／SelectedTestModules／ChangedTestModules 路径时发现一个不存在的 paired-static 测试。已改到实际 `test_paired_accelerator_field_adapters.py`，删除不属于它的旧计时；该真实模块6/6 PASS（0.882s），全 catalog 当前缺失路径=0。此检查只证明文件存在和该模块通过，不代替逐用例路由／执行回执对账。该路由提交 `1558ff905778549a34b0d86b75e2f74672780c85` 已普通 push；CLOC 2.10 `f85e8446→1558ff90` PASS：total／production 仅 JSON code -1，tests 不变，unclassified=0，详见 `paired-route-1558ff90-cloc.log`。

另删除 `backends/simion/simion_component_pa_plan.py` 中未使用的旧 `PROJECT=projects/...` 常量；真实 planner 模块8/8 PASS（0.147s），日志 `simion-component-plan-identity.log`。未改变 PA 身份、尺寸、工作点或缓存语义。

### C4 静态组件 verifier 总等级参数退出（候选）

`ei_verify.ps1`、`wehnelt_verify.ps1`、`dual_cone_verify.ps1` 删除 `-Level Static|Candidate|Formal` 及统一的 Candidate／Formal BLOCKED 尾段；这些选值不再作为当前生产入口存在。实际静态合同、测试、Ruff、旧树拒绝和 host release 保持，输出中的 `LEVEL=Static` 仅表示实际静态检查，不授予 Candidate／Formal。

`tests.contracts.test_project_gate_prevalidation` 新增三组件 `-Level Candidate` 在调用任何项目工作前拒绝且零调用的负例；完整模块6/6 PASS（33.124s），含真实 plain-Lua 子例，日志 `static-gate-level-retirement.log`。未改变模型、粒子数或科学资格，无商业 native。已提交并普通 push `049ec12071d9895fa81669901985392ebfccd56b`；CLOC 2.10 `c6416f78→049ec120` PASS：total code -6、production -15、tests +9，其余汇总项不变，unclassified=0，逐语言和过滤口径见 `static-gates-049ec120-cloc.log`。

### C2 MR 打包冻结输入断链修复（候选）

独立 Agent 5 对打包 PowerShell 的实际 `src/msplatform` 引用检查发现10个已删除 Prepared 目标。现分别改为 `workflows.oa_mr.prism_trial`、`components.multi_reflection_tof.prism_handoff` 和 `components.multi_reflection_tof.joint_mirror_stripe_l0`；影响 `oa_mr.ps1`、两个 segmented runner、dual-stripe seed 和 exact-K runner。只改真实来源路径，不改变科学参数、运行模式或 native 调用。

`test_prism_runner_contract_matrix` 的实际 source-list／`Copy-VerifiedRunInput` 循环及其余合同5/5 PASS（3.544s），0 skip；日志 `mr-frozen-source-owner-fix.log`。旧 Prepared 路径在当前 workflow resources 零命中，diff PASS。无商业 native 或整体验收声明。本单元已提交并普通 push `7c4972d3ee0139336179621fb1df3de83bb3d7ed`；CLOC 2.10 `0e144205→7c4972d3` PASS，total／production／tests 的 files／blank／comment／code 全部 delta=0，unclassified=0，详见 `mr-source-7c4972d3-cloc.log`。

### C2 Assembly 接口准备与中央依赖收口（候选）

`47dc5bd6`／主线 `f9f45f669c2172847d6ebe01ceeae6ad228650de` 已把 prepare-only 接口准备拆为求解器无关的 `assembly.accelerator_interface` 和显式消费 `ExecutionContext`／`ArtifactStore` 的 `workflows.mr_design.accelerator_interface`，删除旧 workflow 包、私有 PowerShell package/capacity/finalization owner。真实 Store 发布、冷读、缺件／篡改和重复 run 拒绝保留；没有增加连续飞行或商业 native 能力。

本单元删除中央 `runtime_dependencies.json` 中已无生产消费者的 `accelerator_interface`、旧 PS 和12个专属资源记录，共享 `mirror_cycle_counter.lua` 改用实际 backend ID，不保留旧 ID 别名。依赖测试改验当前 `oa_mr` 闭包及新 Assembly／MR owner；首轮组合回归暴露旧目录残留 `__pycache__` 形成命名空间包，以及机械替换造成的重复 consumer／键和4个已退役专属 companion 断言。仅删除3个可重建 `.pyc`，按实际闭包修正断言；未恢复旧入口或删除有效 `ip_batching`／`mr_bunch_source` 覆盖。

最终56项组合回归 PASS／0 skip（170.020s，公共墙钟171.610s），日志 `assembly-store-integrated-r2.log`；首轮4 FAIL 保留在 `assembly-store-integrated.log`。JSON、Ruff 与 `git diff --check` PASS。隔离的 OA 真实公共 owner 用例另1 PASS／0 skip（88.536s），日志 `oa-real-public-owner-isolation.log`；此前整组超时仍不记为整组通过。

候选 Changed 实跑273.204s 后 FAIL，日志 `assembly-registry-changed.log`：hygiene、text bytes、documentation 和 Assembly01 等已执行范围通过；安装臂首错为本轮环境未传 `SIMION_LUA_EXE`，另有 `test_current_scientific_implementations_have_no_repository_or_host_dependencies` 报告47条 analysis／Assembly／results 反向依赖。完整47条已提取到 `boundary-errors-current.log`；它们属于 Prepared 迁移后的独立架构首错，不能由本单元56项绿灯替代，也不把本轮环境错误写成生产 FAIL。后续分片 BLOCKED 未计通过；修复后须以显式本机 Lua 重跑同一干净候选。

本项不代替完整 Changed／Repository、双安装或 native 验收。Assembly／文档提交为 `ebb40e8c` 并已普通 push；规范 CLOC 2.10 `9d02767c→ebb40e8c` PASS：total code -126、production -120、tests -6，files／blank／comment 不变，unclassified=0，逐语言和过滤口径见 `assembly-registry-ebb40e8c-cloc.log`。

### C4 非 OA 总等级字段退役（主线整合候选）

Agent 6 的 `0d39f58095f2936d39848420c0864a3f5ff6bec2` 删除公共执行及当前 RF、MR、双锥、EI、Wehnelt producer 对 `formal_gate_passed`、`formal_eligible`、promotion／claim 授权总布尔量的派生、写入和退休前置；保留实际执行、分析、发布、身份、租约和容量状态。EI 的功能 N≥100 改由既有 `execution_mode=full` 与粒子数合同执行，Wehnelt 仍不因此获得性能资格。历史 manifest 原字节和明确版本 reader 保留，未改写旧证据。

作者隔离树321项定向 unittest PASS，其中 MR 有2个既有证据依赖 skip；含真实 PowerShell owner、manifest、retirement、失败恢复、Ruff、PowerShell parser、JSON、文档和 CLOC 2.10。主线以 `23a54dbf` 整合该提交，无冲突。主树首次406用例组合进程在900.233s 硬上限中止，无 FAIL／ERROR 输出；逐用例对账确认前386项均有终态，截断的依赖模块20项另跑 PASS／0 skip（176.578s）。合并同一 SHA 证据为406个唯一用例、404 success、2个既有 MR 证据 skip、0未闭合，见 `nonoa-grades-main-combined-audit.log`、原始 `nonoa-grades-main-integration.log` 和 `nonoa-grades-main-dependencies-r2.log`；不把超时进程写成单命令 PASS。文档 StructureOnly 321文件／0错误。

主线 CLOC 2.10 `ebb40e8c→23a54dbf` PASS：total code -91、production -75、tests -16，files／blank／comment 不变，unclassified=0，逐语言和过滤口径见 `nonoa-grades-23a54dbf-cloc.log`。OA writer／guard 由 Agent 6 在独立后续工作树收口；无商业 native。

### C2 Prepared 反向依赖退役（主线整合候选）

Agent 8 的 `d9bb4061379a7ad1a8f15df61443a6fc1fb32a5b`／主线 `b46577f7` 将 MR 专属合同、能量和 centroid 组合迁到 `workflows.mr_design`，组件出口身份归 Assembly；纯轨迹比较留在 analysis，精确文件复核直接归 io。删除 `analysis.joint_analysis_contract` 和 `analysis.mr_exit_energy`，不保留别名；十个迁移函数以归一化 AST 核对函数体不变，科学数值、原始ID、冻结输入和只读历史语义未改。

原47条 analysis／Assembly／results 反向依赖全部清除。主线完整 `test_scientific_core_boundaries` 16/16 PASS／0 skip（20.486s），日志 `prepared-boundaries-main.log`。作者直接消费者选择最初221项为217 PASS、2个既有证据 skip、1 failure、1 error；两例均为已删除 `accelerator_interface` consumer 的 freezer 断链。后续 `f98b9d98`／主线 `c7f6eedc` 将两夹具迁到当前 `oa_mr` 闭包，保留真实准备、文件字节、来源、GEM SHA 和输出断言，并补 `errors=replace` 以显示原始 PowerShell 诊断。作者221项终态变为219 PASS、2个既有证据 skip、0失败；主线两个所属完整模块29/29 PASS／0 skip（41.888s），日志 `freezer-consumer-main.log`。CLOC 2.10 `da258b03→c7f6eedc` 全部 delta=0，见 `freezer-consumer-c7f6eedc-cloc.log`。

主线 CLOC 2.10 `bbfad30c→b46577f7`：total／production Python files -1、blank +19、code +35，comment及 tests 全部不变，unclassified=0；逐语言和过滤口径见 `prepared-boundaries-b46577f7-cloc.log`。Changed 首轮缺 `SIMION_LUA_EXE` 且1800秒中止，后续分片被阻断，不是通过证据；未运行商业 native。

### C0 无消费者专用恢复体退役（主线整合候选）

Agent 9 的 `c662d6a51af046eb1694b607e5fb0df214277793`／主线 `9adf924d` 删除 `execution.owner` 中 basis、固定 CPT additional-evidence、固定 trace 三类专用恢复及 dispatcher，共599行生产代码；复核仓内生产消费者为零，通用 `resume_finalization`、正常 Store stage 和只读历史证据未改。三份旧 API 专用测试随执行体删除，未作为降门槛手段。

通用覆盖逐项保留：中断发布、活 writer、成功恢复及幂等，缺锁、active binding、失败原因，managed native 成功／失败恢复、来源保护和活动 binding。`test_artifact_store` 新增篡改载荷与 source/destination 双份歧义拒绝，并核原 failed 状态、原因和 publishing 状态不变；固定 run ID、CPT 哈希、旧 Base64 快照等仅属于被删协议的断言不移植。

主线35项 Store／恢复组合回归 PASS／0 skip（87.141s），日志 `orphan-recovery-main.log`；Ruff、diff 和开发标准钩子 PASS。CLOC 2.10 `4eab149f→9adf924d`：total files -3、code -937；production code -571、tests code -366，unclassified=0，详见 `orphan-recovery-9adf924d-cloc.log`。Changed 未通过：环境预检修正后仍有未属于本切片的 mesh→integration 路由断言失败，未越界消红；无商业 native。

### C0 Wehnelt build-only Store 接管（主线整合候选）

Agent 10 的 `fcdf67ba37d8048958000329b376d61d65de8d00`／主线 `4f3ed532` 将注册 profile 改为公共 `msplatform.cli wehnelt-build-only`，由 CLI 组合显式编译输入、ExecutionContext 和 ArtifactStore，再调用既有 `build_wehnelt_model`。删除旧 `wehnelt_build_only.ps1`、MATLAB task／文本报告资源及 `New-RunPackage`、手工 checkpoint、旧终态 writer、`ResumeFinalization` 旁路；三个科学 MATLAB 阶段、MPH 文件名和 inlet-count 语义未改，未改变既有模型树行为。

主线同步删除 gate catalog 对已删 report 的两处 exact、一个嵌套组合及7处正则排除残留；Assembly mesh 路由从 OA 私有测试改到真实 `tests/workflows/paired_accelerator/test_paired_accelerator_static_field_execute.py`，删除重复 retired 理由。组件36/36 PASS（3.708s）；合同组182项中180 PASS、2 FAIL，两个失败均为上述旧 mesh 路由，修后原用例3个子例 PASS／0 skip，日志 `wehnelt-store-main-component.log`、`wehnelt-store-main-contracts.log`、`wehnelt-store-mesh-route-fix.log`。文档 StructureOnly、JSON、Ruff、PS parser、CLI help、diff 与提交钩子 PASS；未把修前合同组写成全绿。

作者另完成23项 COMSOL／CLI／编译器／路由和14项能力查询，覆盖篡改、缺件、过期、缺 Store、inert 成功／失败发布。真实 MATLAB／COMSOL、求解、粒子、GUI未执行；单独 wheel 尝试因环境缺 `bdist_wheel` 未建成，不计发行验收。Changed 仍有环境／其他范围限制，最终同 SHA 验收待做。

CLOC 2.10 `c7f6eedc→4f3ed532`：total files -3、code -1140，production code -498、tests code -642；连同后续路由清理的 `c7f6eedc→WORKTREE` 为 total code -1165、production -523、tests -642，unclassified=0。逐语言与过滤口径见 `wehnelt-store-4f3ed532-cloc.log`、`wehnelt-store-worktree-cloc.log`。

### C4 OA 总等级字段退役（主线整合候选）

Agent 6 的 `c419b86e76a959de192d25e94966f94d4f0db42a`／主线 `a4ee07a8` 删除 OA writer、发布器和历史分析 guard 中的总等级、晋升与 claim 授权字段，保留实际终态、生命周期、科学状态、来源身份及失败关闭。活动 v2 campaign authority 通过现有 `render_campaign_authorities` 刷新，科学值不变；历史 fixture／reader 保持原版本，未为“零命中”删除旧证据。

作者在非 OA `0d39f580` 组合快照上完成253个定向用例：252 PASS、1个既有可选 T5 receipt skip（Candidate111、publisher/history79、theory/source63）；Ruff、PowerShell parser、JSON、diff 与 CLOC PASS。主线全部13个变更 Python 测试模块首轮193项为185 PASS、1个既有可选 skip、7 ERROR（1392.537s），7项共同缺 `MASS_SPECTROMETRY_HOST_CONTEXT_JSON`，发生在测试上下文建立而非字段断言；原日志 `oa-grades-main.log` 保留。用显式 TEST host policy／独立账本重跑两个所属模块31/31 PASS／0 skip（227.622s），覆盖全部7个原环境错误；同一主线 SHA 的193个唯一用例因此闭合为192 PASS、1 skip、0 ERROR，日志 `oa-grades-main-host-context-r2.log`。当前生产源码六字段零命中；仅最近 PROJECT 文档保留历史或退役说明。

主线 CLOC 2.10 `e897da83→a4ee07a8` PASS：total code -23、production -31、tests +8，files／blank／comment不变，unclassified=0；逐语言与过滤口径见 `oa-grades-a4ee07a8-cloc.log`。文档 StructureOnly PASS。无商业 native；Agent 6 的2小时后台会话在提交后到期，不影响已保存提交，但未交付的完整长套件不计 PASS。

### C3 公开 Python 原生消费者接入 Store（主线整合候选）

Agent 11 的 `9c55486c2fc432c08809ff8e3174ba48bad3b117`／主线 `93e2ba0b` 将 COMSOL gas／Assembly tracing、通用 SIMION prepare／fields／track、grounded／split scalar 和双锥四阶段接到显式 standalone 或匹配父 Store scope。递归来源、recorded birth、恢复和模型成员在准入前 guard／claim；已有父 Store 的 workflow 不另建生命周期。双锥保留四阶段 operation graph 和 saved-field 复用，gas-flow 原 CLI 选择工作区内 Store，没有新增第二 CLI。

`native_source_guard` 补双锥 producer closure 与 trajectory→FieldBundle 递归 lineage；`model_execution` 使用现有 `claim_verified` 和精确成员 guard。科学动作、原始ID／时钟、来源、失败恢复和重复 run 语义保持；未改 `execution.owner` 或启动商业 native。

作者定向证据包括平台／Store59、COMSOL particle／ground15、双锥 fresh16、Store accounting13及多个真实进程／恢复首错修复；Ruff、diff、文档321文件0错误。主线组合105项实际为92 success、2 FAIL、11 ERROR（777.533s），日志 `public-store-main.log`：IP–MR成员唯一绑定、gas-flow旧参数／来源哈希、混合物种显式合同及 native-controls旧错误文案四组问题已由原负责人接续定位；另有子进程 traceback 但所在用例 PASS，不重复计失败。上述失败保持未关闭，不用作者定向结果代替主线通过。

主线 CLOC 2.10 `396d538e→93e2ba0b` PASS：total／production／tests code +584／+357／+227，files不变，blank +28／+14／+14，comment不变，unclassified=0；详见 `public-store-93e2ba0b-cloc.log`。无完整 Changed／Repository、双安装或 native 验收声明。

### C3 公共 Store 整合回归修复（候选，部分待复验）

Agent 11 的 `1ea529ae`／主线 `0dfbdf11` 修复前项四组真实失败：IP–MR按每个 manifest 的精确 path+bytes+SHA 分配 required records，合法共享记录可跨 manifest 引用，不再错交单一 manifest；gas-flow 补齐显式 environment 和 projected science／reader 身份；混合物种按当前 C1 registry 保留不同质量、电荷和ID；split 使用真实 member record manifest。native control 仅修正旧错误文案为实际 `native registration identity differs`，保护及恢复断言保持。

作者完整通过范围：gas-flow7/7、split19/19、canonical4/4、native controls30/30、pressure-relaunch单例、平台／Store60/60；真实 derived plan319 records／38 sources 通过。主线87项组合回归 PASS／0 skip（682.718s），日志 `store-integration-fixes-main.log`。IPMR 完整用例在900秒超时，static-world 的 reused-field 外部 payload 保护另有两例失败，均明确未关闭；不将上述部分证据写成全部通过。串行时序与临时文件清理竞争未用修改生产逻辑掩盖。

后续 `f0f85307`／主线 `ca59d716` 将 `operating_producer_reference` 纳入 `require_static_world_reuse` 的空间身份、资产闭包、receipts 和 audit，递归保护原 producer 全部记录；IPMR 补齐 Store prepared/surface 证据、真实 manifest-member 绑定和 collision producer 递归保护。static-world 作者2/2 PASS（343.880s），主线同模块2/2 PASS（352.867s），日志 `static-world-store-main.log`；IPMR derived/reuse 与 tracking 聚焦复验通过。IPMR 完整模块最新仍 `killed`／`stop_reason=Timed out`，不能记为通过或科学断言失败。

前项 CLOC 2.10 `1ce7d170→0dfbdf11` PASS：total／production／tests code +50／+41／+9，files不变，unclassified=0，详见 `store-integration-fixes-main-cloc.log`。后续单元 CLOC 2.10 `a50d805a→ca59d716` PASS：total／production code +45、tests不变，files／blank／comment不变，unclassified=0；详见 `static-ipmr-f0f85307-cloc.log`。无完整 Changed／Repository、双安装或商业 native。

后续 `17afca82` 关闭上述 IPMR 完整用例超时。周期堆栈把首处瓶颈定位到 `_protect_input_sources` 对每个不可变成员×每个来源×每个候选重复 `Path.resolve()`；同类嵌套也存在于通用 SIMION `_protected_source`。现分别预索引来源成员的路径／bytes／SHA 和 manifest 的 path→records，重复记录仍保留列表并拒绝，未改变来源、篡改、恢复或科学断言。完整 `test_ip_mr_sampled_field_execution` 1/1 PASS（514.952s），`test_simion_model_execution`＋`test_open_model_execution` 15/15 PASS（89.431s）；日志 `ipmr-indexed-sources-worktree-r9.log`、`model-source-index-worktree.log`。早期诊断钩子异常退出与手工停止不计通过。Ruff／diff PASS；CLOC 2.10 `c5a80178→17afca82` total／production code +4／+4、tests不变，unclassified=0，见 `ipmr-source-index-worktree-cloc.log`。未运行商业 native、完整门禁或双安装。

`7ddde671` 补齐直接 tracking 消费者：公开操作只在实际存在复用碰撞生产者时保护对应 FieldBundle，不再把 `None` 送入 `guard_native_source`；测试显式使用 ArtifactStore，不改生产回退。`test_ip_mr_tracking_producer_admission` 2/2 PASS（306.580s），含无复用碰撞引用的完整公开跟踪与真实生成 Lua／进程边界；静态世界7项在前序组合运行全部通过。第一次组合回归的缺 Store ERROR 和第二次空引用 ERROR 均保留，未计为通过。日志 `ipmr-tracking-source-guard-worktree-r2.log`；CLOC 2.10 `cc0eab89→7ddde671` total／production／tests code +3／+1／+2，unclassified=0，见 `ipmr-tracking-source-guard-worktree-cloc.log`。无商业 native、完整门禁或双安装声明。

### C3 共享旧 workflow finalizer 退役（主线整合候选）

Agent 26 的 `c9b3a84a`／主线 `f821d326` 删除无生产调用者的 `run_artifact_workflow.ps1`、`execution.owner.resume_finalization` 及 runtime 注册，保留通用 `run_managed_stage`。仍有效的原 action 缺失／篡改、零科学重放、成功／失败恢复、writer／lock、容量 hold 和清理断言迁入 Store 测试；通用复制 helper 独立为 `test_support/source_copy.py`，未误删其他科学 fixture。五套仅镜像旧 owner 的测试随实现删除。

主线 Store recovery 首轮118项为110 PASS、8个真实进程子例 FAIL，原因分别为裸跑无继承父租约及第一次公共父预算1核/384 MiB小于子合同2核/2 GiB；正常 GATE fixture 父预算下5个所属方法／全部子例 PASS（48.035s），未改生产或子预算。依赖／COMSOL／identity／retention／完整 Changed-selection 166/166 PASS（1113.146s）。日志 `finalizer-store-recovery-main-f821d326.log`、`finalizer-observed-public-gate*.log`、`finalizer-routes-main-f821d326.log`。CLOC 2.10 `7e1f62c3→f821d326`：total files -5、code -2460，production code -1098，tests files -4、code -1362，unclassified=0；详见 `finalizer-retirement-main-cloc.log`。旧 no-Store capacity／maintenance／GC 与 field-worker 等残余仍待后续消费者清零；无商业 native、完整门禁或双安装。

### C3 OA/RF/MR/PA 残余消费者 Store 整合（主线候选）

主线 `50eeb140`、`995fcdd0`、`2880c8ce`、`b326969c` 将 Candidate 后处理来源保护、Formal 跨求解诊断、24-case 理想场矩阵及区域 Ez sweep 接到 Store／精确历史只读 guard；删除旧 sweep owner 与孤立 `diagnostic_inputs.py`，不改科学数值或历史摘要。OA diagnostics/sweep 104/104 PASS（511.727s），PowerShell selector PASS；后处理／因果／历史冷读首轮29项有1个 `simion_candidate_source_121` 身份错误，单例及原组合分别重跑均 PASS（133.348s／852.423s），未改生产或校验，原失败保留且不作为稳定性证明。日志 `oa-diagnostics-store-main-b326969c.log`、`oa-field-selector-main.log`、`oa-postprocess-store-main-b326969c.log`、`oa-source-identity-diagnostic.log`、`oa-postprocess-store-main-rerun.log`。

`edc1f8bd` 将 RF convergence、COMSOL mass-filter、response comparison 与冻结 package worker 接到 Store；安装/架构71/71 PASS（523.307s）。科学组合首轮62项有3个 Core 命令子例 FAIL，真实原因是 `verify_project.ps1` 仍从聚合 CLI 旧拼写调用研究入口；`c839f0f9` 改为规范 `msplatform.workflows.rf_mass_filter.research --check-contract`，定向1项 PASS（35.413s），原62项复验全 PASS（744.650s），未删除科学检查。日志 `rf-standalone-installed-main-edc1f8bd.log`、`rf-standalone-science-main-edc1f8bd.log`、`rf-core-command-fix-targeted.log`、`rf-standalone-science-main-rerun.log`。

`646b3a21` 将 PA qualification/response-bank 接到 Store，PA cache／qualification／response-bank 174/174 PASS（369.896s），日志 `pa-corridor-store-main-646b3a21.log`。`b92a1f04` 将 MR fixed-grid 与 bunch-source 纳入嵌套 Store leaves；轻叶60/60 PASS（7.489s），candidate/workpoint 直接消费者172项为171 PASS、1个既有显式跳过（585.408s），日志 `mr-light-leaves-main-b92a1f04.log`、`mr-light-leaf-consumers-main-b92a1f04.log`。

规范 CLOC 2.10 均 PASS、unclassified=0：`96a40560→b326969c` total／production／tests code +160／-23／+183，files +4／+1／+3；`b326969c→edc1f8bd` code +377／+60／+317，files不变；`edc1f8bd→646b3a21` code +440／+293／+147，files不变；`646b3a21→b92a1f04` code +30／-2／+32，files不变；`b92a1f04→c839f0f9` 全口径 code/files delta=0。逐语言、blank/comment 和过滤口径见 `oa-diagnostics-store-main-cloc.log`、`rf-standalone-main-cloc.log`、`pa-corridor-store-main-cloc.log`、`mr-light-leaves-main-cloc.log`、`rf-core-command-fix-cloc.log`。这些提交均无商业 native、完整门禁或双安装验收声明。

后续 `9d17a678`／主线 `56b3d7d9` 将 OA Candidate component family 与 detached responses 切到固定 `artifact_store/oa_candidate` 的 schema-3 Store 资产；原生 component 验证、producer handoff、私有 Fast Adjust assembly 和部分／重复恢复保留，精确版本历史 v1/v2 只读分支不用于新写入。主线 PA cache、managed Candidate PA、radial、formal runtime、corridor freeze 及 Candidate 公共 PA handoff 共226/226 PASS（702.827s），Ruff、两份 PowerShell parse、文档 StructureOnly 323文件0错误与 diff 均 PASS；日志 `pa-oa-component-store-main-56b3d7d9.log`、`pa-oa-component-store-main-docs.log`。CLOC 2.10 `c839f0f9→56b3d7d9`：total／production／tests code +138／+81／+57，files不变，blank +6／+4／+2，comment不变，unclassified=0，逐语言见 `pa-oa-component-store-main-cloc.log`。`field_worker.py` 的旧 producer writer、MR providers／screening 与 OA Candidate/radial 旧容量保护桥仍由在途负责人关闭；本项不是共享旧 GC 清零或商业 native 证据。

`701e6d60`／主线 `71df416f` 将 OA 参数化几何 smoke 迁到 `workflows.parameterized_geometry_smoke`，由显式 ExecutionContext、ArtifactStore、`standalone_native_store` 和 `run_managed_stage` 管理；公开 `oatof_verify.ps1` 只运输新 owner 所需上下文，旧 `run_parameterized_geometry_smoke.ps1` 实际删除，无转发壳。两组件构建、两项 family 校验、raw 审计、IOB build、单粒子 Fly 七项科学操作、Lua/GEM、网格、TRACE、compact 保留及失败关闭保持。主线 Store 正反例、缺件／篡改、发布中断零科学重放恢复、host-resource 与公开根合同12/12 PASS（148.687s），Formal 父字节不变；日志 `oa-geometry-smoke-main-71df416f.log`。Ruff、PowerShell parse、文档 StructureOnly 323文件0错误与 diff PASS。CLOC 2.10 `696222cd→71df416f`：total files +1、code +233，production code +68，tests files +1、code +165，unclassified=0；逐语言与过滤口径见 `oa-geometry-smoke-main-cloc.log`。所有原生操作均为惰性软件夹具，未运行商业 SIMION、GUI/CAD、完整门禁或双安装。

`a50a909c` 将 RF research 的参数校验、合同检查、run/analyze 与 Store 恢复派发完整迁到规范 `rf_mass_filter.research` 模块，删除已无生产消费者的聚合 `msplatform rf-filter-research` parser、分支及函数。此次实际发现规范模块此前没有 `main`，直接 `-m … --check-contract` 会静默不执行；迁移后真实 `-I -B -m` 输出 `QUADRUPOLE_MASS_FILTER_L1_CONTRACT=PASS`，未替换解释器的 PowerShell Core 亦输出该回执及 `PROJECT_GATE=PASS`，见 `rf-research-real-core-entry.log`。CLI/L1/Core 17/17 PASS（227.134s），覆盖真实合同、恢复失败不转绿、ready 恢复和旧别名 invalid-choice 拒绝。Ruff、diff 与 CLOC 2.10 PASS：`c3be15c8→a50a909c` total／production／tests code +12／+2／+10，files不变，blank +3／+2／+1，comment不变，unclassified=0；详见 `rf-research-entry-retirement-cloc.log`。无商业 native、完整门禁或双安装声明。

`0a0be80c` 将 `test_simion_field_action` 迁到显式 ArtifactStore、`guard_native_source` 和 `standalone_native_store`，保持真实 `execute_fields`、来源 claims 和 writer 证明。诊断中先发现旧无 Store 调用被生产入口拒绝，随后确认自制 host 快照只列父进程，导致调度器正确拒绝子进程后代身份；最终改用最末端惰性科学传输加真实进程快照，并断言实际 PID、启动 ticks、退出确认和释放。legacy 复用不再篡改内存 `OpenedArtifact`，而是实际封存一个缺少旧可选 response-basis 的 Store 来源，重复路径别名只复制一次且身份必须一致。冷构建、普通复用和 legacy 来源复用最终1项完整测试 PASS（718.235s），普通／legacy 复用均 frontend/downstream native children=0；早期失败日志保留，未把部分阶段冒充整例通过。日志 `simion-field-action-store-final-r2.log`，Ruff／diff PASS。CLOC 2.10 `89360fdf→0a0be80c` tests code +35、blank +1，production及全部files/comment不变，unclassified=0，见 `simion-field-action-store-cloc.log`。全部原生载荷仍为明确惰性软件夹具，不是商业 SIMION 证据。

`62ecbaad`／主线 `6d26121a` 删除 SIMION field worker 的 no-Store producer、legacy run/cache/config 路径合同、旧 parent/cache probe、future-GEM capacity 扩张、`advance_pa_family_cache_transaction` build/verify/publish/accounting 调用及旧 worker request。`run_member` 现在无 Store 直接拒绝，私有 `-m` 仅接受 `store_member_v1`；raw/parent claims、成员/audit 身份、实际子进程观测、HIT 零原生、缺成员重建和 Store 恢复保留。生产消费者审计确认 `field_execution.execute_fields` 已在无 Store 时失败关闭，因此不是可达性不明的弃用。主线 worker/Store 9/9 PASS（205.296s），覆盖 MISS/HIT、parent/raw、tool/builder/member/audit 篡改、旧 producer 参数／transport 拒绝及 receipt 越界 sentinel；日志 `field-worker-store-main-6d26121a.log`。Ruff、文档和 diff PASS。CLOC 2.10 `dc90e115→6d26121a` total／production／tests code -814／-517／-297，files不变，blank -21／-19／-2，comment -69／-27／-42，unclassified=0，见 `field-worker-store-main-cloc.log`。PA legacy writer／CLI 另由后续提交删除；未运行真实 SIMION。

`f190631b`／主线 `89360fdf` 将 MR COMSOL/SIMION field providers、bunch screening 及其 candidate/workpoint 调用纳入 condition 父 Store broker。新增 screening／field_comsol／field_simion nested stages，返回精确 run_id、run_directory 和 manifest；screening OA–MR cohort 在同一父 Store 内执行。两个 provider 的旧 package/capacity/retention/terminal writer、screening `New-RunPackage`／capacity／Complete-FailedRun、COMSOL 外层 register/retention/manifest/capacity writer 均退出；科学 GEM/Refine/crop、binding、nested window、独立日志、checkpoint-only workpoint 输入和失败关闭保持。大字段总外层 reservation 由 condition context 的整数 `native_store_budget_bytes` 显式声明，不另建子账本。

主线 provider/screening 156项为150 PASS、6个实际 skip（621.067s），完整 condition Store 类、candidate、workpoint、OA–MR execute/Store 共274项为273 PASS、1个实际 skip（1897.831s），合计430个 parent tests；作者此前整类超时未闭合的12个既有 Store 用例已包含在本次全类运行中，未删断言。日志 `mr-provider-screening-main-89360fdf.log`、`mr-store-consumers-main-89360fdf.log`。Ruff、5份 PowerShell parse、文档 StructureOnly 和 diff PASS。CLOC 2.10 `0d21c82a→89360fdf` total／production／tests code +203／+64／+139，files不变，blank +14／+4／+10，comment -44／-1／-43，unclassified=0，见 `mr-provider-screening-main-cloc.log`。未运行真实 COMSOL/SIMION 求场、Fly、GUI/CAD 或科学资格验收。

`6a0d2cf7`／主线 `dc90e115` 删除 OA Candidate/radial 的 `legacy_native_protection`、旧 enter/exit capacity session、`legacy_artifact_root` 与 `legacy_capacity_session.json` 运输。Store ready 来源在科学消费及外层发布期间持 verified claim，failed 来源持 stopped-writer guard；历史外部 run 以终态 manifest 绑定只读 config／本地 inputs/outputs，缺件或篡改失败关闭，不复制或修改父资产。PA handoff 绑定当前 Store stage，Fast Adjust 的 Store／历史事务按各自真实位置读取，不再伪造旧 lease；科学 PA/MPH/IOB、原生验证、电压投影、writer completion 和恢复保持。作者完整 Candidate82、radial56、managed PA8、host/Fast Adjust9及追加1项均通过；主线 managed PA、radial、postprocess/causal/historical cold、host-resource 共100/100 PASS（1540.311s），日志 `oa-source-protection-main-dc90e115.log`。Ruff、4份 PowerShell parse、文档和 diff PASS。CLOC 2.10 `a3b39d72→dc90e115` total／production／tests code -73／-53／-20，files不变，unclassified=0，见 `oa-source-protection-main-cloc.log`。无商业 native。

`d43911d2`／主线 `ec9cd8c3` 删除 SIMION model source 的无 Store resolver／capacity lease 回退；`execute_model` 公开要求 managed native Store scope，Store 来源核精确 asset owner 并持 verified claim，历史外部 run 只读保护 manifest、绑定 run config 和所需 members。几何、drive/clock、member 唯一绑定、原生 argv、materialization receipt 和完成判据不变。主线 model/open-model、split scalar、RF prepared model、双锥 managed stages 共49/49 PASS（238.492s），日志 `model-store-source-main-ec9cd8c3.log`；Ruff、文档和 diff PASS。CLOC 2.10 `474d41ac→ec9cd8c3` total／production／tests code -1／+7／-8，files不变，blank +4／0／+4，comment 0／+1／-1，unclassified=0，见 `model-store-source-main-cloc.log`。旧直接 action 测试 `test_joint_ip_model.py`、`test_oa_fields.py`、`test_simion_rf_fields.py`、`test_simion_rf_tracking.py` 的失效 mock 由后续消费者迁移关闭；无商业 native。

`4ebaf841`／主线 `5c697c76` 删除 PA family legacy build/verify/publish/accounting writer、direct/unmanaged publish、rollback、migration writer、producer handoff/correction/cancel 等旧专用实现及 `advance-transaction` CLI／writer-only 参数。历史 `probe` 不再暗更新 ledger/LRU/GC；Store schema-3 publish/probe/materialize/advance/recover、response receipts、独立 member slots、claims/pins 和原生重开证据保持。保留的历史 v1/v2 validate/subset/repair/probe/load/materialize 只负责精确读取、受损 generation 修复或受控复制，不能构建缺失 family。原129个只镜像旧 writer 的测试随实现删除，9个 Store 测试原样保留；主线 PA cache/layout/Fast Adjust/operating 共66/66 PASS（28.343s），覆盖历史缺件/同长篡改、subset、精确物化、parity repair、旧 advance CLI 拒绝及 Store 恢复/GC 排除。日志 `pa-writer-retirement-main-5c697c76.log`；Ruff、文档和 diff PASS。CLOC 2.10 `5ac08c19→5c697c76` total／production／tests code -5238／-1739／-3499，files不变，blank -269／-32／-237，comment -104／-76／-28，unclassified=0，见 `pa-writer-retirement-main-cloc.log`。旧 retirement pin/maintenance 与三个直接 fixture 引用由后续只读收尾处理；无商业 native。

`9e0c2e31` 删除 OA source comparison／acceptance／slope 的 legacy TTL 续租分支及内层 worker 续租调用，科学 worker 边界只接受 active `store_native_stage_capacity`；IP/Prism 删除仅为旧 mock 保留的 `run_capacity_lifecycle` import／assert，文档改由 `mr_study_store`／ArtifactStore 表述当前生命周期。科学参数、case 顺序、来源和 Store reservation 不变。首轮78项暴露2个遗漏内层 import 和6个漏传字面 host context 的环境错误；修复后原78项全 PASS（233.089s），新增 active Store 接受及 legacy/released capacity 拒绝子例。日志 `store-capacity-small-consumers.log`、`store-capacity-small-consumers-r2.log`；Ruff、文档和 diff PASS。CLOC 2.10 `14d98956→9e0c2e31` total／production／tests code -5／-16／+11，files不变，unclassified=0，见 `store-capacity-small-consumers-cloc.log`。无商业 native。

`ffeb297f` 删除 `RunSession` 的 legacy TTL renewal import／分支和 `defer_capacity_finalization` 写入面；容量接口只返回受管 Store reservation，无 Store 明确拒绝。Store immutable-input records、accountant 和进程观测不变。Store accounting／field worker 10/10 PASS（213.511s），覆盖 deferred writer 缺席、no-Store 拒绝、真实 alias、reservation、来源 claims 和篡改失败；日志 `run-session-store-only.log`。Ruff、diff 与 CLOC 2.10 PASS：`eb699ae7→ffeb297f` total／production／tests code -2／-14／+12，files不变，unclassified=0，见 `run-session-store-only-cloc.log`。无商业 native。

`182f99f2`／主线 `cdc183be` 删除 RF `simion_execution.ps1` 两个无生产调用者的旧 continuation/prepared-field 函数，以及 `run_artifact_support.ps1` 的 capacity session、New-RunPackage、Complete-FailedRun、terminal writer 和 legacy-only helpers，共15个函数，无转发或第二入口。真实 `rf_store_worker` Store continuation/prepared-field、来源 guards、manifest verification、retention 与通用路径保持。主线组合首轮160项为159 PASS、1个 MR continuation 旧容量 mock FAIL；`0cae038b`／主线 `bb89332d` 将该 fixture 改为显式 Store source context，旧容量更新只允许作为调用即失败反例，完整 native-path 5/5 PASS（10.961s），故160个唯一用例全部闭合。通用 `test_run_artifact_support.ps1` PASS。日志 `powershell-owner-retirement-main-cdc183be.log`、`mr-continuation-fixture-main.log`、`run-artifact-support-store-main.log`。Ruff、生产AST、文档与 diff PASS。CLOC 2.10 `94c0c059→cdc183be` total／production／tests code -1890／-780／-1110，files -2／0／-2，unclassified=0，见 `powershell-owner-retirement-main-cloc.log`。MR fixture仅 tests comment +1、code不变。无商业 native。

`8119f0dc`／主线 `b3689468` 新建 `rf_field_checkpoint_smoke` 的 Store producer/consumer owner与纯科学 PowerShell worker，恢复原9³、1 mm、fractional N1 checkpoint 长期覆盖：一次 gem2pa/refine、小IOB build/reopen、PA写保护、consumer独立布局/原生坐标源/诊断Program/0.01µs上限、N1 Fly起止日志、父manifest不变及initial=1/reuse=0。新软件测试另证明缺件/篡改零科学进程、发布中断零worker重放和旧owner缺席。主线新模块＋相邻checkpoint/Store worker 24项为23 PASS、1个显式真实native opt-in skip（90.287s），日志 `rf-native-checkpoint-store-main-b3689468.log`；Ruff、PS parse、文档和 diff PASS。CLOC 2.10 `9feb5b38→b3689468` total／production／tests code +501／+352／+149，production files +2，unclassified=0，见 `rf-native-checkpoint-store-main-cloc.log`。真实SIMION N1尚未重跑，软件fixture不冒称Fly或资格。

`63519424`／主线 `75d60ad4` 删除 `run_managed_stage` 的无Store workspace/artifacts、capacity ledger/session、writing registry、旧capacity finalization/accounting hold与pressure maintenance；公开执行只接受显式ArtifactStore或匹配受管Store scope，自动standalone与嵌套同Store保持，action freeze/writer/retention/manifest/恢复不变。仅旧accounting-hold测试文件及1个旧dynamic-cache-key lease测试随实现删除，有效科学／恢复断言迁Store。主线130项首轮122 PASS、8个裸跑无父租约FAIL；真实公共父GATE下5个所属方法／全部子例 PASS（53.699s），因此130个唯一用例全部闭合，无科学断言失败。日志 `owner-store-only-main-75d60ad4.log`、`owner-store-observed-public-gate.log`。Ruff、文档与 diff PASS。CLOC 2.10 `bb89332d→75d60ad4` total／production／tests code -178／-89／-89，total/tests files -1，unclassified=0，见 `owner-store-only-main-cloc.log`。通用容量核心／maintenance由后续提交收敛；无商业native。

`4dd3f9e8` 在旧 reconcile 测试文件退役前，先将仍适用于历史收据验证的4项 capacity-protection 只读合同独立保存：create/renew/delete 与 reader 的锁线性化、缺席根不创建锁、缺席读取与并发创建、损坏／未知文件失败关闭。新模块4/4 PASS（0.181s），Ruff／diff PASS；旧文件本检查点尚未删除，因此 CLOC 2.10 `2ce743e6→4dd3f9e8` 暂时 tests files +1、code +174，production不变，见 `capacity-protection-read-cloc.log`。后续 maintenance 删除旧文件即消除临时重复，不把旧writer测试保留冒充当前Store覆盖。

`8634a332` 将 OA managed-candidate PA driver 夹具改为真实 `owner.run_managed_stage`／ArtifactStore runs，绑定 Store roots、capacity evidence、completion 与 generated-file retention，并以 Store-result receipt projection 保留 repeated-handoff 的原始build proof；不恢复旧run-package owner。PA历史只读与Store driver完整相邻回归96/96 PASS（371.876s；含OA PA 8项、MR corridor freeze/plan、PA cache/layout/operating cache及native runtime support），日志 `pa-history-store-drivers-main-8634a332.log`。CLOC 2.10 `47c893f7→8634a332` total/tests code +52、production不变、unclassified=0，见 `oa-pa-store-driver-cloc.log`。这是软件fixture证据，不是SIMION native Fly。

`3f46cac6` 后将仍被 solver-review 使用的 GUI receipt→显式source-run保护从旧 maintenance 分类测试中拆出；保留无回执拒绝、ready回执保护和删除回执后恢复拒绝，删除的仅是旧closure-classification断言。定向2/2 PASS（0.181s），Ruff／diff PASS；CLOC 2.10 `3f46cac6→WORKTREE` total/tests code -9、production不变、unclassified=0，见 `gui-source-protection-cloc.log`。后续删除旧 maintenance 不得连同这项有效只读保护覆盖一起删除。

### C7 最小 native 验收输入盘点（未执行）

只读复核确认 C 目前主要是软件／owner 迁移，B 的 SIMION→SIMION、COMSOL→COMSOL、COMSOL→SIMION 三格真实历史证据不因本轮生命周期变化失效，C-r2 也不要求无新风险地整组重跑。最终仍需以同一 C 安装候选补一个 RF recorded-birth→OA→TOF 的真实 SIMION 小例；现成 `rf_split_oatof_native_small_v1` 是 fresh-field 原出生，不是该冻结合同，B 的 OA-born N3 和临时 inert fixture 均不能替代。未找到可直接认证的 RF recorded cohort＋匹配 RF/OA/TOF FieldBundle，找不到时只能标 native unobserved。

气体／公共接线可另选一个真实 saved-field RF–IP 或 IP–MR 小例覆盖 canonical N₂/HS1，不另跑独立 IP／RF–IP／IP–MR 全矩阵。双锥 SDS 因 N₂与0.364 nm绑定变化，应以显式非零压力小母群＋已有静电场做一次真实 Fly；目前只找到历史N100来源，没有现成小N作者，不能静默启动完整CFD+N100。最终顺序为固定SHA→双普通安装／Repository→真实小例→同版复用与逐粒子状态核对；C0五点残差已完成且不设新阈值，不优化收集率。当前未启动任何新 native，历史证据路径和完整边界见 Agent 27 只读回执。

### C7 首轮完整 Repository 与在修候选

`94dfd371` 首轮完整 Repository 实际运行5334.930s后FAIL；文档、文本字节、开发标准和Ruff等通过，失败覆盖machine-contracts四片、assembly合同／三分片、MR三分片、RF domain／quadrupole、host scheduler、static comparison、Dirichlet、IP与OA static。完整阶段状态、测试回执、skip和原日志索引见外部 `repository-final-94dfd371.json`（293619行，不能用局部绿灯改写此FAIL）。其中machine 01为425 tests、3 failures/11 errors，machine 02为606 tests、3 failures/10 errors，发现与回执对账一致；OA四个测试分片因static前置失败而BLOCKED，未冒充执行。

额度中断只中断Agent，不改写上述测试终态；各worktree成果恢复后继续。主线已整合：`52e23e0e` scalar显式Store与detector原SHA／后续release迁移分解，`854df13f` OA static删除旧lifecycle_status并始终执行几何／同步检查，`bc5df4b9` OA–MR receipt显式Store root/asset claim和小清单身份、禁止PA payload重哈希，`c265d0b0` SIMION完整响应操作／manifest journal／当前源保护fixture，`3680b490` 装配独立host state与显式Store parent。主线复验：scalar+detector+OA static 16/16 PASS（21.863s），OA–MR 24/24 PASS（180.206s），SIMION plans+manifest+platform 86/86 PASS（36.196s）；装配19父测试／28记录在真实父GATE通过（94.717s）；`9cf29c91` 又闭合历史／ready guard五模块17父测试／27记录（179.676s），仅修重复Store关键字和父GATE接线。作者离仓wheel OA/MR探针覆盖CLI、wrong-Store、篡改、缺模块、PA禁读和目录不变。CLOC 2.10各提交均PASS，unclassified=0；上述合计tests code +193、production code +5（OA static -5与OA/MR +10），其他语言除OA static PowerShell外不变。最终同SHA Repository／双安装仍未通过或未完成。

RF真实N1在 `6455b370` 首次到达gem2pa，PID57740、returncode1；GEM存在但canonical cwd约266字符，SIMION无法打开相对quad_monolithic.gem，Refine0/Fly false。证据根已迁Git外。Agent 180 的 `6455b370..cc0607ef` 已作为主线 `aadc2c69..fc1ebb48` 全部整合并普通push：科学worker使用公共执行alias，canonical run/IOB/manifest及父controller引用保持，consumer文本、PA和source record均冻结，未建RF私有短路径。主线 `fc1ebb48` 软件4/4 PASS（59.642s），日志 `rf-checkpoint-main-fc1ebb48.log`。作者干净提交 `cc0607ef` 的真实SIMION N1 PASS（53.709s）：producer gem2pa/Refine/IOB build/inspect均returncode0，consumer IOB build/inspect、probe、native Fly及persist均returncode0；Refine=1、consumer重Refine=0。原ID 1保持，起始splat=0，`tof_us=0.1`，实际1 splat，PA写保护及父manifest原字节不变。证据 `native-rf-store-evidence-r2/20261130_004153_e0885e10`、日志 `native-rf-store-n1-r2-cc0607ef-final.log`。该9³、1 mm、fractional N1仅证明机制，不授收集率、N100或Formal资格；最终仍须在最后候选SHA重跑适用native。

首轮后续已整合并普通push `4f195645` 与 `a4990ccd`：前者修 generic connected／managed scalar 的同Store来源scope与原始manifest字节、COMSOL managed重复Store实参及workflow物种注册表，后者修OA consumer显式Store和stationary无`__main__`空跑夹具，实际改用`python -m msplatform.cli rf-stationary`。主线在 `a4990ccd` 联合复验generic connected/managed、COMSOL world/workflow、static-field两模块与host-resource完整模块共 **52 tests PASS、0 skip、570.703s**；原数值身份、复用、篡改、CLI校验和父不变断言保留。日志 `main-shard1-host-static-a4990ccd.log`。Ruff、diff-check及CLOC 2.10 PASS，`79c90d21→a4990ccd` total/tests Python code +28、production不变、files不变、unclassified=0，完整语言表见 `shard1-host-static-a4990ccd-cloc.log`。首轮pytest命令因锁定环境未安装pytest而未启动测试，改用仓库unittest获得上述有效结果；没有把该命令失败算作科学或生产回归。

`82384843` 已在现有双安装探针加入12个退役容量执行模块不可导入负例；两项探针合同测试PASS，真实两臂留最终候选。`3ccba302` 修RF–IP安装夹具：无父调度状态时创建隔离host-state，消费者显式继承所选路径而非再次读取环境。两个作者fixture均在无该环境变量时生成，普通direct-wheel实际消费探针PASS，篡改拒绝、安装包来源、原ID 7/91及INERT边界保持。各段CLOC 2.10均PASS、unclassified=0，日志分别为 `installed-retired-capacity-probe-cloc.log`、`rf-ip-installed-host-fix-cloc.log`。

Agent 190 的共享Store fixture修复已整合为 `3489f8b3`；唯一冲突 `test_platform_api.py` 保留主线已有的单一显式Store实参。作者22项PASS、1个Lua环境skip及17样本安装前置不作为主线双安装通过。主线按真实成本分组后，24个唯一用例全部PASS：前11项、multi-IP 309.455s、后续11项、最后tracking producer 326.621s及renamed 195.397s；初次组合600s／900s／1200s上限只作成本诊断，不改写为PASS。`f7ef6e8c` 删除renamed与managed整合后重复的外层Store scope，保留真实Lua／owner／篡改断言。该提交正文误写193.783s，实际为195.397s（`generic-renamed-main-r2.log`），在此明确更正，不改写Git历史。

`7be66862` 整合MR真实生产helper作用域修复：科学child helper在首次provider调用前定义，主线六模块 **115/115 PASS、429.946s**，日志 `mr-store-main-7be66862.log`。`859c82cb` 将RF无效预算拒绝提前到Store run创建前，主线resource-budget＋axial **81/81 PASS、218.071s**，日志 `rf-domain-main-859c82cb.log`；Dirichlet六项原生skip不授native资格。`897ac746` 整合IP五个Store／合同夹具修复，作者正式 `ip_verify.ps1` Static 404 tests／668 success records／0 failure，生产代码不变。

`4bd8ffc1` 修安装测试的IP–MR显式受保护Store scope、OA来源闭包SHA、continuation负例输入及精确篡改错误断言。诊断direct-wheel已实际通过参考三类粒子／DOP853、mass scan、recorded birth、continuation、历史质量谱／场sweep、RF/IP分析与TOF谱；完整双臂仍未通过。`b84ceb12` 整合machine03生产source-guard修复：递归geometry／stationary父manifest进入精确borrowed闭包，COMSOL scalar使用规范`solution`产品ID，测试线程传播ContextVar；合并时保留真实dispatch、multi-domain与单一层Store scope，并将来源record与本run输出分开。主线冲突相关干净回归 **17/17 PASS**：guard＋world 10项62.010s、dispatch 4项131.200s、generic＋renamed 2项347.057s、multi-domain 1项177.976s。`b1a35ab3` 又整合RF quadrupole四个测试fixture，主线四模块 **25/25 PASS、383.795s**，作者直接消费者56项亦通过，生产不变。`69308f3b` 将RF L1、TOF workflow及历史质量谱安装fixture的host-state显式传入，无父变量快检PASS；完整双臂另跑。上述各主题CLOC 2.10均PASS、unclassified=0；完整Repository与最终同SHA双安装／native仍未完成。

machine03其余完整模块在主线 **41/41 PASS、1328.573s**（`machine03-remaining-main.log`），连同上述冲突相关17项共58项；MULTIGRID真实子进程、失败状态、源不变及旧CLI拒绝均保留。`b86595c5` 已整合machine04的10个有效测试／fixture文件，保留真实空sidecar独立副本、只读源PermissionError、Store claims及恢复断言；主线IP–MR admission **2/2 PASS、288.767s**。其余machine04直接模块 **67/67 PASS、1000.972s**（`machine04-remaining-main.log`），来源保护、失败状态、live source checks及源不变均通过。该主题同时暴露 `test_scientific_core_boundaries` 的17个生产host/process或execution→backend命中，Agent 195 的生产边界修复已整合为 `639cb10d`：宿主路径／ledger解析归 `execution.context`，外部进程归 `process_observation`，source guard不再反向导入backend科学准入；主线边界 **16/16 PASS、8.465s**，原17项命中为0，RF直接消费者 **81/81 PASS、183.817s**，MR直接消费者study 16、qualification 19、campaign 37、condition 40亦全部PASS（组合超时后的最后condition项单独47.089s通过），无白名单或延迟import消红。`b08e01cf` 在安装probe显式映射历史MR provider ID到`ion_processor`，原冻结witness字节及其余几何／priority断言不变；两个布局快检PASS。

安装probe后续按真实首错推进：`21251332` 补交来源record不列本run输出的合并遗漏；`70d3982b`／`e5252810` 将全部双锥prepare调用接显式environment；`62d8718b` 将published gas manifest绑定实际投影science，公共reader已验证100行，实际 `INSTALLED_GAS_AND_MR_CONSUMERS=PASS`。`e62ef4a2` 最后将理想L1公共执行迁入 `msplatform rf-mass-filter-l1`，删除 `research.main/_build_parser`，更新真实 `verify_project.ps1` 与测试；14项CLI／PowerShell driver测试PASS（148.686s），科学默认、Store run/analyze/resume和失败状态不变。`a665fbe6` 又将IP compile/materialize fixture接显式gas environment并投影guide baseline，真实100状态／零native快检PASS；`1c36372e` 仅更新C4已增加只读response核验的audit资源字节钉；`5bf53f97` 给RF tracking birth realization补显式ion物种，质量、电荷、ID和母群不变。各提交CLOC 2.10均PASS；完整双臂仍在复验，不能由分段输出推定通过。

`ff573108` 将离仓admission的PowerShell路径改为fixture显式输入，不再从清空的PATH查找；`64373b1c` 修正分析run ID中的非法下划线；`f0a2eba1` 给IP–MR安装探针和公开tracking操作接显式ArtifactStore，普通wheel保留fixture已实际输出 `INSTALLED_IP_MR_PUBLIC_ADMISSION=PASS`。随后 `installed-dual-no-env-f0a2eba1.log` 实跑567.794s后仍在第一臂FAIL：RF continuation、RF–IP owner与上述IP–MR admission均已通过，首错前进到 `offline_scalar_support`，公开派生因调用方未传Store而按合同拒绝。本单元给该真实离仓调用补显式Store，并把MPH审计精确限定为只允许 `ArtifactStore._records` 和 `io.file_identity.file_sha256` 的不可变来源哈希读取；其他MPH读取仍拒绝，生产来源闭包、进程禁令及 `native_operations=0`／`compute_calls=0` 不变。保留普通wheel环境的真实两次派生／准备支持复用PASS（5.031s），无Store拒绝及完整离线owner回归2/2 PASS（41.551s），原输入字节、来源保护和恢复断言保持。`3a64ac18→WORKTREE` CLOC 2.10 PASS：total／production／tests code均不变，tests Python comment +8，unclassified=0；完整双臂与后续段尚未因此判PASS。

`89142207` 的下一完整轮 `installed-dual-no-env-89142207.log` 实跑571.791s后FAIL，已实际越过离线派生及通用几何段；首错为SFI探针把 `plan_solve_fields` 函数当模块读取 `__file__`，缺件负例也用同一路径。现同时导入规范 `native_plans` 模块与函数，规划调用不变，来源断言及缺件恢复都针对实际安装模块。保留普通wheel的独立新输出目录中，`release_spec`／`recorded_birth` 两配方、真实安装来源和缺 `native_plans` 拒绝均PASS，模块恢复事实另核；首次定向因复用上轮输出目录而拒绝覆盖，未删除旧证据，改用新目录后取得上述PASS。AST核对其余探针 `__file__` 的直接导入名均指模块，无第二处同型函数误用。`89142207→WORKTREE` CLOC 2.10 PASS：代码各口径不变，tests Python comment +1，unclassified=0；双臂仍未完成。

`8e286c85` 的 `installed-dual-no-env-8e286c85.log` 实跑600.543s后FAIL，已通过SFI、收集／连续追踪、MR公开provider、16例interface与两例backend GEM字节钉；首错为MR中性解析器仍用C前旧组件ID参与“PRE-MOVE MR16物理输出”哈希。`ce2a8305→HEAD` 对照及实际计算证明：当前结果只将 `project_id` 从 `parallel_mirror_dual_stripe_mr_tof` 改为 `multi_reflection_tof`；仅在比较视图映回旧ID后，parallel/converging分别精确复现原 `9e697a…`／`58d199…`，其余物理字段和GEM哈希不变。探针现同时断言当前规范ID与原MR16物理哈希，不覆盖历史期望、不改生产几何。保留普通wheel的中性子进程两例、三项缺authority拒绝、禁止backend/execution导入及安装模块缺失负例均PASS。`8e286c85→WORKTREE` CLOC 2.10 PASS：total／tests code +2、production不变，unclassified=0；完整双臂仍待复验。

`b82dc1ec` 的 `installed-dual-no-env-b82dc1ec.log` 实跑659.808s后FAIL，MR中性、detector census、OA–MR receipt、冻结executor、RF convergence／IP reader等均已通过；首错为RF L1探针未传现行必填Store。本单元为positive/changed/missing分别建立显式Store，正例消费公开 `run()` 返回值，失败例从持久manifest／capacity日志读取状态，不恢复旧 `workspace/artifacts/.../workflow_results` 或已清理的Store临时work文件。最终资源释放改核Store真实终态：claims/reservations/run_writers/controls均0、每个已执行operation的binding均complete；执行期capacity快照保持active，不改写为released。保留普通wheel整组PASS：positive 3操作45.507s，changed／missing均只执行prepare后失败，分别21.173s／21.296s；三阶段真实子进程、PYTHONPATH污染隔离、原CSV/metrics、篡改／缺件、失败不重跑和源字节不变断言全部保持。异常保留抽取测试1/1 PASS（0.081s）。`b82dc1ec→WORKTREE` CLOC 2.10 PASS：代码各口径不变，tests Python comment +11，unclassified=0；双臂仍未完成。

`e57f91d6` 的 `installed-dual-no-env-e57f91d6.log` 实跑1006.965s后FAIL，已实际通过RF L1、MR L0 domain workflow、scalar adapter transport、MR prism／stripe、完整TOF design及资源缺失子进程；首错前进到独立 `installed_observation_probe.py`，其内存FieldBundle路由未处于Store父作用域。该用例只验证观测合同转发，现按真实直接单测模式建立 `ArtifactStore`＋`managed_native_store`，补显式workspace，并只对惰性来源guard使用nullcontext；公开track、Store父传播、payload/action及后续真实资源缺失检查不变。普通wheel离仓探针完整输出 `INSTALLED_PUBLIC_OBSERVATION=PASS valid=1 default=1 invalid=4 eligible_units=1 missing_module=1 collection=1 missing_parser=1 static_render=1 static_collection=1`；直接 `PublicObservationTests` 5/5 PASS（6.139s）。`e57f91d6→WORKTREE` CLOC 2.10 PASS：total／tests code +3、production不变，unclassified=0；两臂完整通过仍待复验。

### C7 双安装／真实 native 基线与总等级残项复查

`765bc2d0` 的标准 `test_wheel_and_sdist_install_and_compute_outside_worktree` 已完整 **PASS，1 test／1752.626s／0 skip**，日志 `installed-dual-no-env-765bc2d0.log`。直接wheel与sdist重建wheel分别普通安装，在两个离仓`-I`环境执行主探针和observation探针，最终 `OK`；不是单臂或分段拼接。相同SHA真实SIMION N1亦 **PASS，42.974s**：证据 `native-rf-store-final-765bc2d0/20261130_071438_fbecd381`，producer Refine=1、consumer Refine=0、真实Fly=1、父manifest字节不变、writers stopped，日志 `native-rf-store-final-765bc2d0.log`。该9³／1 mm探索小例只证明运行／复用机制，不证明科学精度、统计性能或仪器验证结论。

用户指出“Formal资格”措辞与现行活动命名仍未退出后，Agent 196 只读复核确认之前C4/CA11/CA15/CA19不能签收：`oatof_verify.ps1` 仍公开 `-Level Candidate/Formal`；OA活动profile、science/numerics、SIMION builder／runtime、诊断workflow、MATLAB晋升授权与现行规范仍有总等级或不必要旧名；`write_formal_asset_manifest.py` 已无生产消费者，可连CLI／专属测试／活动写命令删除。普通candidate数学／结构研究保留；`formal_validation.json`、`formal_assets.json`、历史run ID及 `guard_formal_v1` 等精确只读reader属于冻结证据例外，不改字节、不用于新写入。Agent 197 与198分别以独立worktree整改writer／现行权威规则及OA活动链，主Agent统一审查整合，完成后须在新候选SHA重跑验收；上述765绿灯不抵消残项。

Agent 197 主题已整合并普通push为 `3d3b93e2`：实际删除无生产消费者的 `write_formal_asset_manifest.py`、CLI、专属测试、timing和活动写命令；campaign统一按科学目的、唯一参数权威、声明变化轴和因果不变量治理，具体科学声明可独立预登记阈值／证据但无Candidate/Formal特殊参数等级。LIFECYCLE中的既有 `formal/` 只作历史只读身份，新生产由Store及具名发布／保留合同负责；未改历史manifest或资产。主线六模块 **99/99 PASS（22.943s）**，覆盖通用文件身份、开发标准、历史manifest、release evidence、跨求解记录和布局只读核验；作者另验旧writer不可导入、历史guard及文档结构。`765bc2d0→76db603f` CLOC 2.10 PASS：total code -224、production -152、tests -72，unclassified=0。Agent 198 的OA活动链仍在独立worktree，未把本主题当作CA19全部闭合。

Agent 199 按用户追加要求完成SFI／其它旧命名只读审查，确认还有活动残留：SFI实际混合连续组合、通用标量场和脉冲控制，不是应继续采用的科学术语；`sfi_scalar_*` 应改为 `carrier_rf_pulse_scalar_*`，通用 `single_flight_pulse_hook.lua` 应改为 `pulse_timing_hook.lua`，RF–OA–TOF专用frontend应改为 `rf_oatof_frontend_hook.lua`，并同步运行时身份、资源、fixtures和安装，不只改显示名。公共调度 `formal_*` 实际只是初始／最大缺失单元资源观测；Store新输出仍写 `capacity_ledger_lifecycle.enabled=false`，MR仍运输 `legacy_artifact_root`，均需按真实owner退出。另有失效 `multipole_ip_through_exit_plan`、重复 `gui_source_protection`、活动v1不可执行campaign及现行文档旧命令。`legacy_projection` 实为当前OA→单反射投影，应改名而非删除；容量backfill只剩只读审计可改准确名，calibration仍有显式历史写入用途，须保留退出条件。历史schema／科学ID／精确reader和普通数学术语不机械清零。

本主线已先修P0 `refresh_repository_bindings.py`：从不存在的 `projects/...` 改到真实Component端口，并新增当前仓库实际编译／新鲜度测试，不再只用临时旧布局。`test_repository_bindings` **3/3 PASS（0.063s）**，真实 `python -m tools.repository.refresh_repository_bindings --check` 输出 `REPOSITORY_BINDINGS=PASS`，Ruff／diff PASS。`001335ed→WORKTREE` CLOC 2.10 PASS：total／tests code +7、production不变，unclassified=0。Agent 200 正以独立worktree迁移公共调度 `formal_*` 协议；SFI、Store旧字段、MR旧根和其余清单尚未关闭。

同主题另删除OA focus schema-2新writer的 `loss_particle_count`／semantics旧别名：未到达焦点只由 `not_reached_focus_particle_count` 和原ID表达，不把未确认状态命名为物理损失；原母群分母、传输分数、能量／时钟分析不变。正例与部分命中测试显式断言旧字段缺席，`test_component_focus_analysis` **18/18 PASS（2.556s）**，Ruff／diff PASS，当前PROJECT同步删除兼容别名说明。`d89479d7→WORKTREE` CLOC 2.10 PASS：total／production code -2、tests不变，unclassified=0。现行 `docs/PATHS.md` 同步去除已删除 `New-RunPackage`／`Remove-RunPackageExecutionAlias` 命令及prepared_joint活动消费者描述，改指当前Store／准备入口和 `Remove-ManagedExecutionAlias`；文档StructureOnly **PASS（321 files，0 errors）**，本项docs-only CLOC N/A。

EI当前PROJECT删除Candidate／Formal BLOCKED总表和晋升任务，改列功能粒子、GUI Compute、实际输出数与发布验收的具体缺项；Wehnelt README和正交加速器状态表同样改为具体科学／GUI／CAD／发布边界，不改变任何已完成或未完成事实。`PLOTTING_STANDARDS.md` 的图形等级不再对应旧生命周期，新图归run results或Store具名发布，历史 `formal/results/` 只读，图形合规不推定具体科学声明验收。`science/VALIDATION_METHODS.md` 的预算与反事实结论改为按日常筛选、候选设计和具体科学声明分层，不再把Candidate/Formal列为现行总等级。`INTEGRATION.md` 同步移除旧single_reflection_flight／ResumeFinalization操作指令，当前运行改由公共Recipe、tracing与Store文档承接，历史证据不变。`OPERATIONS.md` 的粒子数档位与科学运行职责改用功能、统计、组件／Assembly和具体声明口径，不保留Candidate/Formal作为现行资格用途。`ROADMAP.md` 的早期成熟度、多极杆功能及平台改进入口也改用具体声明与发布验收，不再把Formal资格或Candidate门禁作为现行总等级。再次StructureOnly PASS（321 files，0 errors），docs-only。

Agent 198 的OA主题经审查整合并普通push为 `b24f1cf9`：活动profile改为 `recorded_release_cross_solver_diagnostics`，science/numerics改为 `current_design.json`／`solver_numerics.json`，SIMION builder/IOB/runtime与诊断workflow按职责改名；`oatof_verify.ps1` 删除 `-Level` 总轴并保留四个具名活动，历史release写入不再接受晋升事务授权。作者231项Python和8项MATLAB CAD测试通过；同一总MATLAB runner另有89个非CAD失败，不能宣称完整MATLAB套件通过。主线关键七模块 **109/109 PASS（269.812s）**，日志 `oa-formal-retirement-main-b24f1cf9.log`。科学粒子、COMSOL19项、SIMION完整数值树、Program/Fly2及三个冻结文件SHA不变。`765bc2d0→54d2a802` CLOC 2.10 PASS：total code -51、production -42、tests -9，unclassified=0。

后续清理两个布局注册器的新输出：`formal_modified` 改为 `recorded_release_modified`，候选模板改记 `source_is_user_created_layout`，helper与错误文本不再使用non-Formal总等级概念；历史formal/archive/history路径禁止作为新模板来源的保护不变。真实安装资源边界 **5/5 PASS（35.920s）**，新增run config新旧字段断言，两份PowerShell AST PASS。组合另跑11项时，唯一失败为既有RF `build_simion_runtime_iob.lua` 测试期待 `pa:load(pa_path)` 而实现使用 `pa_load_path`，本次未改该Lua，保留为独立未关闭项，不计本主题FAIL或PASS。`b24f1cf9→WORKTREE` CLOC 2.10 PASS：total／tests code +5、production不变，unclassified=0。`oatof_verify` 当前分支的变量、run-config输入键和错误文本随后全部改为recorded-release，剩余 `Assert-OaTofFormalAssetsReadable`、`--formal-only` 与formal MPH路径仅为冻结历史只读身份；相关入口／调度 **16/16 PASS（85.368s）**，PowerShell AST PASS，`b036ffa1→WORKTREE` CLOC各代码口径不变、unclassified=0。`verify_geometry_contract` 内部历史变量与错误文本、SFI、公共调度、Store旧字段和MR旧根仍待继续清理。

上述RF失效断言随后单独关闭：测试改为核对实际加载 `pa_load_path`、IOB持久保存 `pa_path` 及写入 `output_iob_path` 三个既有职责，生产Lua字节与长PA边界不变。`test_simion_layout_template_contract` **6/6 PASS（0.006s）**，Ruff／diff PASS；`a3c4f2bf→WORKTREE` CLOC 2.10 PASS，total／tests code +1、production不变、unclassified=0，完整口径在外部 `rf-layout-assertion-cloc.log`。

Agent 200 的公共调度协议主题经主Agent接管、首错定位和消费者补验后整合为 `88b19597`：新 dispatch/usage 采用 schema 3，`formal_first_batch_observation`／`observed_formal_batch` 改为 `initial_observation`／`observed_batch`，观察时限、owner操作ID、PowerShell函数和CLI均改为初始资源观测语义；新writer不写旧字段，schema 2只在具名历史continuation/profile reader中转换，旧CLI明确拒绝。RF tracking、IP、paired、OA–MR和MR continuation的固定分区、真实最大缺批观测、首错停派、在途排空、输入保护及租约释放不变。独立worktree核心 **127/127 PASS（419.623s）**；357项消费者组首跑发现两处当前OA–MR夹具仍为schema 2及两个隔离解释器pywin32串源错误，修夹具并用正确锁定解释器复验原OA–MR方法及两watchdog **3/3 PASS（39.797s／19.920s）**，其余353项已在原组通过。主线同码核心再次 **127/127 PASS（416.307s）**，日志 `dispatch-protocol-main-88b19597.log`。Ruff、9个PowerShell AST、Lua解析、diff及CLOC 2.10均PASS；`001335ed→WORKTREE` total code +195、production +86、tests +109，unclassified=0，详见 `dispatch-protocol-cloc-final.log`。这些为软件／真实进程证据，不是商业native或科学资格；SFI、Store旧字段及MR旧根仍继续清理。

重复GUI来源保护实现已收口：`tools/repository/gui_source_protection.py` 经逐字节对照后删除，唯一生产owner保持为 `msplatform.execution.gui_source_protection`，tools文档改指规范实现；solver review、共享合同和依赖边界 **46/46 PASS（210.282s）**，文档链接／diff PASS。`97d5e174→WORKTREE` CLOC 2.10 PASS：total／production files -1、code -42，tests不变，unclassified=0，日志 `gui-source-protection-dedup-cloc.log`。历史文档及既有receipt身份未改。

OA不可执行v1 campaign已退出活动配置：`three_zone_solver_free_funnel_v1.json` 原字节移到所属组件 `analysis/test_support/`，只作拒绝当前执行的历史见证；v2仍是唯一活动合同。首轮17项暴露v2的 `resolved_geometry` 权威字节已过期后，只用现有 `render_campaign_authorities` 刷新该来源记录；程序化比较确认除 `authorities` 外全部科学内容不变，其他权威项不变。最终 **17/17 PASS（14.796s）**，日志 `oa-three-zone-v1-witness-v2-refresh.log`；首轮失败保留在 `oa-three-zone-v1-witness.log`。Ruff／diff PASS，`8a55618d→WORKTREE` CLOC 2.10 PASS：total code +3，production因v1迁出而code -494／files -1，tests因见证迁入而code +497／files +1，unclassified=0，详见 `oa-three-zone-v1-witness-cloc.log`。未运行商业native，不改物理参数追结果。

Agent 202 的SFI活动命名主题经审查整合为 `98c37855`：`sfi_scalar_binding.py`／`resolve_sfi_scalar_basis`／`sfi_scalar_field.lua` 分别改为 `carrier_rf_pulse_scalar_binding.py`／`resolve_carrier_rf_pulse_scalar_basis`／`carrier_rf_pulse_scalar_field.lua`；通用 `single_flight_pulse_hook.lua` 改为 `pulse_timing_hook.lua`，RF–OA–TOF专用 `single_flight_frontend_hook.lua` 改为 `rf_oatof_frontend_hook.lua`。五个测试模块、类名、owner fixture、所有真实生产消费者、runtime dependency ID、tracking applicability和paired来源哈希、安装witness、Changed路由与权重同步迁移，无alias或双名回退。三个Lua前后SHA分别保持 `2652b289…036c`、`e3ef5a0b…d37`、`aef4acfb…24a`，69路径反向映射逐字节审计PASS。作者共295个唯一测试最终PASS（297次执行含2次复验），分组耗时33.402／58.503+269.669／10.505／43.093／243.536／582.465秒；首轮两项仅缺共享host-state环境，补齐后通过。主线 `src/tests/tools` 对五个旧精确名零命中；`69c344f1→98c37855` CLOC 2.10 PASS，total／production／tests所有代码计数不变，unclassified=0，见 `carrier-rf-pulse-main-cloc.log`。历史schema、冻结record和ROADMAP历史事实未改；完整双安装与商业native仍待最终同SHA验收。主线组合复验200项时，`test_original_owner_four_units_out_of_order_partial_replay_then_zero_calls` 曾出现一次worker握手文件缺失并触发保护性失败，其余199项通过；同SHA该原用例定向复验 **1/1 PASS（247.427s）**，原失败与复验分别保存在 `carrier-rf-pulse-main-98c37855.log`／`carrier-rf-pulse-main-targeted.log`，不把定向重跑写成组合全绿。

无生产或测试消费者的 `workflows/config/multipole_ip_through_exit_plan.json` 及其唯一 `gate_catalog` 路由已删除；这是孤立旧配置退役，其它Assembly recipe和科学资产不变。依赖／布局合同 **20/20 PASS（203.744s）**，catalog JSON／diff PASS，日志 `orphan-multipole-plan.log`。`287268ec→WORKTREE` CLOC 2.10 PASS：total／production files -1、code -311，tests不变，unclassified=0，详见 `orphan-multipole-plan-cloc.log`。

只读历史容量工具 `legacy_capacity_backfill.py` 已改准确名 `historical_capacity_audit.py`，对应测试和测试类同步迁移，无旧模块alias；两个只读动作、历史run字节、拒绝plan/apply/恢复/删除/租约mutation的边界不变。首轮4项中一个测试局部变量遮蔽模块名的ERROR已修复，最终 **4/4 PASS（1.557s）**，Ruff／diff PASS。`0f011ff8→WORKTREE` CLOC 2.10 PASS，total／production／tests所有代码计数不变，unclassified=0，见 `historical-capacity-audit-cloc.log`。共享tools文档将在Store在途主题整合时串行更新，不夹带其改动。

Agent 204 的Store旧容量字段主题经审查整合为 `3ed4fbcb`：新run config及COMSOL/SIMION/RF运输不再写 `capacity_ledger_lifecycle`；OA receipt和response-bank freeze改用现有active `store_native_stage_capacity` receipt与 `paths.artifact_root`、run/project/mode/manifest交叉验证，无替代字段或第二状态机。freeze只接受实际Store native-stage形状，不再从旧component/Assembly目录推断owner，旧 `enabled=true` 不作新正例；精确历史schema1 reader和显式冻结输入读取不变。作者分组最终为OA19、MR80（4个外部封存mirror证据skip）、static79（2个既有skip）、RF96+9+15、continuation/recovery7、Store/source35，另真实response-bank纵链复验1项（161.104s）均通过；初次fixture错误与RF大组900秒终止原日志保留，受影响内容拆组复验，不把超时写成PASS。证据根 `store-capacity-field-20261130-124238/`。Ruff、5个PowerShell AST、文档321文件0错误、diff及CLOC2.10 PASS；`98c37855→8ca3183c` total code +26、production +4、tests +22，unclassified=0。未运行商业native或完整门禁，MR `legacy_artifact_root` 仍是独立后续主题。主线 `3ed4fbcb` 另跑OA／MR freeze／response-bank／static provider／Store/source/RF-family组合 **146项 PASS（471.832s，2 skip）**，日志 `store-capacity-main-3ed4fbcb.log`；`fbe72804→3ed4fbcb` CLOC 2.10 PASS，total code +26、production +4、tests +22，unclassified=0，见 `store-capacity-main-cloc.log`。

公共追踪命名已统一：`workflows.tracing.run_recipe`／native工作流的 `tracking_execution` 参数、当前输出文件和cache身份改为 `tracing_execution`，根CLI改为 `--tracing-execution`；SIMION公开 `track()` 改为 `trace_particles()`，真实workflow、focus、scalar及安装探针消费者同步。后端 `tracking_execution.py` 等私有模块、stage-policy实际 `track` 角色和历史记录不作机械替换；无旧alias或第二执行链。旧CLI、旧关键字与旧SIMION导出均有拒绝负例。组合86项首轮85通过、1个遗漏 `simion_api.track` 别名ERROR；补全后原失败＋平台API **28/28 PASS（13.527s）**，CLI／控制负例 **10/10 PASS（0.398s）**，原3091.660秒日志保留。Ruff、文档321文件0错误、diff及CLOC2.10 PASS；`a59efcee→WORKTREE` total／tests code +13、production不变，unclassified=0，见 `tracing-public-cloc.log`。尚未以本主题做双安装或商业native验收。

Agent 205 的MR旧根B1主题经审查整合为 `b06828ea`：OA–MR `legacy_artifact_root` 请求字段及 `MASS_SPECTROMETRY_OA_MR_LEGACY_ARTIFACT_ROOT` 环境变量已删除，两个子生产者和controller不再运输旧根；资源画像从当前ArtifactStore的registered native run IDs／ready assets解析并复用manifest验证，跨Store、错run、缺manifest和篡改不产生画像。CLI以互斥 `--store-root`／既有 `--runs-root` 区分合法来源，IP/RF通用消费者不回退、不被破坏；携带旧请求字段按unknown拒绝。作者资源画像13、Store workflow10、OA–MR52、workpoint/bunch131、workpoint runner103（1个既有sealed TE1证据skip）及Assembly路由1项均PASS，日志前缀 `mr-store-profiles-*`。完整Changed曾运行874.749秒后FAIL，含campaign临时fixture包发现、失效测试路径及首轮Assembly窄路由问题；修正后未重跑完整Changed，不宣称完整门禁通过。`3ed4fbcb→WORKTREE` CLOC2.10 PASS：total code +118、production +66、tests +52，unclassified=0，详见 `mr-store-profiles-cloc.log`。condition safe-exit和campaign/workpoint恢复中的旧根仍属B2/B3，未关闭。主线 `b06828ea` 的资源画像／Store workflow／OA–MR／workpoint runner组合 **178/178 PASS（570.478s，0 skip）**，日志 `mr-store-profiles-main-b06828ea.log`；`04a05560→b06828ea` CLOC 2.10 PASS，见 `mr-store-profiles-main-cloc.log`。

现行SIMION事件码已从SFI改为职责名：`TRACING_AGE_STOP_CONFLICT_V1`、`TRACING_OBSERVATION_INCOMPLETE_V1`、`TRACING_EQUAL_TIME_DIAGNOSTIC_V1`；OA门禁输出改为 `OA_STATIC_PREFLIGHT`／`OA_TEST_PARTITION`。collector通过单一版本化marker选择器同时读取当前与旧SFI日志，双标记歧义拒绝；新writer不写旧名，原年龄冲突、等时诊断、观测不完整和终止语义不变。Program／原生粒子数据／collector及OA分片 **49/49 PASS（48.898s）**，真实Preflight输出 `OA_STATIC_PREFLIGHT=PASS` 且host lease正常释放；日志 `sfi-events-tracing-renames.log`、`oa-preflight-tracing-marker.log`。Ruff、PowerShell AST、diff及CLOC2.10 PASS；`211477a8→WORKTREE` total code +21、production +11、tests +10，unclassified=0，见 `sfi-events-cloc.log`。历史日志字节未改，无商业native新增。

prepared_joint当前诊断输出已退出旧名：`mrtof_prepared_joint_diagnostic_figure`／`mrtof_prepared_joint_diagnostics` 改为 `mrtof_recorded_joint_diagnostic_figure`／`mrtof_recorded_joint_diagnostics`，新输出的qualification文本也不再使用Formal总等级；门禁标签按实际范围改为 `mr_design_provider_changed` 与 `recorded_joint_trial_changed`，MR当前导航同步。历史 `mrtof_prepared_joint_trial`、原日志和固定提交reader不变。完整诊断、历史发布与依赖边界 **44项 PASS（330.390s，1个未显式opt-in的retained native-97分析skip）**，日志 `recorded-joint-renames.log`；新角色在真实输出和四份figure metadata上均有断言。Ruff、catalog JSON、文档／diff及CLOC2.10 PASS；`52b34009→WORKTREE` total／tests code +3、production不变，unclassified=0，见 `recorded-joint-cloc.log`。

OA当前合同措辞已收敛：`formal_analysis_contract` 改为 `current_analysis_contract`；Candidate workflow升schema 2，`formal_policy`／`formal_is_read_only_during_candidate_run` 改为 `published_reference_policy`／`published_reference_is_read_only_during_candidate_run`。验证器显式拒绝旧schema、旧policy和旧字段；已发布参考只读、禁止自动晋升及独立批准run的保护不放宽，合法Candidate设计概念保留。v2仍只经 `render_campaign_authorities` 更新，本次仅 `analysis_contract` 权威身份改变，科学内容不变；真实repository bindings检查PASS。相关Candidate／three-zone测试首轮41项通过，两项因错误测试类名未加载；按实际类名定向 **2/2 PASS（0.002s）**，原日志保留。Ruff／diff／CLOC2.10 PASS；`8e45edd9→WORKTREE` total code +18、production +4、tests +14，unclassified=0，见 `oa-current-contract-cloc.log`。未运行商业native。

Agent 206 的condition safe-exit主题经审查整合为 `91c68e82`：condition_prepare启动现有OA–MR broker，safe-exit经规范 `run_oa_mr` 在父condition Store scope中成为native stage；删除直接 `oa_mr.ps1` 调用及按旧Assembly根/run ID猜manifest。handoff和摘要保存实际 `manifest.path`／`run_directory`，核对子动作状态、run ID、Store归属和manifest身份；同义 `legacy_science_artifact_root` payload已删除，失败停派、独立日志、lease和科学输入不变。condition42、 campaign/chain106（2个既有外部封存证据skip）、Store/科学边界26均PASS，日志前缀 `mr-condition-safe-exit-*`。Changed1606.082秒FAIL，唯一报告为双安装探针缺 `msplatform.backends.simion.tracing_execution`；该模块在途改名须在干净当前主线复验，不把此轮写成B2通过或科学失败。`b06828ea→WORKTREE` CLOC2.10 PASS：total code +131、production +26、tests +105，unclassified=0，见 `mr-condition-safe-exit-cloc-final.log`。safe-exit已退出旧根；condition context、campaign/workpoint/candidate其余旧根消费者仍需B3，不标整项完成。主线 `91c68e82` 的condition／campaign／chain组合 **148项 PASS（1336.444s，1 skip）**，日志 `mr-condition-main-91c68e82.log`；`01df353e→91c68e82` CLOC 2.10 PASS，见 `mr-condition-main-cloc.log`。

旧容量校准入口已明确隔离：`legacy_capacity_calibration.py` 保留为仅处理显式指定旧台账的一次性历史维护工具，不改名、不接回新运行／Store准入或GC；tools README不再把它描述为普通现行入口。`historical_capacity_audit.py` 继续只有两项只读动作。此项仅文档职责澄清，CLOC N/A（docs-only），真实历史writer行为及冻结记录未改。

Agent 207 的内部tracing主题经审查整合为 `ff82b01e`：118个文件、42个直接改名，`tracking_execution.py`／`tracking_program.py`／`tracking_collection.py`／`tracking_units.py`／`tracking_field_observation.py` 及RF、IP–MR同义实现和Lua资源全部改为正式 `tracing` 名；`plan_tracking_execution`、`execute_tracking`、`collect_tracking_logs`、`guard_tracking_recovery` 等87条符号同步，真实imports、安装探针、测试、gate路由与权重一并对齐，无转发或旧导入alias。完整文件／符号映射在外部 `tracing-internals-rename-map.log`／`tracing-internals-symbol-map.log`。最终通过轮共321次测试执行（含少量跨组重复），所有组0 skip；覆盖OA focus、RF/IP–MR、changed真实GATE发现/回执、静态世界、双锥、公开Store、scalar/split、恢复和解析对照。Ruff、110个Python AST、JSON、4个Lua loadfile、diff和提交钩子PASS；Lua引号字符串集合与基线一致，未改原生role/wire marker。早期机械改名失误和失败均保留，不计PASS。
保留的精确例外是：stage-policy当前动作 `track`（`read_stage_policy(context,"track")`／`payload.action="track"`／SDS现有stage）不是旧执行链；当前持久化/恢复字段 `tracking_kind`、`tracking_units.json`、`simion_tracking_*`、`*_tracking_iob`、`build/verify_tracking_iob`、`track_fly` 在未做版本迁移前保持既有合同；旧历史键、日志marker及旧公开名拒绝测试保留。新tracing applicability绑定新文件名/源码/资源哈希，不伪装旧缓存命中。CLOC2.10所有类别／语言delta均为0，unclassified=0，见 `tracing-internals-cloc-final.log`。现有主环境缺固定wheel构建依赖，实际隔离wheel／双安装和商业native仍未完成；静态安装段测试不冒充离仓验收。主线 `ff82b01e` 的内部tracing／OA focus／平台API／Changed选测组合 **68/68 PASS（308.328s，0 skip）**，日志 `tracing-internals-main-ff82b01e.log`；`814f5d30→ff82b01e` CLOC 2.10 PASS，见 `tracing-internals-main-cloc.log`。

当前 `single_reflection_tof/legacy_projection.py` 已实际更名为 `from_oatof_resolved.py`，`project_legacy_downstream` 更名为 `project_oatof_resolved_downstream`；OA split、平台能力、SIMION和测试fixture全部直连新owner，无旧模块壳。旧 `split_tof_legacy_projection.json` 原字节保留。路径整改后的两轮首错分别暴露作者请求与resolved来源记录变化；以765旧实现独立运行证明：作者请求仅science role/mode不同，映回后复现 `86913c…`；resolved仅science bytes/SHA不同，旧实现复现 `10026d…`。测试只在历史比较视图映射这些已证实字段，实际解析和物理投影仍用当前输入，未改fixture或科学期望。最终21/21 PASS（8.844s），Ruff／diff PASS；`767c9ecf→WORKTREE` CLOC 2.10 PASS：total／tests code +8、production不变，unclassified=0。

OA Component端口及其示例内冻结副本已切换到 schema 2 和 `recorded_release_reference`，当前 `component_port.schema.json` 不再接受旧 `formal_reference`；活动装配夹具同步到当前版本，无兼容分支。用现有 `refresh_repository_bindings` 刷新真实resolved来源SHA为 `EF693B…80C5`，并同步示例副本；实跑 `--check` 为PASS。新增旧scope拒绝负例，端口／连接／投影／SIMION／平台能力共 **61/61 PASS（12.546s）**，Ruff／diff PASS；`bfcbea00→WORKTREE` CLOC 2.10 PASS：total／tests code +17、blank +1、production不变，unclassified=0。历史fixture仍未改，端口迁移的比较视图只映射已核实的版本、scope和来源SHA。

RF／TOF／IP 当前旧实现名已原子迁移：`build_legacy_assembly_interface`／`resolve_legacy_assembly_interface` 按实际输出改为 `build_component_geometry_interface`／`resolve_component_geometry_interface`；`select_legacy_physical_design` 改为 `select_physical_design`，当前选择记录升为 schema 2／`ip_selected_physical_design`；Python／Lua 的 `ip_prism_local_frontend` 改为 schema 2／`ip_prism_trajectory_display`。生产imports、几何／模型／准备／装配消费者、Lua校验、安装探针、测试与当前文档同步，无旧函数或role回退。旧schema／role只保留在三个拒绝负例，历史记录不改；几何、电极、物理与显示控制数值不变。首轮136项因测试进程加载了补前置校验前的模块而有1个负例消息FAIL，原日志 `rf-ip-terminology-01.log` 保留；冻结实现后完整同组 **136/136 PASS（81.895s，0 skip）**，日志 `rf-ip-terminology-02.log`。Ruff与diff检查PASS；文档StructureOnly为321文件／0错误。`fecadd15→WORKTREE` CLOC 2.10 PASS：total code +13（593484→593497）、production +2（291559→291561）、tests +11（301925→301936），unclassified=0；逐语言与过滤口径见 `rf-ip-terminology-cloc.log`。Changed PlanOnly选择29个有效阶段；本机未跟踪 `.worktrees/`／`artifacts/` 也进入输入清单，因此该预演不冒充干净SHA门禁。完整Repository、双安装和商业native不在本主题证据内。

Agent 208 的MR显式恢复主题经审查整合并普通push为 `dfc35e77`（作者提交 `c727acea`）：condition context的旧 `legacy_artifact_root` 与condition/campaign旧根CLI删除，携带旧字段在Store注册前拒绝。campaign沿保存的condition manifest、run config、workpoint handoff和manifest-bound lineage恢复；workpoint不再预测OA–MR child manifest，staged compose保存显式parent manifest及config bytes/SHA，checkpoint缺项不按旧runs根补建。定向终态为checkpoint18、campaign38、chain69（2个既有skip）、workpoint runner104（1个既有skip）／纯逻辑96、screening35、OA–MR63、execution compiler45、prism5均PASS；condition完整轮41 PASS／1个SHA大小写断言FAIL，修正后原用例1/1 PASS，原失败和复验日志分别保留。Ruff、3份PowerShell AST、321文档、diff与提交钩子PASS。`fecadd15→WORKTREE` CLOC 2.10为total／production／tests code +107／+13／+94，unclassified=0，详见 `mr-explicit-recovery-cloc-final.log`。两小时完整Changed因会话上限中断且没有终态，不记PASS或FAIL；完整门禁留待干净候选，不用定向组拼接。无商业native。

OA通用Store职责已退出私有 `oa_candidate.store_execution`：来源保护归 `execution.native_source_guard`，阶段／发布恢复归 `execution.owner`，科学证据分类归 `execution.retention`；上下文读取由各消费者直接调用 `execution.context`。旧模块实际删除，安装副本负例证明不可import，非Candidate历史场、参数化几何、recorded-release及campaign不再反向依赖Candidate包。最小恢复／历史分析组 **43/43 PASS（269.876s）**；Candidate／causal／postprocess／radial扩大组 **162/162 PASS（2730.200s）**，日志 `oa-store-execution-split-02.log`、`oa-store-execution-consumers-01.log`。首轮11个campaign错误来自新授权夹具仍引用已删除数值路径；retired campaign原文保持不变，新授权夹具改为显式选择当前 `solver_numerics.json` 后，campaign／同步合同 **35/35 PASS（8.940s）**，原失败日志保留。Ruff、diff、321文档结构PASS；`6977ba41→WORKTREE` CLOC 2.10为total／production／tests code -9／-11／+2、production files -1，unclassified=0，见 `oa-store-execution-cloc-final.log`。这只是旧容器的一项职责退出，不表示整个 `oa_candidate` 已退役；无商业native或最终双安装证据。

Agent 209 的OA科学归属主题经审查整合并普通push为 `59f09cb4`（作者提交 `38c805f1`）：`oa_candidate.science_paths`／`sync_geometry_contract` 迁至 `oa_tof_design`，`geometry_contract` 的文件路径、JSON装载和backend调用并入既有 `oa_tof_design.resolve_geometry`；`serialized` 直接由Component owner导入。三个旧模块删除，生产、两个PowerShell入口、测试和安装探针同步，无转发或别名。作者验证为sync/static23、candidate-design/campaign40、安装路径1、直接几何／装配32（1个显式历史快照skip）、隔离Candidate准备1、managed-PA边界1均PASS；Ruff、PowerShell AST、开发标准、diff和321文档PASS。主线树与作者提交逐内容相同，主线sync/static/install/campaign组合 **40/40 PASS（23.036s）**，日志 `oa-science-authority-main.log`。`422dd07b→38c805f1` CLOC 2.10为total／production／tests code +10／+1／+9，total／production files -1，unclassified=0。科学输入、生成资源、retired campaign与历史字节不变；完整门禁、双安装、商业native和旧容器其余职责仍未闭合。

纯 `oa_candidate.radial_analysis` 已迁为 `analysis.radial_compaction`；radial编排器、分析来源ID／analysis-only闭包、测试和安装缺席负例同步，无旧模块回退。实际radial全模块与安装路径组合 **57/57 PASS（355.912s，0 skip）**，日志 `oa-radial-analysis-owner.log`。Ruff／diff PASS；`45e85ac9→WORKTREE` CLOC 2.10所有files与code增量为0，仅测试comment +1，unclassified=0，见 `oa-radial-analysis-cloc.log`。指标、事件读取、科学输入和原生行为不变；无商业native新增。

`oa_candidate.solver_diagnostics` 已迁为 `analysis.solver_diagnostics`；Candidate来源闭包、radial CLI、SIMION PowerShell分析入口和测试同步，旧模块只在安装缺席负例中保留。求解器诊断、冻结真实消费者、来源闭包、radial CLI等价及安装路径共 **23/23 PASS（31.535s，0 skip）**，日志 `oa-solver-analysis-owner.log`；PowerShell AST、Ruff／diff PASS。`f397303a→WORKTREE` CLOC 2.10 files与code不变，仅测试comment +1，unclassified=0，见 `oa-solver-analysis-cloc.log`。没有新增商业native或科学资格结论。

Agent 210 的OA分析归属主题经审查整合并普通push为 `a62d1411`（作者提交 `45aafb36`）：`oa_candidate.reference_analysis_core`／`analyze_comsol_detector_events` 分别迁至 `analysis.single_reflection_analysis`／`analysis.comsol_detector_events`，生产消费者、子进程CLI、来源闭包、测试和当前文档同步，旧模块删除且无alias。作者57项直接分析／recorded-release／安装测试及6个Candidate冻结窄用例PASS，0 skip；主线相同直接范围 **57/57 PASS（109.572s）**，日志 `oa-analysis-owner-main.log`。Ruff、开发标准、diff和321文档PASS。`74c86500→45aafb36` CLOC 2.10为total／production／tests code +5／+1／+4，files不变，unclassified=0。首轮环境误指主线editable包的失败保留，不计源码FAIL；最终显式选择worktree来源。科学算法、输出schema、历史闭包原source ID不变；无商业native或最终门禁。

SIMION原生完成行解析已从 `analysis.native_completion` 合并进既有 `backends.simion.native_completion`，不再新建同义backend模块。`FlyCompletion`、解析及单项完成校验与原有批日志恢复共用同一实现，所有Python消费者和RF PowerShell探针直接引用backend，分析层模块删除并有缺席负例。原生完成／前端恢复／双棱镜分析组合 **78/78 PASS（12.249s，0 skip）**，日志 `simion-native-completion-owner.log`；PowerShell AST、Ruff／diff PASS。`74c86500→WORKTREE` CLOC 2.10为total／production code +1／-4、files -1，tests code +5，unclassified=0，详见 `simion-native-completion-cloc.log`。解析语法、科学终态口径和原生行为不变；未启动商业native。

通用形状 `local_bounds` 与位姿变换 `world_bounds` 已从COMSOL backend迁至现有 `assembly.geometry_primitives`；COMSOL投影和两个SIMION消费者直接调用中性owner，无私有跨backend回退。COMSOL几何、双RF Assembly、provider注册、generic scalar、IP–MR binding/basis及碰撞优先级共 **26/26 PASS（205.128+9.224s，0 skip）**，日志 `assembly-bounds-owner.log`、`assembly-bounds-collision.log`。Ruff／diff PASS；`6e95b1af→WORKTREE` CLOC 2.10 total／production code +2／+2、tests不变，files不变，unclassified=0，见 `assembly-bounds-cloc.log`。几何数值、单位和科学身份不变；无商业native。

Agent 211 的detector-census拆分经审查整合并普通push为 `35157da6`（作者提交 `e9955a03`）：backend `read_detector_census` 只读ION／SIMION crossing并规范出生相对TOF；新 `analysis.detector_census` 唯一拥有母群闭合、命中、效率、Gaussian proxy、相关性和结果schema。原 `analyze_simion_log` 是实际组合reader+analysis的适配器，不是旧实现转发。真实消费者、source IDs、安装探针和选测同步。作者39项定向0 skip，旧witness 11案的异常／summary／CSV字节／列／dtype一致；主线solver、安装、radial及Changed选测组合 **131/131 PASS（423.480s，0 skip）**，日志 `detector-census-main.log`。Ruff、JSON、diff和321文档PASS；`6e95b1af→e9955a03` CLOC 2.10为total／production／tests code +128／+73／+55，total／production files +1，unclassified=0。新增独立手算参考向量，未运行商业native、完整Candidate或最终安装父项。

`results.gas_field.read_gas_model` 已并入唯一生产消费者 `backends.comsol.gas_flow`；原terminal producer、model／completion记录、writer释放及七类当前合同校验原样保留。通用 `read_gas_field` 及其显式双锥历史格式reader保持不动，不新增专用目录或兼容alias。两套COMSOL气流合同测试 **16/16 PASS（89.496s，0 skip）**，日志 `dual-cone-gas-model-owner.log`。Ruff／diff PASS；`888fdf9d→WORKTREE` CLOC 2.10 total／production code -3／-3、tests不变，unclassified=0，见 `dual-cone-gas-model-cloc.log`。未启动商业COMSOL。

Agent 212 的内容身份主题经审查整合并普通push为 `019df5a9`（作者提交 `654439f5`）：SIMION compiler私有 `_content_sha256` 删除，42个生产调用点及9个测试夹具调用点改用现有 `io.canonical_json_sha256(...).lower()`，保留原小写摘要和缓存／科学身份，无alias。作者定向144项为143 PASS／1个plain Lua skip，Ruff／diff／文档和CLOC 2.10 PASS；total／production／tests code +14／+6／+8，unclassified=0。主线61项中60项通过，唯一错误为基线同样复现的 `simion.track` 替身属性缺失，非本主题新增，详见 `canonical-content-main.log`。未改三区理论中携带 `identity_field` 的不同函数，未启动商业native。

`analysis.generate_official_particle_table` 已迁至组件 `rf_multipole.official_particle_table`；配置定位、PowerShell公开门禁、测试和旧模块缺席负例同步，通用采样仍归particle_release。生成、坐标映射、发布门禁及夹具 **40/40 PASS（254.472s，0 skip）**，日志 `rf-official-particle-owner-02.log`。首轮夹具仍期待旧research命令，按现行 `msplatform.cli rf-mass-filter-l1` 实际合同修正后复验通过，原失败保留。PowerShell AST、Ruff／diff PASS；`019df5a9→WORKTREE` CLOC 2.10 total／tests code +4／+4、production不变，files不变，unclassified=0，见 `rf-official-particle-cloc.log`。科学配置、粒子字节和原生行为不变；无商业native。

`analysis.radial_compaction` 已迁至 `workflows.oa_tof_design.radial_analysis`：它是OA单器件研究且需组合SIMION reader，不应占据通用分析名。radial编排、分析source IDs、测试及安装缺席负例同步，算法、524 Da／40 mm研究参数和科学结果不变。首轮57项暴露15个无效ION夹具错误／失败；夹具改供合法ION11行后同组 **57/57 PASS（343.996s，0 skip）**，原失败与复验日志 `oa-radial-workflow-owner*.log` 均保留。Ruff／diff PASS；`a20dc697→WORKTREE` CLOC 2.10 files与code不变，仅测试comment +1，unclassified=0，见 `oa-radial-workflow-cloc.log`。无商业native新增。

Agent 213 的专用历史来源主题经审查整合并普通push为 `2aad06f8`（作者提交 `22fe9f0c`）：OA Candidate/COMSOL失败run规则及固定Joint/IP身份从execution迁至 `results.historical_comsol_source`／`historical_joint_source`；中性 `results.historical_run` 负责manifest绑定文件选择与OS只读保护，writer validator显式注入，results不反向依赖execution。真实消费者与测试切换，无旧函数alias；`guard_formal_v1` 作为通用版本化资产reader保留。作者历史COMSOL17、joint6、Candidate4、通用guard9、安装1均PASS，0 skip。主线24项为21 PASS／3个既有外部证据skip，日志 `historical-source-main.log`。Ruff、开发标准、diff和321文档PASS；`a20dc697→22fe9f0c` CLOC 2.10 total／production／tests code +33／+29／+4，total／production files +2，unclassified=0。其他既有科学边界失败未在本主题扩大处理；无商业native。

MR backend 的保护投影已改为直接调用既有 `results.mr_batch_continuation.continuation_protection_projection`，不再绕道 `workflows.mr_design.batch_continuation` CLI。选定来源、导入闭包、非零退出和父记录不变校验保留。runtime-support／native-path组合18项为 **16 PASS／2个既有skip（19.023s）**，日志 `mr-corridor-projection-owner-03.log`；前两轮替身未实现公共函数／旧计数期望的失败均保留并逐项修正。PowerShell AST、Ruff／diff PASS；`99858e9f→WORKTREE` CLOC 2.10 total／production／tests code +3／+1／+2，files不变，unclassified=0，见 `mr-corridor-projection-cloc.log`。未启动商业native。

冻结PA producer交接读取器已从 `workflows.oa_candidate.prepare_candidate_run.load_pa_producer_handoffs` 迁至 `results.pa_producer_handoffs`，SIMION运行时构建器直接消费results owner，Candidate只保留plan/freeze编排；旧函数无alias或转发。真实Store／租约、PA完成与篡改负例组合 **8/8 PASS（164.731s，0 skip）**，日志 `pa-producer-handoffs-owner.log`；PowerShell AST、Ruff和diff PASS。`825a6479→WORKTREE` CLOC 2.10 total／production／tests code +6／+5／+1，total／production files +1，unclassified=0，逐语言与完整过滤口径见 `pa-producer-handoffs-cloc.log`。未启动商业native，完整门禁与双安装仍未执行。

SIMION producer-owned family闭包已从 `execution.native_source_guard` 迁至 `backends.simion.native_source_guard.guard_simion_native_source`：backend持有producer、核对成员／surface witness／Refine收据，公共execution仅接收显式family/source guard回调且不导入backend。SIMION生产消费者及三个恢复入口均显式选择新guard；通用历史来源和COMSOL链保持原公共入口。三个旧 `simion.track` 测试patch改指现行 `trace_particles`，没有恢复旧API。
迁移中helper提前释放句柄和两个局部导入遗漏由真实正例／静态检查捕获并修复，原失败日志保留。最终50个唯一测试均取得PASS：guard／恢复当前组合16项（58.230s）、含中性场景长组17项（632.550s）、field-action 1项（345.142s）、双锥18项（96.128s）、补偿1项（134.133s）及公开recorded-birth／field-reference组合中其余13项；补偿组合曾有一次宿主回执权限错误，单独复验未复现且未记为源码修复。日志前缀 `simion-family-guard-*`；受影响依赖边界、Ruff、diff和321文档结构PASS，完整科学边界套件仍有16条既有其他模块诊断。
`63ef7c13→WORKTREE` CLOC 2.10 PASS：total／production／tests code **+53／+38／+15**，total／production Python files +1，unclassified=0；逐语言与完整过滤口径见 `simion-family-guard-cloc-final-02.log`。未启动商业native，完整Repository和最终双安装仍未执行。

OA solver diagnostics已拆分归属：通用 `compare_particle_exports` 并入现有 `analysis.particle_state_comparison`，OA脉冲／benchmark／质量标度、PA-local场报告及组合CLI迁至 `workflows.oa_tof_design.solver_diagnostics`。SIMION PowerShell、Candidate/radial冻结source IDs、测试与当前文档同步，旧 `analysis.solver_diagnostics` 删除且无alias。诊断 **20/20 PASS（13.030s）**、真实冻结子进程／闭包 **2/2 PASS（13.674s）**、radial实际CLI／worker／分析 **3/3 PASS（11.356s，0 skip）**，日志前缀 `oa-solver-diagnostics-*`。PowerShell AST、Ruff／diff PASS；完整科学边界套件其余15项通过，既有单一测试内诊断由16条降至14条，未新增本主题错误。
`9ade36ec→WORKTREE` CLOC 2.10 PASS：total／production／tests code **+5／+5／0**，files不变，unclassified=0；逐语言和过滤口径见 `oa-solver-diagnostics-cloc.log`。未启动商业native或完整门禁。

PA handoff results reader已改为由workflow／backend调用方显式注入 `verify_record` 与 `validate_run_id`，消除results→execution反向依赖；无默认回退。PA行为 **8/8 PASS（165.141s，0 skip）**，日志 `pa-producer-handoffs-injection.log`；完整科学边界其余15项通过，单一既有失败中的诊断由14条降至10条。Ruff、PowerShell AST／diff PASS。`00e71e61→WORKTREE` CLOC 2.10 total／production／tests code **+5／+1／+4**，files不变，unclassified=0，见 `pa-producer-handoffs-injection-cloc.log`。未启动商业native。

通用 `shape_bounds` 及其数值／convex-hull辅助函数已从Ion Processor私有 `convex_geometry` 迁至组件基础设施 `shape_query`；凸平面、截面和包含谓词仍归组件。Assembly不再导入具体provider，COMSOL／SIMION／CAD／workflow实际消费者均直连新owner，无旧函数alias。几何核心 **38/38 PASS（9.151s）**、COMSOL／SIMION装配与注册 **17/17 PASS（142.025s）**，日志 `shape-bounds-owner.log`、`shape-bounds-consumers.log`。边界检查曾经过宽豁免infrastructure，已由registry/catalog负例捕获并收窄为仅 `shape_query`；最终套件其余15项PASS，仅剩既有单一失败中的8条其他模块诊断。Ruff／diff PASS。
`b5eb0f51→WORKTREE` CLOC 2.10 PASS：total／production／tests code **+7／+5／+2**，files不变，unclassified=0，逐语言与过滤口径见 `shape-bounds-cloc.log`。未启动商业native。

MR原生读取与CLI已退出analysis：`read_scientific_events` 归 `backends.simion.mr_observations`，`main()` 归 `backends.simion.mr_event_analysis`；事件schema校验、统计、碰撞与轨迹比较仍归analysis。`analyze_log`／结构化轨迹比较显式消费调用方注入的 `event_reader`，缺reader负例保留；生产workflow、backend消费者、测试及现行命令同步，无转发。两轮 **75/75 PASS（18.939s／16.648s，0 skip）**，覆盖真实日志字节、CSV类型、合并、缺件／篡改与CLI，日志 `mr-native-reader-owner*.log`。科学边界其余15项PASS，既有单一失败中的诊断降至6条；Ruff／diff PASS。
`79bdc128→WORKTREE` CLOC 2.10 PASS：total／production／tests code **+24／+16／+8**，total／production files +2，unclassified=0；逐语言和过滤口径见 `mr-native-reader-cloc.log`。未启动商业native或完整门禁。

OA单反射文件／运行时分析和COMSOL请求适配器已分别迁至 `workflows.oa_tof_design.single_reflection_analysis`、`comsol_detector_events`；纯数值峰算法、绘图和粒子表reader仍归原analysis/results owner。新workflow可合法消费execution／results，依赖方向不再反转。真实CLI、Candidate子进程与冻结source IDs、recorded-release、truncation、安装探针和当前文档同步；旧模块无转发，安装缺席负例明确保留。
相关60个唯一测试均取得通过证据；原60项中57项首轮PASS，闭包／安装探针修复及3项定向复验闭合，日志 `oa-analysis-workflow-owner.log`、`oa-analysis-workflow-fixes*.log`。完整科学边界 **16/16 PASS（7.826s）**，见 `oa-analysis-workflow-boundaries-final.log`。Ruff／diff／321文档结构PASS。`32570c1e→WORKTREE` CLOC 2.10 total／production／tests code **+5／+5／0**，files不变，unclassified=0，见 `oa-analysis-workflow-cloc.log`。未启动商业native或完整Repository／双安装。

RF专用科学实现已退出公共analysis：`validate_release_construction_gate`、`numerical_qualification`、`followup_analysis` 与固定RF指标／N档合同的 `sampling_analysis` 均归 `components.rf_multipole`；通用 `numerical_observables` 等算法仍归公共层。COMSOL PowerShell冻结路径／模块、campaign消费者、测试与项目文档同步，无旧模块或alias。首轮89项中87项PASS，两个旧引用修复后release／frozen-package／campaign **22/22 PASS（218.338s，0 skip）**，日志 `rf-science-owner*.log`；科学边界 **16/16 PASS**，PowerShell AST、Ruff／diff PASS。
`4edd211a→WORKTREE` CLOC 2.10 PASS：total／production／tests code及files均 **0净变化**，unclassified=0；逐语言与过滤口径见 `rf-science-owner-cloc.log`。未启动商业native或完整门禁。

OA确定性粒子源已拆分：通用 .NET Random、采样、ION11 CRLF序列化及独占写入仍归 `particle_release.dotnet_gaussian_box_ion11`；OA验证合同、默认科学参数和CLI迁至 `workflows.oa_tof_design.particle_source`。写入函数显式接收validator，缺validator在创建文件前拒绝；workflow、Candidate、PowerShell及冻结闭包同步，无旧验证／CLI转发。已知SHA、随机draw顺序和源字节不变。
源／政策 **10/10 PASS（0.297s）**，Store消费者 **8/8 PASS（237.073s）**，Candidate静态源／闭包 **2/2 PASS（20.509s）**；科学边界 **16/16 PASS**。旧PowerShell终态调用已改用当前manifest/publication API，原失败状态和输入哈希断言不变。日志前缀 `oa-particle-source-*`；PowerShell AST、Ruff／diff PASS。`feedfa14→WORKTREE` CLOC 2.10 total／production／tests code **-24／-4／-20**，total／production files +1，unclassified=0，见 `oa-particle-source-cloc.log`。未启动商业native。

OA聚焦的上层候选编排已退出SIMION backend：`component_focus_fast_adjust_action.ps1` 与 `component_focus_field_contrast_action.ps1` 迁至安装包 `workflows/resources/`；`oa_focus_component`经 `importlib.resources.files("msplatform.workflows")` 选择实际资源，组件合同及测试同步。直接处理原生flight的脚本仍归backend；候选循环、选择、参数和失败行为不变。聚焦／注册组合 **27/27 PASS（7.276s，0 skip）**，科学边界 **16/16 PASS**；PowerShell AST、Ruff／diff PASS，日志 `oa-focus-action-owner-02.log`。
`afde6cb4→WORKTREE` CLOC 2.10 PASS：total code 0、production -1、tests +1，total files不变，unclassified=0；逐语言和过滤口径见 `oa-focus-action-cloc.log`。未启动商业native或完整门禁。

MR历史prepared-run的聚合完成读取已退出运行时Git依赖：`_legacy_prepared_success` 仅接受当前字节经原manifest `verify_record` 核验、且SHA等于已审阅固定版本 `A2730BC1…3254` 的历史owner；`build_joint_whole_unit_plan`及CLI删除 `trusted_repo_root`，不再调用 `git show`。未知、篡改、缺聚合终态仍保守规划重算，不把缺历史证据当成功。完整续跑模块 **28/28 PASS（9.853s，0 skip）**，含真实快照、未知版本、失败父及禁止Git调用断言；首轮夹具只替换快照owner SHA的失败已修正为同时绑定当前模块并复验。日志 `mr-history-owner-02.log`；科学边界 **16/16 PASS**，Ruff／diff PASS。
`fabc6181→WORKTREE` CLOC 2.10 PASS：total／production／tests code **-25／-9／-16**，files不变，unclassified=0，见 `mr-history-owner-cloc.log`。未启动商业native或完整门禁。

`3b06ec25` 的双发行离仓验收首轮因未显式提供Lua而在预检拒绝；显式选择 `C:/Program Files/SIMION-2020/lua.exe` 后完成真实wheel、sdist及sdist重建wheel，随后MR公共provider夹具在OA整文件SHA断言停止（410.675s）。对照证实 `fabc6181` 仅把两个focus action路径从backend改到workflow，所选 `closed_two_zone_compact_mr_axial_r3_gap1_4mm` 几何及物理字段未变；探针现将来源SHA更新为实际 `895a07007308ee104e60be0175e4d5a7d900519c8adb1e8cac3ec03662baa2bd`，不改生产或几何。隔离树实际fixture调用PASS，Ruff／diff PASS；`3b06ec25→WORKTREE` CLOC 2.10各语言files/blank/comment/code均零净变化，unclassified=0，见 `installed-probe-hash-cloc.log`。失败日志保留为 `installed-dual-3b06ec25.log`／`installed-dual-3b06ec25-r2.log`；双臂尚未因此判PASS。

RF布局模板的安装资源位置与只读历史证据位置已分离：`resolve_simion_layout_template`、CLI和PowerShell适配器显式接收 `historical_workspace_root`，checkpoint workflow把它作为独立请求字段运输；不再由源码根推断迁移清单所在工作区。所选registry、归档manifest、IOB/CON/PA0哈希、原生参数和父产物保护不变，无旧路径回退。模板／Store定向 **11项PASS／1个原生opt-in skip（59.113s）**，五份PowerShell AST、Ruff／diff PASS，日志 `rf-layout-explicit-targeted.log`。隔离worktree真实SIMION N1在修复前因错误指向 `.worktrees/artifacts` 失败，原日志 `native-rf-store-430d59bf.log`；显式指定主工作区只读历史证据后 **1/1 PASS（52.928s）**，证据 `native-rf-layout-explicit-worktree/20261201_051320_3235b1d5`，日志 `native-rf-layout-explicit-worktree.log`。这是机制小例，不授科学精度或收集率资格；最终候选的完整门禁与双安装另行执行。`430d59bf→WORKTREE` CLOC 2.10 PASS：total／production／tests code **+22／+14／+8**，blank +1／0／+1，files不变，unclassified=0；逐语言与过滤口径见 `rf-layout-explicit-cloc.log`。

`430d59bf` 双发行首臂在OA–MR回执负例中因旧flight路径推断失败（856.326s）；实际正向回执和此前各安装段已通过。探针现从冻结 `workflow_receipt_path` 显式定位flight manifest／analysis，并分别盘点原fixture和搬迁后的Store；只排除Store的 `control/` 锁与 `catalog.sqlite*` 运行状态，科学资产、原始输入和输出仍逐文件核对。真实普通安装consumer中的正向、重复、三类篡改、缺模块和禁读PA载荷段已输出 `INSTALLED_OA_MR_RUNTIME_RECEIPT=PASS`，日志 `oa-receipt-targeted-fd87.log`。生产未改，Ruff／diff PASS；`fd87c3a2→WORKTREE` CLOC 2.10 total／tests code +1，production不变，unclassified=0，见 `oa-receipt-fixture-cloc.log`。完整双臂仍需在新候选重跑。

`d2f879ca` 双发行首臂已通过OA–MR回执、冻结executor、RF convergence和IP continuation等后续段，但整段探针在RF owner changed负例之后触及900秒外层上限（总测试1392.030s）；没有残留探针进程。既有同覆盖历史单臂约631s，本轮同时运行Repository与真实SIMION求场。为保留后续MR／恢复负例，外层探针预算改为1800秒；各阶段120秒限制、逐段计时和科学断言均不变，不宣称这是性能优化或门禁提速。Ruff／diff PASS；`d2f879ca→WORKTREE` CLOC 2.10所有用途／语言净变化为零，unclassified=0，见 `installed-probe-budget-cloc.log`。双臂尚无PASS终态。

RF原生见证采样已改为在真实杆件／环壳的所有合法离散候选中选择径向与轴向最小余量最大的节点，不再接受第一个边缘节点。`d2f879ca` 的RF recorded-birth→OA→TOF普通安装小例实际完成geometry/model及多个PA Refine后，在字段组合检查因8个分段杆见证点缺少相邻完整金属单元而失败关闭，未进入Fly；writers_stopped=true。只读重开已生成IOB证实源整数节点为金属、但 `find_at` 不认可该边缘点，杆件内部点则为 `electrode=true`。修复不改几何、驱动、母群或碰撞规则。真实组件上的原失败见证由旧 `[71,35,50]` 改为新 `[74,35,50]`，实际组件反例另通过；相关native-plan／split／RF–OA组合 **22/22 PASS（8.268s）**，Ruff／diff PASS。日志前缀 `rf-centered-witness-*`，原失败与只读诊断保留。`bda7b45b→WORKTREE` CLOC 2.10 total／production／tests code **+7／+6／+1**，files不变，unclassified=0，见 `rf-centered-witness-cloc.log`。完整链仍待新普通安装候选复验，不授科学精度或收集率资格。

有限COMSOL运行时闭包已删除失效的 `analysis/native_completion.py` 引用，只保留实际 `backends/simion/native_completion.py` owner。真实 `Copy-FiniteComsolRuntime`＋冻结导入检查PASS，1343文件／78.348s，证据 `finite-runtime-timing.log`；PowerShell AST／diff PASS。原测试的两项120秒超时仍保留，待低争用复验，不借本次修复宣称整组通过。`17d27e9a→WORKTREE` CLOC 2.10全部净变化为零，unclassified=0，见 `finite-native-completion-cloc.log`。

`17d27e9a` 的RF recorded-birth→OA→TOF普通非editable离仓链已实际完成并成功发布：run `1cbf718ae101433296ffc6a72673cf5d`，geometry/model/field/runtime_field/trace_0均为本次新生产，3个原ID均有终态，`time_limit=3`、unknown=3、missing=0，零命中不解释为物理损失或资格。日志 `native-rf-recorded-17d27e9a-run.log`，实际命令绑定该SHA；后续代码变化仍需同SHA复验。

Candidate与checkpoint测试现用 `patch.dict` 把继承host-state/token限定到各自显式ExecutionContext，生产对错误来源的拒绝不变。在存在不相关父token／state的反例下，Candidate bootstrap与checkpoint发布中断恢复各1/1 PASS；日志 `candidate-host-isolation.log`、`checkpoint-host-isolation-r2.log`，原host mismatch失败保留。Ruff／diff PASS；`bc986d50→WORKTREE` CLOC 2.10 total／tests code +10、production不变，unclassified=0，见 `host-isolation-cloc.log`。完整门禁仍待执行。

`dafb4091` 双发行已完整PASS（1 test／1769.426s），直接wheel与sdist重建wheel的真实离仓探针及旧入口负例均完成；发行摘要见 `installed-dual-dafb4091/acceptance.json`。同SHA远端Changed run 46536522719 保留为FAIL（349项分片6 FAIL/13 ERROR及248项分片4 ERROR），本地Repository也暴露同一OA静态前置失败；上述双发行不抵消这些红项。当前SHA的Repository继续只作诊断，不拼入后续代码的验收。

其余OA Store／radial测试已按同一方式隔离父租约：主线 `0a5cccba` 五个模块在显式不相关父token/state下69/69 PASS（934.011s），生产host mismatch拒绝不变，日志在 `artifacts/agent214-host-isolation-20261201/`。`f939af71` 只用 `render_campaign_authorities` 更新活动v2的peak_metrics实际43790 bytes及SHA，22项PASS（19.530s）；`f183cff0` 补齐真实owner夹具的sync模块与inert几何边界，正例和选择失败传播PASS（18.111s）。各主题Ruff／diff及CLOC 2.10 PASS，未运行商业native。

主线 `2f1dc5ce` 将公共恢复guard的SIMION索引文件名、路径与schema解析移到显式注入的backend v1 reader，保留先持权后解析、缺件/篡改/未知版本拒绝和原输入闭包；公共execution不反向依赖backend。直接13项、真实消费者3项和边界2项均PASS，日志在 `artifacts/agent214-tracing-history-isolation-20261201/`；CLOC total／production／tests code +66／+19／+47，unclassified=0。当前 `tracking_units.json` 仍是既有持久合同，下一主题按用户清单迁移新写入并隔离精确旧记录读取，不把本提交当作该主题完成。

`297f9ac8` 已将三个RF SIMION worker的历史证据根改为显式 `HistoricalWorkspaceRoot`，公共Store transport缺参时在创建受管运行前拒绝；模板解析不再从安装位置反推。完整lifecycle 9/9 PASS（29.281s）、三份PowerShell AST及Ruff/diff PASS；CLOC 2.10 total／production／tests code +42／+8／+34，unclassified=0，见 `rf-explicit-history-root-*`。补充普通非editable离仓接缝探针在带空格且互不相同的安装根、当前目录和历史根下，确认三个实际安装脚本的参数载荷、显式根中的IOB/CON/PA0解析，以及缺参／缺失根拒绝；无native solver调用，证据 `rf history 297f/installed-probe.log`。该探针使用owner边界替身，不冒充三个科学流程已成功执行或最终双发行。

主线 `4467a2ee` 将OA–MR、IP native/GUI、MR Study、paired pulse及RF checkpoint恢复统一接入 `recover_store_stage`：在写入前核Store登记、内部终态workflow身份、真实父子绑定和发布required assets，拒绝跨workflow、错父run和活跃绑定；合法无manifest failed仅按控制记录幂等读取。配对脉冲及RF checkpoint私有分支删除，其他现有消费者不复制实现。定向组分别15、6、26（1个既有native opt-in skip）、8、12及边界16项均PASS，见 `store-recovery-attribution-20261201/`；CLOC total／production／tests code +169／+66／+103，unclassified=0。未运行商业native或最终门禁。

`dafb4091` 完整Repository实际FAIL，8242.130s，九个失败阶段；原始348453行summary及日志 `repository-dafb4091-*` 保留。后续独立夹具修复主线 `2cc02c86d` 同步guard mock参数、IP Case.geometry和当前粒子数文档期望，五模块27/27 PASS（10.050s），生产不变。当前代码另复验OA Candidate分析重复用与MR candidate嵌套恢复各1项PASS；这些不消除旧SHA的FAIL，也不代替最终同SHA Repository。

tracing核心 `e07c62902`、Lua/双锥 `048197f0`、选测 `35a33d973`、安装 `af12638ee` 及跨组消费者 `32cd7bebb` 已完成同链整合：新运行只写v2 `logs/tracing_units.json`／`simion_tracing_units`，旧v1只在SIMION后端精确读取；公共执行层不反向识别私有schema。相关48项、科学发布34项、recovery6项和剩余消费者61项的原失败均经原用例或定向复验关闭；双锥／独立组整合后65/65 PASS（173.841s）。原失败日志和中断不删除，完整门禁另跑。

整合复验另发现Windows控制记录 `is_file()` 后遇原子替换锁的真实竞争。当前修复把host/worker读取统一到公共有界100次／20ms瞬态 `PermissionError` 重读，持久失败仍抛出，nonce、binding和完成校验不变。最小正反例、原RF来源guard和四单元partial replay共3/3 PASS（351.880s），Ruff／diff及CLOC2.10 PASS，见 `native-control-read-lock-*`。没有以重跑代替生产修复，也没有启动商业native。

MR旧 `--current-preparation` 分支、`build_joint_whole_unit_plan` 及三个专属helper和旧准备聚合guard已删除；旧参数由argparse拒绝且不生成新计划。`--current-run-config`、 `_recover_initial_observation_plan`、 `_bound_parent_input` 和 `continuation_protection_projection` 因真实当前消费者保留，冻结记录不改。MR／OA静态21项及真实OA–MR current-run-config恢复1项PASS；普通wheel仓库外旧参数拒绝、包内旧函数缺席。OA诊断改为 `OA-TOF test partition contains…`，选择范围不变。证据在 `retire-mr-current-preparation-20261201/`，主题CLOC total code -729、production -224、tests -505，unclassified=0。

整合诊断另将RF–IP／OA–MR workbench、双锥numerics及native binary错误文本改为当前tracing/traced名称；原IP–MR／joint几何／粒子数据负例保持。初次组合有两个旧RF–IP文案期望FAIL，修正后geometry定向PASS；原组合其余28项及MR退役／OA恢复均已通过。`83edb842` 双发行第二臂在并行Repository＋真实SIMION下触及1800s外层上限，保留FAIL，不在高争用下继续加timeout；最终双臂须低争用重跑。

`90d6d5e8→765bc2d0` 规范CLOC 2.10 PASS：total code 618524→593548（-24976）、production 303823→292405（-11418）、tests 314701→301143（-13558），unclassified=0；逐语言files/blank/comment/code及完整过滤口径在 `cloc-final-765bc2d0.log`。早先一次性预检误从仓库cwd生成的 `installed_initial_state.csv`、`machine.json`、`stages.json` 共987 B已按精确归属删除，不影响科研资产；原 `.worktrees/`、`artifacts/` 保持未跟踪。当前完整Repository、整改后最终双安装／native及CA逐项交付仍未完成。

`c5918efbd` 已把双锥 `track_fields`／`track_transport` 分别收口为 `trace_from_saved_fields`／`trace_transport`，同步生产分派、测试、安装探针与现行文档；没有旧导入或转发别名，trajectory阶段、已解场复用和SDS校验不变。其余现行SIMION诊断与使用说明同步为tracing/traced，精确v1 `tracking_units` 只读历史边界保留。定向合同、managed-stage、source-guard、IP–MR／OA–MR、CLI、Changed PlanOnly、普通wheel探针和文档检查均PASS；未以此代替完整Repository、双发行或商业native。

四单元恢复的原 `a6badf46` 失败为 `complete=[False,False,True,False]`。保留现场的四轮复验中前三轮PASS，第四轮首个失败波次的 `unit_0001` 实际启动、自然退出0且索引完成，却在后续fresh波次遇到 `worker.json` 存在检查后的短暂缺件；最终durable receipt证明四个fresh子进程均退出0。该第四轮不是原断言的复现，不能据此宣称原根因已定位。当前控制记录读取把 `FileNotFoundError` 与 `PermissionError` 同纳入既有100次／20ms有界重读，两个PowerShell owner改用同目录 `[IO.File]::Move(...,true)` 覆盖发布；持久缺件／锁仍失败，nonce、binding、写入者保护与完成校验不变。失败夹具另以 `unit_0001` 完成信号释放 `unit_0002` 的故意失败，去除两个5秒计时器的先后竞态，生产调度、失败序号、100条终态、6次补跑及零重放断言不变。修复后快速正反例、PS AST、Ruff／diff及完整四单元1/1 PASS（292.298s），日志 `four-unit-recovery-c591-fix-1.log`。`b18ca9279` 上继续三轮均PASS（301.081／295.818／304.188s），即修复后累计4/4；每轮保持 `[True,False,True,False]`、100条终态、6次补跑、全复用0调用，日志 `four-unit-recovery-b18ca9279-{2,3,4}.log`。原失败根因仍不追认，最终同SHA Repository另验。`c5918efbd→WORKTREE` CLOC 2.10 PASS：total／production／tests code +10／+3／+7，files不变，unclassified=0；完整口径见 `native-control-gap-fix-cloc.log`。

完整native控制合同首轮30项通过、1项旧 `test_field_member_passes_precise_sources_to_process_owner` ERROR：该夹具仍传已退役 `cache_root/capacity_session`，在实际Store scope检查前失败，未测到原process owner目标。现行 `test_fine_member_uses_protected_same_parent_asset` 已补精确request、raw、三份Lua资源及私有父payload进入 `immutable_input_records` 的断言，64.844s PASS；旧无Store夹具删除，不恢复旧生产者参数。复验控制合同30/30 PASS（377.549s，0 skip），日志 `native-control-post-fixture-contracts.log`；首轮失败保留。`b18ca9279→WORKTREE` CLOC 2.10 PASS：total／tests code -21，production不变，files不变，unclassified=0；见 `field-worker-stale-fixture-cloc.log`。这只是测试归属收口，不代替最终候选门禁。

`83edb842` 完整Repository已自然结束，11420.438s／FAIL，12个阶段非零；它只作诊断，不能拼入后续候选。Agent 1只读分类与主Agent补查后，OA–MR测试改认当前 `recover_store_stage` 的stage／父发布双调用；RF campaign新增并转发显式 `-HistoricalWorkspaceRoot`，接口入口、预求解失败、预算helper与参数探针同步提供该根，不从安装位置回退。RF四个原失败用例PASS；OA与freezer／MR workpoint／外部provider等五个旧超时项合计6/6 PASS（159.085s），30／40／60秒时限均未修改，日志 `repository-residual-static-fixes.log`、`repository-residual-timeout-recheck.log`。

GUI finalize是合法 `expected_operation_ids=[]` 阶段，公共恢复此前把其无原生binding误作归属不可证。现仅在终态请求／完成记录同时证明零operations、零releases、run／Store身份一致时接受无binding，活跃binding和跨workflow仍拒绝；父发布结合其required native-stage记录核归属，不按目录猜父子。公共API／OA–MR正负例、三个RF用例均PASS；GUI首次定向调用漏传共享host-state而在准备阶段ERROR，原命令不记通过，补齐既定账本后原用例20.036s PASS。日志 `repository-residual-zero-op-recovery.log`、`gui-zero-op-recovery-r2.log`。Ruff、PS AST、diff与文档结构PASS；`6c039c46a→WORKTREE` CLOC 2.10 total／production／tests code +30／+28／+2，files不变，unclassified=0，见 `repository-residual-fixes-cloc.log`。未启动商业native；完整同SHA门禁与双发行仍待执行。

远端 `04503ac72` run 46609444884 是按本提交11路径的Changed选测，**不是** `-FullScope`；其首错为catalog仍选择不存在的 `tests/contracts/test_execution_accounting_hold.py`，后续分片BLOCKED。现删除该模块及旧计时项，现行Store覆盖仍由实际 `test_store_accounting_boundaries.py` 承担。`owner.py` 的冻结PlanPath预演选择该现行模块且无旧名；首轮完整选测组108项共18个FAIL，其中两项是误把Store模块加入 `inputs.py` 专属集合，改为只删除旧项后原2/2 PASS（5.093s）；其余16项均为Windows `0xC0000142` 进程初始化失败、没有功能断言输出，该轮另触及600s外层上限。原日志 `changed-accounting-selection-tests.log` 保留，低争用完整复跑使用900s外层预算且不修改任何测试内部时限；复跑108/108 PASS（494.345s），见 `changed-accounting-selection-tests-r2.log`。旧候选8路Repository在2006.740s时经用户确认停止，根进程退出、公共账本records为空；它不是PASS或FAIL终态，只保留诊断。`04503ac72→WORKTREE` CLOC 2.10 total／production code -2，tests不变，files不变，unclassified=0，见 `changed-accounting-catalog-cloc.log`。最终候选须重跑远端选测、显式FullScope Changed及完整Repository，不能沿用该中断轮。

### C-r2 最终交付与同 SHA 验收（2026-12-01）

最终科学、安装与门禁代码为 `34a316d376244c2530542d3e6ec3040929fc75cb`，普通push后 local／remote任务分支相同。随后的交付提交仅修改本页，不改科学代码、安装资源或机器合同。没有合并／推送master、force或改写历史。证据根为 `C:/Users/Liao/msplatform-artifacts/architecture-c-20261127/`。C0–C6的实际实现、历史失败和定向证据仍见上文，不把早期FAIL改写为PASS。

| 阶段 | 最终事实与证据 |
|---|---|
| C0 | 真实OFF／ON五点V／三分量E残差保留；未启动失败、remaining、有效深路径observer均有原用例证据。用户决定只报残差不新增阈值，不授整场精度资格。 |
| C1 | 气体物性／身份归一到 `physics/data` 与公共contracts；N₂直径0.364nm及电子质量修正是显式科学输入变化，非纯改名。particle_release覆盖正离子／负离子／电子的signed charge、小质量、冷读与参考数值。 |
| C2 | Component／Assembly、Recipe、particle_release、tracing、results／analysis按真实消费者接管，准备和局部研究不豁免；跨组件连续链不重新释放粒子。 |
| C3 | 新生产由ArtifactStore／受管stage唯一登记、发布、恢复与回收；旧容量writer、私有终态、第二GC及临时桥退出。 |
| C4 | 旧执行体、公开CLI／API、profile、注册项、脚本、别名和无消费者死体按主题实际删除；版本化历史读取与第三方固定名不接回执行。 |
| C5 | catalog按真实owner／消费者选测；失效 `test_execution_accounting_hold` 路由删除，完整选测组108/108 PASS。8路是本机实际执行配置，不宣称15分钟目标达成。 |
| C6 | 当前架构、命令、目录、术语与历史例外由现有权威页承担；最终文档结构检查PASS。 |
| C7 | 本表、CA01–CA19、同SHA门禁、CLOC、成本、skip、复现和同步证据如下；没有启动M06–M08或MS／MS。 |

#### CA01–CA19 退出对账

| 编号 | 结果 | 可核验事实／边界 |
|---|---|---|
| CA01 | PASS（按用户修订） | 真实10组有限点V／E残差见 `c0-field-validation/`；只报测量，不设新阈值或整场精度资格。 |
| CA02 | PASS | 未启动失败保留原异常并幂等收尾；活worker／缺证明不放权，见C0-02定向与最终Repository。 |
| CA03 | PASS | remaining随真实增长更新，不双计共享载荷；物理准入、安全保护与失败释放保持，见C0-03及Store回归。 |
| CA04 | PASS | 当前process-owner边界observer实际命中，深路径／alias／来源与completion断言保留；旧FAIL未抹除。 |
| CA05 | PASS | 气体冲突裁决、唯一GasEnvironment、来源／版本／缓存身份及数值变化已记录；历史字节不改。 |
| CA06 | PASS | MR／IP／双锥及生产schema／目录／接口采用现行职责名；无已否决的活动别名或空variant。 |
| CA07 | PASS | 能力归并表的真实消费者已切换到Component／Assembly／公共workflow；无新入口转调旧producer／总控。 |
| CA08 | PASS | 新执行不跨组件重释；原particle_id、birth、仪器时钟与完整母群保留。合法batch、观测、checkpoint和历史reader保留。 |
| CA09 | PASS（声明范围） | 规范初终态／事件／轨迹可冷读；真实RF recorded-birth→OA→TOF N3成功，3条time_limit、unknown=3、missing=0；未知不填成损失或零到达。 |
| CA10 | PASS | 一对象一owner；写进程／claim／binding／publication／GC归属闭合，活跃writer与篡改继续拒绝。 |
| CA11 | PASS | 活动Candidate／Formal总等级退出；普通候选研究保留，历史等级记录只读，合法验证／发布／恢复按实际职责表达。 |
| CA12 | PASS | 被替代的生产入口、脚本、配置路由、生成资源、别名和专属夹具已删除；必要能力由现行实现承接。 |
| CA13 | PASS | 同SHA完整Repository、远端Changed和显式FullScope Changed均实际执行；选测、次数、耗时和skip如下，无拼接不同SHA绿灯。 |
| CA14 | PASS | 普通非editable直接wheel及sdist重建wheel在仓库外完成实际参考／能力探针和旧入口拒绝；没有editable或PYTHONPATH回退。 |
| CA15 | PASS | README／架构／目录／API／配置／导航由当前职责统一；历史／迁移说明与冻结记录保持可追溯，文档无第二进度owner。 |
| CA16 | PASS | 规范CLOC 2.10完整输出见 `cloc-final-34a316d37.log`，含各语言／用途、基线／结果／delta、分类器与过滤口径；unclassified=0。 |
| CA17 | PASS | 最终代码 `34a316d37` local／remote一致；交付文档头单独列明。未跟踪 `.worktrees/`、`artifacts/` 保持原样，未混提。 |
| CA18 | PASS | particle_release系统迁移及三类粒子合同成立；双发行实际探针报告 `ion_positive=1 ion_negative=1 electron=1`、独立E解析和冷读。native碰撞能力不虚报。 |
| CA19 | PASS（下列范围） | 逐链旧职责→新入口→删除项→保留例外如下；实际安装与调用切换证据完整，未以拒绝开关或转发壳代替退役。 |

#### 逐链退役与必要保留

| 旧职责／位置 | 现行唯一承接 | 已删除／退出 | 保留项及理由 |
|---|---|---|---|
| `ion_release`及分散物种／源采样 | `particle_release`、`contracts.species`、规范结果reader | 旧包、动作名、schema／资源生产消费及旧采样入口 | 精确历史receipt／CSV只读decoder；不能调用旧sampler。 |
| 旧物性副本与同种气体冲突参数 | `physics/data`、公共gas／species合同 | 旧reference／重复常量与冲突导出 | 原科学run保持原字节；新输入修正有独立来源和身份。 |
| `single_reflection_flight` recorded源／追踪总包 | Recipe、particle_release、SIMION适配、公共native_tracing | 旧总包、准备／登记／恢复脚本与profile | 冻结源／场证据只读，不能启动旧执行。 |
| composite／跨组件终态导出→重新释放 | Assembly＋公共连续tracing | 旧composite、state_relaunch及新生产重释支路 | 合法数学／观测分段、独立batch和真实checkpoint保留。 |
| FullJoint／prepared_joint及MR `--current-preparation` | Assembly准备、`--current-run-config`、历史分析reader | 旧总控、旧准备重规划、`build_joint_whole_unit_plan`、专属helper／夹具 | 封存prepared记录可只读分析；不生成旧式新计划。 |
| SFI旧组件／门禁／诊断标签 | 现行OA–TOF Component／Assembly和OA–TOF test partition | 旧生产路径、映射、当前标签和旧脚本 | 历史科学ID及防回归记录保留原身份。 |
| OA Candidate／Formal总等级和formal writer | 普通候选设计、具名验证／发布、Store恢复 | 活动总等级、晋升授权、无消费者formal manifest writer／CLI | `formal_*`历史清单只读；不把历史证据重写。 |
| MR condition／candidate／workpoint／固定网格／pulse／CAD独立owner | MR Component、`mr_study_store`、OA–MR／paired Store workflow | 私有package、容量会话、Result writer、终态和恢复转发 | 历史run与固定科学身份不改；真实研究规则仍归MR。 |
| IP standalone functional与GUI prepare／finalize旧owner | `ion_processor.native_functional`／`gui_replay`＋公共Store | 旧独立PowerShell终态、容量／恢复入口和旁路 | 人工GUI与真实原生科学能力边界保留；零操作阶段有严格归属证明。 |
| 双锥 `track_fields`／`track_transport` | `trace_from_saved_fields`／`trace_transport` | 旧导入、公开函数名和双套执行名 | trajectory阶段、已解场复用、SDS校验及SIMION原生命令不变。 |
| RF原生profile、三worker及campaign安装位置反推 | `rf_native_transport`＋Store＋显式 `HistoricalWorkspaceRoot` | checkout／安装目录／cwd推断和旧package writer | 历史证据根显式只读；路径含空格及缺参拒绝均有覆盖。 |
| OA focus／radial／source comparison／parameterized sweep私有终态 | 公共Store恢复与OA现有研究workflow | 私有capacity／resume／manifest状态和重复恢复分支 | 科学算法、参数、分析范围及原父产物不变。 |
| 旧容量台账、owner disposition、maintenance、第二GC | ArtifactStore reserve／claims／pins／retention／collect | 旧writer、backfill mutation、plan／apply、私有compact／GC | 历史台账／receipt只读；合法GC后能继续，旧研究根不被新Store接管。 |
| 现行 `tracking`执行名与 `tracking_units.json` v2新写 | tracing／trace、`logs/tracing_units.json`＋`simion_tracing_units` v2 | 当前执行别名、机器字段、Lua角色、CLI双名和旧选测路径 | 仅SIMION后端精确只读 `tracking_units.json`＋v1；旧中断run由原冻结版本续跑。 |
| `common/`、`projects/`、`integrations/`生产布局及旧测试命名空间 | components／assemblies／src现行职责边界 | 顶层旧容器、旧合同、回退、包装和现行调用 | 历史证据及迁移对照只读；不把 `artifacts/projects` 等持久身份当生产架构。 |
| 失效测试／catalog路径及测试专用旧owner夹具 | 当前测试owner、真实消费者和test-support | 不存在模块、重复路由、无Store producer fixture及旧断言 | 不删有效行为覆盖；失败历史保留，不用改名制造PASS。 |

数值算法 `legacy_sqrt_v1`、第三方固定文件名、SIMION原生 `fly`、COMSOL `finite_track_ended`、普通 `backtracking`／进程跟踪及Git tracking不属于旧执行链，未机械替换。任何历史reader都不能启动旧producer、登记、发布、恢复或GC。

#### 同 SHA 门禁、成本与未执行边界

| 验收 | SHA与结果 | 实际成本／范围 |
|---|---|---|
| 完整Repository | `34a316d37` PASS；51阶段PASS／12 N/A | 外层4904.069s，summary4901.024s；8路；7683测试父项、16426成功outcome、53 skip、0 fail。 |
| 远端Changed（本提交选测） | [run 46617881616](https://github.com/Bibibabibobi96/mass_spectrometry/actions/runs/46617881616) PASS | 精确HEAD公开runner；不冒称FullScope。 |
| 显式Changed `-FullScope` | `34a316d37` PASS；44阶段PASS／11 N/A | 外层6307.230s，summary6304.166s；8路；同一7683父项／16426成功／53 skip、0 fail。 |
| 直接wheel＋sdist重建wheel | `34a316d37` PASS | 638.474s；普通非editable、离仓、`-I`、模块来源、参考DOP853、冷读／复用、物种、旧入口拒绝均通过；日志 `installed-dual-34a316d37.log`。 |
| 真实RF recorded-birth→OA→TOF | `34a316d37` PASS；run `58997fa60e6244869f1913810ddce735` | 2422.579s；geometry／model／field／runtime_field／trace_0均 `reused=false`，succeeded／ready；N3终态完整、time_limit=3、unknown=3、missing=0；日志 `native-rf-recorded-34a316d37-run.log`。 |
| CLOC 2.10 | `90d6d5e8→34a316d37` PASS | total code -24926、production -12149、tests -12777；files +105／+31／+74，unclassified=0；完整表见下及原日志。 |

53个skip按原因为：35项外部／封存历史证据未安装，16项原生opt-in／工具／授权未选择，1项官方CLOC Perl源不可用，1项portable Lua不可用。它们不是隐藏失败，也不把原生／GUI／CAD／商业许可证资格授予未执行范围。真实native小例不证明收集率、聚焦、传输优化、全场精度、网格收敛或跨后端等价；这些留待后续研究，不阻塞本次架构验收。

#### 复现入口

在干净 `34a316d37` checkout运行；`PythonExe`指向仓库锁定的Python 3.11环境。日志路径可换为新的空证据目录，不覆盖本轮原件。

```powershell
pwsh -NoProfile -File ./tools/repository/verify.ps1 -Scope Changed -FullScope -PythonExe <locked-python> -MaxConcurrency 8 -SummaryPath <changed-summary.json>
pwsh -NoProfile -File ./tools/repository/verify.ps1 -Scope Repository -PythonExe <locked-python> -MaxConcurrency 8 -SummaryPath <repository-summary.json>
<locked-python> -B -m unittest tests.contracts.test_installed_scientific_core.InstalledScientificCoreTests.verify_reference_delivery -v
```

双发行需要显式 `SIMION_LUA_EXE`、公共host-state路径并清除继承租约；实际命令和环境保留在外部日志。真实native本次实际公开调用为：

```powershell
$root = 'C:/Users/Liao/msplatform-artifacts/architecture-c-20261127'
$python = "$root/native-rf-recorded-34a316d37-env/Scripts/python.exe"
& $python -I -B -m msplatform run "$root/native-rf-recorded-3b06ec25-author/rf_split_oatof_native_small_v1.toml" `
  --artifact-root "$root/native-rf-recorded-34a316d37-store" `
  --source-revision 34a316d376244c2530542d3e6ec3040929fc75cb `
  --reserve-bytes 17179869184 `
  --execution-environment "$root/native-rf-recorded-34a316d37-environment.json" `
  --profile small_native --workspace "$root/native-rf-recorded-34a316d37-workspace"
```

完整主题提交序列由 `git log --reverse 90d6d5e8b67e5b0bfe3e823b0130c30c266eea2b..34a316d376244c2530542d3e6ec3040929fc75cb` 产生；最终几环为 `1956b778f`（旧MR规划退役）、`c5918efbd`（tracing术语收口）、`b18ca9279`（控制记录竞态）、`6c039c46a`（旧field夹具退出）、`04503ac72`（恢复／RF残项）、`34a316d37`（失效选测目录）。不得把中途FAIL、超时或中断提交单独当最终验收。

#### CLOC 2.10 全口径摘要

每格为 baseline→result（delta）；原日志还含分类器／语言定义SHA、输入快照SHA和完整过滤口径。

**total**

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 291→310 (+19) | 0→0 (+0) | 0→0 (+0) | 130154→134227 (+4073) |
| Lua | 120→121 (+1) | 416→415 (-1) | 830→834 (+4) | 13273→13408 (+135) |
| MATLAB | 188→185 (-3) | 1068→1052 (-16) | 2067→2055 (-12) | 20023→19581 (-442) |
| PowerShell | 150→130 (-20) | 1101→939 (-162) | 1195→1019 (-176) | 46242→37335 (-8907) |
| Python | 1499→1607 (+108) | 33773→32663 (-1110) | 43096→37895 (-5201) | 407829→388033 (-19796) |
| SIMION GEM | 10→10 (+0) | 26→26 (+0) | 51→51 (+0) | 214→214 (+0) |
| TOML | 9→9 (+0) | 46→50 (+4) | 2→2 (+0) | 283→294 (+11) |
| YAML | 2→2 (+0) | 8→8 (+0) | 20→20 (+0) | 506→506 (+0) |
| SUM | 2269→2374 (+105) | 36438→35153 (-1285) | 47261→41876 (-5385) | 618524→593598 (-24926) |

**production**

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 267→276 (+9) | 0→0 (+0) | 0→0 (+0) | 45539→44868 (-671) |
| Lua | 100→101 (+1) | 336→335 (-1) | 705→709 (+4) | 11195→11330 (+135) |
| MATLAB | 120→117 (-3) | 528→514 (-14) | 1476→1464 (-12) | 12486→12073 (-413) |
| PowerShell | 138→119 (-19) | 1038→898 (-140) | 1149→985 (-164) | 44131→35966 (-8165) |
| Python | 714→757 (+43) | 17261→17132 (-129) | 11935→11432 (-503) | 189469→186423 (-3046) |
| SIMION GEM | 10→10 (+0) | 26→26 (+0) | 51→51 (+0) | 214→214 (+0) |
| TOML | 9→9 (+0) | 46→50 (+4) | 2→2 (+0) | 283→294 (+11) |
| YAML | 2→2 (+0) | 8→8 (+0) | 20→20 (+0) | 506→506 (+0) |
| SUM | 1360→1391 (+31) | 19243→18963 (-280) | 15338→14663 (-675) | 303823→291674 (-12149) |

**tests**

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 24→34 (+10) | 0→0 (+0) | 0→0 (+0) | 84615→89359 (+4744) |
| Lua | 20→20 (+0) | 80→80 (+0) | 125→125 (+0) | 2078→2078 (+0) |
| MATLAB | 68→68 (+0) | 540→538 (-2) | 591→591 (+0) | 7537→7508 (-29) |
| PowerShell | 12→11 (-1) | 63→41 (-22) | 46→34 (-12) | 2111→1369 (-742) |
| Python | 785→850 (+65) | 16512→15531 (-981) | 31161→26463 (-4698) | 218360→201610 (-16750) |
| SUM | 909→983 (+74) | 17195→16190 (-1005) | 31923→27213 (-4710) | 314701→301924 (-12777) |

unclassified三表均为0。完整生产／测试分类规则、过滤目录和function明细不被本摘要替代。

### C3 OA Candidate/radial Store 接管（主线整合候选）

Agent 16 的 `319d9714`／主线 `400eddf5` 删除 `candidate_run_lifecycle.py` 私有 package、provisional manifest/checkpoint 和手工终态，Candidate/radial 由 `standalone_native_store`＋`run_managed_stage` 唯一管理，科学阶段经真实 `session.run_process` 登记；恢复改为精确 Store run/stage/context，父结果只读，科学 stage、seed、campaign、时钟与失败分类保持。`972232c1`／`af2e27fd` 又将 manifest-policy 改为真实 Store failed fixture，更新 installed-path，并让 campaign executor 实际获得 ArtifactStore／ExecutionContext；旧 `candidate_run_lifecycle` 与 `_invoke_workflow_owner` 引用清零。

主线 Candidate 82/82 PASS（2255.047s），radial＋因果66/66 PASS（1274.320s），manifest/campaign/install20/20 PASS（17.822s），共168个唯一直接用例、0 skip。覆盖成功／失败／中断、whole-unit replay、failed-parent、缺件／篡改、重复 run、stage／父发布恢复及父字节不变；日志 `oa-candidate-main-400eddf5.log`、`oa-radial-causal-main-400eddf5.log`、`oa-residual-consumers-main-af2e27fd.log`。CLOC 2.10：首段 `6bd1b6de→400eddf5` total／production／tests code -32／+96／-128，残余段 `d1b938c5→af2e27fd` +61／+8／+53，unclassified=0；见 `oa-candidate-store-main-cloc.log`、`oa-residual-consumers-main-cloc.log`。OA diagnostics 与 changed-export 旧来源解析仍由 Agent 16 后续处理；未运行商业 native、GUI/CAD、完整门禁或双安装。

### C3 MR Store 纵切整合（候选，剩余 owner 另列）

Agent 18 的 `f89ac74a`／主线 `b39d9c81` 把 condition 的 prism coverage/continuation 变成同一父 Store 内的 nested stages，删除两个独立入口及 native-corridor runtime 的旧容量写入／续租。`1fdc3937`／`7e0a227c` 再把 candidate chain 纳入 condition Store，删除 source-z 独立 owner；候选失败阻止 finalize，原 logical child ID、历史 flight 分析和动态来源 OS guard 保留。Agent 22 的 `0f47e307`／`268af4b7` 将 mirror L0/L1、exact-K、dual-Stripe 与 target chain 接到 `mr_study_store`，科学 PowerShell 仅作 action，旧 target 独立入口删除。`62f9a498`／`74ce328a` 最后移除 downstream 对已删除退休 wrapper 的调用及 ledger rotation，只保留历史收据只读验证；live payload 仍由原 owner 持有，不能借本纵切冒称 workpoint Store 已迁完。

主线 condition/candidate/OA–MR 首轮234项为233 PASS、1个合并期望 FAIL、3个既有显式原生 skip；修正已迁往 Python 父 Store 的 coverage/continuation argv 后期望方法通过。解析／Changed 首轮112项为95 PASS、2 FAIL、1 ERROR、14个既有外部证据 skip；修正真实 field-audit/downstream 消费者集合及已删除 `mr_exit_energy.py` 路由后3个所属方法全PASS。workpoint 完整模块103/103 PASS（494.915s）。日志 `mr-condition-candidate-main-268af4b7.log`、`mr-analytic-store-main-268af4b7.log`、`mr-condition-merge-fix.log`、`mr-route-merge-fixes.log`、`mr-workpoint-readonly-main-74ce328a.log`。CLOC 2.10 `79d9af1c→74ce328a`：total files +1、code +394，production code +135，tests files +1、code +259，unclassified=0；详见 `mr-store-main-74ce328a-cloc.log`。

后续 Agent 22 的 `772dea93`、`036603d5`、`8b74ba90`／主线 `97f9c78f`、`fdae13ec`、`4857efc8` 已退出五份其他独立研究 owner：fixed-grid correction、timestep convergence、pulse schedule、IP/Prism 与 resolved CAD 均由 Store 接管，科学 controller 保留原参数、进程、日志、停止派发／排空及恢复。主线分析研究72/72 PASS（193.743s），IP/Prism＋CAD/STEP 107/107 PASS（174.127s），无 skip；日志 `mr-analysis-studies-main-4857efc8.log`、`mr-ip-cad-main-4857efc8.log`。CLOC 2.10 `400eddf5→4857efc8` total／production／tests code +552／+288／+264，unclassified=0，见 `mr-standalone-studies-main-cloc.log`。商业 SIMION／SolidWorks GUI 未运行。

后续 Agent 18 的 `adaa98b0`／主线 `5f977ddc` 已退出 workpoint 自有 New-RunPackage、capacity/finalizer 和 terminal writers，condition 以显式冻结 handoff 创建 nested workpoint stage，candidate TE1 重闭合复用同一交接。OA–MR 序列请求在父 Python Store context 内直接 `run_oa_mr`，独立 OA–MR 仍创建自己的正常 parent，无跨进程附加或嵌套 standalone parent。主线 workpoint＋candidate172项为171 PASS、1个既有 skip（680.040s），condition/prism/OA–MR 91/91 PASS（739.954s）；日志 `mr-workpoint-store-main-5f977ddc.log`、`mr-condition-oamr-main-5f977ddc.log`。CLOC 2.10 `d9e9c589→5f977ddc` total／production／tests code +204／+125／+79，unclassified=0，见 `mr-workpoint-store-main-cloc.log`。

仍未关闭：COMSOL/SIMION field providers、fixed-grid、screening/source publication，以及 PA-cache 的 qualification/response-bank 和残余 writer；对应 Agent 18／24 正在后续提交中处理。上述各段无完整门禁或双安装，不把既有证据／原生 skip 写成执行通过。

### C3 PA cache 与 coarse-raw Store 纵切（候选）

Agent 24 的 `218232ed`／主线 `6c54d230` 新增 schema-3 Store PA family cache，以科学身份和精确 member namespace 绑定独立 slot、claims/pins、原子发布、恢复、物化及 GC；原生重开 receipt/log 随 family 保存。coarse-raw 使用 `standalone_native_store`＋`run_managed_stage`，保留 GEM、原生验证、独立 fallback 身份、host lease 与长 PA 公共复制，不再自建 package/capacity/finalizer。

主线 PA cache＋native runner 159/159 PASS（114.194s），覆盖真实 PowerShell managed-stage raw/fallback 资产、第二次零新增 native、missing/tamper、claim/pin GC 排除、独立 slot、发布恢复及冷读；日志 `pa-cache-coarse-main-6c54d230.log`。CLOC 2.10 `a1c5faa8→6c54d230` total／production／tests code +524／+360／+164，unclassified=0，见 `pa-cache-coarse-main-cloc.log`。qualification/response-bank、field-worker/build-formal 等旧 writer 尚未退出，Agent 24 后续提交继续；无商业 SIMION、完整门禁或双安装。

### C3 IP GUI replay Store 接管（主线整合候选）

Agent 21 的 `a5687340`／主线 `63c254fb` 新增 `workflows.ion_processor.gui_replay` 的 prepare/finalize/recover-stage/recover-publication，删除 `ip_prepare_gui_replay.ps1`、`ip_finalize_gui_replay.ps1` 及 functional 旧旁路。准备发布不可变 Store stage；人工 Load/Fly 仅在独立可写副本，finalize 在停止写入及 OS source guard 下以新 run ID 发布终态，不修改准备资产或 baseline。原生 GEM→Refine→IOB→场查询仍在科学专用资源，4 GiB 查询准入、原比较和只读 `verify_retirement` 保留。

主线 GUI/manifest/IP exit/functional 首轮159项为154 PASS、5项同因环境 FAIL：主 agent 错把 `MASS_SPECTROMETRY_HOST_CONTEXT_JSON` 的文件路径当作其 JSON 内容。修正显式上下文后4个所属方法（含全部子例）全部 PASS（38.101s），159个唯一用例闭合；不是放宽生产校验。真实 Store inert 成功、写排除、篡改、stage／父发布中断恢复和幂等零额外 native 均通过。日志 `ip-gui-store-main-63c254fb.log`、`ip-main-host-context-r2.log`。CLOC 2.10 `a99bc185→63c254fb`：total／production／tests code +489／+277／+212，files不变，unclassified=0；详见 `ip-gui-store-main-cloc.log`。未运行商业 SIMION、人工 GUI、完整门禁或双安装。

### C3 solver-review 写入退役（主线整合候选）

Agent 23 的 `01eab7c8`／主线 `81b4fe14` 将 `solver_review_retirement` 收敛为历史收据只读验证及 `--verify`，删除 plan/apply/repair、producer-only helpers 和 `invoke_solver_review_retirement.ps1`。验证测试直接构造明确的历史 retired receipts，保留 full/consumer、多批链、supersession、GUI/stopped runtime、nested manifest、完整性负例及路径重现检查；历史收据和 `docs/history` 字节未改。

主线 retirement/lifecycle/shared contracts、MR static-field binding 与依赖闭包共186项全部 PASS（407.401s），日志 `solver-review-readonly-main-81b4fe14.log`。当前生产仅剩 `run_downstream_workpoint_iteration.ps1` 的已知 mutating-wrapper 调用，由 MR candidate 后续迁移关闭，故本项不冒充 CA19 全仓完成。CLOC 2.10 `095c4e47→81b4fe14`：total files -1、code -3150，production code -1159，tests code -1991，unclassified=0；详见 `solver-review-readonly-main-cloc.log`。未运行商业 native、完整门禁或双安装。

### C3 RF 原生 profile Store 接管（主线整合候选）

Agent 14 的 `4899faae`、`c92900e1`、`9d63d71f`／主线 `cb9a81b1`、`8177fbe7`、`4344e7b7` 将五个 RF 原生 profile 的 finite COMSOL/SIMION、interface、mass-filter 和 campaign 步骤切到 `rf_native_transport`＋ArtifactStore；旧 `project_transport_launcher_support.ps1` 删除，PowerShell 仅保留科学 worker。Store 负责 package、来源保护、manifest、发布和恢复，旧容量 owner 调用退出；N700、原生出生／时钟、原场、整批恢复、`authorized_run_id` 与首错停派保持。stopped checkpoint 使用当前 `guard_historical_run` 扩展，不回读旧容量 owner。

真实离仓 `test_installed_worker_resources` 两臂均 PASS：finite AnalyzeOnly 实际 worker／冻结资源／分析124.698s（作者轮），campaign DryRun 21.329s；主线核心组也均通过。主线核心262项首轮259 PASS、3 FAIL，恢复35项首轮33 PASS、2 FAIL；失败分别为旧 PA 函数截取、旧 AST 声明顺序／仓库 registry 期待，以及 PYTHONPATH 注入夹具不再被隔离 worker 接受。`c027104c` 只迁测试到当前安装布局，未改生产或科学断言；PA、两个 host-runtime 子例及正常 prepare 两个 family 子例后续全部 PASS（128.708s／210.267s），原失败保留不冒充首轮全绿。日志 `rf-store-main-core-4344e7b7.log`、`rf-store-main-recovery-4344e7b7.log`、`rf-runner-contract-fix-worktree-r2/r3.log`、`rf-comsol-normal-fixture-worktree.log`。CLOC 2.10 `674bb96b→c027104c`：total files +4、code +290，production files +2、code +301，tests files +2、code -11，unclassified=0；详见 `rf-store-main-c027104c-cloc.log`。未运行商业 COMSOL/SIMION、完整门禁或双安装。

### C2/C3 paired pulse Store 接管（主线整合候选）

Agent 19 的 `8b44acb0`／主线 `202d6b90` 删除独立 `paired_accelerator_pulse.ps1` owner，新增 `workflows.paired_accelerator_pulse.store_workflow`，由 `standalone_native_store`＋`run_managed_stage` 唯一管理准备、原生执行、比较和恢复；科学 controller 保留原 IOB build/reopen、whole-unit Fly/replay、saved CPT、原ID／时钟及 inherited host lease，静态／saved CPT 模型以只读 OS guard 保护。旧独立入口和 paired `run_artifact_workflow` 注册删除，共享旧 owner／GC 留待其余消费者清零。

主线直接 preparation/runtime/comparison/execute/recovery/lease、依赖和完整 execution compiler 共113项全部 PASS（534.926s），无 skip；覆盖真实 Store 成功、科学失败、request 篡改、stage／父发布恢复、重复恢复零原生重放及真实 dry-run。日志 `paired-pulse-main-202d6b90.log`。CLOC 2.10 `7abc4bb3→202d6b90` PASS：total files +1、code +112，production files +1、code +252，tests code -140，unclassified=0；逐语言口径见 `paired-pulse-main-202d6b90-cloc.log`。未运行商业 native、完整门禁或双安装。

### C3 standalone IP Store 接管（主线整合候选）

Agent 12 的 `7894fa04a90b1d7322a2be12bb104a50fd830069`／主线 `718af786` 将 execution profile 切到现有公共 `msplatform.cli ion-processor-native-functional run`，由新 workflow 组合显式 deployment、workspace、`standalone_native_store` 和 `run_managed_stage`。删除旧容量会话、New-RunPackage、Result writer、PowerShell 终态收尾及 `-ResumeFinalization`；`ip_functional.ps1` 只保留 Store stage 实际消费的原生科学资源，不再是独立 owner 或恢复入口。

独立 IP prepare／dispatch／analyze、正式首批观测、动态批次、原ID／时钟／种子仍由原科学实现执行，未改用 RF–IP 或理想 L1。恢复由同一 CLI 的 `recover-stage`／`recover-publication` 分别调用 Store stage 与 parent publication 恢复，不重放 prepare、Refine、Fly 或分析；内外层租约避免重复占用 heavy grant。

作者定向64/64（114.941s）、恢复6/6、execution contract2/2、编译器45/45、路径／workflow恢复7/7；`test_functional` 43 PASS、1个既有 standalone-Lua 条件 skip（158.144s）。覆盖失败停止、健康在途排空、固定批恢复、活writer、篡改／缺件及幂等。主线160项组合回归 PASS／0 skip（380.370s），含显式 Lua 和 TEST host context，日志 `standalone-ip-main.log`。Ruff、JSON、PS parser、CLI help、diff、文档和提交钩子 PASS。Changed 作者轮约750.7s，仍有未属于本切片的 OA／SIMION 迁移夹具失败，不计通过；未启动真实 SIMION。

主线 CLOC 2.10 `ddf01ea9→718af786` PASS：total files +1、code +431，production code +226、tests +205，unclassified=0；逐语言和过滤口径见 `standalone-ip-718af786-cloc.log`。历史资源画像仍只读查询旧科学 ID／路径，不改写封存 manifest 或旧 run。

### C3 OA source comparison Store 接管（主线整合候选）

Agent 6 的 `6d4030b6974572d2e0df04abd464f8825a3accd6`／主线 `d7fd425d` 将 source comparison、acceptance theory 和 slope scan 改为显式 ArtifactStore 或匹配的受保护父 scope；不同父 Store 提前拒绝。raw 历史来源、ready Store 来源和 failed Store 来源分别使用既有 file guard、`claim_verified` 和 stopped-evidence guard，保护持续到发布结束。

返回 managed result 的实际 run directory 和 Store stage/parent 身份，不再从旧组件根推导路径；旧 TTL 续租退出。OA `recover_finalization` 依次复用 `recover_managed_native_store_stage` 与 `recover_run_publication`，不重放科学阶段。CLI 在原 execution profile 内运输 `--artifact-root`，缺省为 `<workspace>/store`，没有第二套科学配置或 CLI。

目标三个 workflow 中旧 `resolve_run_artifact_root`、旧 ledger 和通用 `resume_finalization` 调用均为零；共享定义待全部消费者清零后退役。作者最终44/44 PASS／0 skip（332.641s），另有真实 Store 恢复2/2、安装态 shared-import1/1；主线73项组合回归 PASS／0 skip（303.136s），日志 `oa-source-store-main.log`。Ruff、diff、开发标准、文档321文件0错误；无商业 native、完整门禁或双安装声明。

主线 CLOC 2.10 `99684854→d7fd425d` PASS：total／production／tests code +189／+81／+108，files不变，unclassified=0；逐语言与过滤口径见 `oa-source-store-d7fd425d-cloc.log`。本任务临时测试对象已清理，原历史字节未改。

### C3 `resume_run` 公开转发层退役（主线整合候选）

Agent 17 的 `b9e0022b4a2e40b7e15e04797af0aa4fb74e68ae`／主线 `a638672f` 删除 `execution.recovery.resume_run` 和 `execution/__init__.py` 导出，保留 whole-unit replay 规划；不新增同名包装。`execution.owner.resume_finalization` 暂留至其余消费者完成迁移。

测试改用真实 ArtifactStore：`recover_managed_native_store_stage` 覆盖原失败及保留策略、错误完成策略、零科学重放、控制／claim／reservation 释放和容量回收；`recover_run_publication` 覆盖缺件、篡改、writer 保护和幂等。`test_platform_api` 改验当前公开恢复 API 与参数负例，不再委派旧 `resume_finalization`。主线61项组合回归 PASS／0 skip（30.609s），日志 `resume-run-retirement-main.log`；Ruff、diff、提交钩子 PASS。`docs/ROADMAP.md` 与 `docs/REPOSITORY_OPERATIONS.md` 已改到当前 Store 恢复职责，未把旧调用写成现行入口。

主线 CLOC 2.10 `aac31f5f→a638672f` PASS：total code +36、production -14、tests +50，files不变，unclassified=0；详见 `resume-run-a638672f-cloc.log`。未运行完整 Changed 或商业 native。

### C3 MR native-condition 与 OA focus Store 接管（主线整合候选）

Agent 13 的 `40ee9019d0e02287806915c982f5eafec1c88c16`／主线 `a575d91e` 删除 `run_native_candidate_condition.ps1`、`run_native_candidate_campaign.ps1` 及 OA focus 旧公开壳和私有 PA cache 事务。两个 execution profile 直接注册 Python CLI；`component_contract*.json` 只声明实际 owner、资源和 Store-stage action。action 不再是公开生命周期入口，未保留兼容转发或第二合同。

真实 MR condition、K 作用域复用、campaign 首错停派、OA 四场对照与有界 Fast-Adjust、源／场／粒子身份、完整母群、历史只读、失败关闭及 writer／资源释放保持。作者新入口最小负例7/7、MR condition/campaign与 OA 相邻121/121、执行编译／Store controller／OA 合同62/62、公共 OA focus Store 8/8，均0 skip；主线171项组合回归 PASS／0 skip（482.760s），日志 `mr-condition-store-main.log`。Ruff、PS parser、严格JSON、文档和 diff PASS；未启动商业 native。

主线 CLOC 2.10 `a638672f→a575d91e` PASS：total files +1、code +1086，production code +690、tests +396，unclassified=0；详见 `mr-condition-store-main-cloc.log`。`oa_mr.ps1` 与其他共享 runner 仍按各自在途迁移保留，既有旧根不由新 Store 接管或改写。

### C3 OA→MR Store controller 接管（主线整合候选）

Agent 15 的 `a7cc17196f6f03b9de1ef2cd6ba626317835c53a`／主线 `b99ed6f5` 将 OA→MR 生命周期组合到 `workflows.oa_mr.store_workflow`：Python 选择 `standalone_native_store` 和 `run_managed_stage`，旧 New-RunPackage、容量会话、PowerShell owner、Result writer 与 `ResumeFinalization` 退出。assembly registry 删除旧 `oa_mr_flight` 项；内部 `oa_mr.ps1` 仅保留科学 controller，Fast Adjust、整批恢复、GUI、身份及分段／连续语义不改为通用 tracing。

恢复由 `recover_oa_mr_stage`／`recover_oa_mr_publication` 分别复用 Store stage 和 parent publication，workpoint、bunch-screening 以显式 JSON 科学请求调用同一 Python workflow，无旧根回退或兼容壳。作者62/62（199.733s）、workpoint111/111（1个既有skip，569.899s）、prism/compiler/bunch/focus/recovery112/112（103.156s）通过；主线260项组合回归 PASS／0 skip（794.471s），日志 `oa-mr-store-main-r2.log`。Ruff、PS parser、JSON Schema、diff、文档和提交钩子 PASS；无商业 native。

主线 CLOC 2.10 `b95417ea→b99ed6f5` PASS：total files +2、code +581，production code +357、tests +224，unclassified=0；详见 `oa-mr-store-b99ed6f5-cloc.log`。与 MR condition 整合时 `SIMION.md` 和 `test_execution_compiler.py` 发生冲突，已按两个现行 Python owner 合并并消除旧 registry 读取，执行编译器45/45、文档门禁通过；未以覆盖一方代替整合。

### C-r2 旧容量运维／第二 GC 退役

`execution.artifact_capacity_maintenance`、`execution.legacy_owner_disposition`、
`execution.historical_source_scratch_retirement` 与 `backends.simion.capacity_maintenance` 已删除，
不再提供旧 maintenance/apply、owner disposition author/activate、misplaced-run retire、
source-scratch GC 或 SIMION 第二维护 CLI。历史校准器保留唯一必要的 disposition 元数据与库存只读校验，
不激活授权、不写处置收据或删除载荷；冻结历史记录保持原字节。

新根只由 `ArtifactStore.reserve/claims/pins/retention/collect` 与 `msplatform gc` 管理容量和回收。
物理准入、软水位、合法回收、claim/pin/必要证据保护、C0未启动失败及remaining语义不变。
`run_capacity_lifecycle.py`、旧根startup/session、旧lease CLI／compact GC与backfill mutation随后已删除；
`capacity_ledger.py`／`capacity_protection.py`仅在历史读取与显式校准所需范围内保留，剩余writer另行逐项收敛。
Store不得接管或清理旧研究根。

`513bff46`／主线 `1ca6b1fc` 的作者保留范围回归151项（48.604s）与Store accounting 5项（23.134s）均PASS，公共run-artifact-support与host-execution-lease脚本PASS；其旧基点完整Changed为6 PASS／4 FAIL／16 BLOCKED，实际2273项中19 FAIL、65 ERROR、15 SKIP（3091.107s），不能作为本主线通过证据，失败详情保留于 `C:/Users/Liao/mass_spectrometry/artifacts/batch-c-r2-capacity-retirement-20261129/`。主线合并保留4项独立capacity-protection只读测试与GUI source-run保护，不恢复已删除的writer测试。

随后从 `run_artifact_support.ps1` 删除已无生产调用者的 `Invoke-RunCapacityCommand`／`Invoke-ArtifactCapacityGate` 及其startup/maintenance mock测试；旧backfill错误提示不再指向已删除PowerShell入口。主线公共脚本PASS，GUI／protection 6/6 PASS（0.337s），Ruff、PowerShell parse与diff PASS，日志 `run-artifact-support-main-1ca6b1fc.log`。CLOC 2.10 `1ca6b1fc→WORKTREE` total／production／tests code -126／-105／-21，unclassified=0，见 `run-capacity-adapter-retirement-cloc.log`。首次相对Python路径预检拒绝不是功能回归，绝对解释器重跑通过；无商业native。

`e7267576`／主线 `4bdff4e1` 删除 `execution.capacity_session`，将solver-review所需历史owner/stopped-receipt验证独立为版本1 `execution.historical_capacity_evidence`；ready pinned ledger、run config、owner／路径和两种行政envelope校验不变，生产reader不依赖测试，历史fixture writer归 `tests/test_support`。作者148项通过；主线历史reader／科学fixture含OA全模块74/74 PASS（675.702s），Store恢复／失败输出／Changed selection 77/77 PASS（633.712s），见 `historical-capacity-main-4bdff4e1.log`、`store-recovery-selection-main-4bdff4e1.log`。

`4bdff4e1` 后删除 `run_capacity_lifecycle.py`、其专属writer测试、`Invoke-RunCapacityLifecycleAdapter`、`Write-VerifiedRunManifest` 的register/assert/finalize分支及 `-DeferCapacityFinalization`；manifest输入／输出／终态校验保持，历史receipt角色字符串只在版本化reader／guard中保留。RF接口fixture改用公共ledger初始化与test-support witness，OA–MR closeout不再用旧adapter mock遮盖生产缺失。组合52项首轮51 PASS、1个fixture重复初始化FAIL，原用例修后PASS（117.002s），故52个唯一用例闭合；公共run-artifact-support PASS，Ruff、PS parse、catalog JSON、旧模块absence及diff PASS。日志 `run-capacity-lifecycle-retirement.log`、`run-capacity-lifecycle-retirement-r2.log`、`run-support-lifecycle-retirement.log`。CLOC 2.10 `4bdff4e1→WORKTREE` total files -2、code -2127，production files -1、code -1019，tests files -1、code -1108，unclassified=0，见 `run-capacity-lifecycle-retirement-cloc.log`。无商业native。

`55cc8add`／主线 `733b3e9a` 删除 PA cache 的 `_PAFamilyCacheKeyLock`、`_key_root_bytes`、旧transaction ledger/progress、published-key inventory、correction receipt与 `approve_pa_family_cache_retirement` 闭合旧写入依赖；历史v1/v2读取、受管物化、schema-3 Store、claim/pin、原生重开、合法GC及Store共用事务helper不变。作者PA 17项、公共锁＋Store GC 6项、OA detached Store smoke 1项通过；主线合并后PA＋公共锁＋OA smoke 19/19 PASS（26.452s），见 `pa-retirement-main-733b3e9a.log`。CLOC 2.10 `4bdff4e1→55cc8add` total／production／tests code -353／-347／-6，unclassified=0；无商业native。

`523b1ca7` 后删除 Store 路径从不生成的 `immutable_input_session` 旧容量租约凭据、`RunSession._holder_start_ticks`、进程请求/Python校验及PowerShell holder／capacity-lease分支。当前 `immutable_input_records` 仍逐文件验证并由父子进程实际持有OS防写句柄；活动Store reservation检查保持。RunSession input-binding 9/9 PASS（0.557s）；真实公共父GATE下immutable-input process 8/8 PASS（66.389s），含错误启动零子进程、大文件unbuffered hash、父子生命周期与故障drain；独立Store控制器死亡后源保护1/1 PASS（10.685s），见 `immutable-records-public-gate.log`、`immutable-records-controller-death.log`。Ruff、PS parse、diff PASS。CLOC 2.10 `523b1ca7→WORKTREE` total／production／tests code -101／-60／-41，unclassified=0，见 `immutable-session-retirement-cloc.log`。无商业native。

`73521f10`／主线 `5a934b40` 删除无生产消费者的 `capacity_ledger.approve_published_cache_retirement` 及 `capacity_maintenance` 再导出；保留历史disposition/owner/pin/consumer/inventory只读解释、显式校准和当前Store回收。fresh-interpreter合同改用公共ledger查询。主线ledger／shared／protection／cross-root／historical reader／完整calibration／solver-review／PA共109/109 PASS（17.310s），见 `ledger-retirement-main-5a934b40.log`；作者文档StructureOnly、Ruff、diff PASS。CLOC 2.10 `733b3e9a→73521f10` total／production／tests code -118／-76／-42，unclassified=0。无商业native。

`2189666d`／主线 `2af4e977` 新建纯 `capacity_policy` 承接load/validate/capture，owner显式消费；旧 `capacity_admission`、`reconcile_artifact_capacity`、`capacity_maintenance` 删除，一次性v2→v3纯转换归显式calibration。`c898987b`／主线 `72e2332f` 将backfill收敛为PA-key snapshot、checkpoint终态审计和小型历史receipt读取，删除plan/apply、cache/run/compact删除、pending resume、租约mutation、旧lease CLI/maintenance及无调用者alias writer。作者分别91项与51项通过。主线联合227项首轮224 PASS、3个旧路由FAIL；删除不存在的run-artifact-workflow路由期待并改验当前Store消费者后，2个所属方法／3个子例PASS（29.706s），227个唯一用例闭合，见 `policy-backfill-integration-72e2332f.log`、`changed-route-fixture-repair.log`。策略消费36项首轮有3个旧无Store夹具失败及1个既有skip；普通worker与alias分别复验PASS（含alias 155.783s），tracking控制协议修复另记，不提前宣称该组全绿。CLOC 2.10：A段total/production/tests code -851/-872/+21，B段-1891/-1630/-261；主线消费者整合 `72e2332f→e95426e1` total/tests code +7、production不变、unclassified=0，见 `policy-backfill-consumers-e95426e1-cloc.log`。完整execution runtime裸跑8项因无继承父GATE失败，真实公共父GATE下39/39 PASS（104.153s）；均无商业native。

tracking 最终单测PASS（258.158s）：失败父完成态 `[True,False,True,False]`、Fly顺序3/2/1、100粒子完整母群、resumed 6 calls、all-reused 0 calls、fresh 12 calls及selected executable identity／篡改拒绝全部保持。修复只显式控制3/2/1/4派发与部分失败2的既有5秒延迟，生产native group握手／Store封存未改；上述36个唯一用例至此闭合，仍有1个既有显式skip。CLOC 2.10 `717479ed→WORKTREE` total/tests code +9、production不变，见 `tracking-store-fixture-cloc.log`。

`eb9f7c6d`／主线 `717479ed` 删除ledger record/touch/prepared-stage handoff与PA reconcile writers及writer-only常量，保留显式校准initialize、严格v2/v3读取、pending查询、路径校验和只读abandonment保护；历史fixtures归固定v3 test witness，writer-only handoff套件删除。作者202项直接回归通过；主线ledger／calibration／PA／historical reader／protection／solver-review／Store核心129/129 PASS（34.884s），见 `ledger-writer-main-core.log`；布局／RF／双锥／SDS／OA PA／frozen-import科学消费82/82 PASS（549.966s），见 `ledger-writer-main-consumers.log`。`b78af741`同步删除catalog中不存在的handoff测试权重，catalog合同与Repository PlanOnly PASS。CLOC 2.10 `72e2332f→eb9f7c6d` total files -1、code -963，production code -350，tests files -1、code -613，unclassified=0；无商业native。

`17214929`／主线 `60c78ef2` 删除capacity protection create/renew/refresh/delete及unlocked writer、pending-disposal准入和专用helper，只保留历史parser、decision lock、legacy closure/commitment、显式lease_directory、路径与8.3语义；固定v1 lease/deletion witness只存在tests/test_support。作者170项通过；主线parser/layout/calibration/solver/PA/Store 166/166 PASS（42.477s）及backfill退役负例4/4 PASS（1.281s），共170个唯一用例，见 `protection-readonly-main-60c78ef2.log`、`protection-readonly-backfill-main.log`。现行 `artifact_retention.py` 保留当前run终态retention，`recorded_file_removal.py` 仅保留原子JSON与调用者精确清单删除原语，不扫描或决定容量/GC。CLOC 2.10 `eb9f7c6d→17214929` total files +1、code -299，production code -351，tests files +1、code +52，unclassified=0；无商业native。

### C0 最终剩余 owner 独立审计（WORKTREE，未闭合）

Agent 5 确认当前 Python 测试无 Prepared／SFI 活 import，runtime dependency 无缺失目标；旧名负例和历史 reader 均有效。上述10处 PS 断链已在本工作树修复并复验。其余实际阻塞按真实调用保留如下，不转为文档豁免：

| 优先级 | 当前活路径 | 实际替代与当前责任 |
|---|---|---|
| P0 | `execution.owner.run_managed_stage` 仍允许无 Store 并初始化旧 ledger；`run_artifact_support.ps1` 仍有待退役的旧容量调用；旧 maintenance/disposition/第二 GC 执行体已在本批删除。RF profiles 仍有旧 package writer；Wehnelt／standalone IP／MR condition／OA focus 已接 Store，主线复验分别在上述单元记录 | 现有 `standalone_native_store`、Store 分支、`ArtifactStore.collect/recover_run_publication`；需逐调用迁移后删除旧写入／恢复分支，不新建第二生命周期 |
| P1 | 非 OA 总等级 writer／guard 已在 `23a54dbf` 删除；OA 对应字段已在 `a4ee07a8` 删除，主线193个唯一用例已闭合 | 保留旧 manifest 的精确只读验证，不改写历史；完整门禁仍未闭合 |
| P1 | 旧 registry `oa_mr_flight` 项及 `accelerator_interface.ps1` 中央 consumer 已删除；内部 OA→MR 科学 controller 已接 Store | 科学归 Assembly／MR owner，执行归公共 Store；连续飞行只能走公共原出生 tracing，prepare-only 不冒充飞行 |

Agent 7 沿实际消费者复核的旧缺口正在逐链关闭：OA source comparison、COMSOL gas/tracing、SIMION split/grounded/dual-cone/operations 已在 `93e2ba0b`／`d7fd425d` 迁移，整合回归首错仍由 Agent 11 修复；standalone IP 已有主线160项 PASS。MR native-condition／OA focus 与 OA→MR 已接 Store，RF profiles 仍有真实科学职责或在途迁移，公共 `msplatform run` 尚未覆盖这些组合，不能标历史或整链删除。退役顺序固定为：仅测试引用的三类专用恢复体（已删除）→Wehnelt 既有 Store API（已接管）→公开 Python 无 Store 消费者→特殊 PowerShell 科学链→公共旧回落／通用恢复→旧日常维护／GC（本批已删除）。新 `ArtifactStore.collect` 只管理自己的新根，不借迁移清理既有旧研究根。

上述未完成项直接阻止 CA07／CA12／CA13／CA14／CA19 与最终同 SHA 验收。当前分支仍只是中间候选；未运行完整 Repository、双发行或适用真实 native。

### C 活跃消费者对账（开工定位，未闭合）

| 实际入口 → workflow/API | component/schema与科学输入 | 资产/进程owner与结果消费者 | C新路径/当前状态 |
|---|---|---|---|
| msplatform run → native_tracing/scalar_tracing | B split OA+TOF、schema2 Study、冻结clock/birth/OFF/ON | ArtifactStore规范结果；既有native owner保护原始PA/MPH | 保留B，C0补真实V/E、not_started与remaining；未闭合 |
| mr_verify及mr_design/oa_mr/prepared_joint | 现MR provider、候选几何/驱动与数学分区 | 原run/field owner及MR分析reader | multi_reflection_tof；准备与追踪分开迁移，未闭合 |
| ip_functional → ion_processor.functional | 现IP provider、source/numerics、HS1/HP-LP输入 | SIMION batch/GUI-replay owner、IP results | ion_processor与唯一N2/模型数据；未闭合 |
| dual_cone阶段 → dual_cone_stages/COMSOL gas-flow/SIMION transport | 独立双锥provider、气流/SDS/碰撞来源 | 原气流/PA/transport owner与轨迹诊断 | dual_cone_tandem_quadrupole，保留真实能力范围；未闭合 |
| multipole_ip_continuous → multipole_ip.continuous | RF variants/IP/MR完整场、原birth/clock/HS1 | 既有whole-unit track owner、REC/分析 | 复用连续实现接公共入口/结果/owner；未闭合 |
| 旧 FullJoint 总控、Prepared 分析与接口准备 | Assembly 接口准备；`historical_joint_analysis`/Store 承接记录分析 | FullJoint 参数、恢复转发、私有 stage、Prepared admission/PS owner 和空包均已删除 | 原历史运行只读；本单元定向已过，最终同 SHA 安装与完整门禁仍未闭合 |
| single_reflection_flight RF recorded-birth | schema12/plan6、RF→OA→TOF真实母群 | split track owner、规范终态/事件 | 补有声明的新连续native小例；未闭合 |
| oa_candidate/oa_formal/compensation及历史mass reanalysis | 本地whole-Fly/response basis、历史分析/认证 | 原local run/验证发布owner、历史reader | 合法研究保留、总等级退出、不可达producer删除；C0-04先修observer |
| EI/Wehnelt现有组件入口/execution_profiles | 当前真实geometry/model能力与源/常量 | 既有COMSOL/运行owner、各产品合同 | 公共输入/能力/owner按实际范围接入；未闭合 |

### C4 首个实修单元：删除旧 COMSOL retrace 不可达体

Agent 6沿真实调用确认`backends/comsol/oatof_retrace.py`的completion读取/物种认证仍供历史分析使用，保留其唯一实现及原执行拒绝；删除拒绝后的37行Python死体。`backends/comsol/matlab/run_fixed_particle_retrace.m`保留既有冻结资源身份和明确错误边界，删除其后329行不可达旧producer。不是恢复composite；后续对应活跃caller退出后再核资源去留。最近PROJECT已区分历史说明和当前可用范围。

`python -m unittest tests.contracts.test_retired_comsol_execution -v`：3 PASS/0 skip，0.767 s；包括执行前拒绝、历史认证成功和错误检测数/run ID/host release未知反例。Ruff、diff与文档StructureOnly PASS。另一组合命令内历史旧测试因缺`MASS_SPECTROMETRY_HOST_CONTEXT_JSON`而ERROR（42.688 s），未计为PASS，保留原日志/临时失败目录；未执行MATLAB或新增native资格。此单元不授C0/C4整阶段PASS。10个PA种子仍有native_plans/rf_tracking/安装的实际消费者及独立实例需求，暂保留；三个tests生产PS的去留正在逐项处理。

已提交并普通push `1b77f612201cba6604d146ae22afb22976bdbc4d`。规范CLOC 2.10按`78144e45→1b77f612`实际PASS，完整total/production/tests各语言与过滤口径见外部`C:/Users/Liao/msplatform-artifacts/architecture-c-20261127/c4-retrace-cloc.log`，计数以提交为输入，不把并行WIP混入；累计C最终再以最后代码身份报告一次。

### C0-02/03/04：启动失败、remaining 与有效深路径观察

未启动证明只由`resource_process_support.ps1`的实际OS Start-Process失败分支触发，`process_owner.ps1`持久化nonce/binding/operation及原错误；Python核对ACK/host/私有work身份、无worker登记、原host账本文件身份和同token正式释放，Store按既有控制锁幂等关闭binding。缺证据、错身份、活worker/登记失败均不放权；外层仍持有的claim/reservation不删除、不清零。不是以缺worker文件/PID/超时推断退出，group协议不外推单worker未启动证明。

`native_tracing._growth_accountant`在新Store引用/冻结输入/科学输出的真实写入边界更新`reservation_written(reservation, remaining)`；仅计本任务私有目录的新增增长，高水线避免同文件重复扣量，不扫描共享旧PA/MPH、不把已存在共享载荷计入增量，不抹去未知未来增长。超出声明预算明确失败，真实free准入保持。受控例free20/P10→写6/free14/R4后第二任务P5可准入，失败释放与重复调用有回归。

`RunSession.run_process`继续用既有短execution alias作为cwd与实际stdout/stderr路径，持久角色/manifest仍canonical。原测试改在当前`processes._invoke_process_owner`的真实请求边界观察并断言observer触发，保留深路径、流alias、context恢复、来源字节不变、completion不变和host/capacity释放断言。有效observer修前1 test FAIL（111.118s，输出流实际深路径）；修后1 PASS/0 skip（138.413s，0 native）。旧90秒FAIL仍保留；不是性能无退化结论。worker120s预算保持；外层覆盖源码冻结与worker的240s预算有实际阶段依据，不靠只增加原90s蒙混通过。

Agent 3的实际定向命令均为仓库`.venv` Python、显式src环境：`tests.repository.test_native_artifact_controls`的两个not_started方法分别1 PASS/6.169s和1 PASS/6.092s；同模块四项父死子活/精确身份/quickexit/活登记失败4 PASS/27.353s；`tests.contracts.test_native_workflow tests.contracts.test_artifact_store -q`26 PASS/10.385s（含remaining），预算细例另重复1 PASS/0.209s。上述加deep测试共34个调用/33个唯一方法、0 skip；wall分项不相加成端到端历时。Ruff/diff PASS。C04的前后observer与日志在`C:/Users/Liao/msplatform-artifacts/architecture-c-20261127/c0-deep-reanalysis/`；C02/03命令结果来自本轮工具执行记录，未伪造单独stdout日志。外部Linux存储probe直接复制到新C目录在Windows无法按shebang启动，exit1不是重现成功或修复PASS，原recorded JSON未改。C0-01实际点验仍在运行，C0整体验收未完成。

上述C0软件单元已普通push为`6ba108fd53a06fe27997190800ab15183984deec`；暂未混入particle_release包移动，跨包命名另主题提交。

### C0-01 实际 V/E 有限点位记录与用户追加决定

用户在本轮明确回复：“报告残差即可，不设置阈值。” 该决定覆盖执行包CA01的事先误差阈值退出条件；本项按真实测量/来源/误差记录交付，不因没有阈值阻塞，也不授予仪器场精度、网格收敛或跨后端等价资格。

比较前冻结frame=oatof_global的5点（mm）：world(200,200,400)、birth(-14,0,-20)、grid1(5,5,-7)、intermediate2(5,5,30)、exit(5,5,270)，分别OFF/ON。原COMSOL MPH独立mphinterp查V/三分量，SIMION8.2实际scalar_field_adapter查绑定窗口；两状态共10组插值支撑均核原始FEM mask全有效。0 Compute、0 Refine，不改源/脉冲/网格；点集冻结SHA为`87F6D968EE98ECA9A012EC6E908E46DAA925B88D6E11503ABF21ABE929196F55`。

| 记录量 | 最大绝对残差 | 所在点/状态 |
|---|---:|---|
| V | 0.1652609324 V | grid1 / ON |
| Ex | 5.701606175 V/m | grid1 / ON |
| Ey | 33.00130575 V/m | grid1 / ON |
| Ez | 55.00354663 V/m | grid1 / ON |

OFF的5点均为零；ON逐点原值、窗口/support与分量残差在外部`C:/Users/Liao/msplatform-artifacts/architecture-c-20261127/c0-field-validation/{point-comparison.json,support-evidence.json,evidence.md}`。COMSOL首次外部诊断因返回单位数组形状断言失败，修形状无关严格校验后原生query exit0/bootstrap PASS并保存10行结果，但Python诊断owner又因标记检查错误最终failed；这些结果按失败owner中的实际成功原生operation证据引用，未改写owner为成功。随后单独SIMION查询owner success/complete/writers_confirmed、容量释放。所有失败原run保留，未第三次冷开MPH；COMSOL runtime自动产生的recovery副本归本任务临时写入，不修改原3.08GB MPH。

### C4 两条失效生产脚本退出

旧`tests/.../comsol/run_n100_candidate_functional.ps1`在StrictMode下先用未赋值Python且调用已退役composite；`run_extreme_particle_count_case.ps1`同样依赖退休retrace和失效旧project路径。反向调用核查只剩活动导航/镜像脚本形状测试，无合法独立生产调用，已删除这两入口，导航改到公共Study及历史只读；删无适用对象的镜像测试和失效清单项，不恢复旧运行凑绿。历史owner迁移映射原字节保留。

`tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_governed_run_entrypoints`与`tests.contracts.test_retired_comsol_execution`组合6 PASS/0 skip，0.869s，包含重复的3个退休合同（非6个全新检查）。场理想化sweep仍有真实消费者，正在迁现有workflow并修其明确路径/owner缺口，不因位于tests就一并删除；该生产链尚未授予安装/native/C3闭合。

## 当前批次 B 检查点

批次B按本页声明的BA01–BA15范围交付；最终代码为`90d6d5e8b67e5b0bfe3e823b0130c30c266eea2b`，本次随后提交仅更新交付记录。最终结果见[最终交付记录](#b-最终交付记录2026-11-27)。不启动C/M06–M08，不授全仓门禁或仪器物理资格。

- 三格新链实际native成功：SSA e95/ee0、CC e95、CS08；同版本复用、N3/N2多电荷、缺件局部重算、合格GC、原pulse N1独立解析基准均已有证据。0 hit/unknown归属和仪器ON/场精度未验证范围不改写。
- ee0正式聚焦Changed已PASS（7阶段/28 tests/0 skip，1820.198s），含完整普通双发行父方法1794.208s；原08广Changed仍保留9 PASS/2 FAIL/15 BLOCKED，不拼成全绿。
- 原15 blocked消费者已逐项执行完：11 PASS、4 FAIL、0 BLOCKED，前后40输入SHA一致。实际故障、过时旧执行正例和历史inert fixture逐项修复；根87项定向回归285.105s PASS，Ruff/文本字节PASS。
- 深路径旧ReanalyzeOnly原90秒测试仍FAIL，旧observer在a9之前即失配；后代自然analysis success/complete，0native、source认证/不变、错误context拒绝/正确context恢复与资源释放均已实证。具体cwd/alias断言仍未验证，作为明确C/P4遗留，不改变timeout、不推断无性能回归、不称整catalog PASS。
- 两个本轮临时worktree已备份全部11个改动字节/patch并验证属于现有任务提交，普通移除，无force/reset主工作树。可重建解包源码清理及原日志/归档保留；研究PA/MPH、原始数据和此前被自动审批拒绝的三个Temp保持不动。
- 最终代码普通wheel、sdist重建wheel两臂离仓参考验收PASS（360.732s），含B预检、mass_scan及installed continuation正反例；b6独立安装同一最终wheel，公共CLI运行`6394fada38644e33b63a84a940f652ae` ready/succeeded，科学结果与b5相同、3374项原生清单不变。最终CLOC已完成；下一步仅按用户后续授权进入C，深路径旧测试仍按具体条件留C/P4。

## 开工事实与边界

- 开工 checkout HEAD：`260c354d8beeeed26a40fdc7c7602e45f06d8934`；实际实现/审计基线
  `b94e0818a4823102425b6ad77327106b07143250`。
- 用户确认旧目标分支已经合入 master；本次从当前 HEAD 创建 `task/architecture-migration-20261126`。
  用户随后授权本地分支及 GitHub 推送；不合并、不改写远端历史。
- 开工仅有未跟踪 `artifacts/`，保持不动。提交图复核确认开工 checkout 是 master 的祖先；
  已暂停所有 Agent 写入、仅暂存本任务两个依赖文件、快进合入 master，再恢复本任务改动，无冲突。
  最初将差异方向误记为审计后增量，现已纠正。master 已含 common/projects/integrations 目录迁移，
  门禁是 `tools/repository/verify.ps1`，普通安装测试是 `tests.contracts.test_installed_scientific_core`。
  master 与执行包审计提交完全相同，无需额外审计后增量分析。
- 本轮正式功能：配方/物性、静态解析 E/B 的数值 tracing、受管结果、CLI/API、复用与安全缓存 GC。
  长期验证：独立解析对照、安装验收和生命周期行为测试。B/C 与 M06–M08 不自动实施。

## 合同与 ownership（实现中）

Agent 0：CLI、工作流、Parquet/HDF5 结果、文档与联合验收。
Agent 1：`physics/`、`recipes/`、根参考 TOML；Agent 2：`fields/`、`tracing/`；
Agent 3：`storage/`；Agent 4：只读评阅映射与旧消费者核查。Git 写操作由 Agent 0 串行完成。

公共结果使用 SI + float64、int64 粒子 ID、实验相对时钟；常量冻结现有质量值，CODATA 升级独立。
场显式声明 E 与 B（零也须声明）；仅静态给定场，时变、碰撞、自洽等未支持组合失败关闭。
初态、事件、终态和轨迹独立；物理结果、停止原因、完整性、执行成功分轴。
新根由唯一 ArtifactStore 管理，禁止新旧账本共同管理。旧链暂不接管。

## 工作单元与验证

### A0：启动审查与公共合同

已读规则、执行包和 JSON 覆盖规则；具体否决优先于泛化同意。
新 CLI 为 `msplatform`，动作统一 tracing；无 transport_mode/友好解析别名。
下一步：实现参考闭环并以真实数值和生命周期行为确认 AC01–AC14。

### A1/A2：配方、单位与真实 tracing

已实现 `physics/reference.py`、`recipes/reference.py`、`fields/__init__.py`、`tracing/__init__.py`。
根 `recipes/reference/` 的四份 TOML 是唯一作者正文。参考单元明确是解析参考几何，不假装真实仪器 provider。
公共常量冻结既有 u=`1.66053906660e-27 kg`、e=`1.602176634e-19 C`；OA 历史兼容值不改。
Decimal 前缀转换一次舍入，0.9 mm 与 0.0009 m 身份一致，label 不影响 recipe/assembly 身份。
装配生成器支持规范串接序列含重复项，执行仅支持实际验证的 reference_cell；图结构明确拒绝。

独立闭式 oracle 与实际 DOP853 在 31 个相同实验时刻比较（含非零初时刻、负电荷、交叉 E/B）：

| 算例 | 最大位置分量误差 m |
|---|---:|
| 无场 | 4.86e-17 |
| 均匀 E | 1.39e-17 |
| 均匀 B | 2.08e-17 |
| 交叉 E/B 负离子 | 6.94e-18 |

最大速度分量误差 ≤1.10e-11 m/s。仅证明参考静态场范围，不证明 RF、商业后端或空间电荷。
事件使用平面根定位；步内多次穿越/切触可能漏检，必须选择合适 max_step，不能宣称任意几何完备。

### A3：存储与真实链初次集成

`storage/store.py` 为新根的唯一 owner；短 SQLite 事务协调 publishing/ready/delete_pending/deleted，
payload I/O 在外，独立 JSON manifest 与 SQL 记录均校验；claim_key/put_asset_claimed 消除获取/发布与GC竞争窗口。
新受管根必须在所有 Git 工作树之外；外层 workspace 本身也有 `.git`，因此实际验收根使用
`C:\Users\Liao\msplatform-artifacts\architecture-a-20261126`，不在旧账本树下。
失联 claim 保守保留；自动验证进程树后释放未实现，不用 TTL 猜测释放。

`workflows/reference_tracing.py` 接通配方→预检→场资产→完整粒子批→独立表/轨迹→发布→重读统计，
`cli.py` 与 `__main__.py` 共用实现。运行自含科学证据，缓存仅 provenance，不变为永久 pin。
缓存键含真实科学输入、相关实现摘要和 NumPy/SciPy/常量版本；无关 label/仓库文档不失效。
失去一个粒子批文件只重算该批，其他批与场保持命中；软水位自动回收后历史 run 仍可重读。

联合针对验证：2026-11-26 `python -m unittest tests.contracts.test_reference_workflow
tests.contracts.test_reference_recipe tests.contracts.test_reference_tracing tests.contracts.test_artifact_store -q`，
22 项 PASS，6.838 s；对应新主链 Ruff PASS。包含真实发布/重读、int64 大于2^53的ID、缺件局部重算、
label/物理变化、自动GC、0命中、取消和注入的求解器失败诊断保真。故障注入不冒充真实物理成功。
初次开发树 run 已完成，但安装后验收尚待执行，不据此关闭 AC13。

## 官方路径与版本

查阅日期 2026-11-26，使用官方库API，无自建文件编码器：
[Python 3.11 TOML](https://docs.python.org/3.11/library/tomllib.html) 的 parse_float=Decimal；
[SciPy solve_ivp](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.solve_ivp.html)
的 DOP853、分量atol、事件根定位（在线文档1.18，锁定1.17.1，本轮测试验证实际安装行为）；
[Arrow write_table](https://arrow.apache.org/docs/python/generated/pyarrow.parquet.write_table.html)
26.0.1 的显式schema读写；[h5py datasets](https://docs.h5py.org/en/stable/high/dataset.html)
3.16.0 的float64/int64分块数据集；
[SQLite事务](https://docs.python.org/3.11/library/sqlite3.html#transaction-control)、
[os.replace](https://docs.python.org/3.11/library/os.html#os.replace)、
[shutil.rmtree](https://docs.python.org/3.11/library/shutil.html#shutil.rmtree)。
Parquet/HDF5 为本次用户指定公开数据合同，取代旧“先证明CSV性能瓶颈才引入”的前置限制；
未借此迁移无关旧结果。新增 pyarrow=26.0.1、h5py=3.16.0 纳入发行与锁文件。

## 剩余消费者与下一批

旧 SIMION tracking/state relaunch、FullJoint 分段分支、Candidate/Formal 资格路径及旧容量账本
仍存在；按真实连续生产链接管进入 B/C，不将新参考链通过当作其退役证据。
具体文件清单、验收数值和交付 HEAD 在各工作单元完成后补录。

## A2/A3 补齐与隔离验证

首次 Changed 门禁运行期间，逐条验收复核发现了物性资源、事件标识和运行控制的实际缺项。
为保护正在消费的源码快照，后续修正置于临时隔离 checkout；原工作树和已有产物保持冻结。
临时 checkout 不创建另一条任务分支，最终由当前任务分支接入同一代码提交。

已补齐：`physics/data/reference.json` 随包发布唯一的新链常量/真空/none 数据，旧版本常量值不变；
初态 `parent_particle_id=null`、`lineage_status=unavailable_initial_snapshot` 明确未知谱系，
初态只是快照，不伪造真实 birth/次级事件。事件有每粒子连续 `event_sequence` 和法向速度符号方向；
磁场下同一观测面的重复穿越保留独立事件。public tracer 与 CLI 均拒绝未知科学字段、非公共常量、
非真空及未实现组合；真实有限输入数值溢出报告 numerical_failure，诊断经发布/重读保留。

`begin_run/mark_running/run_status/finish_run` 将执行状态与 publication 状态分轴，运行前即有固定
run_id/月桶和冻结输入；容量不足保留 queued 及原因，不伪造启动。当前无后台调度器。
`recover_controls` 在持有精确 token 的 OS 锁后才释放失联 claim/预留，无 TTL 猜测。
当前参考 tracer 只在本进程计算；后续 native/独立消费者必须自行持有使用保护，不能根据父进程退出
推断全部后代退出。Windows junction 和多硬链接载荷拒绝，外部目标保持不变。
软水位统计包含登记 run 的占用；只清合格 cache。工作流按本 run 新增字节减少未落盘预留。

来源记录单列 `repository_source`：显式传入完整 SHA 时记 declared，否则诚实记 unavailable；
不会从 cwd 猜来源，也不将整仓 SHA 用作科学缓存键。author.toml 与 resolved.json 均冻结在 run 内。

隔离开发验证：49 项 PASS，26.665 s；包括 6 配方、6 tracing、15 storage、5 完整工作流、
16 科学边界和 1 旧门禁缺陷定向复验。Ruff 与 diff-check PASS。局部验证设置源码路径，
**不作为安装后证据**。旧缺陷是 `test_adapter_uses_real_facade_with_isolated_ledger` 强选
`sys._base_executable`，使虚拟环境任务误用未装包的系统 Python；已仅改两处为当前 `sys.executable`，
不在全局安装包、不修改生产 facade。先前 PATH 重试仍失败的事实保留在验收记录。

### 29 处具体意见的落实表

“原状态”来自评阅表，下面的实现细节属于执行包选择；不把它们回写为新增同意。

| ID | 原状态 | 本轮落实 / 后续边界 |
|---|---|---|
| A02 | 同意 | 版本化严格合同、公共能力预检、依赖摘要；新组合仍须独立验证 |
| A10 | 修改 | 规范 single_reflection_tof 不含 OA、无 alias；真实拆分 B |
| A11 | 修改 | Assembly 物理内容与 SimulationRecipe 分工；真实仪器 B |
| A13 | 修改 | 新链仅连续 tracing；旧重发射 B/C 按链退出 |
| A15 | 同意 | 自洽未实现且明确拒绝；M06 独立 |
| A20 | 修改 | SI/float64、Decimal 边界、分量容差、冻结常量；不混入 CODATA 升级 |
| A24 | 修改 | 独立 ArtifactStore、SQLite/OS锁、预留/GC/恢复；旧 owner 收敛 C |
| N02 | 修改 | msplatform CLI 与 python -m 同实现 |
| N04 | 修改 | SR-TOF 仅显示；真实 provider B |
| N05 | 修改 | RF-MP 仅显示；现有 RF 变体保留 |
| N06 | 修改 | MR-TOF 仅显示；规范名 multi_reflection_tof |
| N07 | 修改 | MR 不设空 variant；真实模型/注册对齐 C |
| N09 | 修改 | IP 不设空 variant；真实模型/注册对齐 C |
| N13 | 不同意 | 不注册 reflectron 子部件；内部几何语义保留 |
| N14 | 不同意 | 不注册 drift_region 子部件；内部几何语义保留 |
| N15 | 修改 | 单一名称生成器、无友好解析 alias；真实 OA 组合 B |
| N16 | 修改 | 同一生成规则；真实 RF/OA/TOF 配方 B/C |
| N17 | 修改 | 同一生成规则；真实 IP/MR 配方 B/C |
| N21 | 同意 | 通用 mass_scan 的自由物种/数量及分析条件进入 B，不本轮扩展 |
| N24 | 修改 | 新链无 segmented；旧生产执行链 B/C 完整退役 |
| N26 | 修改 | 公共 ParticleTracer/particle_tracer/tracing 一致 |
| N27 | 修改 | 新合同不含 transport_mode，也无单值替代枚举 |
| N43 | 同意 | 结局/停止分轴、参考面归属、原生不可用显式 null；真实映射 B |
| N54 | 同意 | 新主题拆至 TRACING/ARTIFACT_STORE/index；旧原生正文其余 C |
| N58 | 修改 | 双锥独立 dual_cone_tandem_quadrupole，覆盖泛化 DCI 旧提案 |
| P07 | 同意 | E/B 显式声明、能力边界；时变/自洽未实现 |
| P08 | 修改 | 新公共领域 tracing；旧自有 tracking 逐链 B/C |
| P24 | 修改 | 新 Store 固定 runs/YYYY/MM/run_id，UTC 元数据 |
| G04 | 同意 | 耗时优化项与正确性失败分开，不按理想分钟数伪报通过 |

### 活动旧消费者与退役入口

以下路径均在 `src/msplatform/` 下，仍可执行，不因参考链完成自动改写；历史产物 owner/状态保持。

| 旧消费者/字段 | 当前 owner | 目标 / 批次 | 退出或保留条件 |
|---|---|---|---|
| assembly/handoff.py 的 HandoffResult；backends/simion/operations.py 消费 | assembly + SIMION | 连续完整母群/时钟合同，B | 先抽出正确校验；对应连续链接管后退役执行支路，历史只读 |
| backends/simion/tracking_execution.py 的 segmented_upstream/state_relaunch；tracking_collection/program writer | SIMION | tracing adapter，B/C | 连同 writer/默认值/门禁退出；保留原 ID 完整批分与真正检查点 |
| contracts/schemas/assembly_registry.schema.json 的 segmented_handoff | assembly registry | 连续链注册，B | 随真实消费者迁移，不只删除字符串 |
| workflows/resources/accelerator_interface.ps1 的 FullJoint 范围/重释放分支 | 原工作流 | 连续实际替代，B | 确认物理场范围/实验时钟后逐分支退役 |
| workflows/single_reflection_mass_spectrum*.py 的 candidate_mass_spectrum、固定五质量/命中约束 | 旧质量谱工作流 | mass_scan，B；等级收敛 C | 校准条件回归具体分析，不限制通用追踪；历史保留原名 |
| components/registry.py、examples/rf_oatof_functional_v1.json 的 single_reflection_oa_tof | 原 provider/示例 | OA 与 SR-TOF，B | 不重写已经复用的 OA 物理；按真实几何与源/场对照 |
| MR/IP 旧长包名和注册；双锥长 package ID | 各组件 | multi_reflection_tof/ion_processor；独立双锥，C | 按真实 provider 迁移，不把项目ID、组件ID、显示名混同 |
| execution/artifact_retention.py、capacity_session、reconcile_artifact_capacity | 旧生命周期 owner | 按根接管，C/剩余M03 | 新旧 owner 不同时管理对象；新 Store 不读取这些目录进行删除 |
| Candidate/Formal 旧 Schema、目录与政策 | 各原生生产链 | 执行/验证/保留/基线分轴，C | 只读历史保留原意；不能整体字符串替换 |

物性/单位的剩余活动消费者：

| 路径 | 当前来源与迁移边界 |
|---|---|
| components/single_reflection_oa_tof/reflectron_dual_stage_solver.py | 使用公共 LEGACY_OA_TOF_ATOMIC_MASS_CONSTANT_KG；B 先冻结旧版本，再单独评估数值升级 |
| backends/comsol/matlab/oatof_configure_particle_model.m、oatof_build_saved_particle_solution.m | 内嵌 u/kg、e/C 换算；B 随 OA/COMSOL 先复现后迁移 |
| backends/comsol/matlab/configure_oatof_segmented_output.m | 质量/电荷表达式；其中 segmented 为采样策略，不按名字自动当跨组件重发射删除 |
| components/dual_cone_tandem_quadrupole_ion_interface/config/ion_transport_science.json → backends/simion/resources/dual_cone_gas_assisted_transport.lua | SDS 气体质量/直径来自配置，Lua 不重复硬编码；B/C 从公共物性与研究环境生成，保留直径定义 |
| components/dual_pressure_rectilinear_ion_processor/config/baseline.json → gas_regions.py / backends/simion/resources/rf_ip_tracking_hs1.lua | 独立气体质量/HS1 截面，现有 placeholder 适用性不伪装已校准；B 迁移且不与 SDS 直径混同 |
| components/dual_cone_tandem_quadrupole_ion_interface/config/gas_flow_science.json → backends/comsol/matlab/build_and_solve_axisymmetric_gas_flow.m | SI 物性与 kB；C 按冻结值生成视图。backends/simion/gas_runtime.py 已复用公共 kB，不误报重复权威 |

下一批 B 的入口依次为 OA/SR-TOF 拆分、现有原生后端公共端口、自由 mass_scan、对应分段链退役；
C 处理剩余消费者/生命周期 owner/总等级/命名和文档收敛。两批均须另行启动，M06–M08 不混入。

### 必要门禁的首轮事实

原工作树的首轮 Changed 门禁使用显式 37 个本任务路径，排除开工已有 artifacts，
摘要位于外部 `architecture-a-gate.json`。完整普通 wheel + sdist 安装验收 PASS，2090.848 s；
machine_contracts 的另外两个分组 PASS（约 780/736 s），静态/文档/Ruff PASS。
总门禁仍为 FAIL：machine_contracts__tests_04 中仅旧 facade 夹具误选系统解释器；
修正后的同一方法已定向 PASS，不把失败的原调用改写成成功。
instrument_assembly 四个分组按首错策略 BLOCKED，尚需补跑；没有据此声称其通过。

末次物性/事件/存储变化仅影响新参考域及其安装资源；原生实现未变化。
`InstalledScientificCoreTests.verify_reference_delivery` 是显式窄验收入口，复用同一父方法的
wheel/sdist 构建、inventory、sdist 重建和相同参考探针，在昂贵旧夹具前选择实际受影响范围。
普通全量测试默认行为保留。窄入口另核验 HEAD/index/status/冻结输入字节、两臂 offline 源树与模块 origin，
子进程清除 PYTHONPATH 并使用隔离解释器。它不替代旧原生能力验收。
最终候选的该窄安装与尚未执行的装配范围将在候选提交后运行；目前未记作 PASS。

## 批次 A 最终验收

科学代码提交：`8ba6a4e91c86df8b68913b2209e12dc552363c4a`，基线为 `b94e0818a4823102425b6ad77327106b07143250`。
已将隔离候选快进接入本地 `task/architecture-migration-20261126`；原有未跟踪 artifacts 保持不动。
本节替代上一节“尚待运行”的状态；上一节保留首轮事实，不回写失败为通过。
最终文档提交仅补证据，不改变该科学代码与安装资源。

### 实际安装运行与复现

最终候选普通 wheel 和 sdist 重建 wheel 的显式窄验收 PASS：430.867 s（外层墙钟431.600 s），
两臂均运行公共 console 与 `python -I -m msplatform`、API、独立 E 解析 oracle、冷读和真实复用。
两棵源码树临时 offline，installed module origin PASS，冻结输入 3206 项，清单摘要
`85e1b47ed06c4a66bfd380d80fea08797ebe917a40c6c0f2d46234b3e5628731`，HEAD/index/status 对照通过。
命令为：

```powershell
.\.venv\Scripts\python.exe -m unittest tests.contracts.test_installed_scientific_core.InstalledScientificCoreTests.verify_reference_delivery
```

另外用普通 wheel 在全新虚拟环境通过 pip 安装实际声明依赖（配套锁约束，无 editable、无源码路径注入），
保留了用户可直接运行的交付目录：
`C:\Users\Liao\msplatform-artifacts\architecture-a-delivery-8ba6a4e9`。
其中 `distribution/` 有 wheel、sdist 与锁，`env/` 为已安装环境，`study/` 保存原 TOML 及实际命令 JSON，
`store/` 为唯一 ArtifactStore 根。可复制运行：

```powershell
$delivery = 'C:\Users\Liao\msplatform-artifacts\architecture-a-delivery-8ba6a4e9'
$cli = Join-Path $delivery 'env\Scripts\msplatform.exe'
$recipe = Join-Path $delivery 'study\uniform_e.toml'
$store = Join-Path $delivery 'store'
& $cli --help
& $cli validate $recipe
& $cli run $recipe --artifact-root $store --source-revision 8ba6a4e91c86df8b68913b2209e12dc552363c4a
& $cli results inspect c9f03dc2ac9d44379918f1c5dde92738 --artifact-root $store
```

| 实际对象/唯一变化 | 结果 |
|---|---|
| 首次普通安装运行 `c9f03dc2ac9d44379918f1c5dde92738` | succeeded；完整母群1、终态1、检测1、101个float64采样 |
| 初态100 u/+e、vx=10000 m/s、E=(2000,0,0) V/m、B=0；x=0.01 m检测平面 | 事件时刻 `9.185857056658535e-7 s`；physical_outcome=detected、stop_reason=normal |
| 对独立匀加速闭式解，使用同一物理采样时刻 | 最大位置分量误差 `8.673617379884035e-18 m`；检测时刻误差 `1.1540919197546408e-16 s` |
| 同一输入第二个 run | field.reused=true；particle batch.reused=true |
| 通过已安装 CLI 执行 GC | 实际释放39,490字节合格缓存；不删除run科学证据 |
| GC 后运行 `9b5b03d63ce14fe8b4111bb2c120554a` | 场与批均MISS并真实重算成功；首次run再次冷读成功 |
| 缺件局部重算（两个完整独立粒子批的行为fixture） | 缺一批终态缓存文件后仅该批重算，另一批及场HIT；label不失效，物理输入变更失效 |

`study/first.json`、`reused.json`、`gc.json`、`rebuilt.json`、`retained.json` 是实际命令结果；
run 内冻结 author/resolved/provenance/execution/summary/manifest、三张 Parquet 和 HDF5。
GC 删除的是明确可回收的性能层，原结果自含科学证据；不是删除唯一载荷后补造结果。

### AC01–AC14 对账（仅批次 A 声明范围）

| AC | 证据与结论 |
|---|---|
| AC01 | 29意见表、唯一规范修订与B/C清单；原145/20/2及否决不改写，实施选择单列 |
| AC02 | 新CLI/端口统一tracing；6配方/6tracing测试与已安装能力预检，未知科学字段和不支持组合拒绝 |
| AC03 | assembly物理指纹、生成名、recipe_id、owner、label、run_id独立；重复运行新ID且科学缓存不受label影响 |
| AC04 | Decimal单位边界、分量容差、非零实验初时刻、公共常量冻结；无常量数值升级 |
| AC05 | 已安装physics/data资源实际加载；本轮真空/none/常量单源，六类旧消费者逐项列出 |
| AC06 | 4种独立闭式oracle与实际DOP853、重复磁场穿面；安装后E链另有实测误差，未宣称时变/RF验证 |
| AC07 | 发布后三表/HDF5冷读，母群闭合、权重独立、int64大ID大于2^53仍精确 |
| AC08 | 0命中/截断可成功，取消/真实溢出/受控solver失败/缺记录分别表达，诊断经序列化保留 |
| AC09 | 参考平面精确component/electrode/surface归属；未知native信息显式null/不可用，不从终点猜测 |
| AC10 | 15项storage验证包含共享必要引用、原子获取/删除竞争、发布/删除中断恢复、真实短进程死亡控制恢复 |
| AC11 | run占用也计软水位；软超限可继续，实际free不足先GC并保留queued原因，保护对象不删 |
| AC12 | 首/次运行、相关输入变更、label、缺件单批重算、真实GC后重算均有行为证据 |
| AC13 | 最终普通wheel/sdist窄验收与独立交付环境真实全链通过；软件门禁的旧基线失败另表保留，未冒充全仓PASS |
| AC14 | A已实现/验证范围与下列旧链正确性欠项、未实现能力、耗时优化分开；B/C和M06–M08未开展 |

### 软件门禁结果与旧链正确性欠项

| 检查 | 实际结果 | 范围/限制 |
|---|---|---|
| 最终针对测试 | 49 PASS，26.665 s | 单位、数值、数据、存储、依赖边界及旧解释器夹具定向修复；开发树验证 |
| 完整原普通安装验收 | PASS，2090.848 s | 首轮冻结源码；不冒充末次资源/字段修改后的证据 |
| 最终候选参考安装 | PASS，430.867 s | 普通wheel和sdist重建；只关闭受影响参考链 |
| 静态/文本字节/Ruff/文档 | PASS | staged标准、Owner前置和文档结构；不是商业或GUI资格 |
| Changed首轮 | FAIL，约2149 s | 单个旧测试强选base Python；修正后同方法定向PASS，原FAIL保留 |
| instrument_assembly Owner | FAIL，约697 s | 01/03/04分组PASS；02组193测试仅1个历史资产兼容ERROR |

Owner 唯一失败为
`tests.workflows.paired_accelerator.test_paired_accelerator_pulse_preparation.PairedPulsePreparationTests.test_actual_110745_all_100_states_use_original_235338_common_field`。
原因是历史 schema2 plan 的 `grounded_shield_id`、其他角色键及环ID列表与当前消费者硬取 `common_ground`
等键不兼容。这是实际旧链正确性缺陷，**不是性能项，也不是PASS**。
用独立 b94 checkout 和同一235338 manifest/plan只读调用即可重现；相关消费者与基线字节完全一致，
故不归因于A参考实现。按本轮不混入B的边界，保留为B的明确入口；不能修改旧manifest使其通过。

可复制只读基线复现（运行后退出1并报告common_ground，无模拟/无产物写入）：

```powershell
$env:PYTHONPATH='C:\Users\Liao\mass_spectrometry\.tools\p4-composed-candidate-r1\src'
Set-Location 'C:\Users\Liao\mass_spectrometry\.tools\p4-composed-candidate-r1'
& 'C:\Users\Liao\mass_spectrometry\simulation_repo\.venv\Scripts\python.exe' -c "import json; from pathlib import Path; from msplatform.backends.comsol.paired_static_model import load_paired_static_model_source; p=Path(r'C:\Users\Liao\mass_spectrometry\artifacts\projects\instrument_assembly\runs\20261025_235338__sim__cross__paired-accelerator-static-field'); plan=json.loads((p/'inputs/bvp/paired_accelerator_static_field_plan.json').read_text(encoding='utf-8-sig')); print(__import__('msplatform.backends.comsol.paired_static_model',fromlist=['']).__file__); load_paired_static_model_source(p/'run_manifest.json',p/'run_manifest.json',expected_plan=plan)"
```

该历史 manifest SHA256=`10862ABF99C5D20A094E6FE40277D81D115059153F4FCE9D6E3DECAC1EAECE83`，
plan=`26EDF6019898507E5A74C3792AF465FB3096816893F07AF1D70D2336E13EA49D`；
`backends/comsol/paired_static_model.py` 文件SHA256=`078DA8AFE33EBD263101A5AB72D3B4E6A6DE55B707430069794EC6C94B70D9B4`，
`workflows/paired_accelerator_pulse/prepare.py`=`80841BDBC0050964F670805E342BBF71F117D860D3955D2321C219036A9CCC12`，当前与b94一致。
修复入口是明确版本/形状的只读映射、环列表及电压/几何语义校验和最小行为fixture，不重写原科学历史。

未实现/未验证：真实仪器组件迁移、SIMION/COMSOL新端口、RF时变、自洽、真实birth/次级生成、
native内部checkpoint、完整索引重建、后台自动派发、全3D/AMR/丰富可视化。它们不被本轮参考链证明。
耗时优化：原完整安装约35分钟、窄参考安装约7分钟、Owner约12分钟，均未作为科学或软件PASS替代。
未为追求理想时间重跑完整回归或大型模拟；只有实际受影响的安装范围和原先BLOCKED范围补验。

提交后在原工作树对同一49项重新核验 PASS，23.256 s，使用当前已安装开发环境，无源码路径注入。
该次绑定已接入的8ba代码，覆盖最终junction测试的明确cwd/timeout。它是小型针对性核验，不是全仓回归。

临时隔离 checkout 已确认路径和干净状态后经 `git worktree remove` 删除，移除文件逻辑大小
221,673,169字节（约211MiB），可从8ba提交完整重建。开工已有 artifacts、基线checkout及历史manifest未动。
成功安装验收的临时环境由既有验收框架清理；两次失败门禁的诊断保留用于B旧链复核。
独立交付环境、发行文件、真实run证据与早期小型开发诊断保留在Git树外；不删除必要科学结果。

### CLOC 明细

CLOC 2.10，基线 b94e0818a4823102425b6ad77327106b07143250 → 代码提交 8ba6a4e91c86df8b68913b2209e12dc552363c4a。最终证据文档不改变以下代码计数。

命令：tools/repository/report_cloc_delta.ps1 -Base b94e0818a4823102425b6ad77327106b07143250 -Current 8ba6a4e91c86df8b68913b2209e12dc552363c4a -ClocExe <workspace>/.tools/cloc/2.10/cloc.exe。首次本机Perl locale不支持C.UTF-8，改用LC_ALL/LC_CTYPE/LANG=C后原工具通过，未替换计数口径。

每格：baseline → result (delta)。未分类为0，无静默归类。

| Scope | Language | Files | Blank | Comment | Code |
|---|---|---:|---:|---:|---:|
| total | JSON | 281 → 282 (1) | 0 → 0 (0) | 0 → 0 (0) | 125984 → 126022 (38) |
| total | Lua | 119 → 119 (0) | 413 → 413 (0) | 828 → 828 (0) | 13219 → 13219 (0) |
| total | MATLAB | 186 → 186 (0) | 1066 → 1066 (0) | 2053 → 2053 (0) | 19701 → 19701 (0) |
| total | PowerShell | 150 → 150 (0) | 1100 → 1100 (0) | 1195 → 1195 (0) | 46113 → 46113 (0) |
| total | Python | 1419 → 1435 (16) | 32657 → 32905 (248) | 42260 → 42461 (201) | 394041 → 396011 (1970) |
| total | SIMION GEM | 10 → 10 (0) | 26 → 26 (0) | 51 → 51 (0) | 214 → 214 (0) |
| total | TOML | 1 → 5 (4) | 10 → 43 (33) | 2 → 2 (0) | 58 → 219 (161) |
| total | YAML | 2 → 2 (0) | 8 → 8 (0) | 20 → 20 (0) | 506 → 506 (0) |
| total | SUM | 2168 → 2189 (21) | 35280 → 35561 (281) | 46409 → 46610 (201) | 599836 → 602005 (2169) |
| production | JSON | 258 → 259 (1) | 0 → 0 (0) | 0 → 0 (0) | 42302 → 42340 (38) |
| production | Lua | 99 → 99 (0) | 333 → 333 (0) | 703 → 703 (0) | 11141 → 11141 (0) |
| production | MATLAB | 118 → 118 (0) | 526 → 526 (0) | 1462 → 1462 (0) | 12164 → 12164 (0) |
| production | PowerShell | 138 → 138 (0) | 1037 → 1037 (0) | 1149 → 1149 (0) | 44012 → 44012 (0) |
| production | Python | 673 → 685 (12) | 16622 → 16796 (174) | 11480 → 11588 (108) | 181604 → 182893 (1289) |
| production | SIMION GEM | 10 → 10 (0) | 26 → 26 (0) | 51 → 51 (0) | 214 → 214 (0) |
| production | TOML | 1 → 5 (4) | 10 → 43 (33) | 2 → 2 (0) | 58 → 219 (161) |
| production | YAML | 2 → 2 (0) | 8 → 8 (0) | 20 → 20 (0) | 506 → 506 (0) |
| production | SUM | 1299 → 1316 (17) | 18562 → 18769 (207) | 14867 → 14975 (108) | 292001 → 293489 (1488) |
| tests | JSON | 23 → 23 (0) | 0 → 0 (0) | 0 → 0 (0) | 83682 → 83682 (0) |
| tests | Lua | 20 → 20 (0) | 80 → 80 (0) | 125 → 125 (0) | 2078 → 2078 (0) |
| tests | MATLAB | 68 → 68 (0) | 540 → 540 (0) | 591 → 591 (0) | 7537 → 7537 (0) |
| tests | PowerShell | 12 → 12 (0) | 63 → 63 (0) | 46 → 46 (0) | 2101 → 2101 (0) |
| tests | Python | 746 → 750 (4) | 16035 → 16109 (74) | 30780 → 30873 (93) | 212437 → 213118 (681) |
| tests | SUM | 869 → 873 (4) | 16718 → 16792 (74) | 31542 → 31635 (93) | 307835 → 308516 (681) |

完整过滤口径（由原工具报告，以下仅格式化其数值，未自行计行）：

```text
FILTER=extensions=.py,.m,.ps1,.lua,.gem,.fly2,.json,.toml,.yml,.yaml,.c,.h,.cc,.cpp,.cxx,.hpp,.cs,.java,.js,.jsx,.ts,.tsx,.go,.rs,.rb,.php,.swift,.kt,.kts,.sh,.bash,.zsh,.bat,.cmd;excluded_components=.git,.venv,.tmp,artifacts,generated,vendor,vendors,third_party,third-party,thirdparty,run,runs;excluded_lifecycle_paths=any/docs/history/**|root/scratch/**|artifacts/projects/<project>/(archive|scratch)/**;language_overrides=.m:MATLAB|.fly2:Lua|.gem:SIMION_GEM;production=execution_profile_entrypoint|run_*.ps1|verify_*.ps1|tests/support(non-test-named);tests=fixture|test_support|testing_support_path|test_*.(py|ps1|m|lua)|*_test.py|tests_boundary/*_fixtures.py|tests/**/__init__.py|*Test.m|*.Tests.*;unclassified=other_code_below_test_or_tests_path;worktree_source=git_tracked_plus_nonignored_untracked
```


## B 前收尾（2026-11-26，本轮不启动 B）

对照交付 `dad49d1c9049a5c3ba349003af4998d50ec9082e`；开工 HEAD 与此相同，分支
`task/architecture-migration-20261126` 跟踪同名 origin 分支，无后续提交。
原有未跟踪 `artifacts/` 保留；开工时要求不改历史研究资产、不合并、不推送（后续推送授权见最终交付）。本节是本轮接续入口，
上文 A/P4 的原始结果保持原义，不能把本轮定向复验外推成 Owner/P4 全门禁通过。

### 1. 计算写入者失联

已完成：`storage/store.py:run_writer/recover_interrupted_runs` 使用原 OS 文件锁机制，
`reference_tracing.run_recipe` 从 running 前到发布/异常收尾持锁。只有取得原随机 token 锁且
尚无 publishing/ready 记录的 running 才变为 failed，原因明确为 writer interrupted before publication。
原 ID、冻结输入、部分 work 字节保留，`run_status.work_path` 可查询；不生成终态、不发布成功缓存。
无 token 的旧 running 保守保留待调查。claim/预留经原 recover_controls 释放；活 writer、已发布结果不变。
已校验的 publishing 恢复可消除此前发布 I/O 异常留下的 failed 状态，以 manifest 的真实状态收尾。

验证：`.venv/Scripts/python.exe -m unittest tests.contracts.test_artifact_store -q`，17 项 PASS（3.735 s）；
真实 spawn 短子进程在写入后/发布前被 terminate，死/活 writer 对照、清单及 SHA-256 不变、无捏造终态、
精确控制释放、再次 reserve、ready 不回退、二次恢复无变化及原 publishing 恢复均通过。
`.venv/Scripts/python.exe -m unittest tests.contracts.test_reference_workflow -v`，5 项 PASS（5.657 s）；
正常发布/失败/取消、queued 准入失败、复用、GC、缺件局部重算接线仍通过。
Store 两个改动文件 Ruff PASS。测试临时根自动清理；未触碰真实研究产物。

剩余旧消费者仍为上文旧 owner/原生链清单，本轮只接入 reference_tracing；
下一步处理同一次运行的 TOML 单次读取，再处理有证据支持的旧资产读取边界。


### 2. 作者配方单次读取

第 1 项代码/证据已提交 `c656c647`。本单元在现有 `recipes.reference.load_recipe(path)` 中单次
`read_bytes`，用该快照解析十进制 TOML，返回 SimulationRecipe.source_bytes；resolved-only 构造没有来源快照。
`reference_tracing.run_recipe` 用该份字节归档，provenance 哈希来自这份冻结文件，不再重读外部作者路径。
科学身份仍来自原 resolved 投影，来源字节不进入 task key；label-only 仍命中科学缓存。

`.venv/Scripts/python.exe -m unittest tests.contracts.test_reference_recipe tests.contracts.test_reference_workflow -v`：
12 项 PASS（6.794 s），其中可控 read_bytes hook 在首次外部读取后将 E 从 2000 改为 4000 V/m，
确认首次只读一次且计算/归档/来源 SHA 全为旧值；下一次运行才使用新值。
两次轨迹事件均由独立匀加速公式核对（位置误差 <1e-10 m），后次实际更早到达，场缓存正确失效。
Ruff 四个改动 Python 文件 PASS，diff --check PASS。
已增强原安装验收的参考片段，核对 installed CLI 的 author/resolved/provenance 与来源字节，
并输出数值误差；直接 wheel 和 sdist 重建 wheel 的离仓验收留到第 3 项之后、同一最终代码提交运行。

剩余旧消费者与上文清单相同；下一步只做已取证的历史 common_ground 读取边界修复，不启动 B。


### 3. 历史 common_ground：已修并复验

第 2 项代码/证据提交 `55144d39`。旧基线的 KeyError 仍是原始失败事实；本轮新增的技术选择是：
仅在 `backends/comsol/paired_static_model.py` 的旧资产读取边界，按嵌套 composition plan 3
解释六键 renderer 绑定，现行 plan 5 保持规范角色；外层 plan 2 本身不能区分格式。
映射依据为现有 `backends/simion/tof_electrode_mapping.py` 的版本化前端协议与冻结 electrical ON 表，
grid2 明确为 exit grid，不是第二中间网格。仅适用 three_zone_square 的 OA-only 域，
不宣称整个装配 ground 等价，不支持无证据的 plan 4。

源 plan 和 export consumer plan 即使无 expected_plan 也校验：五角色、接地、环 ID 顺序/长度、
唯一正整数、完整有限电压与冻结 electrical 严格一致。缺字段、新旧混合、角色冲突、环列表不匹配、
未知版本均拒绝。新 writer 未增加旧格式，不改历史 manifest，不放宽物理校验，不恢复旧生产框架。

5 项定向测试 PASS（7.447 s）：新旧等价/拒绝夹具、原 saved-model BVP 测试、
`PairedPulsePreparationTests.test_actual_110745_all_100_states_use_original_235338_common_field`、
export-only 及平铺来源漂移。原失败方法现通过，100 个原始状态完整绑定原 235338 公共场；
测试禁止读取 MPH/PA，未运行 COMSOL/SIMION。改动文件 Ruff 和 diff --check PASS。
历史小证据复验 SHA-256 未变：235338 manifest
`10862ABF99C5D20A094E6FE40277D81D115059153F4FCE9D6E3DECAC1EAECE83`，plan
`26EDF6019898507E5A74C3792AF465FB3096816893F07AF1D70D2336E13EA49D`。

原 Owner-02 失败报告保留，本轮定向通过不能改写为完整 Owner 门禁通过。
剩余 P4 与旧消费者仍按原清单；B 前不再受该已复现 KeyError 阻塞。
下一步仅在固定最终代码提交运行两发行离仓参考链，再登记结果与 CLOC。


### 4. 最终代码与离仓交付

最终代码提交 `991feedb805fc8278394fc5cc036983c162601cf`，此前两个独立修复提交为
`c656c647`、`55144d39`。随后用户明确授权“从现在开始远端一直保持和本地一致”；
三个修复提交已普通推送到同名 origin 任务分支，远端 SHA 与本地代码 SHA 相同。
本节为后续纯证据文档提交，不改变通过验收的代码；完成后同样普通推送。
未合并 master、未改写远端历史。开工与验收结束的已有未跟踪 `artifacts/` 保持不动。

| 验证 | 结果 | 判据与范围 |
|---|---|---|
| Store | 17 PASS，3.735 s | 真实强杀、活进程、ready、控制释放、重复恢复、publishing 恢复 |
| 配方/参考 workflow | 12 PASS，6.794 s | 单次外部读取、突变后当前/下次隔离、独立匀加速 oracle、原正反例 |
| 历史 OA reader | 5 PASS，7.447 s | 新旧等价/拒绝、原 110745/235338 方法、saved model/export/flat provenance |
| 最终两发行离仓参考验收 | PASS，346.964 s | 同一代码提交的直接 wheel、sdist 重建 wheel；普通安装，非 editable |
| Ruff / staged 开发标准 / diff --check | PASS | 实际改动范围；不代替完整 Owner/P4 或科学资格 |

直接 wheel run `bf126413427e49b096e094c68ed4b397`；sdist 重建 wheel run
`f0855480c289496b80c020bcaac2b15e`。两臂均 N=1、detected=1、101 样本，succeeded + complete，
公共 CLI 冷读统计一致、第二次运行场和批次实际复用，author/resolved/provenance 对账通过。
共同作者 SHA-256 为 `D8CC1F3B06C0F394D04D110591AB806166176E6904953584406A010CEF97CD1F`。
事件时间均 `9.185857056658535e-7 s`；独立匀加速解析解事件误差 `1.1540919197546408e-16 s`，
轨迹最大位置误差 `8.673617379884035e-18 m`（既有判据分别 <5e-15 s、<1e-10 m，未放宽）。
源树离线、已安装模块 origin、清除 PYTHONPATH/PYTHONHOME、隔离解释器均通过；
HEAD/index/status 和 3206 文件清单不变，清单 SHA-256
`d94593eec2bd34a7d60b4f7c0ba8daa33eb8b7d99bd6bfb5f23b0fbf6eec1003`。

实际运行的复现入口（仓库根、锁定环境；安装验收内部在仓库外执行公共 CLI/API）：

```powershell
.venv/Scripts/python.exe -m unittest tests.contracts.test_artifact_store -q
.venv/Scripts/python.exe -m unittest tests.contracts.test_reference_recipe tests.contracts.test_reference_workflow -v
$readerTests = @(
  'tests.workflows.paired_accelerator.test_paired_accelerator_static_field_execute.PairedStaticExecutionTests.test_versioned_oa_voltage_projection_rejects_ambiguous_inputs',
  'tests.workflows.paired_accelerator.test_paired_accelerator_static_field_execute.PairedStaticExecutionTests.test_saved_solution_requires_bound_completion_bvp_and_backend',
  'tests.workflows.paired_accelerator.test_paired_accelerator_pulse_preparation.PairedPulsePreparationTests.test_actual_110745_all_100_states_use_original_235338_common_field',
  'tests.workflows.paired_accelerator.test_paired_accelerator_pulse_preparation.PairedPulsePreparationTests.test_export_only_source_flattens_original_model_and_binds_own_simion_plan',
  'tests.workflows.paired_accelerator.test_paired_accelerator_pulse_preparation.PairedPulsePreparationTests.test_export_source_rejects_bvp_or_flat_origin_drift'
)
.venv/Scripts/python.exe -m unittest @readerTests -v
.venv/Scripts/python.exe -m unittest tests.contracts.test_installed_scientific_core.InstalledScientificCoreTests.verify_reference_delivery -v
```

测试保留证据位于主机 Git 树外 `msplatform-artifacts/architecture-a-closeout-20261126/`：
`991feedb-installed.log`、`991feedb-cloc.log`、`991feedb-verification.json` 和
`991feedb-acceptance/acceptance.json`（含来源清单与三个发行文件摘要）。
临时安装工作区 `installed-scientific-core-yxmty_pg` 已由测试正常清理，可由上述入口重建；
释放字节数未测量。此前 A 独立交付环境及真实研究产物未清理。

本轮第 1、2 项验收完成，第 3 项为**已修并复验**。未执行完整 Changed/Owner/Repository/P4，
未重跑无关门禁、大型模拟、商业求解、GUI/CAD或 Formal 验证；原失败记录与其他 P4 残项保留。
剩余旧消费者和 B/C 入口仍见上文“活动旧消费者与退役入口”，M06–M08 未开始。
本轮三项没有未决实施选择；B 开工仍须另行授权，沿执行包既定默认方案和上述真实消费者清单推进。
若 B 将引入 queued 重新派发或原生后代执行，须在那个边界先处理相应合同：
当前 writer 登记后、mark_running 前被杀仍属 queued，旧 writer 行不会被本恢复入口清理并续用；
没有 writer token 的历史 running 也不能据 PID/超时自动判死。原生消费者须各自持权，
不能外推当前同步参考进程的锁保护。`recover_publications` 仍要求管理员确认 writer 停止并独占操作。

### 本轮 CLOC 对账

CLOC 2.10：`dad49d1c9049a5c3ba349003af4998d50ec9082e` →
`991feedb805fc8278394fc5cc036983c162601cf`。证据文档提交只改 Markdown，代码计数不变。
实际命令（LC_ALL/LC_CTYPE/LANG=C）：

```powershell
tools/repository/report_cloc_delta.ps1 -Base dad49d1c9049a5c3ba349003af4998d50ec9082e -Current 991feedb805fc8278394fc5cc036983c162601cf -ClocExe <workspace>/.tools/cloc/2.10/cloc.exe
```

原工具 CLOC_DELTA=PASS；未分类 0。每格为 baseline → result (delta)，数值直接格式化自原工具，不另行计行。

| Scope | Language | Files | Blank | Comment | Code |
|---|---|---:|---:|---:|---:|
| total | JSON | 282 → 282 (0) | 0 → 0 (0) | 0 → 0 (0) | 126022 → 126022 (0) |
| total | Lua | 119 → 119 (0) | 413 → 413 (0) | 828 → 828 (0) | 13219 → 13219 (0) |
| total | MATLAB | 186 → 186 (0) | 1066 → 1066 (0) | 2053 → 2053 (0) | 19701 → 19701 (0) |
| total | PowerShell | 150 → 150 (0) | 1100 → 1100 (0) | 1195 → 1195 (0) | 46113 → 46113 (0) |
| total | Python | 1435 → 1435 (0) | 32905 → 32921 (16) | 42461 → 42493 (32) | 396011 → 396258 (247) |
| total | SIMION GEM | 10 → 10 (0) | 26 → 26 (0) | 51 → 51 (0) | 214 → 214 (0) |
| total | TOML | 5 → 5 (0) | 43 → 43 (0) | 2 → 2 (0) | 219 → 219 (0) |
| total | YAML | 2 → 2 (0) | 8 → 8 (0) | 20 → 20 (0) | 506 → 506 (0) |
| total | SUM | 2189 → 2189 (0) | 35561 → 35577 (16) | 46610 → 46642 (32) | 602005 → 602252 (247) |
| production | JSON | 259 → 259 (0) | 0 → 0 (0) | 0 → 0 (0) | 42340 → 42340 (0) |
| production | Lua | 99 → 99 (0) | 333 → 333 (0) | 703 → 703 (0) | 11141 → 11141 (0) |
| production | MATLAB | 118 → 118 (0) | 526 → 526 (0) | 1462 → 1462 (0) | 12164 → 12164 (0) |
| production | PowerShell | 138 → 138 (0) | 1037 → 1037 (0) | 1149 → 1149 (0) | 44012 → 44012 (0) |
| production | Python | 685 → 685 (0) | 16796 → 16804 (8) | 11588 → 11609 (21) | 182893 → 182981 (88) |
| production | SIMION GEM | 10 → 10 (0) | 26 → 26 (0) | 51 → 51 (0) | 214 → 214 (0) |
| production | TOML | 5 → 5 (0) | 43 → 43 (0) | 2 → 2 (0) | 219 → 219 (0) |
| production | YAML | 2 → 2 (0) | 8 → 8 (0) | 20 → 20 (0) | 506 → 506 (0) |
| production | SUM | 1316 → 1316 (0) | 18769 → 18777 (8) | 14975 → 14996 (21) | 293489 → 293577 (88) |
| tests | JSON | 23 → 23 (0) | 0 → 0 (0) | 0 → 0 (0) | 83682 → 83682 (0) |
| tests | Lua | 20 → 20 (0) | 80 → 80 (0) | 125 → 125 (0) | 2078 → 2078 (0) |
| tests | MATLAB | 68 → 68 (0) | 540 → 540 (0) | 591 → 591 (0) | 7537 → 7537 (0) |
| tests | PowerShell | 12 → 12 (0) | 63 → 63 (0) | 46 → 46 (0) | 2101 → 2101 (0) |
| tests | Python | 750 → 750 (0) | 16109 → 16117 (8) | 30873 → 30884 (11) | 213118 → 213277 (159) |
| tests | SUM | 873 → 873 (0) | 16792 → 16800 (8) | 31635 → 31646 (11) | 308516 → 308675 (159) |

完整过滤口径：

```text
FILTER=extensions=.py,.m,.ps1,.lua,.gem,.fly2,.json,.toml,.yml,.yaml,.c,.h,.cc,.cpp,.cxx,.hpp,.cs,.java,.js,.jsx,.ts,.tsx,.go,.rs,.rb,.php,.swift,.kt,.kts,.sh,.bash,.zsh,.bat,.cmd;excluded_components=.git,.venv,.tmp,artifacts,generated,vendor,vendors,third_party,third-party,thirdparty,run,runs;excluded_lifecycle_paths=any/docs/history/**|root/scratch/**|artifacts/projects/<project>/(archive|scratch)/**;language_overrides=.m:MATLAB|.fly2:Lua|.gem:SIMION_GEM;production=execution_profile_entrypoint|run_*.ps1|verify_*.ps1|tests/support(non-test-named);tests=fixture|test_support|testing_support_path|test_*.(py|ps1|m|lua)|*_test.py|tests_boundary/*_fixtures.py|tests/**/__init__.py|*Test.m|*.Tests.*;unclassified=other_code_below_test_or_tests_path;worktree_source=git_tracked_plus_nonignored_untracked
```


## 批次 B（2026-11-27）：B0–B6 同一 Goal 连续实施

### 开工与输入

用户明确启动批次 B。开工 HEAD `a9d76aa4dcdbaf8099c9ce5aa0585d6fce18c3be` 与 B 执行包审计一致，
无相关后续增量；任务分支 `task/architecture-migration-20261126` 跟踪同名 origin，远端同步授权继续。
只有原有未跟踪 `artifacts/`，保留不动。禁止 reset、主线合并和历史改写。

已按顺序读取外部 `ms_phase_b_execution_20261126/start_agent_B.md`、acceptance_report_A.md、
implementation_plan_B.md、verification_evidence.json，再读 goal_prompt_B.md；证据索引全部文件大小/哈希核对通过。
只创建一个 active Goal：完整 goal_prompt_B 原文加完整计划路径绑定；工具目标字段最多4000字符，
15181字符的完整计划不能直接拼入目标字段，已全文读取且 B0–B6/BA01–BA15 全范围适用，不削减任务。
Goal与执行提示词是同一项工作；不只完成B0就结束，不自动加入C/M06–M08。

| 外部输入 | SHA-256 |
|---|---|
| start_agent_B.md | 6dff4ab3eea14aa574dc8372178ea47401ddc7e72fa3ce7f4df187bdeabc3664 |
| goal_prompt_B.md | 19a71f5ddbecc040f3da92fc6067f0e2ad7370db77818607a715b175b8235733 |
| implementation_plan_B.md | 102488c5782cde85e0068b0851e76ed77c4072185d3693565085519bffc6ddb7 |
| acceptance_report_A.md | 62d592da32ed98fbc9885125ffdf129d04555ef32235f35ac62e49c24f579fb8 |
| verification_evidence.json | d16c619816445cea65e2b8a6d03e73451abcf762a250a2de05c0f065732ba62b |

A独立审计的37 unittest/36 PASS/1 Linux junction SKIP及四个B0反例是输入事实，不能当本轮修复PASS。
原三项A收尾已经解决，不重新立项；原评阅状态与本轮技术选择分别保留。

Agent 0：Goal、公共合同/CLI/workflow整合、迁移记录、Git串行与最终验收；
Agent 1：B0电荷/共面终止面；Agent 2：B0干净构建说明；Agent 3：B0存储；
Agent 4：只读B2/原生移植闭包。共同文件均明确唯一写入者；原生资源执行统一协调。

### B0-03：失败 GC 候选不阻塞后续准入

已实现 `storage/store.py:collect` 单次pass冻结候选身份，每个候选最多尝试一次；pending优先，
ready转pending仍在短事务复核pin/claim/必要引用。失败保留delete_pending与原因、不虚计释放、继续其他候选。
`reserve` 继续在回收后重读实际free决定准入；没有新GC或账本。

`.venv/Scripts/python.exe -m unittest tests.contracts.test_artifact_store -q`：19 PASS（4.584 s）。
新增可控 A删除失败/B足量成功后准入、pin/claim保护、全部失败每轮只尝试一次且零释放。
free是受控观测（0→6 B，准入需求5 B），不是对真实卷释放量的测量。原writer/publishing恢复仍通过。
对应两文件Ruff PASS。临时夹具自动清理，没有删除真实研究数据。

剩余：B0-01/02/04正在独立实施；之后立即进入B1公共合同、B2拆分/B3场源、B4原生链、B5 mass_scan、
B6旧执行退役/交付。当前旧消费者清单仍见上文，不声称B或BA01完成。CLOC将在该主题提交后按实际SHA核对。


### B0-01/02：电荷精确表示归一和共面竞争

已复核 `physics.normalize_charge_c`：保留既有binary64整数×e规范值和科学身份，精确接受该表示或
同一冻结十进制常量精确相乘后一次舍入的表示，不采用通用ULP窗口/相对容差。
±3的作者辅助charge_c=±4.806529902e-19 C归一到旧规范值±4.806529901999999e-19 C；
常量数值未升级，真实矛盾拒绝。author/resolved/tracer使用同一函数，实际输出初态采用规范值。

`tracing.preflight` 拒绝相同axis/精确位置的竞争终止面，与声明顺序无关；共面observation合法。
求解前将非终止observation排在terminal前，确保同根处的合法观测不会被终止截掉，两种作者顺序均验证。
不扩展为任意三维角点/切触算法改写；CLI validate/run均在昂贵执行前走同一预检。

`.venv/Scripts/python.exe -m unittest tests.contracts.test_reference_recipe tests.contracts.test_reference_tracing tests.contracts.test_reference_workflow -v`：
20 PASS；±1/±3的author/resolved/tracer/output，真实矛盾、竞争两顺序、合法观测两顺序及原参考闭环均通过。
Ruff与diff --check PASS。初版测试曾误认为terminal具有charge_c而得到4个KeyError，已按实际合同
核对initial电荷与终态一致性后通过，初版错误不作为生产失败或PASS。旧审计探针只作观察，不代替回归。
tracer实现摘要改变已进入现有批缓存键；物理规范值和版本化常量保持不变。

B0-03已提交/推送 `0873971a`；B0-04干净构建正在验证独立backend进程的可靠命令，尚未计通过。
下一步立即推进B1的既有Study/Assembly接线；B2只读闭包已确认OA本来只复用一次，不能重写第三套OA。


### B0-04：干净构建说明已验证；B0退出

`docs/TRACING.md` 改为固定已提交快照的git archive、干净Python3.11 venv、pyproject声明的
setuptools65.5.0/wheel0.38.4，并分别在两个独立Python backend进程构建wheel和sdist。
不再假定锁文件安装了build frontend。固定源 `a9d76aa4` 干净构建PASS：wheel5706249 B、
sdist4851908 B；主机小证据 `.tools/b0-04-build-evidence-20261127/build-evidence.json` 含来源/版本/摘要。
初次同进程连续调用退出0却将sdist写入source/bdist_wheel，已纠正文档并用全新快照重验；
初次部分构建不作为PASS。此项仅构建可复制性验证，不冒充本轮最终安装/native验收。

自动批准审查拒绝递归清理本次临时目录 `msplatform-b0-04-997974f7bbbc433abe14f3264bc55430`，
仅报告blocked by policy，无更具体原因；没有重试或换方式绕过。约1081448135 B逻辑文件仍保留，
未声称释放；都是本次可重建源码/venv/发行产物，不涉及既有研究数据。清理限制不是B原生资格PASS。

B0-01/02已提交/推送 `f0febc9e`；四项B0现在闭合，BA01只声明其实际验收范围。
B1共同合同沿现有StudyDefinition(component_requests/recipe/drive/physics/release/numerics)、
components.resolve_component和assembly.assemble，不另造第二Study/Assembly或CLI。
同一load_recipe将以版本化native作者配置绑定完整自包含Study JSON的path+SHA，单次读字节、冻结/归档依赖；
运行时不重读可变科学源。预检区分实现/主机/证据，不以parse成功代替native支持。

B2取证已确认实际仪器OA开口与standalone第一隙约束不同，必须由OA owner表达受验证的仪器机械输入；
OA↔下游连接须由真实端面/开口和位姿推导验证，不能伪造port、空连接或按同电位合并ground身份。
剩余旧消费者与原清单一致，B1–B6/BA02–BA15均在推进、尚未验收；下一步公共配方和独立组件合同。


### B1/B2 首个实体单元：版本化包含关系与真正下游 provider

已实现 `assembly/containment.py`、recipe2/plan6和interface4；旧recipe1/plan3–5、interface1–3原义保留。
ports为空只用于没有实际机械对接面的新接口；显式containment把实际成员AABB经刚体变换核验到
provider派生圆柱包络内，检查关系唯一/无环/连通和scope边界，不伪造端口/接触面。
`assembly/electrode_binding.py` 已允许group身份相同的interface3/4，仍以instance+group为唯一科学键，
OA ground与下游ground不合并。包络只证明包含，不表示无障碍、joint field正确或native资格。

独立 `components/single_reflection_tof` 只拥有飞管、双级reflectron与detector的真实下游输入；
下游公式从旧geometry_contract真实提取，旧复合reader委托同一owner，未复制第二套活跃物理公式。
OA仪器机械输入复用已存在的受版本/producer/壁开口校验的instrument投影，原standalone第一隙校验未放宽。
source→resolved→interface独立重算，伪造bounds拒绝。registry/依赖图/source_closure已同步。

独立oracle来自 `d55198ff7b4387ba54807906a23b96cd2c5bcb88` 的原geometry_contract源码，
源SHA256 `0b28054be43cd0b98feacfa01efd3c7b136873654a89bb641975c7d553c091c6`，
冻结于 `tests/contracts/fixtures/split_tof_legacy_projection.json`，非新实现自比。
45条电极完整属性/电压、detector面及局部范围逐值相等。原已有detector/OA屏蔽重叠
在点 `[58,0,-0.5] mm` 精确查询均interior；保持原几何，限制已写新组件PROJECT，未宣称无碰撞。

最终本单元命令：`.venv/Scripts/python.exe -m unittest tests.contracts.test_split_tof_provider
 tests.assembly.test_containment_layout tests.contracts.test_geometry_members
 tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_installed_geometry_provider
 tests.components.orthogonal_accelerator.analysis.test_bare_three_zone_component -q`：30 PASS（4.405 s）。
原assembly22项先前PASS；独立5项containment含变换/负例/版本隔离/电极scope。
对应生产/测试Ruff PASS。Agent5只读复核发现的v4电极绑定缺口和原同实现自比夹具均已修复。
B1配方/结果/native保护桥仍为未提交的独立单元，不把它们夹进本主题；真正compiler/source/drive/native
消费者闭包和BA03/04整体验收尚未结束。

主机工具预检：首次未提供Python选择而启动拒绝（不是工具/物理失败）；随后
`$env:SIMULATION_PYTHON_EXE=(Resolve-Path .venv/Scripts/python.exe).Path;
 pwsh -NoProfile -File tools/repository/verify_toolchain.ps1 -SkipSolidWorksProbe`
PASS，实际MATLAB R2025b探测True；SolidWorks文件基线检查、COM运行探测SKIPPED，未做CAD/GUI资格。
后续COMSOL仍须正式6.4/R2025b launcher与实际资源准入。

剩余：SIMION完整frontend/prepared/track正在迁移，三格native均未验证；COMSOL既有全仪器CPT为static ON，
OA-only gate不可套整仪器关掉常开反射场。新路径必须同模型保存OFF/ON两解，再组合背景+OA脉冲差场；
不能把独立MPH的withsol引用误当共同解，也不能用reader fixture冒充原生完成。B4实际host与Store prelaunch
接线、B5 mass_scan、B6旧执行退役继续，不停止Goal。


### B4 结果格式单元：原生出生与旧初态快照分开

`results/model.py:TraceResult` 成为同一 solver-neutral 结果对象；`tracing.TraceResult` 保持同一公开对象。
`results/particle_data.py` 增加显式 schema2/native_birth_verified，初态 primary_birth 与 schema1 的
unavailable_initial_snapshot 分离；没有把旧快照升级成出生证据。Parquet/HDF5/execution 的版本、frame、
clock、出生依据交叉核验；次级谱系仍明确不支持。真实出生须由各 native adapter 从实际初始化记录核验，
reader fixture 的显式标记不是原生资格。

定向命令 `.venv/Scripts/python.exe -m unittest tests.contracts.test_native_particle_data
 tests.contracts.test_reference_workflow tests.contracts.test_reference_tracing tests.contracts.test_native_recipe
 tests.contracts.test_reference_recipe -q`：27 PASS（10.717 s），包括合成schema2读写/篡改负例及原参考链。
本次结果主题只提交结果对象/格式、原公开重导出和相应边界声明；配方/后端/保护桥继续独立实施。
B3/4三格原生仍未执行，不把格式往返计为BA08。下一步接实际源/终态与同一公共CLI。

Agent3已修复尚未提交的native完成回执过早删除活holder控制问题，继续真实process-owner prelaunch绑定。
其临时测试目录 `C:/Users/Liao/AppData/Local/Temp/tmphou0uqsj` 清理同样被自动批准审查拒绝，仅有blocked
by policy，已停止重试；未声称释放容量。保留已知窗口的保守保护，不用裸PID/超时自动释放。


### B1 配方冻结单元

结果格式主题已提交/推送 `19c2d0ce`。`recipes/reference.py:load_recipe` 同一入口新增schema2 native作者配置，
`recipes/native.py` 只读一次显式path+SHA绑定的完整Study JSON；resolved内嵌原字节和来源哈希，并冻结小型clock/epoch资源。
validate仅从冻结bytes重编译现有components.resolve_component/assembly.assemble，不重读可变科学源。
assembly可读名由同一assembly_name生成器生成，名称、内容assembly_id和recipe_id分别表达；作者label/来源路径不入科学身份。
常量版本与vacuum在作者输入显式选择，resolved冻结public constants/gas dataset；不支持旧常量隐式升级、碰撞或自洽。
COMSOL数值采用其真实CPT控制maximum_step_us/relative_tolerance/absolute_tolerance，非把采样输出间隔冒作积分步长。

定向 `.venv/Scripts/python.exe -m unittest tests.contracts.test_native_recipe tests.contracts.test_reference_recipe -q`，
以及对应Ruff通过；此前结果/配方/reference联合27项PASS（10.717s），加入公共入口声明后boundary等27项PASS（18.904s）。
测试覆盖外部Study一次读取/变更后本run不变、SHA/冻结内容篡改拒绝、label/path身份稳定、缺显式数值/clock/源拒绝。
这里只交付解析冻结，不把parse成功当native支持；公共capability报告、真正运行、三组合新证据仍在整合。

旧消费者：原复合OA–TOF公开native入口的跨组件HandoffResult/state_relaunch/segmented_upstream仍需合并本轮守卫；
IP–MR及其他C链的合法续传和历史reader不全局禁用。下一步合并独立编译、实际birth源示例及同一CLI执行。


### B2/B3/B4 SIMION 软件消费者闭包与原始出生

配方冻结主题已提交/推送 `1d12e480`。分体模型现在由 `backends/simion/split_compiler.py` 编译，
`operations.build_geometry/prepare_model/solve_fields` 复用既有owner，`fields/native_plans/field_execution`
按真实独立OA/RF/TOF实例准备carrier_off、可选rf_reference和pulse_delta；同一parent域中的真实电极见证、
下游3PA优先级/电压/探测器面保持。原parent域z_max的5.7e-14 mm舍入差采用既有32ULP边界规则，
原118×76×3201网格不变，实际缩域0.1mm仍拒绝。包络及准备通过不是joint场/无碰撞资格。

`tracking_execution/program/collection` 消费独立组件与实际首个RF（无RF时OA）的原birth和真实位姿；
保留全局实验时间，不在OA重新释放。旧复合与新split真实OA–TOF scope均拒绝HandoffResult（空也拒）、
state_relaunch及segmented_upstream；独立RF和C的IP–MR合法续传不变。统一结果适配在实际collection后，
从initialize/terminate/有限圆面观测核验原始ID/6D/记录；未证明detector面交叉不冒充detected，缺件明确incomplete。
trajectory product声明5个schema2科学数据文件，版本证据取实际Windows executable固定资源并核对文件身份。

官方依据：SIMION [global segment](https://simion.com/info/workbench_program_extensions.html#sim-segment-global)、
[time](https://simion.com/info/time.html)、[roadmap](https://simion.com/info/roadmap.html)，2026-11-27查阅，
本机8.2.0.11；ion_time_of_flight包含TOB，age另减birth，不能再次加birth；segment_global适用8.2。
此次仍未执行SIMION Refine/Fly，Lua/合成日志只证明声明的软件边界。

`ion_release/dotnet_box.py` 注册box策略并直接复用旧唯一 .NET RNG/ION11 generator；保留.8E实际输入精度，
原generator文件未改。显式选择public u/e转换为canonical速度，尚未证明与SIMION initialize速度等值；
旧OA兼容u和旧COMSOL舍入e没有偷偷替换为新值。两/三组件作者例已冻结原几何、域/网格、V(t)、clock；
OA N=3是原算法N1000的确定前缀，原ION11三行CRLF SHA256 47dead2ebc4d21dfd87244bbc3c24baa1ea22ecdd0e63f16d620594c5cb5a757；
RF N=3为原100母群前缀。小N与新组合是本轮技术选择，不是原评阅批准或旧native资格。

本单元联合 `.venv/Scripts/python.exe -m unittest tests.contracts.test_split_tof_simion
 tests.contracts.test_split_tof_tracking tests.contracts.test_simion_particle_data
 tests.contracts.test_split_native_example tests.contracts.test_native_workflow -q`：20 PASS（6.291s）；
其中native_workflow公共入口尚为独立未提交整合，其他17项验证本主题的软件入口与负例。
对应生产/测试Ruff PASS；旧ION11四项PASS，原SIMION compiler/native-plan兼容15项曾PASS。
未启动商业软件，不把上述结果计为BA06/08/09整体验收。

实际COMSOL独立几何候选已由正式6.4/R2025b launcher完成build+冷开+owner发布：run_id
`20261127_012417__build__comsol__geometry-b9b8d5258ade`，manifest SHA256
50948D07CCD42623117A05AAB9CBD6D51EAB7D4A457B7E39B0F17413224FE4A5；来自冻结的WORKTREE源，
不伪称HEAD已验证。45 member/43电压group/5理想片；未求场、未CPT，owned_scope_unknown资源观测警告保留。
源记录位于本轮原生owner run。后续提交冻结后需按实际影响复验。

下一步B4：先补实际旧载荷跨阶段及原生后代防删保护，再启动SIMION公共链；原TTL/terminal读锁不能独自证明GC安全。
B5 mass_scan纯原语已测试，公共多物种执行仍未接入；COMSOL三格新求场/飞行与普通安装仍未完成。


### B 累计 CLOC（至SIMION软件闭包）
CLOC 2.10：`a9d76aa4dcdbaf8099c9ce5aa0585d6fce18c3be` → `7091001768b8852f687af5b99b5d8fd4e358d3a6`，PASS，unclassified=0。
实际命令：`tools/repository/report_cloc_delta.ps1 -Base a9d76aa4dcdbaf8099c9ce5aa0585d6fce18c3be -Current 70910017 -ClocExe C:/Users/Liao/mass_spectrometry/.tools/cloc/2.10/cloc.exe`；LC_ALL/LC_CTYPE/LANG=C。
结果来自指定提交；执行时WORKTREE有并行未提交改动，未将其计入指定SHA。表格直接格式化工具输出。

| Scope | Language | Files | Blank | Comment | Code |
|---|---|---:|---:|---:|---:|
| total | JSON | 282 → 288 (6) | 0 → 0 (0) | 0 → 0 (0) | 126022 → 129000 (2978) |
| total | Lua | 119 → 119 (0) | 413 → 413 (0) | 828 → 828 (0) | 13219 → 13219 (0) |
| total | MATLAB | 186 → 186 (0) | 1066 → 1066 (0) | 2053 → 2053 (0) | 19701 → 19701 (0) |
| total | PowerShell | 150 → 150 (0) | 1100 → 1100 (0) | 1195 → 1195 (0) | 46113 → 46113 (0) |
| total | Python | 1435 → 1456 (21) | 32921 → 33131 (210) | 42493 → 42597 (104) | 396258 → 398704 (2446) |
| total | SIMION GEM | 10 → 10 (0) | 26 → 26 (0) | 51 → 51 (0) | 214 → 214 (0) |
| total | TOML | 5 → 7 (2) | 43 → 45 (2) | 2 → 2 (0) | 219 → 251 (32) |
| total | YAML | 2 → 2 (0) | 8 → 8 (0) | 20 → 20 (0) | 506 → 506 (0) |
| total | SUM | 2189 → 2218 (29) | 35577 → 35789 (212) | 46642 → 46746 (104) | 602252 → 607708 (5456) |
| production | JSON | 259 → 264 (5) | 0 → 0 (0) | 0 → 0 (0) | 42340 → 44385 (2045) |
| production | Lua | 99 → 99 (0) | 333 → 333 (0) | 703 → 703 (0) | 11141 → 11141 (0) |
| production | MATLAB | 118 → 118 (0) | 526 → 526 (0) | 1462 → 1462 (0) | 12164 → 12164 (0) |
| production | PowerShell | 138 → 138 (0) | 1037 → 1037 (0) | 1149 → 1149 (0) | 44012 → 44012 (0) |
| production | Python | 685 → 698 (13) | 16804 → 16929 (125) | 11609 → 11668 (59) | 182981 → 184350 (1369) |
| production | SIMION GEM | 10 → 10 (0) | 26 → 26 (0) | 51 → 51 (0) | 214 → 214 (0) |
| production | TOML | 5 → 7 (2) | 43 → 45 (2) | 2 → 2 (0) | 219 → 251 (32) |
| production | YAML | 2 → 2 (0) | 8 → 8 (0) | 20 → 20 (0) | 506 → 506 (0) |
| production | SUM | 1316 → 1336 (20) | 18777 → 18904 (127) | 14996 → 15055 (59) | 293577 → 297023 (3446) |
| tests | JSON | 23 → 24 (1) | 0 → 0 (0) | 0 → 0 (0) | 83682 → 84615 (933) |
| tests | Lua | 20 → 20 (0) | 80 → 80 (0) | 125 → 125 (0) | 2078 → 2078 (0) |
| tests | MATLAB | 68 → 68 (0) | 540 → 540 (0) | 591 → 591 (0) | 7537 → 7537 (0) |
| tests | PowerShell | 12 → 12 (0) | 63 → 63 (0) | 46 → 46 (0) | 2101 → 2101 (0) |
| tests | Python | 750 → 758 (8) | 16117 → 16202 (85) | 30884 → 30929 (45) | 213277 → 214354 (1077) |
| tests | SUM | 873 → 882 (9) | 16800 → 16885 (85) | 31646 → 31691 (45) | 308675 → 310685 (2010) |

完整过滤口径：

```text
FILTER=extensions=.py,.m,.ps1,.lua,.gem,.fly2,.json,.toml,.yml,.yaml,.c,.h,.cc,.cpp,.cxx,.hpp,.cs,.java,.js,.jsx,.ts,.tsx,.go,.rs,.rb,.php,.swift,.kt,.kts,.sh,.bash,.zsh,.bat,.cmd;excluded_components=.git,.venv,.tmp,artifacts,generated,vendor,vendors,third_party,third-party,thirdparty,run,runs;excluded_lifecycle_paths=any/docs/history/**|root/scratch/**|artifacts/projects/<project>/(archive|scratch)/**;language_overrides=.m:MATLAB|.fly2:Lua|.gem:SIMION_GEM;production=execution_profile_entrypoint|run_*.ps1|verify_*.ps1|tests/support(non-test-named);tests=fixture|test_support|testing_support_path|test_*.(py|ps1|m|lua)|*_test.py|tests_boundary/*_fixtures.py|tests/**/__init__.py|*Test.m|*.Tests.*;unclassified=other_code_below_test_or_tests_path;worktree_source=git_tracked_plus_nonignored_untracked
```
classifier SHA256=d3abfc94e920066445561b696c76131b43eab9713a0cbcb9e2c1270ba7136952；language definition SHA256=985e60f06bd8981c36966a0895cccfccd182fd625c79eb6ae94b65a12c5508a6。
日志存本轮外部证据根 `70910017-cloc.log`。后续native生命周期/公共运行/COMSOL主题尚未计入，最终交付按最终实际SHA再累计。


### B4 跨阶段原生资产读取保护

`execution/native_source_guard.py:guard_native_source` 按显式真实owner root和expected_kind，
在既有terminal共享锁/容量decision锁的建立窗口冷读原manifest与owner，再对manifest/run_config/产品data逐文件
使用既有guarded_file_identity，持防写/防删OS句柄至context退出；不引入第二GC/TTL租约，也不接管旧payload删除权。
terminal共享锁本身不能挡旧GC：已真实子进程证明同时仍可取capacity decision锁；不能误称它是PA保护。
正常跨阶段保护与native后代保护不同，后者仍需PS owner自行持有完整不可变输入句柄。
既有source lease仍避免账本先标pending的管理争用，遇pending不猜测修账，失败关闭或按原owner重算。

`.venv/Scripts/python.exe -m unittest tests.execution.test_native_source_guard -q` 两项PASS；
真实Windows小fixture子进程对manifest/run_config/payload写入/删除，以及原remove_recorded_files删除均被拒绝，
context退出后允许；错root/kind/散列拒绝。生产/测试Ruff PASS。
加入公共workflow/mass_scan/reference定向联合18项PASS（11.248s），仍无商业工具调用。
helper首次保护包含原reader与guard的两次大文件hash，尚未测性能，未为优化放松信任边界。
下一步同一CLI运行将持此guard直到下游接管和SI结果复制完成；原native子进程持权接线由Agent3继续独立验证。


### B5 物种母群与归并单元（公共原生执行仍在整合）

`workflows/mass_scan.py` 复用唯一sample_release：canonical_mass_scan_request仅组合非空species_requests，
质量/电荷/N/分布仍来自各原release_spec，不复制第二套物种权威。物种唯一，同epoch，显式粒子ID全局唯一；
缺省/None ID按物种顺序避开所有显式ID确定分配，权重局部映射冻结为全局映射，样本N与物理权重分开。
`recipes/native.py` 同Study release入口接受该版本化集合，每个源/clock/显式控制分别校验；
COMSOL原生出生比较的SI容差必须作者显式声明，不用输出采样间隔替代积分控制。

merge_mass_scan只归并已成功完整批、保留真实ID与各6D/事件/轨迹，拒绝缺终态/外来身份/重复/混合谱系；
analyze_mass_scan独立报告各species原始和加权检测率，0-hit和1-hit可作为完整科学负结果，
峰统计/标定不足给not_applicable，不将分析准入倒灌成追踪失败，也未假称实际拟合已执行。
实际失败/缺件不能用零命中掩盖。各批frame/clock由运行owner在归并前验证，TraceResult本身没有伪造元数据。

mass_scan定向5项及Ruff PASS，含单物种、不等N、同mass +1/+2、权重、null/显式ID、混合clock、
0/1-hit、缺件/重复与schema2冷读；native_recipe+native_workflow联合16项PASS（5.622s）。
其中nativeworkflow新公共调度仍未提交，本主题软件原语不代表真实+1/+2原生完成或BA12全通过。
下步同一run_recipe按物种完整批运行，共享实际场依赖、缺批局部重算，之后以真实小N+1/+2闭合。

COMSOL后续工程probe（WORKTREE源）固定几何/5mm mesh实际6,277,920元素；已知5m工程守卫在求场前拒绝，
run `20261127_013605__sim__comsol__pulse-basis-baa1c658928b`，peak快照约4,927,029,248 B，
owned_scope_unknown限制仍保留。没有OFF/ON解，没有CPT；mesh元素不是节点或DOF，不拿默认二阶推断冒实测。


### B4 当前接线与原生运行恢复入口（继续Goal）

当前已提交/推送到 `7b48a0fe`，前一读取保护提交为 `d0c7cbbf`，未合并主线。
原有artifacts保留。以下是进行中事实，不作为批次完成：

- Agent3单worker真实host prelaunch ACK/worker登记/持久completion已冻结；父controller被杀仍保护，
  正常/非零退出/登记前死亡/nonce错拒绝均实际小进程测试；新增public recover_controls自动重读原私有work回执，
  recover_interrupted_runs可收尾，坏回执原因可查询且保护保留。Store19 PASS；native首次8/9的唯一错误文案断言已修，
  对该真实10.600s用例单独重验PASS，另一登记前死亡用例PASS，不重复无关完整suite。
  PS现在即便有Python immutable_input_session仍自行持原source防删句柄；真实父死后源PA不能unlink，worker结束后可删。
  sourceguard/前端field精确读输入已补，working/refine私有写目标不误加immutable。
  原生group尚失败关闭，未验group副本留工作区外.tools/native-group-wip-20261127，不能把单worker外推group。
- Agent2/5双基场适配现使用两个真实OFF/ON解，Eoff+gate*(Eon−Eoff)保留常开反射场；共享reader验证同MPH的两个
  独立solution/dataset/request/coldread/mesh/vacuum/真实producer product，18项软件合同PASS。
  五槽世界background PA未闭合，public scalar admission仍拒绝，不让PA联集之外静默零场；Agent4正在复用原neutral机制。
  split模型native_drive_rows的JSON顺序漂移已规范排序并重编译精确等值，尚待独立提交。
- 新native_tracing同一CLI/run_recipe的schema2公共执行仍WORKTREE，单次作者bytes/冻结Study/clock、分阶段Store小引用缓存、
  原owner exact product文件guard、全母群schema2重读、多物种批及分析准入已接，18项workflow/mass/reference/sourceguard联合PASS。
  增强preflight实际走tracking planner，拒绝无RF装配中的RF专属数值；新增cache kind必填/完整性/clock资源/原生资源字节身份。
  新CLI还没有真实完成run，COMSOL helper已新增且正在整合；不宣称BA02/06/09/12/15全通过。
- COMSOL独立几何与未求解模型真实冷开PASS；100万/500万工程mesh上限两次均在Compute前停止，第二次实测6,277,920元素。
  固定5mm网格、阶次/BVP不变的7m上限新run `20261127_014602__sim__comsol__pulse-basis-82a20bcf1fb3` 已通过mesh守卫，
  mesh_facts独立事实文件先关闭保存，仍在求场。最新单点COMSOL14.24GiB/MATLAB1.26GiB/系统可用8.16GiB，接近16GiB树预算，
  原owner保留守卫；曾出现owned_scope_unknown，未证明全程资源观测完备，不扩大预算或伪称求场成功。
  若明确越限且owner未行动，须沿受管取消/drain保留失败；不得裸杀Python后声称native已停。

恢复后先核对上述7m native实际状态/证据与当前Git差异，接Agent3冻结单元、COMSOL公共helper，补完整世界carrier再跑SIMION。
不重新做全仓P4，不重复已完成A/B0，不自动启动C/M06–M08。后续CLOC按实际提交累计（上一完整表至70910017）。


### 预算语义纠正与单worker原生生命周期单元

Agent0此前将16GiB工程工作集观测预算误认为硬停止条件，指示过早结束7m run。
已重新完整核对 DEVELOPMENT_STANDARDS 6节与 REPOSITORY_OPERATIONS 资源观察：预算越限只告警，
健康原生进程应自然完成，只有中央策略确认持续物理危险才可危险停止。原资源代码和期望测试没有改成硬停。
`20261127_014602__sim__comsol__pulse-basis-82a20bcf1fb3` 实际由Agent人为中断，
owner随后确认writers_stopped/正式host release；17,417,613,312B峰值是同时观测值，
但该越工程预算不构成模型/solver失败或发布禁令。旧记录原样保留，不能改写为物理失败或PASS。
本次没有合格field，无CPT；未确认recovery不用于伪checkpoint。纠正性同网格/BVP/阶次/精度新run
`20261127_015508__sim__comsol__pulse-basis-fd136b758ffa` 已启动，不因预算告警/unknown杀健康solver。

本单元实现入口：storage/store.py 的claim_token/bind_native_controls/record_native_worker/complete_native_controls，
execution/native_artifact_controls.py 的scope与真实持久receipt验证，原processes/process_owner/resources以及
RunSession的明确operation_id接线。native启动前原host grant+nonce ACK、启动后登记确切creation identity并ACK；
controller死亡不放行未启动工作，已启动工作保护延续至原owner/drain/非inherited release正式证明。
原work中留host/ACK/worker/receipt事实；public recover_controls/interrupted_runs自动只查已登记私有work并幂等对账，
坏回执不释放、native_recovery_issues可查询。complete不删活holder跨stage控制，holder最终退出/OS token才释放。
没有超时/裸PID失联判死，没有新调度器/daemon/第二资产owner。

PS即便接到Python immutable session，也自行用原Protect-ImmutablePaSource持精确输入防写/防删句柄，
到native后代drain结束才释放；field_worker与field workbench补全既有owner的真实source输入清单。
原始raw/parent保护，工作私有PA保持可写。controller正常跨阶段由已提交guard_native_source补足。

验证：Store19 PASS（5.366s）；native单worker9项首次8 PASS，仅坏nonce文案断言过严失败，
修正后对应真实controller强杀/自动恢复10.600s用例PASS；另一登记前死亡自动恢复已PASS。
此前单worker/Store/原process联合29 PASS（48.538s）、非零exit3真实例13.482s PASS；
最新field输入+session父死源防删+future geometry四项12.235s PASS；相关Ruff PASS。
独立静态审查未发现被guard源PA同阶段原生写回，未把静态审查当Refine/Fly证据。
此前直接field suite无enclosing GATE且文件编辑中得到1 ERROR，不作为当前验收；必要GATE后续相称补跑。

限制：本提交只单worker和原生文件生命周期，scope下group明确未实现，副本保留外层.tools待下一主题；
不是BA09全部闭合。SIMION真实Refine/Fly、COMSOL真field/CPT、wheel/sdist新链离仓仍待完成。

### B 原生求场事实与失败收尾修复（80f0164d → 本主题提交）

纠正性 run `20261127_015508__sim__comsol__pulse-basis-fd136b758ffa` 的 OFF/ON 两次原生
Compute 均实际完成：6,277,920 mesh elements、各9,363,200 DOF，共存 MPH 3,082,205,877 B。
Python 后验拒绝 MATLAB JSON 的精确整数浮点表示 `6.27792E+6`；这不是原生求解失败，原失败 manifest 不改写。
后续恢复只捕获现存输出身份并冷开校验，捕获时点显式记为失败 Python 校验之后；不能倒称旧输出已经发布封存。
工程 BVP 为有限外箱0 V、真空εr=1、mesh auto5/electrode_hmax5 mm，是新增 probe 技术选择，
不是 SIMION Neumann 同边值问题或数值收敛资格。owned_scope_unknown 的观测限制仍保留。

一次恢复因旧 verifier 只接受单 study 而原生退出1；期间 Agent1修改原 action 源，导致最终化又受阻。
这两项诊断均保留。新 owner 修复：确认真实 writer 停止后，源改变成为明确失败事实而不掩盖原异常；
`RunSession.declare_file` 原子保存明确角色日志。`owner.recover_failed_finalization` 只接受该既存
reopen_pulse_basis 失败状态、冻结 action/完整文件角色/配置/真实 process 与 launcher/原 host release 证据，
仍走原 `_finalize`，不运行 action、不启动原生、不产生科学成功产品。缺证据保持保护。
实际35个 run 文件与35个配置输入（20外部）逐项核对后，原 hold 已收尾 failed/complete，
capacity lease 已释放，3.08 GB 源 MPH 未复制或改写；失败终态 manifest SHA256
`2B31B84B149073F0753E277D8D4B96936A822B73C9BE3B83B20EBD4F47E49F38`。

本主题命令：`.venv/Scripts/python.exe -m unittest tests.contracts.test_owner_action_freeze tests.contracts.test_owner_failed_recovery -q`，
11 PASS（9.908 s）；相关 Ruff PASS。覆盖真实动作源改变后的失败关闭和缺件/角色/身份/release 反例，
不将 inert fixture 当成原生求场验证。下一次冷开 run
`20261127_023910__analysis__comsol__basis-recovery-e7a42a44d31e` 正执行0 Compute校验，
整个 action/native/owner 闭包保持冻结直到最终化返回；尚未宣称该次成功或 basis 合格。

当前 HEAD 在本主题前为80f0164d，任务跟踪分支普通推送同步；原有 artifacts 与所有其他并行改动保留。
剩余旧消费者：旧复合新执行入口退役、plan6 recorded-birth 读取与准备仍在定向迁移；
SIMION Refine/Fly、COMSOL CPT、桥接实际采样/Fly、普通安装及 BA01–BA15 最终对账尚未完成。
后续主题包括group生命周期与公共三组合调度；当前不代表批次B完成，不启动C。

### B4 group 原生控制基线（7082d495 → 本主题提交）

冻结group operation集合，原PS owner登记每个实际worker的PID+creation identity并取得精确ACK，
在原句柄逐一drain和非继承host正式释放后才对账Store；未启动集合必须明确证明，缺件/nonce错/身份冲突保留保护。
quick-exit直接读取原Process句柄退出事实，不伪造host live登记；坏live登记不能回退为quick-exit。
实现为既有 store/native_artifact_controls/processes 及两个PS owner，不新增调度器或TTL。

隔离代码树实际16项原生短子进程测试PASS（188.200s），Store19及Ruff PASS。
main接线后，使用共享主机账本环境变量
`MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=C:/Users/Liao/mass_spectrometry/artifacts/platform/host_resources.sqlite3`，
运行 `tests.repository.test_native_artifact_controls` 的
`test_single_quick_exit_receipt_covers_success_and_failure` 与
`test_group_controller_death_preserves_all_workers_and_automatically_recovers`，2 PASS（36.344s）；
边界16 PASS（8.639s）。首次main尝试漏该必需环境变量而在worker启动前失败，修正后复验，不记为通过。

限制：中央持续物理危险可能停止并重新调度同一operation；当前operation→单身份不能自动闭合多attempt，
仍保守留权。Agent3已按真实scheduler路径只读确认，下一主题保留冻结operation集合，为每次实际启动增加身份与ACK，
不改预算/调度策略或强制单worker；不能把本基线称为BA09全通过。
测试临时目录 `C:/Users/Liao/AppData/Local/Temp/tmpft8zbwq3` 已确认无活进程，精确清理被自动策略拒绝，
保留原目录且未换路径/命令绕过。未清理任何真实研究产物。

### B3 显式原生资产的唯一配方快照

`recipes/native_assets.py` 扩展同一load_recipe：可显式冻结COMSOL共存OFF/ON manifest；桥接时同时冻结
原SIMION source-free FieldBundle作为碰撞载体，并要求作者显式world/windows采样。只读各小manifest一次，
不复制或在配方解析时读取PA/MPH；实际owner/几何/物理/采样覆盖由消费者另行验证。
`recipes/native.py` 冻结验证只读snapshot；科学身份纳入manifest内容身份与采样，不纳入路径或label。
错product/kind/未绑定产品/递归world碰撞源/非有限或下溢采样/错误策略均拒绝。

`.venv/Scripts/python.exe -m unittest tests.contracts.test_native_assets tests.contracts.test_native_asset_recipe tests.contracts.test_native_recipe -q`
14 PASS（3.420s），相关Ruff PASS。真实公开解析集成覆盖首次读取后外部manifest变化、冻结验证不重读、
路径/label不失效以及采样/碰撞内容变更失效。不是场解或原生追踪验收；桥接导出与实际Fly待下一主题。

### B3 COMSOL 双解与原生追踪软件闭包

`backends/comsol/assembly_particle_tracing.py` 与 MATLAB `solve_assembly_pulse_basis.m` 在同一模型保存
两个独立stationary解，原静态场保留，OA按原pulse切换；`trace_assembly_particles.m` 实际CPT入口消费
同一原birth、统一实验时间、显式积分控制与现有public物性。`particle_data.py` 输出schema2完整SI母群/终态/事件/轨迹；
缺失或无法归属的原生状态保持不完整，不能补成成功。`workflows/comsol_tracing.py` 编译同一冻结Study，
显式basis reference分支保护background/on并逐项比较实际projection与两组request，可跳过Compute直接追踪。
目前该CPT和reference编排只通过软件测试，未运行真实粒子，不能认定BA06/07/08/12通过。

`assembly_native_scope.py` 按真实manifest-bound run_config与geometry来源重建project身份，
旧复合project的新geometry/model/solve/basis/CPT执行明确拒绝；历史read/export/0Compute恢复保留。
不凭实例名猜物理角色。两项旧inert transport fixture不具备provenance，明确mock该独立scope检查，
另有真实冻结链与错误/不一致projection正反例，不把mock当owner科学证明。

设置共享host账本环境后，运行COMSOL scope/workflow/particle_tracing/world_scalar_contract/
assembly_electrostatic_model_managed/stationary_managed_failure 六模块，23 PASS（98.623s），相关Ruff PASS。
新增projection mismatch负例单独PASS。真实冷开脚本为外部workspace `recover_basis.py`，最终run
`20261127_023910__analysis__comsol__basis-recovery-e7a42a44d31e` 已success、writers_stopped=true、host released、
workspace workflow leases=0，background/on产品发布；manifest SHA256
`E2F7AC36D7854589C72C0C5DD375D8F90323154688709F447463194066030CB2`。
本次compute_calls=0，比较两solution/dataset、43组电压、mesh与真空均与真实Compute report一致。
借用原MPH SHA256 `02179DB42E4A25922315A13B4AAF8347C8B18C3BD9C291EF952FB3A72FEFA031`，
3,082,205,877 B、solver_native_binary；身份是Python失败之后新捕获。无新的Compute或收敛资格。
下一步固定已安装代码，从离仓同一公共CLI引用此basis跑真实小N CPT；新场与追踪证据分开报告。

### B2/B3 SIMION 连续追踪与显式双解世界载体（软件闭包）

`split_scalar_binding.py`/`scalar_sample_binding.py` 绑定真实同模型OFF/ON与独立solution/dataset、冷读和物理request，
Lua `split_scalar_field.lua` 使用 Eoff+gate*(Eon−Eoff)，常开反射场不丢失；两域支持均须有效，无静默零场。
`split_scalar_workbench.py`、native_plans和iob_core复用原managed owner生成五槽world，
background为最低优先级槽1，原四个碰撞载体为2..5；不调用Refine或Fly，不复制大PA。
world IOB仅在该owner run内冷开验证；后续track必须从已评阅五槽seed重建，不能引用已释放短路径别名。
当前仅支持OA原生坐标与assembly坐标identity pose；其他pose明确拒绝，未宣称通用旋转world。

`tracking_execution/program/units` 使用实际8.2.0.11可执行文件身份与原生出生/6D/母群/有限检测面事件，
保留源birth和实验epoch，drive phase不替代实验时间；无跨组件重新释放。Lua `%d` 已实际证明32-bit边界，
当前SIMION adapter在实际planner拒绝particle ID >2^31−1，公共存储仍int64，不隐式截断。
split模型native_drive_rows按(instance,group)规范排序，JSON往返后重编身份一致。

公开SIMION compile/build/prepare/solve/track 及旧mass-spectrum新执行入口拒绝旧复合OA/TOF，
历史纯compiler和analysis读取保留；新的owner正例全部迁真实plan6 RF/OA/TOF，原预算/clock/分批/拒绝断言保留。
范围不是IP/MR/C的全仓退役。plan6 recorded-birth preparation/reader作为独立下一单元，仍在软件验收。

同一main代码联合运行 split_scalar_binding/world/tracking、split_tof_tracking、simion_particle_data、
split_tof_simion、platform_api、legacy_composite_retirement 八模块，64 PASS（23.318s），SIMION相关Ruff PASS。
首次联合失败为legacy负例错误消息已被更早退休guard改变，精确区分legacy/split后通过；
另一次新测试在patch时首次导入造成mock污染，修复测试导入顺序，不放宽生产校验。
上述均不是实际Refine/Fly证据，三个原生组合及已安装链仍须运行。

### B2/B5 同一公共CLI调度、分阶段复用与worker证据

`workflows/reference_tracing.run_recipe` 单次load后把同一source_bytes交`native_tracing.run_loaded_recipe`，
CLI沿同一validate/run接显式ExecutionContext。原生输入、分阶段小引用、每物种完整独立批和发布均走既有Store；
PA/MPH仍由原owner删除，不移交给第二GC。`scalar_tracing` 仅显式导出既存OFF/ON和支持域、world、连续原birth追踪，
无Compute/Refine回退；源geometry/prepared/field与collision的每个真实manifest受同一owner root防写删保护。
跨workspace源明确预检拒绝；不复制manifest或扩root伪装保护。

只读审查修复scalar tracer帧选择、共享/跨backend实现缓存身份及same-run命中即时落盘。
场缓存不纳入workflow/label/粒子N，追踪缓存纳入原母群与数值；桥接摘要包括真实双backend/shared代码。
`native_evidence.summarize_native_workers` 冷读四份owner回执，记录每个原PID+creation及整数退出码；
缺件/未知为unavailable，不以stage_productions推断真实solver调用。发布证据路径改为run内相对路径。
实际Compute/Fly次数仍须按真实原生报告及新owner运行列表另行对账。

native_workflow/scalar_workflow/scientific_core_boundaries/native_evidence联合29 PASS（15.301s），Ruff PASS；
首次25项中边界一项发现scalar具名workflow缺配方依赖声明，按现有具名workflow边界补齐并复验，未给所有workflow开放。
外部安装venv已按requirements-lock完成普通依赖安装，尚未安装本主题wheel或实际运行native。
下一步从提交快照构建发行，先COMSOL→COMSOL引用真实已发布basis跑CPT，再闭合SIMION及桥接真实小N。

### B 安装后发现的两个执行前缺陷（cd1f2156候选）

cd1f2156普通wheel已从git archive固定快照构建，独立venv按requirements-lock普通安装。
仓外 `-I` 确认msplatform来自installed/Lib/site-packages，COMSOL和SIMION配置validate均PASS，
但两条实际run均在原生追踪/Refine之前失败，不能称安装链通过。

COMSOL首次Store位于外层mass_spectrometry Git worktree，既有安全边界在创建前拒绝；
仅部署改为 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/comsol-installed-store`。
随后raw run `20261127_025248__sim__comsol__pulse-48595d495340` failed、writers_stopped=true、operations=[]：
epoch record缺retention_role，且其product路径原本会引用稍后移动的Store work文件。
修复为保留原epoch身份并冻结小JSON到native owner input，产品只引用该稳定副本，原输入和副本均受子进程guard；不复制MPH。

SIMION安装版run和同一公共API诊断均报large unclassified record，traceback定位 `_execute` 的可执行文件身份记录：
真实SIMION exe 10,106,136 B超过8MiB tier，需要明确evidence role。修复只显式声明可执行文件身份为required_evidence，
不改原生载荷分类/阈值/预算。两次均未启动Refine/Fly。

定向运行large executable回归+COMSOL particle/workflow，15 PASS（1.846s），Ruff PASS；
epoch测试覆盖无role原记录、删原work后副本仍可读及源变化拒绝。下一候选重新普通安装后重跑受影响链。
外部诊断位于 `batch_b_comsol_small_cli_20261127/installed-run*.log` 与
本轮外部证据根 `simion-installed-study/installed-api-diagnostic.log`，原失败运行保留，不补造轨迹。

### B2 plan6 recorded-birth 消费者迁移

`single_reflection_flight/prepare.py` 新request_v12.schema.json分支只接已发布plan6 FieldBundle，
冻结原CSV/RF metadata/完整顺序ID/clock authority/epoch并对真实model及drive身份；实际tracking planner验证源frame/pose。
`recorded_birth.py` 对同一preparation manifest与FieldBundle重读核对，再交原母群给公共连续track。
没有选粒、重编号或跨组件重新释放。旧schema保持历史读取，不为旧复合重新开执行入口。

审查发现新CSV不能继承旧preparation的零时间偏移假设；schema12现要求作者显式有限instrument_origin_us，
prepare/reader同值，source_time_mapping入provenance，不重复加epoch。非零7.5us正例和缺值/bool/NaN/Inf拒绝已测试。
当前真实metadata验证器只支持RF源，OA-only recorded明确拒绝；不猜等值或放宽源校验。

schema12与历史preparation联合46 PASS（72.066s）；该次后新增原点字段仅影响schema12，
对应最终单项复验PASS（3.106s），Ruff PASS。原生owner在fixture中mock，尚无recorded-source实际Fly，
不把软件迁移视为三格native或完整仪器资格。下一步真实已发布FieldBundle可按同一新合同验收；
当前并行的安装链为fresh source，不能冒称它验证了本recorded路径。

### B4 中央危险停止后的多attempt保护闭合

既有scheduler可在确认持续物理危险后停止一个worker并重新排同一operation。
`native_group_attempts` 在同一Store记录每次真实(operation,attempt,PID,creation)，
PS worker登记和ACK都含完整attempt身份，不复用上一次operation ACK。
最终receipt逐一保留原Process句柄drain的真实整数退出码（危险停止的null观察不能转成0），
正式host release后对账所有已启动attempt及明确未启动集合，才能解除原claim/预留。
不覆盖旧身份，不改scheduler/预算，不强制单worker；缺/错/重复证据保权，恢复两次幂等。
旧单次group读取仅在原证据确有一次attempt时解释，旧版单独兼容回归未运行，不外推已验证。

真实短子进程、测试owner内可控中央危险采样（无商业软件）：原受管危险停止→保留sibling→稳定后重启
PASS（22.493s）；第二次ACK前/后父死及旧/新attempt分别篡改拒绝、回执修复后恢复两次PASS（2项49.549s）；
quick成功/非零、mixed failure/未启动集合PASS（31.503s）。Store19 PASS（5.434s）、Ruff/diff-check PASS。
worker证据汇总同步按attempt保留pressure victim与后续成功，不拿最终成功覆盖早前停止。
native_evidence与科学依赖边界联合21 PASS（10.349s），无新科学solver证据。

本单元补的是同一生命周期真实attempt证明，不声明整个BA09已通过；商业原生跨阶段/合格缓存自动回收、
缺批局部重算仍需实际链对账。当前运行中的398ba7b0安装快照未被修改，之后最终发行需包含本修复。

### B SIMION 实际几何失败后的工程限额修正

398ba7b0已安装CLI真实run `20261127_025726__build__simion__geometry-23e1b95e6a77` 在operation3退出1：
`build_detector_variant.lua` 原公式 nx×ny×nz×8×3.25/1024² 给165×165×126探测器PA集合估算85.057354MiB，
而两份示例Study显式detector.max_mib=64。不是host工程监测强停，resource_budget_exceeded=false，
owner已failed/writers_stopped=true/host released；未Refine/Fly。

新增工程选择采用既有oaTOF参考builder的128MiB限额；两示例只改此max_mib与TOML Study SHA，
测试按原字节替回64可还原原Study SHA，证明网格、几何、source、N、pulse、时钟和精度未改变。
`downstream.compile_downstream_specs` 对split的已推导真实网格提前执行同一Lua估算，
不放宽Lua校验、不改宿主准入。64与估算相邻更小值在纯预检拒绝，恰好估算/128通过。
split_detector_budget/native_workflow/split_tof_simion 12 PASS（5.776s），相关Ruff PASS。
此选择为本轮新增工程修正，不是原评阅同意或物理变更；下一安装候选须真实重跑。

并行COMSOL rawrun `20261127_025800__sim__comsol__pulse-363a967be681` 已原生启动，
bootstrap在CPT边界集合互斥/完备断言失败（trace_assembly_particles.m:60），无粒子结果；
owner已failed、writers_stopped=true、exit1、host released、无workflow lease。
实际集合调查继续，不能宣称CPT通过，也不能删除严格物理校验来凑绿。

### B6 旧执行对账与保留的C边界

真实调用审查发现旧COMSOL完整composite的直接旁路：Formal Validate、oatof_retrace.run_species_retrace、
安装资源run_fixed_particle_retrace，以及run_oatof_model/底层builder的默认particle-flight模式。
新执行现明确拒绝并指向公共Study，不是因为segmented-output字样而删除COMSOL时间采样。
geometry-only/field-design-only组件研究保留；历史Verify/Publish/Recover仍须原封存证据，不降低资格门槛。
同一公共新链没有继承Candidate/Formal总等级。

Python API与真实pwsh Validate无路径/无owner早拒绝两项PASS（0.777s），Ruff PASS。
MATLAB guard仅完成静态审阅，未运行MATLAB正反例，不报native已验证；未保留镜像源代码字符串的脆弱单元测试。

| 旧入口/消费者 | 本轮路径与owner | 处置/下一批 |
|---|---|---|
| 完整OA–TOF handoff/分段scope及旧复合执行 | public Study → native_tracing → SIMION operations/tracking_execution、COMSOL assembly_native_scope | 本轮明确拒绝，连续birth路径真实组合验收仍在进行 |
| 旧mass-spectrum/COMSOL整机retrace/Formal Validate | public Study/mass_scan → 同一native owner | 旧新执行拒绝；历史读保留 |
| plan6 RF recorded birth | schema12 preparation/recorded_birth → public simion.track | 软件迁移；真实recorded Fly未验证，OA-only recorded拒绝 |
| registry ip_mr_chain / accelerator_interface FullJoint / prepared_joint_execute | IP provider、MR参考和manifest-bound producer身份检查 | IP–MR活跃旧链交C，本轮不删 |
| accelerator_interface普通OA→MR接口准备 | prepare_interface，仅准备与验证接口 | 不是粒子传播，保留 |
| assembly/handoff.py | 母群/时钟/坐标与原始源校验 | IP/MR等仍消费，保留中性职责 |
| 历史manifest/record reader、COMSOL时间输出分段 | 只读证据与原数值采样语义 | 保留，不宣称全仓segmented清零 |

当前COMSOL0Compute边界诊断已启动，SIMION新工程预算候选正在独立构建/安装；
没有将本退休软件检查冒充BA06/08/10/11/12/15全部通过。

### B COMSOL 面集合失败的实际根因与最小修复

两次新managed只读诊断均0 Compute、不保存原MPH、源闭包冻结至owner终态。
第一run `20261127_030559__analysis__comsol__boundary-546ef21fcef2` manifest SHA256
`D187E68A8B80D6890642561A46486250647FE344995C24CACFBEFA78D04EFACD`；
第二run `20261127_030937__analysis__comsol__boundary-b5413d7f1527` manifest SHA256
`7EB344C7824AE449811013926C1741A7A2AF5CC5DCCDCEB2B9F251A4CCC1AFED`。
`results/boundary_sets.json` 逐45member记录真实面ID与每项布尔，不采纳先前同组metal/sheet重叠猜测。

实际vacuum427、metal416、sheet5、outer6，三种交集均空，uncovered/extra均空。
CPT内存创建前后均相同；vacuum size=[1,427]，metal=[416,1]，sheet=[1,5]、outer=[1,6]，assigned=[427,1]。
原isequal(sort(assigned),sort(vacuum))=false，但双方(:)后=true；错误是数组方向，不是物理集合。
生产MATLAB只在最终完整覆盖isequal两侧各加(:)，保留三个互斥和逐member非空及全部面ID检查。
COMSOL particle/workflow14 PASS，Ruff PASS；真正修后CPT尚未运行，不用诊断替代轨迹证据。

SIMION c8479985实际几何IOB冷开4实例PASS（Fly/Refine均false），geometry与prepared model两owner success/writers_stopped，
求场run `20261127_031207__sim__simion__fields-9cb9e717bba3` 正运行，尚无Refine/Fly成功声明。

### B4 成功对账后保留真实worker证据

只读验收设计发现原processes成功reconcile后会删host/ack/worker，
而公共workflow在稍后汇总四文件，导致真实worker观察不可用。
现只清理临时worker-ack，原host/ack/worker/receipt四份证据随Store work正常发布，不建第二回执权威。
原nonce/进程创建身份/原owner drain/release校验与保权不变。

真实短进程：single1个和group3个worker在发布前均available且真实returncode=0；发布后inspect_run及再次汇总通过，
原controller强杀恢复仍通过。三项57.367s PASS，Ruff/diff-check PASS。
正在运行的c8479985安装快照未包含此修复；其实际调用数必须用原owner运行清单/回执对账，不能声称其Store观察完整。
最终发行应验证四文件发布及缓存/缺件链；本修复不代表Compute/Fly计数或科学native已成功。

### B15 既有安装验收增加B配方片段

仅扩展既有 `test_installed_scientific_core.py` 的INSTALLED_PROBE与source inventory，
同一wheel/sdist重建wheel两安装臂及原reference_only窄验收都走B片段，不另建安装framework。
从installed purelib读取两组split schema2 TOML/JSON，与本次source快照SHA核对；
public CLI、`-I -m msplatform`和API实际preflight一致，旧复合compile/旧mass Fly在native前拒绝。
implemented/host条件与native_verified=false明确区分，不mock commercial运行。

c8479985普通已安装venv的仓外只读抽取片段实际PASS：
`INSTALLED_B_NATIVE_PREFLIGHT=PASS schema2=1 split_oa_tof=1 rf_split=1 retired_execution=1 native_run=0`。
首次抽取调用参数不足IndexError，纠正后PASS，未改live安装环境。现有shared-import与author-tree guard两项
最终定向PASS（1.504s），AST/Ruff PASS。完整最终两发行安装尚未执行，native证据仍分别绑定实际候选SHA。

### B5 可复制双物种作者小例（尚待native）

`examples/oa_split_tof_mass_scan_small_v1.json/.toml` 是同一public recipe的最小mass_scan：
第一species完整保留原N3请求；第二同mass100、charge_state2、N2、稳定species_id=m100_charge2、IDs4/5、权重各0.5。
Study除release外和原单物种逐字段相同，TOML只变label与Study路径/hash。
几何/场/drive/pulse/source分布与seed/clock/numerics/recording均未调优。
Study SHA256 `A7D75ED3EAB3E198D4196868B9CE1AA9A787554DC83CEA5088C545B81EACB9E6`。

公开load与实际planner检查完整5母群、3/2不等N、同mass双电荷、独立权重；
新例两项与installed shared-import/author-tree guard联合4 PASS（5.536s），Ruff/diff-check PASS。
既有两发行安装probe/inventory同步加入该第三组资源，但当前活跃c847安装不含新例，未冒称通过新例安装或native。
下一步复制这两作者文件到仓外并用现有public CLI，共用已求场依赖，验证原批复用与新增+2批、同输入零native增量和缺批局部重算。

### B4 检测观测覆盖与未知结果统计（c7801608 后，提交见 Git）

已实现独立于轨迹完整性的版本1 `data_integrity.detector_observation` 合同，入口
`results/detector_observation.py`、`results/particle_data.py`、`workflows/mass_scan.py`。
四种状态绑定原母群ID；参考 tracer、SIMION reader 显式声明能力，当前 COMSOL reader 明确 unavailable，
不再将空事件表与 unknown 终态当成检测效率0。多物种保留每批覆盖，完整观测的真实零命中仍可统计；
旧结果先核验原摘要，再返回 legacy_unqualified 与原 stored_summary，不重写历史。
执行失败、缺终态、整体 incomplete 在 species 统计前即拒绝；新公共 native 检测请求的轨迹缓存只准入完整检测观测。

实际命令 `.venv/Scripts/python.exe -m unittest tests.contracts.test_mass_scan tests.contracts.test_simion_particle_data tests.contracts.test_reference_workflow tests.contracts.test_comsol_particle_tracing tests.contracts.test_native_workflow -q`
本轮38 PASS（11.022s）；软件夹具含 COMSOL CSV→Parquet/HDF重读、混合物种、真实零命中语义、legacy ready重读和native缓存准入。
这些软件测试不替代原生检测器证据。当前 COMSOL CPT 三粒子已有真实6D，但未采集可归属的探测事件；
后续 native 辅助变量与有限面验证仍是 BA06/BA08 未关闭项，旧 COMSOL reader 仍是剩余消费者。

本主题实际 Changed 入口调用7个显式生产路径（见 `evidence/obs-gate-plan.json`），并非空Changed或全仓P4重验。
首次执行 repository_text_bytes 因26个本轮路径的CRLF工作区字节失败；仅机械转为其声明的LF，不改语义。
纠正后 `obs-gate-lf.log` 已越过字节检查，但已有完整安装测试
`test_wheel_and_sdist_install_and_compute_outside_worktree` 因未配置 `SIMION_LUA_EXE`/PATH Lua失败，
其余阶段按fail-fast阻塞或等待已启动阶段结束。不能报告完整Changed PASS；本轮定向38项的软件结果单独成立。
最终安装仍按B交付的普通wheel及sdist重建wheel、仓外参考链与B资源准入执行，不把该环境失败冒充科学失败。

### B4 无completion的CPT失败证据收尾（e95f6705 后）

现有 `execution.owner.recover_failed_finalization` 增加受限trace分支，原basis分支保留。
仅接受明确trace action/退出回执、原journal完整角色和恰五个新增SCI证据，借用MPH仍是原solver_native_binary，
不改其删除owner。无原成功completion时只生成failed completion，无products，不补造科学成功。
五输出、冻结/installed action及native源的Windows禁写句柄覆盖最终发布；源/输出均注明停止后新捕获，
不把run_config中的路径称为原native SHA seal。原result/journal完整字节与身份快照保留。

`.venv/Scripts/python.exe -m unittest tests.contracts.test_owner_trace_recovery tests.contracts.test_owner_additional_evidence -q`
11 PASS（2.950s），Ruff PASS。新fixture实际经过_finalize/_publish/retention/terminal publication，
仅capacity和test run ID检查替身；原角色、五输出与原字节快照均检查。Agent1独立审查未发现实际阻断。
真实原run043646收尾实际PASS（失败语义保留）：failed/complete/writers_confirmed=true/resume_action=null，
manifest SHA256 `53E1B213FF192579D395B322328DC4843AB454BB0D98C948D8260E2B1A71F810`，无products；
五输出实际摘要逐一匹配，原ValueError保留，borrowed model记录与原basis两产品精确相等。
capacity released/source_protection_leases=[]、原lease文件不存在、host无原活动token。
总收尾7.942s，含既有公共publication/file_record必要输入SHA核验；没有复制模型或建立哈希旁路。
可审原输入/结果/实际handler源码快照位于
`C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/evidence/c439-trace-role-recovery-input.json`、
`c439-trace-role-recovery-result.json`、`c439-recovery-owner.py`。
此收尾不关闭CC原生成功交付项；固定代码后公共CLI复验仍待执行。

### B3 实际ground派生的借用记录绑定修复（6c59b402 后）

普通8a8f wheel=5,867,925字节，SHA256 `CFDFD556C7164F93104E674E6E25DE57CA49B82CCB5D310B90E2F1A3D898504B`，
安装于仓外 `installed-standalone-b1`；沿同一public CLI、原显式field source和新工程profile执行
`20261127_051111__sim__simion__ground-a365aeb095c1`。
六原生操作实际全部PASS：flight_tube 239,343节点/11,132金属/11个FSS节点；
detector 3,430,350节点/2,028,181金属/54,035个FSS节点，build和独立verify一致、Refine0/Fly0。
原owner为success/complete、capacity released、source_protection_leases=[]，但product随后被open_artifact拒绝：
`artifact data member is not bound by the run manifest: resource_build_flight_tube_variant.lua`。
这是发布合同失败，不能当可消费场或已Fly；公共Store此次为failed，无活动native binding或reservation。
旧manifest/载荷保持原样，不补改历史manifest。

修复 `grounded_runtime._bind_retained_field_inputs` 把保留的原FieldBundle data records逐项登记为本run借用输入，
原path/retention_role/owner均不变，不复制大PA；source-free条件显式保持。
真实 `publish_terminal_state`→`open_artifact` 小文件合同验证登记后可重读、未绑定对照被拒；
analytic_ground_tracking/split_scalar_world16 PASS（6.921s），Ruff PASS。
下一安装候选只需重做6个几何/零势步骤，不重Refine；尚未把该修复标为真实完整追踪通过。

### B4 实际CPT发布角色缺陷与修复（8a8f27d0 后）

冻结c439安装的实际run `20261127_043646__sim__comsol__pulse-6a98fcb94ac5` 已完成native计算，
真实native faces=[382,436]、flag全部0，三粒子Freeze停止于22.373134802670766、23.603974615275654、
21.232021467610377us（均早于80.051373us首脉冲采样）。原CSV及SI重读为母群3/终态3、观测complete、0/3检测、
3 unknown，无补猜实体；但owner在生成completion之前因未声明initial_states.parquet角色失败。
五SCI文件虽已写出并重读，内存产品记录未持久化，`execution_completion.json`不存在，
最终为failed/finalization/inspect_writer_completion，不是已发布成功或合格缓存。

修复 `assembly_particle_tracing._declare_particle_outputs` 在write_particle_data之前预声明五SCI文件，
后续FileRecord与product路径复用声明结果，原数值/source/pulse/场保持。
实际RunSession classifier回归验证声明前拒绝、声明后真实写入/分类；
COMSOL particle/workflow17 PASS（2.259s），Ruff PASS。未把离线完整统计补造成原success completion。
原run由现有owner审计后以failed证据收尾；源和输出只能按停止后的新捕获注明，
run_config.native输入持久化的是路径，不是当时的SHA，不能宣称原native seal。
固定代码后另一次普通安装public CLI验证完整发布链是必要正确性验证，仍复用原场，0新增field Compute；
不为节省这一轮追踪另造科学导入或平行缓存权威。

### B3/B4 独立ground载体及canonical IOB候选（6412f4e4 后）

新增技术实施选择（不改写原评阅状态）：旧已发布flight_tube/detector PA0族不交供应商重开；
新 `backends/simion/grounded_runtime.py` 复用现有owner、调度、公共source guard及 `raw_collision_pa.lua`，
验证冻结原builder/tool/model/零电极与齐次Neumann边界，在新私有generation只重建两几何，
构造全新普通零势PA并逐节点/电极/FSS独立冷开，6个原生操作、Refine0/Fly0。
原frontend/reflectron借用原owner，derived metadata明确analytic而非原求解器生产；
`verified_ground_origin`认证请求、原来源、实际build/verify日志及借用记录，两个owner在实际Fly全程受保护。
原source字段中旧PA族仅作为科学/重建证据保留；低层原生track拒绝未转换的split源，不恢复旧生产框架。

`native_tracing.py` 对同一public CLI/API自动安排该运行载体阶段，cache key绑定源field identity、
实际converter/plan/owner与exe身份；无须作者另写科学配方或重Refine。COMSOL→SIMION world同样认证derived及原producer。
部署新工程profile `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/simion-engineering-standalone/stages.json`
显式新增prepare_grounded_runtime_fields预算（沿原build_geometry、async_io=false），旧profile不修改。

真实小IOB已证明canonical保存后经alias重开会按alias拼写解释相对PA，从而missing；
不是Windows文件不存在。四槽/五槽现都使用canonical IOB保存、verify、Fly，原公共alias仍作working directory，
五槽自有background也保持canonical。seed使用受审空structural seed，不先打开旧field IOB再覆盖其PA。
旧PA长路径输入的公共防写/独立短副本规则保持，未另造运输/哈希协议。

软件验证：ground/scalar/world/真实RF渲染25 PASS（root复跑16.337s）；public explicit-field workflow14 PASS（13.963s），
Ruff PASS。真实SIMION小native测试在公共host lease下验证3D/cylindrical零势+FSS、非零BC拒绝、
canonical冷开与alias负例、五槽production build_geometry_iob/iob_core priority读回；临时小PA按测试生命周期清理，
没有持久化科学run证据，不拿它代替实际仪器链。
原fixture迁移另25 PASS；共享准入3例中large-exe failure与canonical Fly协议PASS，4-unit replay例仍被旧空observation拒绝；
该fixture已改用同一split planner的真实detector面，正定向重验，其后行为不提前标PASS。
迁移同时发现并修复实际RF→OA连接查找和杆件计数旧字段缺陷；既有RF field observer仅迁到同槽布局的plan6，未扩world/noRF。

后续重验到all-reused分支又发现真实SI publisher仍读取本机SIMION版本，导致无工具完整复用失败。
现完整复用从已认证直接父complete trajectory metadata继承版本，并核对其单元index的原exe bytes/SHA；
缺失、unknown或冲突拒绝新SI发布，新/部分重算仍核验实际选中exe。没有拿Python版本冒充SIMION。
最后在共享host ledger下运行
`test_simion_tracking_units.TrackingUnitPlanTests.test_reused_version_comes_only_from_completed_matching_parent`
与 `TrackingUnitOwnerTests.test_original_owner_four_units_out_of_order_partial_replay_then_zero_calls`
2 PASS（239.523s）；含5个版本正反子例、完整100母群/4单元、乱序、部分重放6调用、完整重放0调用。
该测试明确 `native_qualification=false`，版本seam为 `inert_fixture_not_simion`；是真owner/子进程/保护协议的软件验证，
不能当SIMION仪器Fly。先前2个large-exe failure/canonical Fly协议正例已通过，故原3个共享准入待验项均已定向处理。

尚待：新普通安装后真实原fields受管派生、tracking wrapper/Fly、COMSOL→SIMION完整域、复用/GC/缺批及最终门禁。
本条是可审阅候选与相称验证事实，BA06等真实链未完成，B Goal继续active。

### B 执行检查点（c4398e9c 后）

已普通提交并推送：检测覆盖 `7761a3a4`；真实失败证据收尾 `8e4020b4`；
显式SIMION场引用 `ffc819cb`；COMSOL detector候选 `c4398e9c`。
原有未跟踪artifacts及无文本差异的工作区状态保留，不reset、不合并主线、不改写远端。

冻结 `c4398e9c` 用git archive建立独立仓外source，普通PEP517隔离构建wheel，
wheel=5,860,818字节、SHA256 `6A98178E4AD4DE6CA22CBEE79AB8E7B81DB806A96F9AEC0FBA8A61BC74FE1D89`，
安装在 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/installed-c4398e9c`。
最初no-build-isolation尝试因本地缺bdist_wheel失败，随后使用声明的隔离build依赖成功；未改pyproject或共享venv。
实际仓外已安装 `python -I -m msplatform run` 沿原COMSOL作者/场启动
`20261127_043646__sim__comsol__pulse-6a98fcb94ac5`；本记录时仍运行，不把启动或preflight当PASS。
完整命令、部署和日志位于 `.../comsol-installed-c4398e9c/environment.json`、`native-run.log`，
输入仍是原 `batch_b_comsol_small_cli_20261127/oa_split_tof_comsol_small_reused_v1.toml`。
最终同代码双发行离仓验收尚未执行；当前安装只用于该候选的真实CPT，不冒称BA15完成。

### B3 生产理想pulse与线性PA组合原生探针

普通c847已安装Python `-I split-linear-pulse-probe/run_probe.py --environment <simion-installed-c8479985/environment.json> --workspace <原共享workspace> --profile small_native --execute`
运行 `20261127_042546__analysis__simion__split-pulse-490bd1400a1d` 成功，manifest
SHA256 `4C0BE663B1ABEC67B7AA722AA7F9E900248398DBDD719CFEEDFD9A91F5EB5D39`；
真实generate_pa/probe两操作，Compute0/Refine0/Fly0；新建9³合成线性PA，未改原仪器源/场。
production pulse hook、model_drive/waveforms、adapter/composer均来自该固定安装，SHA绑定于
`C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/split-linear-pulse-probe/frozen.json`
（SHA256 `E60916B233AC4EE747FBBF4AAED48DE7877C08F22D69789FC396D00F5F5CCE7A`）。
原Study pulse start80.0513730009902us、width7.2727272727272725us、epoch0us保持。
独立 `validate_probe.py <owner>/results/pulse-cases.tsv study.json epoch.json` 再次PASS5点：
start−ε关、start开、中点开、end关、end+ε关，原OA全部static/pulse组电压与合成PA梯度匹配。
这是实际生产理想gate/模型电压及两标量基底选择机制，epoch+elapsed由探针显式映射；
不是仪器E/V精度、真实particle flight、solver运行时clock callback或非理想波形资格。

### B4 COMSOL检测器生产候选（ffc819cb 后，待真实CPT）

`backends/comsol/assembly_particle_tracing.py` 从同一Assembly冻结作者有效面/变换/组件身份，
原OFF/ON几何投影和geometry_validation必须一致，不从其他solver或粒子坐标猜观察面。
`matlab/trace_assembly_particles.m` 在实际守护模型上检查propagated detector∩vacuum的完整三角面网格，
使用原冻结1e-6mm/normal_abs阈值判定平面、有限半径和法向；所选面Wall Freeze+辅助标记，
其余metal/outer/ideal原互斥全覆盖合同不变，原source/pulse/field/mesh不变。
`backends/comsol/particle_data.py` 仅在新合同及标记存在时提供检测观测，使用原生stop-time/Freeze6D生成事件；
旧CSV仍unavailable，缺标记为incomplete，不能补猜。
实测官方完整版本串 `COMSOL Multiphysics 6.4 (Build: 293)` 现被严格接受，release预声明并保留失败输出。

`.venv/Scripts/python.exe -m unittest tests.contracts.test_comsol_particle_tracing tests.contracts.test_comsol_workflow -q`
17 PASS（2.086s），Ruff PASS；含已监测0-hit、命中事件Parquet重读、缺标记/无合同拒绝及旧CSV。
同一public `msplatform validate` 对原仓外COMSOL作者和已恢复OFF/ON场预检通过，留存
`evidence/comsol-detector-candidate-preflight.json`；native_verified=false仍明确保留。

完整面网格0Compute只读run `20261127_042330__analysis__comsol__boundary-e6dbd2af84c3` owner成功，
manifest SHA256 `CD89FA7095715AF07565897FB1456F837CCACFD2E1909ECBA6B15E8C34116AFA`，未保存原模型。
候选382/436分别181/375三角、112/215顶点，平面误差0、最大半径40.000000000000014mm、无退化；
其余8候选平面偏差1mm被拒。旧Cylinder采样只选382，不足以全覆盖，因此生产从现场网格求集合而非硬编码ID。
独立盒子v3的32,438网格元素及真实mesh1绑定、三粒子6D/stop/flag解析结果已独立复核。
这些均不冒充仪器CPT新代码已通过；下一步从本主题冻结安装候选，使用原作者/场和新运行身份实际复验。

Changed汇总现已结束：FAIL（357.728s），5阶段通过、3失败、15阻断。
除1个缺Lua安装测试外，22个field worker/transport/tracking软件fixture仍使用已退役composite，
在进入测试主体前被guard拒绝；其后行为未验证。Agent2正按split公共输入迁移fixture，不放宽退役守卫。

### B2 显式SIMION场引用与只读科学准入（8e4020b4 后，提交见 Git）

`recipes/native_assets.py` 复用已有source-free FieldBundle机器合同冻结小manifest；
`workflows/simion_field_reference.py::admit_simion_field_reference` 从冻结Study独立重编完整模型，
校验field numerics/design/bank、成员载荷、downstream空间身份、clock与owner，不另建配方权威。
`native_tracing.py` 接入预检与全生命周期原生source guard；选择引用时跳过geometry/model/solve，
缺件无回退。原field producer与当前trace实现分别记账，路径不进入科学身份。

实际命令 `.venv/Scripts/python.exe -m unittest tests.contracts.test_simion_field_reference tests.contracts.test_native_workflow tests.contracts.test_native_asset_recipe -q`
14 PASS（12.187s），Ruff与diff-check PASS。执行图夹具断言track期间guard仍持有且三个构建入口均不调用；
该夹具不是真实native轨迹。
真实发布场 `20261127_031207__sim__simion__fields-9cb9e717bba3` 的manifest SHA256
`FEEE0346CDED73BFE8E950FE191AB1C9401915D51D3EFFBD1BDE18F9D4CDBA80`，
60项实际数据与完整科学合同只读准入PASS；原生操作0，不改原manifest/载荷。
留存的可复制命令 `.venv/Scripts/python.exe C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/explicit-simion-source-study/verify_readonly.py`，
同目录保留作者TOML、原Study/clock字节及 `readonly-admission.json`。
首次外部作者误用绝对manifest path被现有公开规则拒绝；改成作者相对路径后通过，未放宽解析规则。
此准入仅证明科学源可复用，旧flight_tube/detector PA0 family不可直接供应商重开；
下一步使用原owner受管派生新的standalone零势载体，保留原PA族及其原删除owner，不重复昂贵Refine。

### B4 真实CPT失败证据收尾（7761a3a4 后，提交见 Git）

入口 `execution/owner.py::resume_failed_evidence_finalization` 限定已审阅的
`20261127_032027__sim__comsol__pulse-8cca4fee9218` 及冻结action/MATLAB/task/completion身份；
不会从文件后缀推测角色，也不会升级科学结果。三份native输出的Windows禁写/禁删句柄覆盖身份核验至最终发布。
恢复证据保存原result/journal字节及摘要，注明停止后捕获而非原始native seal；原completion不改写。

首次真实调用因未显式传原生保留completion policy在写审计证据后停止；未删除或回滚证据。
新增受限partial接续验证原始外部evidence及精确journal差异，使用原
`backends.comsol.assembly_particle_tracing._comsol_batch_completion_api` 完成同一终态收尾。
实际 `evidence/cpt-failed-evidence-recovery-input.json`、`...-result.json` 位于
`C:/Users/Liao/msplatform-artifacts/architecture-b-20261127`，可重现原审阅身份。
最终 `status=failed, stage=complete, writers_confirmed=true, resume_action=null`，
manifest SHA256 `D4CD9B619465668BE590A2CA7E83FC0507417E4D447BED58909AC91038F65ECC`；无products。
release/facts/CSV/recovery各一条required_evidence输出，实际摘要独立重算匹配；
completion仍为 `BA43206EABDED23C9E316F433AB07F22B016C1AB85D8E1BB92BBF819B6E54D5B`。
capacity released、source_protection_leases=[]、原lease文件不存在、共享host DB无原token活动记录。

`.venv/Scripts/python.exe -B -m unittest tests.contracts.test_owner_additional_evidence -q`
6 PASS（1.783s）及Ruff PASS；测试实际调用_finalize/_publish/retention并复现缺policy后接续，
终端发布与capacity在该软件测试使用替身，完整账本证据来自上述真实收尾，二者不混淆。
尚未把失败CPT归为合格缓存；下一步用新实现与新运行身份执行native检测器链。

### B3 原生解析探针与负结果（不等于仪器精度资格）

真实 SIMION 8.2.0.11 受管分析 run `20261127_040451__analysis__simion__split-linear-358b84377f9f`
成功发布，manifest SHA256 `FE0EF84C142724BACF69FAB689474EE1C2C8488904D2189D26FEA646899246A1`。
脚本位于 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/split-linear-probe`；
实际 `generate_pa` 与 `probe` 两操作，21项包括非零原点、非等距网格、两线性电势独立解析梯度、窗口边界、
超支持域与坏mask拒绝。预置机器舍入容差 V=1.0800249583553523e-11 V，E=2.1600499167107046e-11 V/mm。
composer 的时间门在此探针中是局部测试函数 `[1,2)`，因此只证明原生SDK采样和两基底组合运算，
不将其冒称为原仪器 V(t) pulse/epoch 的验证，也不是 COMSOL→SIMION 插值精度资格。

COMSOL 零力辅助变量探针 run `20261127_040750__analysis__comsol__detector-aux-5e61e6437d3c`
owner成功发布，manifest SHA256 `9ED5CBEF63E2400A658EC86A3AC3ADFA1EAFE0D5E64D975F5DFD138FE6711D80`；
但实际 `validate_probe.py <run>/results/probe_results.json` 失败：三粒子坐标、速度、hitflag为null、fs=0，
独立直线解析检查不通过，不能据owner成功报告物理或检测能力通过。
外部探针位于 `C:/Users/Liao/mass_spectrometry/artifacts/batch_b_comsol_detector_probe_20261127`，
保留原输入和失败证据，下一步排查释放设置并用新身份验证；原仪器source/pulse保持原义。
独立零Compute几何面检查已按共享调度启动，结果待核；不据其启动宣称有限面归属已完成。

v2 (`041926__analysis__comsol__detector-aux-039d2f62ddc1`) 显式激活cpt/求解序列后仍有相同null结果；
实际study绑定 `geom1, nomesh`。新v3仅为独立合成盒显式建立小网格并检查绑定，未改仪器网格或原输入。
真实run `20261127_042239__analysis__comsol__detector-aux-28a1f7c0a5fb` owner成功，manifest
SHA256 `66987517181E2187D6D7B543971D1B749BF06D6A40902664B3AB9BA715E840F4`；
使用同一原始 `validate_probe.py` 独立检查实际6D、stop time与辅助标记，PASS：target1/other0/not_arrived0，容差仍1e-6。
该结果只证明零力盒子的真实Wall Freeze+辅助标记机制，不替代仪器有限面归属、实际电场或探测效率资格。

### B 当前接续检查点（3ae2a0bf 后，Goal 继续）

- Agent 0 核对 HEAD `3ae2a0bfcfe4c4758f612fbf7e79185bc37d1bd0`，任务 tracking branch 已普通 push；保留已有工作与 artifacts，不回退审计提交。
- 已安装 e95f6705 的 SIMION→SIMION 公共 CLI 成功：Store `52dde608d07245b99185f77da95c9a17`；原 owner ground `20261127_052420__sim__simion__ground-e80d5922d785`、track `20261127_052524__sim__simion__track-152081d324db`。真实 Fly，0 新 Refine/场 Compute；母群/终态/检测观测均 3，检测 0，unknown 3，分析不适用，不能解释成已归因物理损失。
- 同安装版本的 `native-reuse-acceptance/acceptance.py` 已完成 first/repeat/k2/damage/repair/gc。K2 为同质量100 Da、电荷+1的3粒子权重1和+2的2粒子权重0.5，完整母群5、总权重4、0 hit。缺件只删专属Store中443 B `reference.json`，只重算原trace，场和另一物种trace保留。准入自动GC删除登记215153 B的合格候选；未持久化 released_bytes，不能声称独立测得物理释放量。完整事实/命令见外部 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/native-reuse-acceptance/acceptance-summary.md`、config/state及各阶段log。
- 补充实际公共库 API `run_recipe` 重放成功：`installed-standalone-b1/Scripts/python.exe -I ./api_repeat.py`（离仓工作目录为上述 acceptance 目录）；Store run `cc1fee3193224eb08caed33742482dc1`，ready/succeeded/complete。`api-repeat-before.json` 与 `api-repeat-after.json` 均32个原 owner目录且逐项相等，`stage_productions=[]`、无native控制记录，保留完整前后清单。原six-stage脚本repeat/gc仅有增量记录，不能回填为各自均独立保存清单。
- COMSOL→COMSOL 固定 e95f6705 安装的 `20261127_054319__sim__comsol__pulse-cf4b85430700` 仍在真实CPT计算，原场复用；不修改其 b1安装环境，不把旧失败CPT当通过。
- COMSOL→SIMION 首次已安装CLI实际失败于 `field solution borrowed model binding differs`，在export前退出，未新Compute。023910恢复产品是 captured_model/captured_compute_report 的共驻双解，不是旧borrowed_solution。Agent 1 在唯一现有 `assembly_field_export.resolve_model_source_manifests` 增补该明确恢复合同：恢复request、双产品模型/报告一致、冷重开、原失败producer completion的角色与writer退出/释放证据；保留 after-stop identity，未把MPH捏造成原producer输出，未重哈大型MPH。
- 根复跑 `python -m unittest tests.contracts.test_comsol_world_scalar_contract tests.contracts.test_comsol_scalar_multigrid tests.contracts.test_assembly_scalar_owner_fill tests.contracts.test_simion_prepared_model -q`：35 tests，7.107s，PASS。Agent 1 的26 scalar tests/Ruff PASS；fixture补明确product_id，不放宽生产校验。真实023910 background/on只读解析通过，不等于export/Fly通过。
- 下一步：独立复核、提交解析修复后建新的普通wheel和隔离env2继续CS；b1保持冻结。最终代码仍须普通wheel/sdist重建wheel离仓验收、实际Changed必要门禁、最终CLOC和BA逐项对账。本节不能作为整批B完成声明，不启动C。

### B6 旧资格入口的精确边界（ad385834 后只读对账）

Agent 4 沿真实入口复核，BA14 的结论是**新链不继承 Candidate/Formal 总等级**，不能写成全仓旧 Candidate 已全部退役。一次性调用栈证据在 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/evidence/b-retirement-final.md`。

| 旧入口 | 本轮状态／剩余入口 |
|---|---|
| SIMION `tracking_execution` segmented_upstream/state_relaunch、operations HandoffResult、OA–TOF相关registry/schema | 本轮新执行拒绝跨组件出口再释放；原始母群/坐标/clock与合法分批保留。公共连续入口为`msplatform run`、native_tracing、simion.track。 |
| 固定五质量single_reflection_mass_spectrum_study / simion.mass_spectrum | 旧新运行及续跑拒绝，历史结果只读；新mass_scan以显式物种/母群运行。 |
| COMSOL旧composite粒子求解、Formal Validate/retrace/旧MATLAB粒子builder | 对应新求解拒绝；geometry-only/field-only及历史Verify/Publish/Recover按原证据门槛保留；未做MATLAB guard原生正反例，不能宣称这一层真实通过。 |
| oa_candidate.run_candidate → candidate_simion_stage → run_n100_transport.ps1 | **仍可达的C旧实验**：当前源码以生成N100 ion为本地显式初态做一次整体Fly，未发现消费上游跨组件出口再释放的依据。不能说已全部退役，也不能将旧OATOF_CANDIDATE=PASS作为新链等级。默认COMSOL粒子模式被旧composite guard阻断，完整旧Candidate当前可用性不宣称通过。 |
| oa_candidate.run_compensation / execute_oatof_compensation.ps1 | 原source.ion三臂独立实验，保留C旧owner；未发现跨组件出口重释依据，不因名称一刀切删除。 |
| IP–MR registry、accelerator_interface -FullJoint、prepared_joint/trial、assembly/handoff readers | 未迁C活跃链／历史母群、坐标和时钟读取；本轮不能声称全仓segmented清零。普通OA→MR prepare_interface只准备接口。 |
| RF schema12 recorded-birth | 编译/源/clock/完整母群合同已迁，真实RF recorded Fly未验证。BA06三组合的SSA小N使用原OA源，不等于RF整机native验证；本轮不新增RF研究。 |

门禁事实继续保留：ad385834首轮repository_text_bytes失败于未显示为语义diff的一处CRLF，机械LF后通过；第二轮documentation发现下游新provider README缺根README导航，已补实际链接。第三轮实际完整installed测试仍构造schema11/SFI旧composite正例，被退役guard拒绝。Agent 2仅更新这段验收为owner/native前明确拒绝，保留独立历史reader和RF-IP/IP-MR/offline_scalar，不能为绿灯更改三基场物理或恢复旧框架。该轮gate尚非PASS，最终证据待后续记录。

解析修复提交已为 `ad385834ec8aefb0266c5636b17007ca3806bfd8` 并普通push；其普通wheel已从git archive构建，SHA256 `908f124ec150b757e68ea98b580e8f2c9acd199caeb4c156c016904a995ad2a5`，独立b2安装成功。CS公共CLI新raw `20261127_060451__analysis__comsol__assembly-scalar-c873ceeda982` 已越过旧失败，五网格输入冻结；账本证实因CPT `heavy_stage_active`等待COMSOL重阶段，不能以已创建运行当导出成功。b1 CPT环境未更动。

### B 原生CC通过、CS仍待修复（ad385834 后最新接续）

- **COMSOL→COMSOL已实际通过声明的小N闭环**。固定e95f6705/b1公共CLI运行 `20261127_054319__sim__comsol__pulse-cf4b85430700`；Store `28234aa32d4e45bdb3da93a4883a0167` 为 succeeded/ready。Agent 3用安装后的公开 read_particle_data/summarize_particle_data/analyze_mass_scan 重读，20个发布文件的manifest/SHA闭合，3母群/3初态/3终态/12轨迹样本完整。3个冻结birth的SI位置、速度、质量、电荷、权重与原算法重新采样逐项一致。原OFF/ON场explicit-reference复用，仅生产1个trace，未新求场。
- 原生worker PID9988/creation与Store观测相同，exit0，host released；仅核对CC自身3 claims、reservation、binding/writer、workflow容量lease均已结束，不要求正使用同源的CS释放其合法保护。usage最后running/1649.538s是陈旧快照，不作当前活性或最终耗时依据。3.08GB MPH只对原record/manifest身份，不重新读取或哈希。
- 检测面382/436，观测complete，0 hit，总权重3；native status2的三个终态为unknown，停止时刻22.373134803、23.603974615、21.232021468 us。原pulse开始80.051373 us，**全部早于ON停止**；每粒子的0、80.051、90、100 us采样中，停止后的坐标/速度为Freeze保留状态，不能当仍在飞行或据此授予ON响应验证。峰形/校准not_applicable；不改birth来制造命中。证据 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/evidence/cc-installed-acceptance.json` / `.md`。
- **CS仍未通过**。ad385834/b2新raw `20261127_060451__analysis__comsol__assembly-scalar-c873ceeda982` 已成功原生导出OFF五grids，0 Compute；CLI随后在本地support分类失败：grid1索引195007，world `[56,-37,-0.929186803411028]` mm同时属于 `oa/grounded_shield` 和 `tof/common_ground` 实体内部，原FEM mask0。原shape_query严格拒绝不同group interior，不能选一个owner绕过。world/birth已形成support，grid1失败，尚无ON导出/Fly，不能以raw成功代替整链成功。
- Agent 1确认上述两组OFF/ON均精确0 V；原COMSOL真空由outer扣全部solid（keepsubtract/propagatesel），两组外露边界20/35面、交集为空。新技术选择仅为**多组同电位导体内部填值**：保留完整group集合，每一工作点全部电位严格相等才填；不同或未知继续拒绝；boundary/unsupported不晋升；默认唯一owner查询保持拒绝。prepared CSV labels升级版本2并绑定identity，每次ON复用重新校验全部组电位，不用OFF相等偷偷合并owner。这不改几何/BVP/原电压，不等于原评阅额外批准。
- 为保护仍在自然收尾的失败Changed gate，在 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/overlap-worktree`（detached ad385834）隔离实现；主repo生产与b1/b2安装保持冻结。Agent 1负责3个fill/query/export生产文件及相应v2测试；Agent 5仅负责两个COMSOL recovery fixture（真实8组RF Assembly/provenance与inert launcher），不改生产guard。Agent 2修旧SFI正例为明确拒绝，保留历史pure oracle、reader和IP/MR合法消费者；最终普通双发行验收等新candidate整合后再运行，避免已知非最终版本重复安装。所有未通过门禁保留原log/summary，不能称仅环境问题。
- 当前矩阵：SSA真实通过、CC真实通过、CS正确性失败待以上最小修复/再验；Goal继续。最终BA01–BA15、必要门禁、普通wheel/sdist重建wheel、完整CLOC、提交和远端同步尚待收尾。不启动C或额外RF研究。

### B3 同电位重叠支持实现验证（隔离候选，待native）

Agent 1在隔离worktree交付六文件：shape_query、assembly_scalar_fill、assembly_field_export及shape_query/scalar_fill/prepared_support测试。Agent 0独立运行shape/scalar/support/owner_fill/multigrid共50项，8.676s PASS；新增world_scalar_contract 8项由Agent 1运行PASS，Ruff/LF PASS。Agent 3独立只读复核未发现阻断正确性缺口。真实point OFF/ON完整双组0V、改变一组拒绝的脚本/结果在 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/overlap-point-evidence/check_point.py` 与 `result.json`；不读/哈希MPH。

默认查询继续拒绝多组，显式prepared-query选项只报告完整集合，不授权单一owner。strict interior全参与组电位每工作点精确相等才填；boundary/unsupported保守不填。CSV `index,group_ordinals_v2`严格排序/唯一完整组序号，复用时重查各节点完整几何组和当前电位；support identity绑定v2标签与查询版本，拒绝活动v1复用。保留历史v1原文件只读，不回写。

现有COMSOL实现身份同时进入raw export和support的cache key；本次代码升级将保守使原raw stage miss，需要再次冷导出但仍0场Compute，不为省这次重导出新增作者权威或缓存框架。既有同版本SSA缺件局部/0native复用事实不因此改写。隔离候选先冻结六文件做b3真实CS，主repo仍供原失败gate健康分片自然收尾；等该轮结束后安全快进整合并普通push，不在活跃源闭包下热改。此处软件PASS不能代替CS native PASS。

### B 原生脉冲解析基准与最新CS阻断（0a4b7651 / 9d1556d4）

- 原instrument N3不改birth。另用synthetic N1做受管真实Fly，冻结原pulse起止、0.001us最大步长、100 Da/+1e、10 V/m线性ON场及独立SI分段常加速度解；五个开前／中／关后采样PASS，最大位置误差1.6791164e-8 mm、速度误差3.130741e-6 m/s，均在事先固定的0.0002 mm/0.02 m/s与time 1e-7 us内。0 Refine、0 COMSOL Compute，SIMION8.2.0.11。完整成功run `20261127_062747__analysis__simion__pulse-fly-30ed2c9dc75e`，manifest SHA `419AA7BEDC71B7D02EB9D8512AF40B1946A58D7DB49A2F4703D39162B9C5C3B6`，writers_confirmed、stage complete；原公共canonical IOB/production scalar/pulse回调，无新PA路径。外部 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/split-linear-fly-probe/README.md`、run_fly.py、validate.py及authority.json载明精确命令/参数/来源。这只是ON回调机制和数值基准，不是仪器场准确度、命中或Formal资格。
- 首个微型run `20261127_062623__analysis__simion__pulse-fly-4227fdd7e6ca` native与解析也完成，但漏声明私有IOB seed，retention失败。后续只读核查明确：**已有原success completion**、四worker exit/release，result failed/finalization、manifest checkpoint，容量lease仍active；不得当作无completion失联、覆盖原completion或私改ledger释放。seed由冻结build_iob.lua创建3×3×3，不是复制16MB安装placeholder；与第二run的同生成器/388B seed事后字节完全相等，仅说明after-stop身份，不能称v1原native封存。Agent3在外部recovery-v1做严格只读评估，是否可用原正常_finalize恢复原publication尚待完整审查；目前没有执行维护，没有将v1算合格。v2独立成功保持原记录。
- overlap实现冻结提交 `0a4b7651986facd1956cf9aaa2c17d811bc7c63f`（六文件），CLOC2.10实际PASS日志 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/0a4b7651-cloc.log`。隔离b3普通wheel安装成功，CLI实际已完成OFF/ON五网格原生导出与全部支持派生，原grid1重叠点在两工作点均成功通过；派生requested native_operations=0。
- b3随后**未进入Fly**，失败 `co-resident computed and cold-reopened native evidence differs`。Agent1逐项核对10个字段及路径均相等；真实MATLAB JSON用 `6.27792E+6`/`7.0E+6`，解析成精确整数值的float6277920/7000000，SIMION COMSOL-source reader仍额外要求Python int，拒绝了合法表示。已限定复用COMSOL现有_native_exact_count的严格正整数、有限、<=2^53检查；不改报告、mesh限额、字段相等性或源manifest，不放宽科学校验。修复候选尚待验证，b4暂不盲跑已知同错。
- 同时发现0a输出policy字串仍旧unique语义；独立候选 `9d1556d4607c56678d954f167e29e03c27fa36b5` 已统一两producer和active consumer为 `equipotential_dirichlet_solid_interiors_v2`，历史artifact读不变、旧活动policy拒绝。根独立26 tests 10.828s PASS，Ruff PASS；b3环境不热改。仅metadata候选还缺上述native整数表示修复，不能称最终CS通过。
- 主任务分支仍为ad385834且与origin同步，保持正在自然收尾的旧Changed源闭包；上述两个隔离候选待该轮结束后安全快进整合/普通push。Agent2已修旧entry拒绝/纯历史fixture、7个capabilities split正例，Agent5已修真实8组RF几何provenance recovery与public dispatch fixtures，各自定向PASS，尚待最终代码双发行和相称门禁。当前SSA/CC声明范围真实通过，CS仍正确性失败；Goal未完成。

### B 接续：来源保护与最终软件复验准备（2026-11-27 07时）

- 旧广Changed已自然完整结束，正式结果仍FAIL：PASS7、FAIL4、BLOCKED23、NOT_APPLICABLE19；四machine_contracts分片失败，不把blocked当通过。原 `evidence/final-changed-ad385834-docs.log` 与 `-summary.json`保留。源读取冻结已释放，主分支已安全快进隔离候选链至 `3398c72d7ac49a17668e4be3ae9a036994a00fba` 并普通push，原本地WIP不覆盖。
- 新source计数修复为 `57152517cacea2e6784fa93eda09a417df9121f5`，根26 tests 10.182s PASS。其普通wheel SHA `80d9d08a19d72df54286dd4b6520d8c3c374947eb04c71451e6d963c0354efdd`，安装b4后实际越过计数检查：OFF raw `20261127_064653__analysis__comsol__assembly-scalar-a79a821798e1`、ON raw `20261127_065051__analysis__comsol__assembly-scalar-37d391b62445` 与十个v2 supports完成。COMSOL源场依旧复用，未新Compute。
- b4尚未Fly：`20261127_065525__sim__simion__world-8450b7246601` 在进程启动前正确拒绝 `model geometry member has no active owner protection`。两个缺失直接owner为原015508 pulse-basis与012811 prepared-model；顶层恢复product保护不传递。该run summary/manifest/completion均failed、operations/releases为空，实际lease已释放、ledger ready、无b4活动进程；capacity_session日志的active是旧快照。Agent1隔离修复显式核验原来源再加入source_references，原保护guard不动；首轮23个world/binding tests根独立11.550s PASS，随后补审正常来源显式prepared依赖，尚待最终交付/原生重试。
- 旧gate失败对应fixture已分项处理：COMSOL geometry/prepared/field Source改真实8组RF或真实split Assembly/manifest provenance；recovery两项166.729s PASS、electrostatic8项/root2.175s PASS、stationary11项PASS、geometry7项PASS。publisher补真实非空expected ops与身份负例，5项PASS；Lua empty-surface六场景为末位gsub多返回参数污染，括号取单值后原全部正反例PASS，生产参数未改。SQLite owner-failure fixture明确事务后close，模块2项PASS且本次Temp cleanup成功；原gate唯一持有者未证明，未归因生产子进程或删除残留。
- Agent2保持历史pure reader/basis/窗口/renderer/oracle，旧schema11/SFI真实复飞及recovery正例改明确guard+owner0；entry3、tracking8（17.993s）、refinement3（13.810s）定向PASS。真正RF-IP场景清除借用split fixture的TOF观察污染，原Lua/HS1/输入反例保留；capabilities7项5.225s PASS。installed probe迁当前split执行、旧路径明确拒绝，并保留RF/IP/MR及历史读；完整发行尚未运行，不以开发树抽取片段冒充installed PASS。
- 微型v1 benchmark已按原success completion完成一次性私有维护，原completion SHA `E99575C91BBC472D481AA33C7B2BB4874F14A6A29808B1932885D9AB688CB7E5`及字节不变，无产品、physical_qualification仍not_granted。新增seed/audit均入manifest，retention removed=[]，ledger ready/pin/310659 B、原lease消失、result complete/released、公共resume再执行无副作用。原result/journal/completion字节在外部及run audit保全；seed身份仍after-stop对比。不是新增公共恢复能力，不改写首次retention失败历史，不启动vendor、不删文件。外部 `split-linear-fly-probe/recovery-v1/maintenance.py` 与记录保留。
- 最终验证决定：完成来源保护并冻结最终candidate后，仅运行一次公共实际增量Changed（`ad385834 → final_sha`非空路径），执行目录所选完整适用阶段，内含普通wheel/sdist重建wheel两臂；不另重复full installed、不跑Owner/Repository或大型研究。旧PASS可以作为各自原代码证据，不能拼成官方Changed PASS。最终CLOC/BA对账/实际CS成功仍待完成，Goal保持active。

### B4 显式原owner保护补齐（556303d5 后）

`split_scalar_workbench._basis_original_owner_refs` 仅提取成功field_solution中真实manifest-bound的prepared_manifest；明确依赖才保护，无依赖不扩权。已审captured共驻源继续经原resolver及原recovery request核对failed/prepared双来源，不把顶层保护当传递。原manifest禁写句柄持续到native owner结束，两个原owner显式进入source_references；worker `_protected_source` 原样保留，不复制MPH、不改删除归属。

根在整合后的主工作树运行 `python -m unittest tests.contracts.test_split_scalar_world tests.contracts.test_split_scalar_binding -q`：24 tests，11.147s PASS；真实惰性capacity lease验证消费时受保护、正常/异常结束释放，缺/篡改/未绑定原manifest拒绝，普通明确prepared依赖可用、无依赖不扩权；Ruff PASS。该单元尚待公共已安装b4重试，预期COMSOL原采样/support按真实key复用，必须以实际阶段与worker记录证明；不预先称0native或整链通过。

### B 用户入口合同同步（1868fc2c 后）

`docs/TRACING.md`与`docs/COMSOL_BACKEND.md`已同步等电位多组支持/v2标签、保守未知边界、逐工作点重核及不授物理owner/精度；`docs/tools/COMSOL_API.md`记录实际MATLAB JSON精确网格计数的格式与唯一验证helper。参考初态snapshot的version1/lineage与已验证原生birth的version2/primary_birth在用户入口明确分开。下游provider README补仓库README导航。此单元只维护当前合同与导航；实际native/gate通过范围仍由本页对应证据记录，不因文档更新提升资格。

### B3 world成功后的显式selection接线（3e2c52f1 后）

de88重试重新采样OFF/ON（原场0 Compute），其world `20261127_072142__sim__simion__world-cfea186ecb50` 四项实际exit0、summary/manifest/completion success、writer stopped；27个显式source refs已含原015508与012811，证明保护修复越过原失败。track `20261127_072417__sim__simion__track-fda5a79a70e5` 在启动native前失败，原因为workflow未传现有scalar_field_basis参数；0 operations且正常failed/已释放，未补造SCI或Fly。

`workflows.scalar_tracing.run_scalar_stages` 现将用于world的同一selection显式传入simion.track，不从metadata另建authority、不取消guard。spy回归核对完整geometry、OFF/ON及两个有序窗口一致。根执行scalar_workflow/split_scalar_binding/split_tof_tracking共17项，7.315s PASS；Ruff/LF PASS。该接线仍须用新安装版本真实Fly验证。bridge_source整体身份会保守使已完成采样/world阶段失效，实际重算须据回执报告，不声称代码升级零重算；不因此扩大缓存重构。

### B4 三个原生组合闭合（08eab366代码快照）

COMSOL→SIMION 已由普通wheel安装的公共CLI完成，Store `b3bac2eedb3340318a6d8531f8e5e8f5` 为 succeeded/ready；原SIMION owner `20261127_074232__sim__simion__track-fe43712319cc` 完成 build_tracking_iob、verify_tracking_iob、track_fly 三项操作且均exit0，包含一次实际Fly，不是三次Fly。原geometry/prepared/field/collision五个资产阶段复用；OFF/ON冷采样、支持、world、trace二十二阶段本次新做，原COMSOL场0 Compute。源码变化保守使采样键失效的事实保留，不把升级运行标为0native复用。

公开SCI重读为3初态、3终态、0事件、3个birth轨迹样本；后续请求采样时刻已晚于原生停止，不补造轨迹。detector观测complete、0/3命中、总权重3、unknown归属3，arrival/峰拟合/校准不适用。停止时刻23.00、24.27、21.83 us，均早于原pulse起点80.051373 us；未改变birth制造命中。此新链功能证据与真实N1 ON回调解析基准相互独立，不能据此授予仪器ON响应、跨后端数值等价或统计精度。

| field_source → particle_tracer | 实际版本与本机条件 | 已安装公共新链小N事实 |
|---|---|---|
| SIMION→SIMION | e95f6705/b1；SIMION8.2.0.11 | Store 52dde608d07245b99185f77da95c9a17，3/3终态、complete 0 hit、unknown3；1 Fly、无新Refine/场求解；后续N3/N2多电荷和局部重算实证见前节。 |
| COMSOL→COMSOL | e95f6705/b1；COMSOL6.4 Build293、MATLAB R2025b | Store 28234aa32d4e45bdb3da93a4883a0167，3/3终态、12记录样本（停止后Freeze）、complete 0 hit、unknown3；1 CPT、原OFF/ON场复用。 |
| COMSOL→SIMION | 08eab366/b4；同COMSOL/MATLAB及SIMION | Store b3bac2eedb3340318a6d8531f8e5e8f5，3/3终态、complete 0 hit、unknown3；OFF/ON五网格各冷采样0 Compute、支持/世界完成、1 Fly。 |

三格均为明确外部给定场、真空/B=0、已声明几何/源/时钟/脉冲的受管小N技术验收，不是任意Assembly、RF、碰撞或自洽能力。COMSOL有限外框Dirichlet与SIMION Neumann不是相同BVP，不以终态时间接近声称等价。原生字段无法给出物理接触归属时保持unavailable，不按末位置猜电极。

CS普通wheel SHA256 `6257E0064C2240788172DCE9AEAEE3360440046056D96789FE233F01BA0AF527`；作者SHA `646D263200FEA2C2733241E6841773FA1654B16BF7FC7BEA762FB024D803C5A9`、resolved SHA `BB37B6AACF2CA68D629B0F557AAE33836EEC127C191D7C3547122323187810F3`。完整manifest身份/窗口/软件版本在`scalar-installed-study/cs-final-matrix-evidence-08eab366.json`，同版本重放证据在`scalar-installed-study/repeat-08eab366/evidence.json`。

CS有效域与掩码：每工作点world675783点/原FEM有效639620、birth11475/11475、grid1 252450/229024、intermediate2 252450/236930、exit252450/244978。FEM无效点不是一律填零：只对语义几何证明严格导体内部且本工作点全部参与组电位精确相等者生成v2支持；world原36163个FEM无效节点中35279个严格导体内部填值、884个边界保持无效；其余boundary/unsupported保持拒绝。实际原生调用证明选定窗口与support可消费，不替代全仪器插值收敛。独立SDK线性场、真实N1分段常加速度和COMSOL零力解析基准的事先容差及实测误差见相应前节，未看结果后放宽容差。

主要逐字节/运行证据位于 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/`：`scalar-installed-study/result-evidence-08eab366.json`、`evidence/cc-installed-acceptance.json`、`native-reuse-acceptance/acceptance-summary.json`，作者/resolved、环境、源码身份与原owner引用均保留；旧失败原run不改写为成功缓存。

### B 最终验收对账（随最终交付记录更新）

| 验收 | 当前事实与限制 |
|---|---|
| BA01 | B0四项定向实修通过；原A writer/source_bytes/历史reader修复保留，未重立项。 |
| BA02 | 共同Recipe/CLI/API、独立field_source/tracer、预检拒绝和三格实际入口通过。 |
| BA03–04 | 独立OA/不含OA下游、注册/编译/geometry/drive/source消费闭合；冻结旧45电极oracle及原源/驱动/clock核对。RF recorded-birth已有软件迁移，未执行RF原生Fly，不外推。 |
| BA05 | 原V(t)/epoch保留；SDK原pulse和实际N1 Fly独立解析验证通过；仪器N3均早于ON停止，仪器ON效果未验证。 |
| BA06 | 三格实际已安装小N新链成功，详见上表，不授仪器物理资格。 |
| BA07–08 | 各格SI/母群/初终态/事件/轨迹与unknown边界已记录；mask/support单位及独立可解释基准通过，未测仪器COMSOL→SIMION独立点值/梯度holdout残差，不声称仪器网格收敛。 |
| BA09–10 | 真实worker生命周期/原owner保护与正常失败收尾，受控父退出/子仍活/取消恢复合同，阶段预算与唯一删除owner；实际reserve触发合格GC。未把登记215153B说成独立测得释放字节。 |
| BA11 | SSA真实repeat/API重放无新增native、K2只增N2、缺443B受控缓存只重算N3trace、GC保留历史SCI；CS同版本重放8448b694e34f486aba0a783744a32d2f ready/succeeded、27/27 stage复用；原生根前后3266项path/size清单完全一致、无新增owner/receipt；无native-control记录的worker计数为null而非伪称实测0。两个run公开读取的数据/分析逐项一致。 |
| BA12 | K1及K2 N3/N2、100Da的+1/+2、权重总和4、完整0hit/分析不适用、母群归并与失败负例通过。 |
| BA13–14 | B链跨组件重释入口拒绝；合法分批/观测及历史reader保留；新链无Candidate/Formal总等级。旧Candidate/compensation的本地初态实验及历史owner、IP/MR等列C；MATLAB guard原生正反例未执行。 |
| BA15 | 声明范围内PASS：ee0聚焦Changed、90d6d5e8定向87项/meta10项及最终双发行离仓验收、最终b6公共CLI、规范CLOC均有实际证据。原08广Changed仍FAIL；原15消费者11 PASS/4 FAIL，修复后按影响定向复验，未重称全catalog绿灯；深路径旧90秒测试仍FAIL并有明确C/P4条件。最终代码与后续docs-only交付身份分开。 |

### B 可复制的已安装命令

下列命令在已有已封存原生资产及授权工具环境重放；路径含该主机环境。重新冷建场/大型研究不是这些命令的隐含前置。完整能力选择/作者冻结/预算由所指作者及environment承担，不以source-revision参数替代真实安装代码身份。

```powershell
$deliveryRoot = 'C:/Users/Liao/msplatform-artifacts/architecture-b-20261127'
$nativeWorkspace = 'C:/Users/Liao/mass_spectrometry/artifacts/batch_b_comsol_split_small_20261127'
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH = 'C:/Users/Liao/mass_spectrometry/artifacts/platform/host_resources.sqlite3'
# SSA，同质量+1/+2，N3/N2；原作者和场manifest必须仍存在
& "$deliveryRoot/installed-standalone-b1/Scripts/python.exe" -I -m msplatform run "$deliveryRoot/native-reuse-acceptance/authors/oa_split_tof_mass_scan_small_v1.toml" --artifact-root "$deliveryRoot/native-reuse-acceptance/store" --reserve-bytes 1073741824 --execution-environment "$deliveryRoot/simion-installed-standalone-b1/environment.json" --profile small_native --workspace $nativeWorkspace --source-revision e95f6705cfe1544c269bab66504a046f5daae759
# CC，原birth/原OFF/ON；一次真实CPT可能耗时，已有缓存按实际阶段复用
& "$deliveryRoot/installed-standalone-b1/Scripts/python.exe" -I -m msplatform run 'C:/Users/Liao/mass_spectrometry/artifacts/batch_b_comsol_small_cli_20261127/oa_split_tof_comsol_small_reused_v1.toml' --artifact-root "$deliveryRoot/comsol-installed-store" --reserve-bytes 1073741824 --execution-environment "$deliveryRoot/comsol-installed-e95f6705/environment.json" --profile trace_existing_field --workspace $nativeWorkspace --source-revision e95f6705cfe1544c269bab66504a046f5daae759
# CS，08eab366已安装冻结包与相同作者/窗口
& "$deliveryRoot/installed-standalone-b4/Scripts/python.exe" -I -m msplatform run "$deliveryRoot/scalar-installed-study/scalar_recipe.toml" --artifact-root "$deliveryRoot/scalar-installed-store" --reserve-bytes 1073741824 --execution-environment "$deliveryRoot/scalar-installed-study/environment-08eab366.json" --profile scalar_native --workspace $nativeWorkspace --source-revision 08eab3660225ca48382333a4c56068533afd8a22
```

上面是运行/重放命令；有意删除单个缓存和调整GC水位的六阶段验收已执行，不应当作日常命令反复执行。公共API重放脚本 `native-reuse-acceptance/api_repeat.py` 保留完整前后native目录清单与公开读取事实。

### B 临时构建副本清理

确认十二个 `distribution-<sha>/source` 目录均在本任务外部根内、无reparse、无活动进程引用，并保留每份source.tar及SHA、wheel、build/install日志后，使用PowerShell原生Remove-Item仅删除重复解包树。逻辑文件字节合计4,850,159,822 B，未独立测定并发门禁期间物理释放量；可由保留归档/原Git提交重建。证据 `evidence/extracted-build-source-cleanup.json`。不删除原生PA/MPH、科学Store、已安装环境、原研究产物或门禁Temp。此前自动审批拒绝的三个Temp清理目标保持原状，未重试或绕过。

### B 最终增量复验发现的问题（08eab366轮，原轮已结束）

本轮普通双发行离仓父测试已实际PASS（1951.566 s），两臂参考链包含真实DOP853、独立电场解析对照、重读/复用/作者快照，B配方预检/退役拒绝亦PASS；不是新的厂商native。安装后36个选中路径的bytes/SHA、HEAD和status不变。

完整Changed为FAIL，不能以安装通过掩盖：`test_scalar_pa_fill.PaFillTests.test_conflict_never_publishes` 的科学guard正确拒绝不同电位，旧断言文案未迁；`test_scientific_core_boundaries` 发现 simion_field_reference 对recipes的实际逆向依赖。后一项不是测试误报，修复职责上移至现有native_tracing，不放宽boundary白名单。原两个失败分片及其他健康分片均已自然结束，原log/summary保留。原发行身份在 `evidence/final-changed-08eab366-distribution-hashes.json`，不冒充后续新代码安装证据。最终修复、影响范围验证与BA15仍待闭合。

### B 门禁发现的职责修复（08eab366后，本主题提交）

最终08轮实际9 PASS/2 FAIL/15 BLOCKED/27 NOT_APPLICABLE，3337.056s，机器分片01 506、02 474、03 772、04 648合计2400 tests；1项symlink创建权限skip、2 failure。两个失败分别为PA填充负例仍要求旧shape-query错误文本，以及field-reference helper对recipes的实际逆向依赖。原轮不回写PASS。

`native_tracing._validated_simion_field_reference`复用唯一validate_recipe/validate_collision_reference，在源guard前核验冻结引用；`_admit_simion_field_reference`由已验证snapshot解码时钟并调用低层。`simion_field_reference.admit_simion_field_reference`接收Study/reference/clock，保留独立重编全模型及场numerics/design/bank/member/downstream/clock验证，不导入recipes、不新增recipe权威或豁免边界。预检和实际执行统一走同一包装，实际源guard作用域不缩短。测试保留完整原模型/字段/引用篡改与保护负例，新增snapshot篡改在guard前拒绝；PA测试精确匹配不同电位冲突的新错误，未改生产guard。

根实际执行 `python -m unittest tests.contracts.test_scientific_core_boundaries tests.contracts.test_simion_field_reference tests.contracts.test_scalar_pa_fill tests.contracts.test_native_workflow tests.contracts.test_native_asset_recipe -q`：42 tests，22.074s PASS；四文件Ruff与git diff --check PASS。log为外部 `evidence/boundary-fix-targeted.log`。本单元尚未取得新SHA普通双发行/已安装native资格；原08及e95原生结果保持各自代码身份，不自动提升为本提交证据。

验证选择：没有合法public Resume/failed-only门禁；PlanPath是同checkout冻结选择，不能修改后消费旧计划。后续采用公共窄Changed验证真实变动测试、原15 blocked消费者的原catalog命令逐项补检，以及最终代码完整普通双发行父方法；所有结果按项记录，不拼出一次原完整Changed PASS。不重复未受影响的2400项或冷求场。最终必要检查失败则继续按实际原因处理。


### B 最终受影响已安装原生复验（ee0bb140）

最终代码为 `ee0bb140d425ec9fa727a149808ed2bc60cc40ca`。普通隔离构建wheel SHA256 `A38BC2D33E53035BC13DA6F323A66C4BB3B026D26B3D3D60141E2AE6E2D28E57`，安装到独立b5，不升级b1/b4。最终安装测试wheel与b5 wheel的1345个msplatform/成员逐字节完全一致（归档metadata不混比），证据`evidence/ee0-native-and-installed-wheel-payload-comparison.json`。

保持原作者、原Study、源birth、原031207 sealed fields和原环境策略，仅将Python/policy_path指向b5。首次Store `8fa83f03944b4516ac5c3fb13f41cfc6`和同版本重复 `5d76749d7f4048b4876fa14e1be937c7`均succeeded/ready。新增成功ground `20261127_085349__sim__simion__ground-61a274793a36`的6项操作和track `20261127_085504__sim__simion__track-f06eab9768c4`的3项操作均exit0，包含一次Fly；无新Refine/COMSOL Compute，不将9个worker误称9次Fly。所有9条native binding complete，两个原owner lease文件已消失，Store claims/reservations=0。

重复运行stage_productions=[]、无新增native-control证据，worker_count为null/unavailable（不是实测计数0）；3374项原生路径/size及小receipt/manifest SHA前后完全不变。公共read_particle_data/summarize/analyze的初态/终态/事件/轨迹/分析逐项一致。3母群完整，complete 0 hit、unknown归属3、轨迹仅各birth样本，不授仪器精度或动态ON资格。完整记录`final-simion-ee0bb140/acceptance.json`及before/after-first/after-repeat、first/repeat日志。

本次职责移动仅在显式SIMION引用分支；COMSOL原生/采样分支与原物理、vendor接口未改，42项边界/场引用/原生workflow定向复验通过。CC/CS真实新链资格仍绑定各自e95/08代码，不自动贴ee0新标签；不重复未受影响的昂贵原场/CPT/冷采样。

可复制的最终SSA命令（工作目录任意；所有外部原资产须保留）：

```powershell
$deliveryRoot = 'C:/Users/Liao/msplatform-artifacts/architecture-b-20261127'
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH = 'C:/Users/Liao/mass_spectrometry/artifacts/platform/host_resources.sqlite3'
& "$deliveryRoot/installed-standalone-b5/Scripts/python.exe" -I -m msplatform run "$deliveryRoot/explicit-simion-source-study/oa_split_tof_native_small_v1.toml" --artifact-root "$deliveryRoot/final-simion-ee0bb140/store" --reserve-bytes 1073741824 --execution-environment "$deliveryRoot/final-simion-ee0bb140/environment.json" --profile small_native --workspace 'C:/Users/Liao/mass_spectrometry/artifacts/batch_b_comsol_split_small_20261127' --source-revision ee0bb140d425ec9fa727a149808ed2bc60cc40ca
```

同质量+1/+2的真实N3/N2 mass_scan与局部重算/GC仍见此前e95专项命令及证据，不把最终单物种重复冒充重新做了整个六阶段试验。


### B 最终普通发行与聚焦门禁（ee0bb140）

公共命令 `tools/repository/verify.ps1 -Scope Changed -PythonExe ./.venv/Scripts/python.exe -ChangedPath tests/contracts/test_installed_scientific_core.py,tests/contracts/test_simion_field_reference.py,tests/contracts/test_scalar_pa_fill.py -SummaryPath <external>`（PowerShell调用时ChangedPath传真实数组）实际PASS：7 PASS、37 NOT_APPLICABLE，1820.198s。三个unittest分片分别11/6/11项，共28 tests、0 skips。完整普通双发行父方法1794.208s PASS；wheel与sdist重建wheel各自离仓执行真实DOP853/独立解析/重读/复用/作者快照及B公开配方预检/退役拒绝，B probe明确native_run=0，与上述b5实际native证据分开。

日志/summary及input/post记录在外部 `evidence/final-focused-ee0bb140*`。结束时HEAD、三个选中路径bytes/SHA一致，staged/unstaged实际diff为空；不是利用空Changed选择取得PASS。该scope仅声明实际列明检查，未重跑08轮2400项，也不把旧广Changed FAIL改成PASS。原15 blocked消费者的完整原命令另行逐项补检，最终结果见后续对账。

最终发行SHA256：普通wheel `605D9A444600DC307FC6483A724F401AE566869B885F274364D81160473830FF`；sdist `290A6A9FEFFE07AEF5B048070D5B29D85AC0FD0DA5B27690EA4230A510B231D7`；sdist重建wheel `697773C8AE5636EFD57D93349149FB0FB48CF4B438D60570A793EF9517EF9F3E`。完整文件大小与路径在 `evidence/final-focused-ee0bb140-distribution-hashes.json`；测试自身按既有临时生命周期清理发行Temp，native b5独立普通wheel保留。

### B 原 blocked 消费者补检（ee0bb140 原始结果）

由最终checkout的未修改官方PlanOnly逐项对照原command/modules/requires/resource后执行，15项前后40输入SHA均一致。以下是原始结果，不因后续修复回写PASS。tests_run按completed invocation统计，包含阶段间重复，不将subtest outcome数冒充测试数。

| stage | 原结果 | tests_run | skips |
|---|---|---:|---:|
| simion_backend | PASS | 371 | 7 |
| rf_multipole_domain_tests | PASS | 524 | 2 |
| instrument_assembly__tests_01 | PASS | 123 | 0 |
| instrument_assembly__tests_02 | PASS | 156 | 0 |
| instrument_assembly__tests_03 | PASS | 238 | 0 |
| instrument_assembly__tests_04 | FAIL | 217 | 0 |
| parallel_mirror_dual_stripe_mr_tof_static | PASS | 142 | 1 |
| single_reflection_oa_tof_mass_analyzer_static | PASS | N/A（静态前置） | 0 |
| single_reflection_oa_tof_mass_analyzer_static__tests_01 | FAIL | 84 | 0 |
| single_reflection_oa_tof_mass_analyzer_static__tests_02 | FAIL | 232 | 2 |
| single_reflection_oa_tof_mass_analyzer_static__tests_03 | PASS | 159 | 0 |
| single_reflection_oa_tof_mass_analyzer_static__tests_04 | FAIL | 304 | 0 |
| rf_multipole_quadrupole_static | PASS | 338 | 0 |
| rf_multipole_hexapole_static | PASS | 18 | 0 |
| rf_multipole_octupole_static | PASS | 18 | 0 |

完整命令、原日志、逐个skip名称和原因见 `evidence/focused-ee0-blocked-detailed-report.json`。其中portable Lua单例后来以局部PATH实际PASS（1 test，0.408s，`evidence/portable-lua-recheck-ee0bb140.log`）；原RF suite skip不删除。需显式native授权/lease、retained native-97、历史source snapshot与OATOF_THREE_ZONE_T5_RECEIPT的其他跳过保持未验证。

深路径ReanalyzeOnly旧测试原90秒FAIL继续保留；其observer早于B即已失配，超时后真实Python分析自然完成3 species/0native，source通过11exports认证且两次resume前后字节不变，错误context拒绝、正确context恢复PASS，host/capacity均释放。具体cwd/alias断言未由旧observer证明，留C/P4；未比较B前耗时，不推断无性能回归。证据 `evidence/deep-reanalysis-diagnostic/evidence.md` / `.json`，独立范围审计 `evidence/b-exit-scope-independent-audit.md`。不得将该历史case或整catalog称PASS。

### B6 消费者补检后的最小收尾（ee0bb140后，本主题提交）

唯一生产变化是 `workflows/single_reflection_flight/continuation.py::render_legacy_iob_builder` 两条当前locator完整字面值。继续要求调用总数5、各项唯一、已知header/CLI包络和整段字节比对；未知/旧表达式及额外locator拒绝。B canonical IOB已加入preserve_canonical_instances，原变换器未同步，确属保留whole-batch历史兼容路径的软件回归。没有恢复旧composite新执行或改动物理/求解器/源/clock。

测试同步分别是：旧recorded-birth composite正例改实际ContractError+owner0，保留模型/几何/clock/源篡改；当前plan6 RF的粒子、clock、model与producer绑定另由现有v12/tracking实际公开调用测试覆盖。旧mass run/resume不可再用来生成新母资产，七个旧producer成功/故障断言替为两个具名API/真实PS入口拒绝测试，owner/native0；历史reanalysis/来源篡改/终结恢复独立fixture和方法保留。新mass_scan的N3/N2、多电荷、局部重算、失败和重读由新链独立证据验证，不称旧producer仍通过。

reflectron compensation本轮未迁入split生产：测试改用现有旧author→resolved→Assembly→private纯compiler的历史inert oracle，完整旧合同/源/clock保留，不拼接/重命名split字段、不伪称真实native；五项原正负basis断言均保留。ideal source package fixture补真实single_reflection_tof依赖，原mutate/missing-executor反例保留；权限测试分别验证退休mass/Formal Validate不创建owner/lease，其他合法入口的permission/release保持。原项目Formal Verify/Publish/Recover和resume_finalization不被退休。

既有安装probe新增从purelib内实际读取iob_core并执行严格continuation lowering/未知locator拒绝，marker为`INSTALLED_B_CONTINUATION=PASS current_locator=1 unknown_rejected=1`。同一marker加入reference_only和完整两臂父断言；此时仍待本提交实际安装，不能把开发树或外部候选PASS冒充installed。

根主工作树实际87 tests、285.105s、0 skips PASS（whole continuation/recorded-birth consumer、边界、RF绑定、退休API/PS、compensation及两个package/permission病例）；Ruff、git diff --check、repository_text_bytes PASS。原命令选择逐行保留在外部`evidence/final-consumer-fixes-tests.txt`，log为`evidence/final-consumer-fixes-targeted.log`。不重复已完成的2400项、20分钟Candidate全模块或无关完整32分钟RF/IP安装；最终实际ordinary两发行参考/B/新reader验收仍将执行。

```powershell
# 在simulation_repo根运行；这是定向软件回归，不启动商业求解器
$env:SIMION_LUA_EXE = 'C:/Program Files/SIMION-2020/lua.exe'
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH = 'C:/Users/Liao/mass_spectrometry/artifacts/platform/host_resources.sqlite3'
$tests = Get-Content 'C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/evidence/final-consumer-fixes-tests.txt'
& ./.venv/Scripts/python.exe -m unittest @tests -q
```

历史deep case的原始失败与后续实际功能证据分轴记录，依据独立范围审计留C/P4：若需声明该深路径cwd/stream alias合同或要求相关旧Owner全绿，必须先重建有效observer，再按明确预算核验；不能从本次晚于90s的成功推断此前性能或每时刻保护。本轮BA09依靠独立生命周期合同和真实native保护证据，不用此单一诊断冒充。

清理：此前12个解包source逻辑字节4,850,159,822 B；本次普通移除两个已提交/备份的临时worktree（225,725,941 B及223,228,025 B）和distribution-ee0/source（404,358,497 B）。只统计删除内容的逻辑文件字节，未独立测得并发期间物理释放。完整raw备份/补丁在`evidence/worktree-backups/`，清理审计`evidence/final-worktree-cleanup.json`。所有对应Git提交/source.tar/wheel/log仍可重建；不动研究PA/MPH和真实Store，三个原自动审批拒绝Temp保持不动。


### B 累计 CLOC（08eab366代码快照）

规范工具实际PASS；原日志 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/code-08eab366-cloc.log`。每格为 基线 → 结果（delta）；只统计指定提交，不把未跟踪产物或WIP算入。

#### total

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 282 → 291 (+9) | 0 → 0 (+0) | 0 → 0 (+0) | 126022 → 130154 (+4132) |
| Lua | 119 → 120 (+1) | 413 → 416 (+3) | 828 → 830 (+2) | 13219 → 13273 (+54) |
| MATLAB | 186 → 188 (+2) | 1066 → 1068 (+2) | 2053 → 2067 (+14) | 19701 → 20023 (+322) |
| PowerShell | 150 → 150 (+0) | 1100 → 1101 (+1) | 1195 → 1195 (+0) | 46113 → 46242 (+129) |
| Python | 1435 → 1499 (+64) | 32921 → 33761 (+840) | 42493 → 43073 (+580) | 396258 → 407993 (+11735) |
| SIMION GEM | 10 → 10 (+0) | 26 → 26 (+0) | 51 → 51 (+0) | 214 → 214 (+0) |
| TOML | 5 → 9 (+4) | 43 → 46 (+3) | 2 → 2 (+0) | 219 → 283 (+64) |
| YAML | 2 → 2 (+0) | 8 → 8 (+0) | 20 → 20 (+0) | 506 → 506 (+0) |
| SUM | 2189 → 2269 (+80) | 35577 → 36426 (+849) | 46642 → 47238 (+596) | 602252 → 618688 (+16436) |
#### production

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 259 → 267 (+8) | 0 → 0 (+0) | 0 → 0 (+0) | 42340 → 45539 (+3199) |
| Lua | 99 → 100 (+1) | 333 → 336 (+3) | 703 → 705 (+2) | 11141 → 11195 (+54) |
| MATLAB | 118 → 120 (+2) | 526 → 528 (+2) | 1462 → 1476 (+14) | 12164 → 12486 (+322) |
| PowerShell | 138 → 138 (+0) | 1037 → 1038 (+1) | 1149 → 1149 (+0) | 44012 → 44131 (+119) |
| Python | 685 → 714 (+29) | 16804 → 17255 (+451) | 11609 → 11933 (+324) | 182981 → 189466 (+6485) |
| SIMION GEM | 10 → 10 (+0) | 26 → 26 (+0) | 51 → 51 (+0) | 214 → 214 (+0) |
| TOML | 5 → 9 (+4) | 43 → 46 (+3) | 2 → 2 (+0) | 219 → 283 (+64) |
| YAML | 2 → 2 (+0) | 8 → 8 (+0) | 20 → 20 (+0) | 506 → 506 (+0) |
| SUM | 1316 → 1360 (+44) | 18777 → 19237 (+460) | 14996 → 15336 (+340) | 293577 → 303820 (+10243) |
#### tests

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 23 → 24 (+1) | 0 → 0 (+0) | 0 → 0 (+0) | 83682 → 84615 (+933) |
| Lua | 20 → 20 (+0) | 80 → 80 (+0) | 125 → 125 (+0) | 2078 → 2078 (+0) |
| MATLAB | 68 → 68 (+0) | 540 → 540 (+0) | 591 → 591 (+0) | 7537 → 7537 (+0) |
| PowerShell | 12 → 12 (+0) | 63 → 63 (+0) | 46 → 46 (+0) | 2101 → 2111 (+10) |
| Python | 750 → 785 (+35) | 16117 → 16506 (+389) | 30884 → 31140 (+256) | 213277 → 218527 (+5250) |
| SUM | 873 → 909 (+36) | 16800 → 17189 (+389) | 31646 → 31902 (+256) | 308675 → 314868 (+6193) |
#### unclassified

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| SUM | 0 → 0 (+0) | 0 → 0 (+0) | 0 → 0 (+0) | 0 → 0 (+0) |

#### 输入身份与完整过滤口径

```text
BASELINE=a9d76aa4dcdbaf8099c9ce5aa0585d6fce18c3be
RESULT=08eab3660225ca48382333a4c56068533afd8a22
CLOC_VERSION=2.10
CREATED_UTC=2026-11-26T23:31:17.5907223+00:00
CLASSIFIER_SHA256=d3abfc94e920066445561b696c76131b43eab9713a0cbcb9e2c1270ba7136952
LANGUAGE_DEFINITION_SHA256=985e60f06bd8981c36966a0895cccfccd182fd625c79eb6ae94b65a12c5508a6
INPUT_IDENTITY SNAPSHOT=baseline FILES=2234 SHA256=2e9c89b9e7a4ddd9d2d2e95a292cfbe15ca5b439965fa762bd82c4277fa07818
INPUT_IDENTITY SNAPSHOT=result FILES=2314 SHA256=c362a78247cf671b52190e0b2ac8f5dcc3c4d40617dcd1bf4f744742832948f9
FILTER=extensions=.py,.m,.ps1,.lua,.gem,.fly2,.json,.toml,.yml,.yaml,.c,.h,.cc,.cpp,.cxx,.hpp,.cs,.java,.js,.jsx,.ts,.tsx,.go,.rs,.rb,.php,.swift,.kt,.kts,.sh,.bash,.zsh,.bat,.cmd;excluded_components=.git,.venv,.tmp,artifacts,generated,vendor,vendors,third_party,third-party,thirdparty,run,runs;excluded_lifecycle_paths=any/docs/history/**|root/scratch/**|artifacts/projects/<project>/(archive|scratch)/**;language_overrides=.m:MATLAB|.fly2:Lua|.gem:SIMION_GEM;production=execution_profile_entrypoint|run_*.ps1|verify_*.ps1|tests/support(non-test-named);tests=fixture|test_support|testing_support_path|test_*.(py|ps1|m|lua)|*_test.py|tests_boundary/*_fixtures.py|tests/**/__init__.py|*Test.m|*.Tests.*;unclassified=other_code_below_test_or_tests_path;worktree_source=git_tracked_plus_nonignored_untracked
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=production REASON=active_powershell_entrypoint FILES=53
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=production REASON=execution_profile_entrypoint FILES=17
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=production REASON=non_test_source FILES=1246
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=tests REASON=test_filename FILES=842
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=tests REASON=test_support_path FILES=76
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=production REASON=active_powershell_entrypoint FILES=53
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=production REASON=execution_profile_entrypoint FILES=17
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=production REASON=non_test_source FILES=1290
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=tests REASON=test_filename FILES=876
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=tests REASON=test_support_path FILES=78
```

功能分类完整输出保留在原日志。

### B 累计 CLOC（至 f216a7af，不含后续改动）

基线 `a9d76aa4dcdbaf8099c9ce5aa0585d6fce18c3be` → 结果 `f216a7afd0a3b27be21402915209defa9964d78e`；CLOC 2.10；源日志 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/f216a7af-cloc.log`。

生成时间：`2026-11-26T19:00:42.8870293+00:00`；分类器 SHA-256 `d3abfc94e920066445561b696c76131b43eab9713a0cbcb9e2c1270ba7136952`；语言定义 SHA-256 `985e60f06bd8981c36966a0895cccfccd182fd625c79eb6ae94b65a12c5508a6`。

以下每格为 基线 → 结果（变化），直接转录日志。

#### Total

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 282 → 290 (+8) | 0 → 0 (+0) | 0 → 0 (+0) | 126022 → 129542 (+3520) |
| Lua | 119 → 120 (+1) | 413 → 416 (+3) | 828 → 830 (+2) | 13219 → 13257 (+38) |
| MATLAB | 186 → 188 (+2) | 1066 → 1066 (+0) | 2053 → 2065 (+12) | 19701 → 19951 (+250) |
| PowerShell | 150 → 150 (+0) | 1100 → 1100 (+0) | 1195 → 1195 (+0) | 46113 → 46229 (+116) |
| Python | 1435 → 1487 (+52) | 32921 → 33596 (+675) | 42493 → 42932 (+439) | 396258 → 405297 (+9039) |
| SIMION GEM | 10 → 10 (+0) | 26 → 26 (+0) | 51 → 51 (+0) | 214 → 214 (+0) |
| TOML | 5 → 8 (+3) | 43 → 45 (+2) | 2 → 2 (+0) | 219 → 267 (+48) |
| YAML | 2 → 2 (+0) | 8 → 8 (+0) | 20 → 20 (+0) | 506 → 506 (+0) |
| SUM | 2189 → 2255 (+66) | 35577 → 36257 (+680) | 46642 → 47095 (+453) | 602252 → 615263 (+13011) |

#### Production

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 259 → 266 (+7) | 0 → 0 (+0) | 0 → 0 (+0) | 42340 → 44927 (+2587) |
| Lua | 99 → 100 (+1) | 333 → 336 (+3) | 703 → 705 (+2) | 11141 → 11179 (+38) |
| MATLAB | 118 → 120 (+2) | 526 → 526 (+0) | 1462 → 1474 (+12) | 12164 → 12414 (+250) |
| PowerShell | 138 → 138 (+0) | 1037 → 1037 (+0) | 1149 → 1149 (+0) | 44012 → 44128 (+116) |
| Python | 685 → 711 (+26) | 16804 → 17189 (+385) | 11609 → 11881 (+272) | 182981 → 188154 (+5173) |
| SIMION GEM | 10 → 10 (+0) | 26 → 26 (+0) | 51 → 51 (+0) | 214 → 214 (+0) |
| TOML | 5 → 8 (+3) | 43 → 45 (+2) | 2 → 2 (+0) | 219 → 267 (+48) |
| YAML | 2 → 2 (+0) | 8 → 8 (+0) | 20 → 20 (+0) | 506 → 506 (+0) |
| SUM | 1316 → 1355 (+39) | 18777 → 19167 (+390) | 14996 → 15282 (+286) | 293577 → 301789 (+8212) |

#### Tests

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 23 → 24 (+1) | 0 → 0 (+0) | 0 → 0 (+0) | 83682 → 84615 (+933) |
| Lua | 20 → 20 (+0) | 80 → 80 (+0) | 125 → 125 (+0) | 2078 → 2078 (+0) |
| MATLAB | 68 → 68 (+0) | 540 → 540 (+0) | 591 → 591 (+0) | 7537 → 7537 (+0) |
| PowerShell | 12 → 12 (+0) | 63 → 63 (+0) | 46 → 46 (+0) | 2101 → 2101 (+0) |
| Python | 750 → 776 (+26) | 16117 → 16407 (+290) | 30884 → 31051 (+167) | 213277 → 217143 (+3866) |
| SUM | 873 → 900 (+27) | 16800 → 17090 (+290) | 31646 → 31813 (+167) | 308675 → 313474 (+4799) |

#### Unclassified

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| SUM | 0 → 0 (+0) | 0 → 0 (+0) | 0 → 0 (+0) | 0 → 0 (+0) |

#### 输入快照与分类统计

```text
WORKTREE_DIRTY=true
WORKTREE_TRACKED_DIRTY_COUNT=10
WORKTREE_UNTRACKED_COUNT=15
INPUT_IDENTITY SNAPSHOT=baseline FILES=2234 SHA256=2e9c89b9e7a4ddd9d2d2e95a292cfbe15ca5b439965fa762bd82c4277fa07818
INPUT_IDENTITY SNAPSHOT=result FILES=2300 SHA256=85dff72c8bee7d4bb94fee1bbcc63a8e92c582a1092dff0f2f8119e9698c63be
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=production REASON=active_powershell_entrypoint FILES=53
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=production REASON=execution_profile_entrypoint FILES=17
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=production REASON=non_test_source FILES=1246
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=tests REASON=test_filename FILES=842
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=tests REASON=test_support_path FILES=76
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=production REASON=active_powershell_entrypoint FILES=53
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=production REASON=execution_profile_entrypoint FILES=17
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=production REASON=non_test_source FILES=1285
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=tests REASON=test_filename FILES=868
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=tests REASON=test_support_path FILES=77
```

#### 过滤及分类口径

```text
extensions=.py,.m,.ps1,.lua,.gem,.fly2,.json,.toml,.yml,.yaml,.c,.h,.cc,.cpp,.cxx,.hpp,.cs,.java,.js,.jsx,.ts,.tsx,.go,.rs,.rb,.php,.swift,.kt,.kts,.sh,.bash,.zsh,.bat,.cmd;excluded_components=.git,.venv,.tmp,artifacts,generated,vendor,vendors,third_party,third-party,thirdparty,run,runs;excluded_lifecycle_paths=any/docs/history/**|root/scratch/**|artifacts/projects/<project>/(archive|scratch)/**;language_overrides=.m:MATLAB|.fly2:Lua|.gem:SIMION_GEM;production=execution_profile_entrypoint|run_*.ps1|verify_*.ps1|tests/support(non-test-named);tests=fixture|test_support|testing_support_path|test_*.(py|ps1|m|lua)|*_test.py|tests_boundary/*_fixtures.py|tests/**/__init__.py|*Test.m|*.Tests.*;unclassified=other_code_below_test_or_tests_path;worktree_source=git_tracked_plus_nonignored_untracked
```

源日志同时记录功能分类；本摘要仅转录指定两个提交快照，未重新运行 CLOC，WORKTREE 状态仅为日志运行时环境信息。

### B 累计 CLOC（至 c4398e9c，后续未提交改动不计）

基线 `a9d76aa4dcdbaf8099c9ce5aa0585d6fce18c3be` → 结果 `c4398e9c4aeb2b4449cbb99a3338606ae743e6aa`；CLOC 2.10；原日志 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/c4398e9c-cloc.log`。
生成时间 `2026-11-26T20:40:03.0906419+00:00`；classifier SHA256 `d3abfc94e920066445561b696c76131b43eab9713a0cbcb9e2c1270ba7136952`；语言定义 SHA256 `985e60f06bd8981c36966a0895cccfccd182fd625c79eb6ae94b65a12c5508a6`。
以下每格为 基线 → 结果（delta），直接由规范工具输出转录；不以工作区增量冒充提交快照。

#### total

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 282 → 291 (+9) | 0 → 0 (+0) | 0 → 0 (+0) | 126022 → 130154 (+4132) |
| Lua | 119 → 120 (+1) | 413 → 416 (+3) | 828 → 830 (+2) | 13219 → 13257 (+38) |
| MATLAB | 186 → 188 (+2) | 1066 → 1068 (+2) | 2053 → 2067 (+14) | 19701 → 20023 (+322) |
| PowerShell | 150 → 150 (+0) | 1100 → 1101 (+1) | 1195 → 1195 (+0) | 46113 → 46232 (+119) |
| Python | 1435 → 1494 (+59) | 32921 → 33677 (+756) | 42493 → 43025 (+532) | 396258 → 406641 (+10383) |
| SIMION GEM | 10 → 10 (+0) | 26 → 26 (+0) | 51 → 51 (+0) | 214 → 214 (+0) |
| TOML | 5 → 9 (+4) | 43 → 46 (+3) | 2 → 2 (+0) | 219 → 283 (+64) |
| YAML | 2 → 2 (+0) | 8 → 8 (+0) | 20 → 20 (+0) | 506 → 506 (+0) |
| SUM | 2189 → 2264 (+75) | 35577 → 36342 (+765) | 46642 → 47190 (+548) | 602252 → 617310 (+15058) |

#### production

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 259 → 267 (+8) | 0 → 0 (+0) | 0 → 0 (+0) | 42340 → 45539 (+3199) |
| Lua | 99 → 100 (+1) | 333 → 336 (+3) | 703 → 705 (+2) | 11141 → 11179 (+38) |
| MATLAB | 118 → 120 (+2) | 526 → 528 (+2) | 1462 → 1476 (+14) | 12164 → 12486 (+322) |
| PowerShell | 138 → 138 (+0) | 1037 → 1038 (+1) | 1149 → 1149 (+0) | 44012 → 44131 (+119) |
| Python | 685 → 713 (+28) | 16804 → 17218 (+414) | 11609 → 11904 (+295) | 182981 → 188785 (+5804) |
| SIMION GEM | 10 → 10 (+0) | 26 → 26 (+0) | 51 → 51 (+0) | 214 → 214 (+0) |
| TOML | 5 → 9 (+4) | 43 → 46 (+3) | 2 → 2 (+0) | 219 → 283 (+64) |
| YAML | 2 → 2 (+0) | 8 → 8 (+0) | 20 → 20 (+0) | 506 → 506 (+0) |
| SUM | 1316 → 1359 (+43) | 18777 → 19200 (+423) | 14996 → 15307 (+311) | 293577 → 303123 (+9546) |

#### tests

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| JSON | 23 → 24 (+1) | 0 → 0 (+0) | 0 → 0 (+0) | 83682 → 84615 (+933) |
| Lua | 20 → 20 (+0) | 80 → 80 (+0) | 125 → 125 (+0) | 2078 → 2078 (+0) |
| MATLAB | 68 → 68 (+0) | 540 → 540 (+0) | 591 → 591 (+0) | 7537 → 7537 (+0) |
| PowerShell | 12 → 12 (+0) | 63 → 63 (+0) | 46 → 46 (+0) | 2101 → 2101 (+0) |
| Python | 750 → 781 (+31) | 16117 → 16459 (+342) | 30884 → 31121 (+237) | 213277 → 217856 (+4579) |
| SUM | 873 → 905 (+32) | 16800 → 17142 (+342) | 31646 → 31883 (+237) | 308675 → 314187 (+5512) |

#### unclassified

| Language | Files | Blank | Comment | Code |
|---|---:|---:|---:|---:|
| SUM | 0 → 0 (+0) | 0 → 0 (+0) | 0 → 0 (+0) | 0 → 0 (+0) |

#### 输入快照、分类与过滤

```text
WORKTREE_DIRTY=true
WORKTREE_TRACKED_DIRTY_COUNT=39
WORKTREE_UNTRACKED_COUNT=19
INPUT_IDENTITY SNAPSHOT=baseline FILES=2234 SHA256=2e9c89b9e7a4ddd9d2d2e95a292cfbe15ca5b439965fa762bd82c4277fa07818
INPUT_IDENTITY SNAPSHOT=result FILES=2309 SHA256=856d824220941b383f47236321c85877e28bf65d46503503ef69b1443621db3b
FILTER=extensions=.py,.m,.ps1,.lua,.gem,.fly2,.json,.toml,.yml,.yaml,.c,.h,.cc,.cpp,.cxx,.hpp,.cs,.java,.js,.jsx,.ts,.tsx,.go,.rs,.rb,.php,.swift,.kt,.kts,.sh,.bash,.zsh,.bat,.cmd;excluded_components=.git,.venv,.tmp,artifacts,generated,vendor,vendors,third_party,third-party,thirdparty,run,runs;excluded_lifecycle_paths=any/docs/history/**|root/scratch/**|artifacts/projects/<project>/(archive|scratch)/**;language_overrides=.m:MATLAB|.fly2:Lua|.gem:SIMION_GEM;production=execution_profile_entrypoint|run_*.ps1|verify_*.ps1|tests/support(non-test-named);tests=fixture|test_support|testing_support_path|test_*.(py|ps1|m|lua)|*_test.py|tests_boundary/*_fixtures.py|tests/**/__init__.py|*Test.m|*.Tests.*;unclassified=other_code_below_test_or_tests_path;worktree_source=git_tracked_plus_nonignored_untracked
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=production REASON=active_powershell_entrypoint FILES=53
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=production REASON=execution_profile_entrypoint FILES=17
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=production REASON=non_test_source FILES=1246
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=tests REASON=test_filename FILES=842
CLASSIFICATION_DETAIL SNAPSHOT=baseline CATEGORY=tests REASON=test_support_path FILES=76
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=production REASON=active_powershell_entrypoint FILES=53
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=production REASON=execution_profile_entrypoint FILES=17
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=production REASON=non_test_source FILES=1289
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=tests REASON=test_filename FILES=873
CLASSIFICATION_DETAIL SNAPSHOT=result CATEGORY=tests REASON=test_support_path FILES=77
```
规范工具分别统计total/production/tests，unclassified=0；完整功能分类保留在原日志。

### B 最终交付记录（2026-11-27）

Agent 0完成整合/Git/交付；Agent 1完成独立物理与退出范围审查；Agent 2完成软件/两发行安装；Agent 3完成实际native与复用验收；Agent 4完成旧消费者补检/历史失败诊断；Agent 5完成fixture审查。各流已结束，本轮止于B。B0四缺口、B1公共配置、B2拆分消费、B3/B4原生矩阵、B5通用mass_scan、B6退役/安装的实际结果见上文；BA01–BA15以对账表的声明范围和限制为准。原评阅状态与本轮技术选择保持分离。

最终生产/测试代码`90d6d5e8b67e5b0bfe3e823b0130c30c266eea2b`已普通push至`origin/task/architecture-migration-20261126`；此后交付提交仅改本页，其确切身份由包含本节的Git提交确定。未合并或推送master、未改写历史。原状态缓存M无实际diff、原未跟踪artifacts保持。下列证据根统一为`C:/Users/Liao/msplatform-artifacts/architecture-b-20261127`。

#### 最终安装与实际公共运行

最终代码调用既有`tests.contracts.test_installed_scientific_core.InstalledScientificCoreTests.verify_reference_delivery`，1 test PASS，360.732s；不是重跑完整RF/IP安装probe。直接wheel和sdist重建wheel两臂均使用普通安装、离仓工作目录、`-I`，证实purelib来源/源树不可访问；真实DOP853参考链、完整读回/复用/作者快照、B拆分预检/旧执行拒绝、mass_scan 3+2母群与+1/+2及严格continuation正反例全部通过。B部分`native_run=0`，不冒称新的商业求解。两臂参考事件时间9.185857056658535e-7 s，独立解析时间误差1.1540919197546408e-16 s、最大位置误差8.673617379884035e-18 m。前后3273 tracked文件SHA、HEAD和工作区状态相同；日志与源树前后证据在`evidence/final-reference-90d6d5e8*`，保留发行在`final-reference-90d6d5e8/`。

| 发行 | SHA256 |
|---|---|
| distribution/mass_spectrometry_analysis-0.4.0-py3-none-any.whl | 92376530440EDD7872824F03F54EFC3C8B75CF9CDBFF6D031932FEDF1F881588 |
| distribution/mass-spectrometry-analysis-0.4.0.tar.gz | 172C30B2E7C9F18A54F3141F9B1E711F1B92CAF331007E4CBD4F50EF65EC9DB4 |
| rebuilt/mass_spectrometry_analysis-0.4.0-py3-none-any.whl | 58FF85C188B39ABC5076BA8DE630291C1BBAFE38220CE2CD77F8C68902471A7A |

最终wheel与ee0真实native b5 wheel的1345个msplatform成员逐字节比较：无新增/删除，唯一差异是历史strict continuation定位器，其余1344相同；证据`evidence/final-reference-90d6d5e8-native-payload-comparison.json`。这不是自动补做所有组合的冷求解资格。

b6隔离环境普通安装最终wheel并实际执行以下公共CLI，成功得到run `6394fada38644e33b63a84a940f652ae`、ready/succeeded。公开read_particle_data/summarize/analyze的初态/终态/事件/轨迹/summary/analysis与b5一致；stage_productions=[]，原生3374项path/size及小receipt/manifest哈希清单无增删改，claims/reservations=0。无新增native-control记录时worker_count为null，不能写成观测到0个worker。此命令是合格缓存复用；不是新的冷Fly/Refine/Compute。

```powershell
$taskRoot = 'C:/Users/Liao/msplatform-artifacts/architecture-b-20261127'
$pythonB = "$taskRoot/installed-standalone-b6/Scripts/python.exe"
& $pythonB -I -m msplatform run "$taskRoot/explicit-simion-source-study/oa_split_tof_native_small_v1.toml" --artifact-root "$taskRoot/final-simion-ee0bb140/store" --reserve-bytes 1073741824 --execution-environment "$taskRoot/final-simion-ee0bb140/environment-b6.json" --profile small_native --workspace 'C:/Users/Liao/mass_spectrometry/artifacts/batch_b_comsol_split_small_20261127' --source-revision 90d6d5e8b67e5b0bfe3e823b0130c30c266eea2b
& $pythonB -I -m msplatform results inspect 6394fada38644e33b63a84a940f652ae --artifact-root "$taskRoot/final-simion-ee0bb140/store"
```

实际命令/安装/公共API对账见`final-simion-ee0bb140/b6-run.log`、`b6-install.log`、`b6-evidence.json`及b6-before/after.json。CC/CS原命令、环境、输入和冻结来源保留于上文及逐格证据；不把不同源码身份混称同一次运行。

| field_source → tracer | 实际installed native证据 | 物理/数据边界 |
|---|---|---|
| SIMION → SIMION | ee0 b5：8fa83f03944b4516ac5c3fb13f41cfc6，真实新ground/track、1 Fly；同版重复5d76749d7f4048b4876fa14e1be937c7；最终90代码b6复用见上 | N3初终态齐全，0 hit、unknown3，轨迹只有birth样本 |
| COMSOL → COMSOL | e95 b1：28234aa32d4e45bdb3da93a4883a0167，实际CPT；cc-installed-acceptance.json | N3初终态齐全，12轨迹点，Freeze后行不解释为继续运动；0 hit、unknown3 |
| COMSOL → SIMION | 08 b4：b3bac2eedb3340318a6d8531f8e5e8f5，真实1 Fly；同版重复8448b694e34f486aba0a783744a32d2f | N3初终态齐全，3 birth样本，0 hit、unknown3；OFF/ON场域mask保留 |

三格仪器粒子均在原80.051373 us脉冲前停止，未验证仪器ON效果/命中性能/网格收敛/跨后端等价或Formal。ON机制另有真实synthetic N1 Fly与独立分段解析解（最大dx=1.6791164e-8 mm、dv=3.130741e-6 m/s，事先容差内），及SDK线性场与COMSOL零力独立基准。仪器COMSOL→SIMION点值/梯度holdout残差未测。不能把unknown填成丢失、命中或物理通过；完整0-hit的分析明确不适用。

#### 必要验证与保留失败

| 对象/实际代码 | 实际结果 | 解释 |
|---|---|---|
| 08广Changed | FAIL；9 PASS/2 FAIL/15 BLOCKED/27 N_A；2400 tests、1 skip，3337.056s | 原科学边界逆向依赖与guard消息断言错误已修，保留原失败记录 |
| ee0聚焦Changed | PASS；7 PASS/37 N_A、28 tests/0 skip，1820.198s | 含完整双发行父方法1794.208s；不是最终90的完整重跑 |
| ee0原15 blocked消费者逐项补检 | 11 PASS/4 FAIL/0 BLOCKED | 40个输入前后SHA相同；原阶段失败不改写，逐阶段完整表在evidence/final-consumer-table.md |
| 90最小修复定向回归 | 87 tests PASS/0 skip，285.105s | 严格converter、旧执行拒绝、compensation历史basis、真实provider/host保护等；evidence/final-consumer-fixes-targeted.log与tests.txt |
| 90安装meta | 10 tests PASS，3.507s | evidence/final-installation-meta-90d6d5e8.log |
| 90最终双发行reference_delivery | PASS，1 test/360.732s | 真实参考+安装B软件合同，见上；不代替三格native证据 |
| Lua可移植资源定向 | 1 test PASS，0.408s | 实际Lua5.1.5 PATH；原suite skip记录仍保留，其他11个opt-in/native97等skip未外推验证 |
| 历史深路径ReanalyzeOnly测试 | 原90秒测试仍FAIL；cwd/stream alias断言仍未验证 | 见下，不能报告全catalog绿灯或无性能回归 |

深路径旧observer在baseline a9已零匹配，本轮未改原测试或延长timeout。诊断后代自然结束、实际analysis success/complete且0 native、source认证/哈希不变、错误context拒绝/正确context恢复和资源释放均有证据；这些事实不证明原observer的cwd/alias断言或每一时刻保护，也不能证明90秒问题是B引入或早于B。`evidence/deep-reanalysis-diagnostic/evidence.json`、evidence.md及独立`evidence/b-exit-scope-independent-audit.md`记录原失败、进程身份和completion不变。若C/P4需声明该历史深路径合同或旧Owner全绿，必须先修正有效observer，再在明确预算下验证；本轮不扩成P4性能整改。B生命周期判据由独立合同和真实native保护证据支持。

Ruff、本轮文本字节与diff检查已通过；最终交付文档StructureOnly PASS（322文件、0链接错误）、文本字节PASS（2497文件）及git diff --check PASS。追加文档时的CRLF/EOF检查失败已规范化为LF并复验通过。不无理由重复完整回归、大型模拟或已通过的完整RF/IP安装。最终代码之后仅docs-only记录不触发科学重跑。

#### 旧消费者与C的明确入口

| 旧路径/owner | B实际处理或替代 | C/剩余条件 |
|---|---|---|
| composite SIMION / HandoffResult / segmented_upstream / state_relaunch | 新公共连续native链拒绝跨组件重新释放；中性母群/clock/历史读取保留 | assembly/handoff.py历史reader与其他链依赖继续逐链迁移 |
| 旧固定5物种mass run/resume | 执行拒绝，改公共mass_scan；历史analyze/resume_finalization保留 | 深路径observer/cwd验证按上节C/P4条件 |
| COMSOL composite/retrace/Formal Validate及MATLAB粒子builders | 旧粒子执行guard；合法geometry/field-only和历史Verify/Publish/Recover保留 | MATLAB guard原生正反例未执行，不宣称旧Owner全绿 |
| Candidate本地初态→单次whole Fly | 没有全量退役；未发现跨组件export/relaunch；默认COMSOL模式guard | 本地N100能力/旧等级不可继承为新链资格，C另审 |
| compensation source.ion三臂 | 只保留历史/独立response basis软件消费者 | C的旧生产消费者，不接回新split链、不做native调优 |
| IP–MR / accelerator_interface -FullJoint / prepared_joint | 仍为C试验入口；普通OA→MR prepare只是接口 | 尚未迁移真实粒子链 |
| RF schema12/plan6 recorded-birth | 编译/source/clock/母群软件消费者已迁 | 真实RF recorded Fly未验证，不扩本轮独立RF研究 |

合格缓存自动GC实际删登记215153 B的可回收资产，缺443 B引用只重算N3批、N2/场保留；非研究二进制破坏。任务内可重建解包源码及两个任务worktree在字节备份、归属/依赖/无活进程检查后普通移除，逻辑文件字节合计5,703,472,285 B，不冒称实测物理磁盘释放。归档、wheel、日志、环境、真实PA/MPH/Store及被自动审批拒绝的三个Temp保留；审计见evidence/extracted-build-source-cleanup.json与evidence/final-worktree-cleanup.json。下一批不自动启动，全仓迁移仍未完成。
### B 累计 CLOC（最终代码90d6d5e8）

规范工具实际PASS；原日志 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127/code-90d6d5e8-cloc.log`。下表直接转录规范输出，每格为 baseline → result（delta）；以指定Git提交为输入，未跟踪研究产物、状态缓存M和随后docs-only提交不混入。


**total**

| language | files | blank | comment | code |
|---|---:|---:|---:|---:|
| JSON | 282 → 291 (+9) | 0 → 0 (+0) | 0 → 0 (+0) | 126022 → 130154 (+4132) |
| Lua | 119 → 120 (+1) | 413 → 416 (+3) | 828 → 830 (+2) | 13219 → 13273 (+54) |
| MATLAB | 186 → 188 (+2) | 1066 → 1068 (+2) | 2053 → 2067 (+14) | 19701 → 20023 (+322) |
| PowerShell | 150 → 150 (+0) | 1100 → 1101 (+1) | 1195 → 1195 (+0) | 46113 → 46242 (+129) |
| Python | 1435 → 1499 (+64) | 32921 → 33773 (+852) | 42493 → 43096 (+603) | 396258 → 407829 (+11571) |
| SIMION GEM | 10 → 10 (+0) | 26 → 26 (+0) | 51 → 51 (+0) | 214 → 214 (+0) |
| TOML | 5 → 9 (+4) | 43 → 46 (+3) | 2 → 2 (+0) | 219 → 283 (+64) |
| YAML | 2 → 2 (+0) | 8 → 8 (+0) | 20 → 20 (+0) | 506 → 506 (+0) |
| SUM | 2189 → 2269 (+80) | 35577 → 36438 (+861) | 46642 → 47261 (+619) | 602252 → 618524 (+16272) |

**production**

| language | files | blank | comment | code |
|---|---:|---:|---:|---:|
| JSON | 259 → 267 (+8) | 0 → 0 (+0) | 0 → 0 (+0) | 42340 → 45539 (+3199) |
| Lua | 99 → 100 (+1) | 333 → 336 (+3) | 703 → 705 (+2) | 11141 → 11195 (+54) |
| MATLAB | 118 → 120 (+2) | 526 → 528 (+2) | 1462 → 1476 (+14) | 12164 → 12486 (+322) |
| PowerShell | 138 → 138 (+0) | 1037 → 1038 (+1) | 1149 → 1149 (+0) | 44012 → 44131 (+119) |
| Python | 685 → 714 (+29) | 16804 → 17261 (+457) | 11609 → 11935 (+326) | 182981 → 189469 (+6488) |
| SIMION GEM | 10 → 10 (+0) | 26 → 26 (+0) | 51 → 51 (+0) | 214 → 214 (+0) |
| TOML | 5 → 9 (+4) | 43 → 46 (+3) | 2 → 2 (+0) | 219 → 283 (+64) |
| YAML | 2 → 2 (+0) | 8 → 8 (+0) | 20 → 20 (+0) | 506 → 506 (+0) |
| SUM | 1316 → 1360 (+44) | 18777 → 19243 (+466) | 14996 → 15338 (+342) | 293577 → 303823 (+10246) |

**tests**

| language | files | blank | comment | code |
|---|---:|---:|---:|---:|
| JSON | 23 → 24 (+1) | 0 → 0 (+0) | 0 → 0 (+0) | 83682 → 84615 (+933) |
| Lua | 20 → 20 (+0) | 80 → 80 (+0) | 125 → 125 (+0) | 2078 → 2078 (+0) |
| MATLAB | 68 → 68 (+0) | 540 → 540 (+0) | 591 → 591 (+0) | 7537 → 7537 (+0) |
| PowerShell | 12 → 12 (+0) | 63 → 63 (+0) | 46 → 46 (+0) | 2101 → 2111 (+10) |
| Python | 750 → 785 (+35) | 16117 → 16512 (+395) | 30884 → 31161 (+277) | 213277 → 218360 (+5083) |
| SUM | 873 → 909 (+36) | 16800 → 17195 (+395) | 31646 → 31923 (+277) | 308675 → 314701 (+6026) |

**unclassified**

| language | files | blank | comment | code |
|---|---:|---:|---:|---:|
| SUM | 0 → 0 (+0) | 0 → 0 (+0) | 0 → 0 (+0) | 0 → 0 (+0) |

```text
CLOC_DELTA=PASS
BASELINE=a9d76aa4dcdbaf8099c9ce5aa0585d6fce18c3be
RESULT=90d6d5e8b67e5b0bfe3e823b0130c30c266eea2b
CLOC_VERSION=2.10
CLASSIFIER_SHA256=d3abfc94e920066445561b696c76131b43eab9713a0cbcb9e2c1270ba7136952
LANGUAGE_DEFINITION_SHA256=985e60f06bd8981c36966a0895cccfccd182fd625c79eb6ae94b65a12c5508a6
INPUT_IDENTITY SNAPSHOT=baseline FILES=2234 SHA256=2e9c89b9e7a4ddd9d2d2e95a292cfbe15ca5b439965fa762bd82c4277fa07818
INPUT_IDENTITY SNAPSHOT=result FILES=2314 SHA256=e24f7bc6d5c442be4609c186ff615342a618950c2cf4325852b9e011c90164f6
FILTER=extensions=.py,.m,.ps1,.lua,.gem,.fly2,.json,.toml,.yml,.yaml,.c,.h,.cc,.cpp,.cxx,.hpp,.cs,.java,.js,.jsx,.ts,.tsx,.go,.rs,.rb,.php,.swift,.kt,.kts,.sh,.bash,.zsh,.bat,.cmd;excluded_components=.git,.venv,.tmp,artifacts,generated,vendor,vendors,third_party,third-party,thirdparty,run,runs;excluded_lifecycle_paths=any/docs/history/**|root/scratch/**|artifacts/projects/<project>/(archive|scratch)/**;language_overrides=.m:MATLAB|.fly2:Lua|.gem:SIMION_GEM;production=execution_profile_entrypoint|run_*.ps1|verify_*.ps1|tests/support(non-test-named);tests=fixture|test_support|testing_support_path|test_*.(py|ps1|m|lua)|*_test.py|tests_boundary/*_fixtures.py|tests/**/__init__.py|*Test.m|*.Tests.*;unclassified=other_code_below_test_or_tests_path;worktree_source=git_tracked_plus_nonignored_untracked
```

### D Store 显式恢复验已发布阶段

公共恢复在读取 ready 阶段的归属和证据时持有 Store 的校验占用。直接指定阶段或只给父 Run ID 都核对密封载荷。篡改拒绝并保留原状态，无重复发布。独立检出原三项 Run 恢复通过（首次四项调用 1.605 s，新增夹具因父载荷为空报错，原日志保留）；补齐父载荷后原新增方法通过（0.361 s，阶段与父 Run 两种选择）。证据见 `stage-ready-recovery/`。未运行商业软件或 Repository 门禁。

### D MR Stripe 形状数值归部件

`components.multi_reflection_tof.stripe_shape_selection` 唯一持有 B 样条根求解和来源回执。既有 Exact-K、Stripe 及联合试验调用，四份 PowerShell 源冻结列表均直达该科学实现。原 419 行字节不变，同输入的回执 SHA-256 为 `456EB6F5B8FAE5FDEF1BDA3E22C1553859B10F4A8ABF96DDCF5DC516A9385AF0`。原六项通过（10.023 s），含禁止装载原技术树的冷进程和旧模块缺席。证据见 `stage-mr-stripe-shape/targeted.log` 及 `mr-stripe-shape-science/`。实际数值 worker 的旧调用正在后续职责迁移。未运行商业软件、完整门禁或双发行验收。

### D SIMION 气体编码器归技术适配器

`adapters.simion.gas_runtime` 持有原气体查表和 Lua 编码。三个实际调用和双锥 PowerShell 冻结清单已切换，旧模块缺席。移动文件原字节不变，六组生成 Lua 与物化 JSON 原字节相同。独立检出 15 项通过（27.802 s），含实际独立 Lua、拒绝及 Changed 路由。完整证据见 `gas-runtime-adapter-cut/` 与 `stage-gas-runtime-adapter/`。未运行 SIMION 求解器、Repository 或两路安装。
