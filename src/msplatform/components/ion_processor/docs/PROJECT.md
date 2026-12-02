# 双压力区矩形射频离子处理器项目状态

2026-12-01：通用box／cylinder_x／convex shape bounds及数值辅助函数归 `msplatform.components.shape_query`；Ion Processor只保留凸平面、截面与包含规则。Assembly、COMSOL、SIMION和实际workflow均直连公共owner，无旧函数转发。55项几何／装配消费者测试通过，未改变坐标、单位或科学几何，未启动商业native。

## C 生命周期切片：standalone IP Store

`native_functional`现编译到既有`python -m msplatform.cli ion-processor-native-functional run`，显式消费
execution environment、profile、workspace和ArtifactStore。`native_functional.py`只组合公共
`standalone_native_store`与`run_managed_stage`；独立IP的prepare、正式首批观测、分批、原始ID、时钟、
recovery planning及analyze仍由原科学实现执行。`ip_functional.ps1`仅保留这些原生科学步骤和源guard，
不再建立容量会话、`New-RunPackage`、PowerShell owner、旧Result或独立收尾。

Store父run与native stage分别保留其实际身份；科学run ID仍绑定原生stage。恢复只调用
`recover_managed_native_store_stage`或`recover_run_publication`，不重放prepare、分析、Refine或Fly。
旧`-ResumeFinalization`及旧组件run根不是新生产路径；历史封存run仍按原manifest只读消费。
本轮仅做软件与inert进程验证，不启动真实SIMION，不新增原生飞行、GUI或科学资格。
定向64项IP guard/批次/恢复/配置测试、43项功能消费者（1项既有Lua环境跳过）、45项执行编译器及
7项原生路径/公共恢复消费者均通过；另有injected-source绝对路径、写锁、篡改和缺件回归通过。
真实Store夹具覆盖成功、失败、发布中断、活writer拒绝和幂等恢复；这些不是原生或科学资格。
Changed的卫生、文本、文档、开发标准和Ruff阶段通过；三个大型合同组仍被未修改的OA/SIMION迁移夹具
Store-scope及错误文本问题阻断，因此本轮不声明Changed或全仓安装验收通过。

## C 生命周期切片：IP GUI replay Store

GUI准备与终态分析由`python -m msplatform.workflows.ion_processor.gui_replay`显式消费ExecutionContext和ArtifactStore；
旧两个PowerShell owner及`functional.py`的`prepare-replay/finalize-replay`旁路已删除。新workflow复用
`standalone_native_store/run_managed_stage`，原生科学资源只保留GEM→Refine→IOB→场查询和原4 GiB查询准入，
不再调用旧容量会话、run package、manifest writer或`run_capacity_lifecycle`收尾。

baseline轻量投影、只读`verify_retirement`、原GEM/程序/源/时钟、私有场族及分析比较算法保持；实际消费文件由OS guard
阻止写入和替换。准备stage封存后不可原地Fly，用户在独立可写副本中操作；`finalize`以新run ID发布已停止副本的
终态Store stage，不修改准备资产或baseline。stage/publication恢复只调用公共Store恢复，不重放科学动作。
本轮仅执行求解器无关及inert真实进程软件验证，不启动SIMION、手动GUI或新科学资格；61项GUI规划/生命周期/正反/恢复回归及
34项受影响的公共manifest合同测试通过，Ruff、PowerShell parser和文档StructureOnly通过。
真实Store夹具覆盖准备与终态成功、source写拒绝/篡改、stage seal及父发布中断恢复和幂等；恢复未增加原生调用。
完整命令与边界见[SIMION](SIMION.md#gui准备与批处理区别)。

IP functional and GUI-replay Python consumers now share the explicit run-root context for both
installed source (`src` plus root) and frozen closures. Direct `PYTHONPATH` assignment and checkout
working-directory fallback are absent from those launchers; native path environments, recovery,
resource ownership and scientific behavior remain unchanged. This software routing change adds no
native or scientific qualification.

The project verifier now loads the installed execution lease resource with an explicit HostContext. Callers must select Python through `-PythonExe` or `SIMULATION_PYTHON_EXE`; the verifier no longer assumes a checkout `.venv`. Test discovery and scientific behavior are unchanged.

The finalization-recovery fixture now selects the same current package as the public entry through an explicit temporary Python environment, rather than mixing the source entry with an unrelated installed copy. The package-mismatch guard remains unchanged. The original CLI recovery parent passed all publication/seal/unknown-writer cases in 69.873 seconds, including byte-stable repeated recovery and no new native execution. Full same-candidate acceptance remains separate.

Functional and GUI-replay preparation call the installed SIMION seed-freezing owner with their
explicitly selected IOB and common PA placeholder; the placeholder remains unchanged. Frozen
preparation and functional software tests cover the moved source. This does not add IP native
flight, collision or scientific qualification.

IP preparation now freezes only the selected installed `msplatform` provider and no longer scans
loaded modules under retired `common`/`projects` roots or queries a checkout for new source context.
Recorded extraction comparison reads the analysis run's frozen source context instead of inferring a
repository from the installed module. All 43 functional tests (one existing optional-tier skip), both
detached-preparation tests and all 31 extraction-comparison tests passed without SIMION; this does not
add native or scientific qualification.

本页维护独立器件的输入、有效结论、资格和开放动作。操作见[项目入口](../README.md)与
[SIMION说明](SIMION.md)；完整局部实验、接口迁移及实现修复见
[文档收口里程碑](../../../../../docs/history/projects/dual_pressure_rectilinear_ion_processor/20261026__assembly-documentation-consolidation.md)。

## 当前状态与封存边界

The STEP backend projects every canonical IP solid and Boolean tool, including
all 15 scientific groups, without a cropped instrument view. The actual CadQuery
2.8 export and cold-import checks completed for baseline, formed and perturbed
IP designs, each with two differently posed complete instances. Their 10,298 /
10,824 / 10,298 probes had no failed checks; source and checkout identities were
unchanged across the run. Evidence is
`.tools/phase04-codex-takeover-20261109/v87-ip-step-real-cad-root-r3`.
The guarded wall was 7759.049 seconds under shared host admission; this is a
functional CAD result, not the software 15-minute benchmark. Ordinary-installed
IP STEP execution and SolidWorks cold-open remain separate acceptance boundaries;
no SIMION/COMSOL field, gas, flight or Formal qualification is added.

The [public COMSOL geometry projector](../../../../../docs/COMSOL_BACKEND.md#complete-assembly-geometry-stage)
now accepts the same complete IP solids and Boolean tools, retaining all 15
scientific groups and canonical contour vertices. Pure public RF–IP and formed
contour consumers cover source identity, parameter changes, poses and numerical
translation refusals. The prism/tetra representation does not modify the physical
design. Native COMSOL geometry, selections, cold reopen and installed translation
remain unverified; this does not replace the retained SIMION field/HS1 chain.

Installed field-diagnostic acceptance keeps the original synthetic quadratic test contract:
11-decimal coefficient agreement and finite nonnegative RMS below 1e-11 V. Identical
inputs and NumPy produced different last bits with selected OpenBLAS kernels, so
those fitted floats are checked against both the analytic polynomial and original
witness at that existing precision; all other metadata, fit identities and image
inventories remain exact. Production fitting and scientific thresholds are unchanged.
The precise fields from the earlier public CI failure were not retained in its log;
new failures report their differences without masking the primary assertion.

本项目拥有HP／LP拓扑、RF驱动、气体与碰撞、捕获／转运／聚集／抬升／正交引出时序及独立验收。
The former P4 replay wrappers have been retired in favor of the current Store entry above; batching no longer
imports an unused recovery alias. The original functional module passed all 38 tests after that earlier migration;
this does not rerun GUI replay, Refine, Fly or qualify a new source/field model.
公共收尾故障矩阵归common owner；`tests/components/ion_processor/test_owner_finalization_recovery.py`仅保留原CLI恢复与未知writer接线，避免重复执行完整公共矩阵。
工作台运行资源冻结显式传递现有保留分类器，覆盖原大 PA 占位种子；未分类大输入仍拒绝，
种子不当作已求解场。IP交接所有record读取及producer记录也复用同一分类器；真实8 MiB无显式role记录及等长篡改
负例通过。此为软件身份验证，不是新的Windows原生或SIMION资格。七项原独立冻结、准备及上游接入回归通过，源／时钟／母群及冻结记录含义保持。
The complete IP retains its entrance guide, HP/LP and extraction exit. Dedicated cooled and local-frontend products are withdrawn; an internal guide projection does not carry full-IP qualification.
真实上游接入、器件间位姿和下游联合飞行归[统一集成](../../../../../docs/ASSEMBLY.md)。

| 对象 | 当前结论与限制 |
|---|---|
| 独立简化器件 | 原生实体、GEM→Refine、RF/DC／脉冲和HS1碰撞功能贯通 |
| 封存独立GUI | 2026-10-16用户确认加载及飞行无问题；原包保留 |
| 真实上游注入 | 已接收冻结出口状态；不同物种有独立负结果与功能证据，见下文 |
| COMSOL、空间电荷、厂家CAD、气体截面标定 | 未完成 |
| 全程网格／时间步收敛、统计显著性、实机性能 | 未取得资格 |

HP／LP压力和温度是当前碰撞气体浴的规定输入，不表示已经求解整机压力分布或分子流。
HS1截面仍为未标定示例值。原解析规定电场已退役，活动生产只使用原生电极场及具名电压合同。

### 原批分区恢复

`python -m msplatform.cli ion-processor-native-functional run --continuation-predecessor-manifest <原manifest> --run-id <新run>`
连同注册profile要求的显式deployment、workspace和`--artifact-root`保持前驱完整批次分区和原ID；已完成（包括已归档）的单元由manifest引用，缺失完整单元重做。
公共scheduler按实际最大缺失单元选择同身份画像；画像不足时先执行该原单元观测，保留其实际进程，
再按实测CPU、内存和现有互斥策略派发剩余单元，不再强制单路恢复。未知writer仍保守处理，
健康worker自然结束；该恢复不是原生积分checkpoint，不改变前驱终态。

旧 `accelerator_interface/execute.ps1 -FullJoint` 的 MP→IP 分支及其准备 RunId 恢复参数已退役，
不再启动跨组件重释放。独立 IP 仍可通过上述 `-ContinuationPredecessorManifestPath` 恢复自己的完整批次；
历史 MP→IP 准备包只作为显式、只读的注入输入按原身份核验。当前跨组件追踪从公共 SimulationRecipe 的
原始出生母群开始，保持原 ID、物种和实验时钟，不把旧出口状态重标为新源。

上游注入的冻结准备按已声明资源集合去重，同一canonical clock schema只冻结一次，已有目标仍由公共freeze_file严格拒绝。保护接线夹具使用正式公共路径上下文和本次解释器，并保留成功、非零退出、已确认异常及未知writer的原停止事实与主／收尾错误断言；纯软件opaque seed不证明原生资产有效性。

当前上游接收、组件出口与prepare冻结直接消费规范`msplatform.analysis.particle_census`，
中立CSV读取／写入使用`msplatform.contracts.particle_state`，不靠common别名的模块路径补冻结依赖。
生成包在作者目录移走后仍以自己的完整core与动态资源再次prepare；缺资源与删除core helper保持拒绝，
原稀疏ID、权重、母群、出生／到达钟及源字节不变。此为软件闭包，不新增原生飞行或科学资格。

## 当前输入权威

| 内容 | 唯一入口 |
|---|---|
| 几何、气体、RF、时序 | [baseline](../config/baseline.json) |
| 电极电压 | [native_operating_point](../config/native_operating_point.json) |
| 完整出生源 | [source](../config/source.json) |
| 数值与验收 | [numerics](../config/numerics.json)、[acceptance](../config/acceptance.json) |
| 来源及假设 | [geometry_sources](../config/geometry_sources.json)、[source_parameter_sources](../config/source_parameter_sources.json) |
| 坐标与诊断 | [coordinate_transform](../config/coordinate_transform.json)、[diagnostics](../config/diagnostics.json) |
| 公共执行能力与内部预算 | [execution_profiles](../config/execution_profiles.json)、[runtime_profiles](../config/runtime_profiles.json)，两者职责分开 |

来源文件解释尺寸与假设，不是第二份可调真值。声明式候选由同一入口消费完整外部配置，缺失字段失败关闭；
任何改动生成新run，不缩放旧出口速度或改写封存结果充当新工况。

本地到器件world帧为`world=(-local_z,local_x,9.8-local_y)` mm：world x横向、+y慢漂移、-z引出，
速度只旋转，时间不变。该帧方向兼容MR，不自动等于MR装配坐标。z=0是有界观察面，
不是实体端口、接地／无场面或已经验证的第一时间焦点。

封存参考的识别性摘要：HP／LP／guide长100／80／30 mm、r0=2 mm；N100、524 u、+1圆柱源，
纵向5±1 eV截断Gaussian、横向300 K；RF为3.7 MHz、1000 Vpp，气体300 K、28 u，HP／LP为1／0.2 Pa。
精确源采样、时序、原生电极和派生尺寸只认该run冻结输入；这些摘要不能重建模型。
300 K是文献启发的入口横向假设，非厂家实测温度；不重居中或缩放有限母样本。

## 有效结果与默认诊断

功能参考为`20261016_121423__sim__simion__ion-processor-thermal-n100-auto`，用户确认包为
`20261016_122844__test__simion__ion-processor-thermal-user-workbench/simion/processor.iob`。
两者身份与科学边界见[功能里程碑](../../../../../docs/history/projects/dual_pressure_rectilinear_ion_processor/20261016__thermal-source-gui-accepted.md)。

| 指标 | 封存参考 |
|---|---:|
| 原始母群／终态 | 100／100 |
| HP捕获／引出 | 97／97，六项原功能检查通过 |
| 上游损失 | ID24、64、80；0 timeout |
| 同97粒子出生／捕获总能量均值 | 4.989944／0.042768 eV |
| 引出总能量均值／人口sigma | 3892.109885／35.327658 eV |
| z=0束斑人口sigma(x,y) | 0.084756／0.345205 mm |
| z=0到达时间人口sigma | 3.179094 ns |

三个损失保留原生solver_stop与全部采样；亚网格几何余量不能证明精确撞壁。
97/100与其他源的95/100或100/100不能单凭一次差异称为优化。GUI场采样一致不是全场收敛，
也不要求随机碰撞轨迹逐点重现。加载包及唯一轨迹继续保留，文档收口不改变公共保留合同。

## 统一组装迁移任务

提供者从同一native projection发布真实guide入口、E14出口屏蔽端面、截面、壁厚及具名电极集合。
纯几何、轮廓、凸体算法与机械接口的唯一实现位于`msplatform.components.ion_processor`，

The retained IP design and guide projection are solver-independent. SIMION rendering
is owned by `msplatform.backends.simion.ip_geometry`. The dedicated cooled feature
was withdrawn by the user in P4 V8.5; it is no longer an executable variant.
Original IP HP/LP geometry, all fifteen electrodes, HS1 and historical run data remain.

Exact plane sections, rectangle/convex cutout subtraction and section centroids are owned by
`msplatform.components.ion_processor.section_geometry`. The
fixed IP/project axis convention and existing curved-Boolean refusal remain explicit;
this is not a general freely rotated section renderer. IP diagnostics consume this same geometry; the dedicated local guide/OA figure consumer was withdrawn in V8.7. The installed `msplatform.workflows.ion_processor.section_diagnostics`
owns recorded-run rendering/export and producer identity; its former
pure geometry bodies and import aliases are absent. Software/cold-install evidence
for this migration does not add native impact or field qualification.

An electrode may contain several solids; CSG pieces and PA labels do not redefine its physical identity. Retained projections use their actual geometry, without invented apertures, equipotential faces or clocks. An interface does not replace geometry and field verification.

`msplatform.backends.simion.ip_exit`只读封存运行，发布公共canonical粒子状态、原ID、物种、实测6D、绝对时间和全母群census；
历史 MP→IP 准备记录的母群终态可携带每ID相对权重，IP出口census同时保留未转交粒子的权重；记录缺少
母群权重时保留未知，不能把缺失权重当单位权重计算全链效率。转交分类复用公共`particle_census`。
零出口发布`zero_exit`和完整母群census，不构造空粒子状态；下游应停止匹配和飞行并保留负结果。
上游零出口导致的IP空接收run也输出同一零出口结论，不宣称IP已飞行；未转交ID不作为物理损失，
注入源的原始`species_id`与权重随出口保留。历史准备 run 只有在终态manifest已发布且来源完整时才可作为显式输入。
IP源与批次源的6D及直接速度序列化投影使用公共`particle_source`，原坐标变换与原ID映射不变。
已发布的历史 MP→IP 准备记录通过公共manifest引用核验准备run终态、原始输入包和上游manifest，
IP冻结输入保留该引用；未发布的准备包仍按原记录边界拒绝，不弱化原生完成与科学结果检查。
不重建速度、不执行求解。实例路由由冻结配方指定，测试粒子权重不表示实际电流。
单位、父母群、边界事件与唯一时钟由接收方独立验收；实际端面与数值z=0观察面分别保留。

### 真实上游状态注入

上游接续准入的唯一实现位于`msplatform.backends.simion.ip_handoff`，其schema随SIMION backend资源冻结；RF封存结果读取位于`msplatform.backends.simion.transport_result`。坐标映射位于`msplatform.components.ion_processor.coordinates`，出口发布位于`msplatform.backends.simion.ip_exit`，continuation ancestry与保护路径位于`msplatform.results.ip_continuation` (also owns the read-only native data directory selector; existing owner protection and plan failure semantics remain unchanged)。项目`functional`、`batching`和保护路径投影直接消费这些安装模块，旧项目坐标、出口、提取的continuation helper、`upstream_admission.py`及旧schema均已退役且无转发。原ID、物种、母群、相对权重、出生／到达钟、科学负结果和零出口语义保持；生命周期、manifest与退役核验继续使用安装execution实现。

The read-only native-data selector now has the same installed results owner as
continuation ancestry. Twelve original plan/absence/error cases retain their
returns, exception messages and input bytes. The actual frozen functional
consumer and ordinary wheel/sdist-rebuilt-wheel checks passed, including refusal
when the selected reader is missing. Execution protection remains with the
existing owner; this migration does not establish a new SIMION or recovery run.

原生时序编译器位于`msplatform.components.ion_processor.timing`，项目`functional`直接消费其唯一实现；Lua驱动资源位于`msplatform.backends.simion/resources/native_drive.lua`，prepare仍按原字节冻结为运行内`simion/native_drive.lua`。旧项目函数与Lua路径已退役且无转发；phase、仪器时钟、15电极顺序、无PA／无求解边界不变。
科学事件CSV writer亦从安装SIMION backend冻结，原运行内相对路径、列、精度和字节保持。

公共functional入口的`-InjectedSource`接受冻结状态包，默认独立源行为不变。
上游状态不重采样，出生与到达绝对时刻、原ID及物种保留；碰撞随机源绑定原ID，批次序号不改母群身份。
到达前表示尚未进入IP，不表示未出生；零出口不启动下游Fly。

注入状态的正相对权重从冻结injected_states.csv按原ID保留，经release适配到出口canonical；
不归一化、不以缺字段默认1，独立原生生成源仍采用原等权1合同。权重是统计元数据，不改
SIMION输入速度、能量、采样或物理力，不代表实际束团电荷。2026-10-27的32项admission／
component-exit回归覆盖原生等权、注入等权3.5与非等权0.125／8、ID重排、缺ID／缺权重拒绝；
出口其余字段和母群census不变。这是纯状态交接修复，无需以新飞行验证轨道；既有封存产物不重写，
历史非单位注入权重导出需按冻结输入重新导出后才可用于相应加权统计。

| 冻结接入工况 | 有效结论 | 资格边界 |
|---|---|---|
| 100 Da／+1，20261022_213053 | 接收100个真实机械出口ID，74进入HP，0捕获／提取，六项验收均未通过 | 完整failed负结果；具体失稳机制未知 |
| 524 Da／+1，后继真实接入 | 81／100提取，后继MR状态／时钟与100母群闭合 | 原捕获／提取门限仍failed，功能交接不等于性能通过 |

原始输入、终态分类、完整manifest与后续链证据只查
[真实状态交接](../../../../../docs/INTEGRATION.md#真实多极杆ip状态交接)。
完整负工况可交接其实际出口并携带原failed结果；未完成原生、无效状态或零出口不能进入下游实飞。

## 局部诊断的有效结论

以下都是已完成的具名N100研究，源、几何、场、网格、数值与时钟分别由各自冻结study和原run绑定。
它们不替换封存独立基线，不自动启动整机联合、优化或GUI。详细矩阵及证据链接保存在
[收口前原文](../../../../../docs/history/projects/dual_pressure_rectilinear_ion_processor/20261026__assembly-documentation-consolidation.md)。

| 科学问题 | 可保留结论 | 不支持的解释 |
|---|---|---|
| LP长度×抬升电压2×2 | 高电压的x角展宽响应较大，缩短LP未消除；固定共同95个ID比较 | 单次N100总体显著性、原因百分比 |
| 提取孔与LP压力 | 屏蔽孔0.8→1.0 mm减弱一部分x场致展宽；LP0.2→0.1 Pa保留HS1尾部 | 将全部末端角宽当冷却温度，或删尾部改善指标 |
| RF零交叉关断 | x角宽增加、y角宽降低；开关遵循具名零交叉序列 | 两轴同时改善、实测电源波形或严格微观配对因果 |
| E10／E11局部调压 | 角宽、束宽、发射度、能散与损失有取舍 | 无代价准直或最优电压 |
| 直角／成形提取与连续辅助轮廓 | 相空间取向、束腰与时间宽度改变；D对C的x角改善伴随y角和时宽恶化 | 厂家等形CAD或已选最佳轮廓 |
| D基准调压／Outer覆盖对称 | 三组分别96／97／34引出；对称覆盖形成不利入口势垒 | 仅凭外观对称保证性能 |
| 出口后时间焦点与假想小孔 | 保留t–vz相关可估计零场RMS焦点；小孔以传输损失换条件宽度 | 真实Prism焦点、粒子冷却或MR分辨率 |

完整D对照见[独立里程碑](../../../../../docs/history/projects/dual_pressure_rectilinear_ion_processor/20261020__d-auxiliary-voltage-and-symmetric-coverage.md)。
轮廓尺寸中未知坡角、唇厚、圆角和抽气窗仍是作者假设；LP61.5 mm裁短不等于对称光学优化。
连续辅助片的弦近似几何误差不是场或轨迹误差界。

### 未解决的数值与损失边界

- C37触发r0人工径向接受边界，不是已证明撞金属；D99进入末端漏场并离开数值观察面，端域长度未收敛。
- 多个solver_stop终点距连续实体仅亚网格余量，不能确定实机接触位置或原因。
- 受力预算支持开关节点约定可能造成残差，但缺内部节点直接记录，不能称已证明求解器错误。
- 真实碰撞历程可在干预前分叉，不能把局部对照当逐轨迹纯因果实验。
- RMS最小、中央68%／90%宽度和直接峰宽是不同指标，不能按高斯任意互换或用去趋势宽度冒充真实焦面峰宽。

## 执行与复用

生产入口、原生场复用、分批和GUI副本见[SIMION实施](SIMION.md#执行与验收边界)。
默认诊断保留全部母群、损失、分时空间云、相空间、冷却能量及引出后结果；同时刻云和逐粒子穿面集合分开。
原生Fly完成事实、科学终态与性能验收分别校验。配置、源和实际代码依赖由运行冻结，
新飞行不继承来源场的粒子结果或GUI资格。


空间穿面诊断已由 `spatial_crossings.py` 适配公共 `plane_crossings` 的版本1
`bounded_linear_directed_plane_crossing` 内核。IP仍选择脉冲后的首次负z穿面，保留原行号、
完整母群及终止原因；脉冲前记录按原顺序先过滤，z=0仅取实测出口。内核状态视图按冻结
epoch加原生elapsed时间一次，诊断表继续在原mm／mm-us及原生 `t_us` 上插值，不往返换算速度。
当前独立运行epoch=0；frame和epoch必须来自已声明配置，不提供缺字段默认值。

样本只流式读取一次，适配器每ID保存当前夹持原状态；公共receipt产生后立即插值，不缓存完整转换轨迹。
已知出口／终态限定重建区间：原生Lua先写积分步末采样再插值终止事件，因此晚于终态的原始采样仍保留，
分析以完整实测终态替代末端锚点；仅有终止时刻时，保留同刻实际样本可支持的前段，不能虚构终态坐标。
正z穿面不包含终止瞬间，z=0继续单独发布真实出口；缺终态仍允许两个实测样本支持的有界穿面，
不能据此外推存活。所有脉冲后原始采样仍核验有限性及每ID时序，过滤晚样本不掩盖非法记录。
出口自身允许的z=0记录容差不授权平面区间外推：出口仍高于请求正z平面时，该平面保持unknown。
未知穿面不解释为损失；完整母群原ID和相对权重不受生命周期截段影响。
functional在源码冻结闭包前导入新内核，断仓回归验证冻结副本实际计算及缺模块时拒绝回退。

2026-10-27迁移验证：extraction／geometry／functional共78项求解器无关测试通过。
对基线 `b5efb9d9c1963b5fc62a4c44c34549c08a9a6878` 的100组合成输入（5,200条记录、1,740行输出）
逐字段数值相同、输入未修改；专项出口越界用例从 `alpha=1.0000000000090001` 改为unknown。
这些是分析与冻结链回归，不是新原生飞行或科学性能资格。

同日将寿命边界、完整母群分类和显式分母效率接入公共particle_census版本1；IP保留原精确记录、
分阶段gap和显示插值，出生／入域包含而终止排除。缺terminal或缺采样不能推断存活；既有lost／
loss_count／diagnostic_losses.csv语义明确为非出口终止，包含timeout及未判明停止，不直接证明撞壁，
图显示改为non-exit terminal。局部OA与RF机械出口也使用同一母群内核，各自物理判定仍由原适配器负责。

注入IP从冻结canonical表读取完整入域ID权重；新增census权重和、实测extraction_exit条件效率保留
原相对权重。全链计数分母来自冻结上游母群；没有完整上游权重权威时，全链加权效率为null并说明原因。
本节快照sigma／冷却矩仍明确标为等权，不因census加权而改变；新增公共beam结果采用下述独立方法身份。

验证为54项公共／三消费者focused回归，以及IP与RF两runner实际冻结/删模块拒绝回退探针各1项；
后者不启动商业求解器。基线b5efb9d对照的600行IP状态、30行局部OA census及两组RF结果，
全部原有字段精确相同；新增权重手算覆盖计数2/3与相对权重65/93。RF重复母ID由静默折叠改为拒绝。

新run冻结`inputs/runtime_profiles.json`中的内部资源与保留预算；公开`execution_profiles.json`只供执行规划。
历史GUI重放通过显式`allow_legacy`读取原冻结`inputs/execution_profiles.json`的旧预算格式，
不改历史字节；两份预算并存或把新公开执行合同当预算均拒绝。普通新运行不走历史兼容入口。

## 公共束流与图形诊断

原`analysis/beam_focus_diagnostics.py`已迁到[公共束流模块](../../../../../src/msplatform/analysis/beam_focus_diagnostics.py)，
项目位置退役且不保留转发包装。IP几何分析与局部OA直接复用schema 2的束宽、真角度发射度、
时间／能量相关与零场反事实预测；观察面、脉冲、实际出口、固定粒子群和缺测政策仍由适配器确定。
注入全母群相对权重仅从manifest-bound `injected_states.csv`经canonical loader一次读取，ID必须与source事件完整匹配；
原生源按其既有合同明确全1。公共均值、中心协方差、角度残差与漂移矩复用总体矩，原点RMS与中心sigma分列。
等权分位使用具名linear算法；非等权分位为weighted ECDF左逆，不在观测间插值；相对权重不表示电流。

受控几何比较把完整原ID到相对权重映射与源6D／时间共同视为源不变量，包含未提取母粒子；
权重比例变化或全体共同缩放均拒绝，不通过归一化掩盖输入变化。公共beam的单个群体统计仍保留
相对权重比例不变性；sources、exits、共同群、状态及权重键在比较或聚合前均要求正整数ID，拒绝bool／float且不重编号。
该输入guard修复保持原方法身份；84项相关分析／渲染测试通过，另40组等权输入的47,054个旧数值字段
与基线b5efb9d9精确相同，包含unknown观测且输入未修改。

迁移验证五模块75项通过，40组合成case的52,808个既有数值字段与旧实现精确相同；
新增带权手算、ID顺序、比例不变与完整CSV身份回归另测。快照／冷却专用旧等权矩没有被暗改为新beam方法。
真实冻结副本已运行带权beam计算，删除冻结公共模块后失败且不回退活动仓库。

几何图与局部OA复用[公共图形导出](../../../../../src/msplatform/io/figure_export.py)，保留原名称、PNG／SVG、
IP的210 DPI及白底。manifest记录实际导出的尺寸／格式／DPI／字节，路径整批预检；失败只清理本批创建文件。
六模块合计80项通过，包含真实PNG／SVG渲染；冻结副本实际导出与缺模块拒绝也通过。
冻结回归以同一参数化执行循环保留五类实际计算／导出、冻结源码来源及逐模块删除后拒绝回读仓库的检查。
这些结果不构成新Fly、场、数值收敛或科学性能资格。

## 开放动作与关闭条件

1. 按[统一集成状态](../../../../../docs/INTEGRATION.md)完成实际请求、端口、电极与驱动消费对照；
   Retained IP and complete assemblies require their actual applicable acceptance; interface-only regression does not qualify a physical assembly.
2. 若恢复碰撞／损失调查，先做固定状态短程步长／开关验证、C37真实边界继续飞行及D99端域对照，
   保留全部原生状态；未经新授权不恢复已暂停的整机优化。
3. 真实上游捕获或匹配改动须冻结物种、母群、到达时钟、唯一变量与接受标准；旧100 Da负结果和524 Da门限失败保留。
4. 声明定量性能前补齐截面标定、网格／全程步长、随机重复及实机几何依据；COMSOL与空间电荷作为独立能力建设。
5. 新GUI包用独立可写运行目录准备，用户验收与文件默认重放分别记录，不覆盖已确认包。

新独立产物归`artifacts/components/ion_processor/`；跨组件装配及联合证据归集成owner。

IP功能入口的正式首批观测及重规划由公共SIMION机制执行；IP继续负责批次物化和物理判据。

IP批次请求可在提供已验证场身份及冻结程序后计算，计算过程不创建IOB或场；正常准备入口继续使用同一身份投影。
`ip_functional.ps1 -ContinuationPredecessorManifestPath`目前支持完整母群已归并的显式终态前驱：
验证原生批完成、母群、科学输入与程序身份后直接引用原CSV重分析，不启动PA、IOB或Fly，也不改父run。
多代重分析先验证前驱与数据源的 manifest 绑定，在容量会话中保护来源链，再引用原始完整母群；出口也沿该绑定读取原生证据。
正式批次完成回调持久记录每个原生进程的实际退出码与批次身份；旧结果缺少该证据时不能仅凭结束日志推断单批成功。
未归并的终态前驱按原批次计划恢复：完整单元须有原进程退出码、日志、输入和输出的 manifest 绑定；
未知或不完整单元整批重飞，保持原分区和ID。公共`prepare_fixed_partition_dispatch`检查真实画像覆盖；bootstrap不是容量上限，画像不足时观测最大的原缺批，再由`calibrate_recovered_missing_plan`按实际CPU／内存规划。仅首观测单worker；在运行观测批占用计入预算，资源不足仍保守准入，不多送CPU通道。真实短进程接线已覆盖5000粒子原分区／2、4、8缺批及充足资源重叠、紧张时串行；它不运行SIMION或冒称全装配链恢复。原始 worker 数据由受保护的前驱提供；
已归档 worker 的四个 CSV 在新 run 解包供现有 merger 读取，种子、HS1 和日志仍引用原始证据。
合并后按既有文件移除合同删除临时解包；多次部分失败沿每代绑定追溯原完成单元，不重新启动已复用批。
全批复用只执行合并和分析，不启动 SIMION；混合恢复引用前驱场并持有防写锁，使用新 run 发布结果，不修改父 run。
外部 PA 家族由原 owner 的 manifest 保持唯一字节权威；新 run 只绑定小来源 manifest 与现有
`native_field_consumption.json`，后者保留精确 family records 和几何／网格／Refine投影。
准备的元数据绑定本身不授权原生消费：正式 `NativeFieldRun` 和混合恢复均在首个原生调用前逐成员执行一次
公共 immutable-source 字节校验并持有防写／删除句柄，持续到新 run 发布与完整验证结束。
消费侧同时持有原终态发布的共享读取byte-lock，拒绝pending journal；多个reader可同时消费，publisher须等待全部reader退出。来源 manifest、run config 和PA不能
在此窗口被替换。后续投影与子manifest不再重复读取原owner的大PA，不新增跳过校验参数。
部分恢复按冻结场的来源判断外部家族，沿用上述保护；不会因未传`NativeFieldRun`而把已接续场误当新建家族写打开。
显式场与部分恢复同时指定时，只在实际adopt前获取一次最终来源保护，不重复获取同一终态发布锁；全批复用不进入该adopt分支。
summary与stdout报告失败阶段、原因、恢复动作、稳定结果路径和阶段／总耗时；summary计时截止结果观察，
stdout的最终owner总耗时另含发布及资源释放。未知写者保留保护并要求先确认其完成，不能直接重试。
正常IP收尾由Store stage的既有`run_managed_stage`执行：冻结request、实际进程／host完成事实和保留记录，
随后seal native stage并由外层`standalone_native_store`发布父run。发布中断沿
`msplatform.cli ion-processor-native-functional recover-publication --store-run-id <id> --artifact-root <store>`重放；已终止且证据完整的stage沿
`recover-stage --native-stage-asset-id <id>`恢复，deployment参数仍显式提供。两者均不准备源／场／IOB、
不重飞、不修改前驱。活writer、active binding、缺件或篡改失败关闭；ready重读与重复恢复保持幂等。
未知writer不进入终态，原始科学异常与收尾次错分别保留。
`msplatform.backends.simion.ip_exit.load_component_source`验证封存的IP来源与结果；科学门限失败、诊断失败与写入状态未知分别记录，
未知写入者不发布终态或显式释放受保护资源。
原生准备命令与IOB模板构建同样以公共观察器的实际退出事实决定停写；退出未知时保留PA句柄、资源和容量保护，原始异常不被收尾覆盖。

## 普通执行计划与新场身份

`native_functional`只调用现有`msplatform.cli ion-processor-native-functional run`组合根，不每次先跑整套软件回归；编译结果以`--configuration-directory`运输同一冻结功能源、科学／数值／接受配置，并以显式bindings选择deployment与Store。action=run不等于已完成原生或科学通过。
新PA在writer确认停止及必要flush后，由公共immutable guard在持续防写句柄内建立一次身份；内部prepare-dispatch、模板及收尾复用同一活guard，不重复全文读取。保护中断或未知writer不放行；外部已发布家族仍核对manifest期望身份，不能用新场投影覆盖。

## 机器能力与解析输入

2026-11-02，`functional.prepare`随[科学核心实迁](../../../../../docs/REPOSITORY_OPERATIONS.md#科学核心发行与旧入口)
冻结`src/msplatform`生产源码及其本地schema资源，继续绑定所选配置、源、时钟及原生动态资源。
仍被本项目公共模块导入的`ion_release.release`旧入口由
`FROZEN_SCIENTIFIC_BRIDGE_MODULES`显式声明；粒子物理与刚体变换旧桥均已退役。
状态、能量与穿面消费者直接使用canonical实现，不改变冻结科学语义。
两代隔离准备回归实际移走作者目录，再以`-I`仅从第一代冻结代码和资源准备第二代；
释放CSV、时钟、Fly2等输出保持逐字节一致，缺失runtime或placeholder仍在物化前拒绝。
两方法通过（10.603秒）；上游admission与电子枪绑定联合45项通过（27.111秒）。
初轮旧schema路径缺失及后续缺兼容桥的失败保留为迁移诊断，不计通过；
这只是软件准备与来源隔离验证，没有新Refine、Fly或科学资格。

小 fixture 的 seed 对共80字节、明确为非原生 opaque 数据，只检查复制／绑定，不读取真实大 placeholder，
不证明 IOB／PA 格式、Refine、Fly 或科学资格。
共享读者／发布者及 pending journal 完整矩阵归公共 `test_terminal_publication_lock`；
项目只保留实际 IP 场消费和部分恢复 guard 接线，退役不调用 IP 的重复公共锁用例。
Root 六个不同方法取得通过证据：初轮五项通过、一项诊断解码错误；显式 UTF-8 后仅补公共用例通过2.590秒。

profile 区分软件检查与实际科学动作；现有 ConfigurationDirectory 接口继续消费声明配置，不增加新 runner。
能力查询与执行编译见[公共合同](../../../../../tools/repository/README.md#执行dry-run)；READY 仅描述声明条件。

## 结构化记录与默认诊断

D-r4 的 C-F06 产品切片：新 preparation 在冻结 resolved model 中声明
`particle_state_format=ip_event_parquet_v1`；functional analysis 只写
`results/particle_state.parquet`，int64 ID、binary64 数值以及事件/状态/reason 顺序完整保留。
文件内记录版本、工程单位、实际轴映射、时钟、源 species 和 admitted-source 无权重功能分母；
其为原 IP 截面事件产品，不冒充中立 SI initial/terminal/trajectory 数据产品或新的连续传播资格。
共享列序权威为 `msplatform.contracts.particle_events`，结果codec不反向导入组件；
科学检查沿同一 RF event-row 验证器执行，diagnostics 与 GUI replay 冷读同一产品。
Parquet选择与写入均要求显式冻结格式声明；新GUI replay也冻结当前输出声明，历史baseline不改写。
已声明的新产品缺失、两种表示同时存在、坏 schema 或非有限值均失败关闭。
历史仅按原完整列顺序读取 CSV，不改写历史载荷，不将缺失的新产品回退为旧 CSV。

D4后续读取切片：主diagnostics的离散事件现在只消费上述canonical产品，按冻结配置恢复
project位置与速度分量，保持原事件顺序、reason及绝对时钟；速度由m/s换算为mm/us供既有
统计路径使用。采样轨迹为独立产品，继续流式读取samples.csv。历史canonical完整列CSV
经过同一读取器，未声明的新Parquet、缺件及损坏不能回退至raw events.csv。
主诊断图与post-extraction图的事件均消费canonical，采样轨迹继续消费samples。
section图只从canonical提取terminal/reason分组，并读取具名snapshot表；不读取raw events或samples。
三类诊断图均按实际消费记录来源，保留section中字符串粒子ID分组、接受面排除规则，
以及post-extraction原z=0平面、负vz、绝对时间、mm和mm/us条件。
`project_event_rows`是同一canonical到项目观测约定的唯一解码，不落地第二份表；binary64
换算不声称恢复原15位CSV文本或供应商原始字节。

`ip_runtime.lua`通过项目自有`scientific_event_csv.lua`生成events/samples，header和15位序列化
由项目代码定义，并非SIMION固定CSV ABI。原batch merge的完整source/terminal cohort检查、
whole-unit/partial复用、ZIP封存回读以及GUI replay逐表/重复Fly比较仍消费这些raw文件；
恢复准入亦检查其存在。故本次没有删除或重复转存raw event/sample文件，没有另建默认表。
迁移这些执行／历史消费者与采样轨迹存储仍是独立未闭合边界。本切片diagnostics 20项
通过（7.991秒），覆盖当前／历史canonical读取等价、raw events缺失不影响主诊断、当前产品
缺件／损坏不回退、旋转帧及加权母群；图元数据验证只列实际主诊断输入。Ruff与diff检查通过。
这些为纯软件与合成事件检查，不新增SIMION运行或科学资格。
后续默认子图读取切片验证：canonical codec 11项（1.193秒）、主diagnostics 20项
（7.363秒）、post-extraction 5项（3.778秒，含current/historical及有／无出口四种冷读），
section 10项（15.094秒，含terminal分组current/historical）通过；Ruff与diff检查通过。
缺件／损坏均失败关闭，raw events缺失
不影响这些事件读取；测试未删除真实run或改动原生恢复资产。

保留范围：SIMION Lua 的 events/samples、分批归并、场审计、释放/注入和 component-exit
CSV 仍是现有边界；本切片未迁移这些角色，也未证明完整 C-F06、DA12 或 DA24。
Store 封存/发布仍由原 native-functional stage 承担，没有第二套生命周期。
本轮产品冷读10项（含非object/错误类型元数据与未声明Parquet拒绝）、既有diagnostics 17项、GUI replay 5项、RF原始event witness 5项及
particle-state合同7项通过；functional 43项通过（1项既有可选层跳过，175.696秒）。
后提取diagnostics 5项（2.496秒）与section diagnostics 9项（15.258秒）通过。
集成复核后，functional 43项重跑中1项因并行退役 `exporters/step.py` 源码扫描竞态失败；
该项在稳定源码下单独重跑通过（13.747秒），其余41项通过、1项既有跳过。
GUI-plan 56项中53项通过，3项旧CSV mock随后改为真实当前typed输出并定向重跑通过
（21.231秒）；历史baseline夹具保持无格式声明且按原完整CSV列读取。
Ruff通过。仅做软件、纯合成事件及冷读验证，未执行 Refine、Fly、GUI 或新增科学资格。

采用已有锁定 PyArrow 26.0.1 的官方
[write_table](https://arrow.apache.org/docs/python/generated/pyarrow.parquet.write_table.html) /
[read_table](https://arrow.apache.org/docs/python/generated/pyarrow.parquet.read_table.html)
（Apache Arrow，2026-12-02 查阅）。显式 Arrow schema 与 Parquet 元数据采用受支持接口；
IP 单位/帧/分母的定义属于项目合同，不宣称供应商推荐科学口径。


`runtime.lua`以公共`scientific_event_csv.lua`写events／samples，原15位精度、采样与轨迹请求政策不变；
`functional.prepare`在输出前检查并把同一写入器冻结到运行及可执行源码闭包，缺资源拒绝。
`diagnostics`对samples流式读取，对离散事件消费canonical产品，保留完整母群、原ID、6D和绝对时钟；帧／权重继续沿既有权威解释。
格式损坏失败，不用少行输入制造通过。新公共化不改变碰撞种子、驱动、积分或接受规则。

canonical状态保留原reason：接受为transmitted、明确逃逸／电极损失为lost；协议timeout为timeout，
未解析的solver_stop／unknown为unknown，不再全部写lost。母群、capture／extraction及原门限不变。
原non-exit terminal诊断不证明碰撞原因，未知电极保持unknown。
软件CSV／冻结／诊断回归不等于新增求场、飞行或科学资格，既有协议timeout及损失解释须按原范围报告。

2026-11-01，三个独立Lua测试夹具补齐实际公共`native_run_path.lua`／`scientific_event_csv.lua`，
并按真实builder加载顺序核验配套文件；原联合验证的15项夹具FAIL保留。
三个受影响模块定向28项全部通过，公开墙钟16.168秒，使用实际Lua 5.1.5、0求解器调用；
原HS1、时钟、单位、随机种子及路径归属断言保持，不改变物理判据或授予新的科学资格。

### 运行根与冻结原生路径

正式`msplatform.cli ion-processor-native-functional run`在准入前选择显式ExecutionContext与Store，原生stage持久身份使用`artifact_run_dir`；
实际Python与SIMION准备／批次调用沿同一Store stage的`Get-RunNativeExecutionContext`选择执行表示，
同步运输cwd、argv、环境及Lua内的种子／场／IOB引用。主机库保持原身份，恢复只读取Store登记位置。
`functional.prepare`冻结实际动态资源、所选配置和官方seed/placeholder；新解释器可仅凭该源码闭包
重新准备同一GEM与源，不从今日活动默认配置补输入。公共持续只读guard的一次身份记录直接交dispatch，
原分区／原ID恢复、未知writer保守处理和科学接受条件不变。
本改动的软件夹具不等于新场Refine或功能Fly资格；外部PA仍由原owner及既有私有副本／保护边界处理。

2026-10-31 小型真实路径验收 run `20261031_141654__sim__simion__ip-path-probexxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`：
实际冻结 IP prepare 和原项目 build_workbench，经公共 IOB owner 完成新建11³／0.1mm未求解零场、保存、重开，
删除旧 execution alias 后以新 alias 冷重开同一 IOB，四个原生进程均实际退出0。
PA 在 builder 前取得持续防写 guard；保护前可写、保护中拒写，文件属性前后均 Archive，未设置 ReadOnly。
外层公开调用43.5748秒，纯准备2.5341秒，原生边界6.1688秒，公共路径准备0.76335秒／运输0字节；
终态、容量、资源释放及两个 alias 清理完成。小 Result 位于该主题 scratch 的
`agent2/native_ip_proposal/complete_owner_draft/root_native_result.json`。
该11³ PA仅验证 IOB／pose／路径与保存机制，0 Refine、0 Fly，不代表完整IP场、N=100功能或科学资格。


### 迁移前CLI恢复的解释器运输证据

IP原CLI沿公共workspace路径约定优先消费SIMULATION_PYTHON_EXE，未显式提供时保留仓库.venv默认。选定后准入及后续Python消费者使用同一解释器；无效显式路径仍由公共路径检查拒绝，不静默回退。GitHub system Python环境无需伪造仓库.venv即可按原CLI恢复publication／seal收尾，unknown writer仍保留保护；生产容量底线与科学输入不变。

历史CI604的accelerator五个subfail及5dd的IP publication／seal两个subfail均保留原FAIL。当前HEAD隔离源码不含.venv，由既有外部解释器执行：IP原方法三个场景通过33.398秒；accelerator四个方法最终分别通过dispatch2.933／实际provider8.664／请求归一化3.960／terminal4.495秒（首轮两项fixture上下文补齐前失败记录保留）。另以当前JointWorkflow命名和已迁project恢复测试作消费者投影，三个accelerator方法通过10.974／5.059／4.840秒；原未改dirty dispatch另验3.172秒，确认已修而跳过live重复补丁。迁IP fixture补回原HEAD已有惰性native_path_preparation后，publication／seal／unknown三个场景通过37.516秒，保留初次三FAIL及全部原保护／错误断言。

上述为定向软件方法及真实PowerShell／Python进程，公共GATE自然释放、零商业调用；两种隔离投影都使用HEAD公共机制，不依赖dirty common支持。不是最终全范围CI、SIMION物理或科学资格，也不把不同scope的b771成功当作覆盖。

### Installed batching dependency

Active batching callers now consume the sole installed
`msplatform.backends.simion.particle_batching` implementation. Existing batch
plans, ID rebasing, emission ordering and project-owned scientific checks are
unchanged. This migration provides no new native or scientific qualification.

### Historical MP-to-IP preparation

The former MP-to-IP state-handoff producer and launcher are retired. Existing published records remain readable under their original identities; current cross-component tracking starts from explicitly authored original births through the public SimulationRecipe and a single GasEnvironment. This change does not add native transport or scientific qualification.

The shared recorded-beam moments, crossing and focus methods now come directly from installed
`msplatform.analysis`; IP preparation freezes those same modules and its original detached consumer
checks still reject missing dependencies. The original weighted/cohort/clock semantics remain; this
source migration does not add native transport or scientific qualification.

### P4 GUI replay seed and frozen-locator closure

GUI preparation now freezes the existing official one-instance IOB/placeholder pair into
its own `simion/iob_seed/` through the unchanged public pair freezer. The resolved
configuration, plan and run inputs bind that actual pair; the unused extra IOB copy
has been removed. Baseline PA families are neither copied nor vendor-opened by this repair.

Two software defects were reproduced: the old configuration selected the canonical source
IOB instead of the owned pair, and an actual frozen builder could not load its omitted
`native_run_path.lua`. Preparation now selects that helper only when an already verified,
manifest-bound builder or field probe refers to it. The exact baseline helper must itself
be bound and intact before any GUI output is written; current installed/workspace code
never supplements an incomplete historical snapshot. Controls without the dependency
retain their original closure.

The affected software modules passed 55 parents (61 successful records, 20.257 seconds),
including unchanged Lua builder execution with inert APIs after the original test-only
seed source became unavailable, relative-placeholder rejection, helper absence/tampering,
and historical controls. Earlier wrong-binding RED and first nine-parent run (seven
successes, exception-expectation mismatch plus missing locator) remain retained in the P4
handoff evidence. This is software path/identity evidence: no Refine, Fly, GUI confirmation,
HS1 validation or scientific qualification was performed. The 15-electrode drive, mother
cohort, clock and collision semantics are unchanged. Arbitrary proper IP native placement
remains P11 OPEN; the existing supported placement restriction is an adaptation boundary,
not a claim of physical impossibility.

### P4 scientific input compilation and installed resources

The sole IP source/profile/scientific-input and observation-boundary checks now live in
`msplatform.workflows.ion_processor.preparation`, together with the existing diagnostic
control validators. Their original bodies and rejection semantics are preserved. The
root functional workflow delegates scientific compilation/materialization to the installed
`msplatform.workflows.ion_processor.functional` owner. SIMION batching and GUI replay
belong to `msplatform.backends.simion`; project PowerShell entries are one-way adapters
with an explicit repository root for research configuration. Installed resources own
PowerShell lifecycle, workspace resolution, resource profiles and the structural seed
placeholder. This owner migration does not itself qualify a native operation.

`compile_source(config, *, admission=None)` accepts an explicit in-memory research request
and preserves the existing release or validated `ip_handoff` admission, original birth,
arrival, mother/species identity and clock. It needs no vendor file, seed or field and does
not write files. `materialize_inputs(run, config, *, configuration_files, hs1_source,
admission=None)` freezes the corresponding explicit research files and official HS1 source
and writes unsolved GEM/FLY2/configuration inputs. Those files must describe the same values
as the supplied request before admission-derived replacement; conflicting representations
fail before output writes. A research edit is applied by updating that selected authority
and parsing its values, with no hidden project defaults. Diagnostic controls are validated
only when explicitly supplied. Materialized inputs are not a PreparedModel or FieldBundle:
no IOB, Refine, Fly or GUI readiness is implied.

An explicit `baseline.physical_design_selection` names the original `native_grid_mm` and
`native_aux_segments` used once to select the existing staircase/Boolean CSG.
The selected solids, cutouts and contour variant remain fixed when representation
`native_grid_mm` changes; the target segment count must remain valid and match the
selected staircase. Resolved inputs retain the selection and baseline identity.
Current selected-design records use schema 2 and role `ip_selected_physical_design`;
other versions or roles are rejected before representation or assembly-interface publication.
The selected scientific baseline is frozen through the existing configuration-file
authority; the public workflow accepts it via its existing `-ConfigurationDirectory`.
Inputs without this selection keep the original compilation behavior.
Recorded extraction/geometry studies and the retained receiver-layout reader
reconstruct this declared authority and reject tampering or undeclared design changes.
This does not extend the legacy segmented MP-to-IP strategy or qualify a new field.

The isolated geometry/consumer suite passed 125 parents and 150 subtests; old/new
default, partial-cut, coarse and contour projection/GEM hashes matched exactly.
A separate actual selected-receiver test passed. Targeted direct-wheel and
sdist-rebuilt-wheel consumers passed in 85.130 seconds with exact source/archive/
installed payload joins, N=100 unsolved inputs, tamper and missing-resource refusal.
These are software checks; native representation, coupled fields, continuous MP-to-IP
and final whole-Repository/installation acceptance remain open.
The initial integrated API slice passed 183 parent tests and 271 subtests in
403.109 seconds. Adding the scientific-baseline authority then passed 186 of 187
tests; the remaining new recorded-reader fixture omitted that declaration. After
correcting the fixture, 41 affected tests and 50 subtests passed in 17.903 seconds.
The baseline-authority wheel/sdist consumer arms passed in 84.891 seconds, including
exact frozen baseline/numerics/source/vendor bytes and package payload joins.
All source and checkout guards remained unchanged. These distinct snapshots do not
constitute a final whole-Repository or native acceptance.

The HS1 lifecycle adapter has one installed owner, `msplatform.backends.simion.collision_hs1`.
Its source and the retained IP caller remain unchanged by the cooled withdrawal.
The four original IP Lua bodies are byte-identical installed `ip_*.lua` resources and are
materialized under their original run filenames. NativeDrive, the 15 electrode IDs,
thermal/pressure/PRNG/collision equations, positive-polarity scope and current placement
restriction are unchanged. Arbitrary native IP placement remains P11 OPEN; HS1 has not been
replaced by SDS or vacuum transport.

Scoped software and detached ordinary wheel/sdist-rebuilt-wheel checks passed. Both installed
rounds used the explicit SIMION-2020 official `examples/collision_hs1/collision_hs1.lua`
(23,973 bytes, SHA-256 `c8f6ef6ce6ee3252e89af68de6dea31d32685ba5f0165494c63673d8ddb58acb`),
compiled/materialized N=100 inputs and rejected a missing installed IP runtime before output.
The full ordinary parent took 199.345 seconds and joined 432 payload members. Its initial
initializer used CRLF; that epoch is retained. The LF-only successor rebuilt both wheels
and passed targeted installed IP calls with exact 432-member source/wheel/two-install joins
in 83.646 seconds. Scientific bodies were unchanged and vendor executions were zero. Initial incidental old-owner test mocks/imports and one pre-discovery edit error
remain recorded separately from their corrected checks. This is input/identity/resource
acceptance, not new HS1 trajectories, scientific qualification or full Repository acceptance.

### P4 existing native-field references

The existing producer-reference and field-adoption policy now has one installed owner,
`msplatform.workflows.ion_processor.field_reference`. `bind_native_field(run, config, parent)`
checks the same terminal IP manifest, geometry/grid/refine identity, completed-Refine log,
GEM bytes and uniquely bound 18-member family (`pa#`, `pa0` through `pa15`, `pa-surf`).
It uses the unchanged canonical manifest CLI with explicit native retention policy and the
selected Python environment; its cwd is the explicit consumer run, with no repository-root
lookup. `adopt_native_field(run, parent)` records that reference in the existing consumer
configuration. The two old root bodies have exited; root preparation and the existing
`adopt-native-field` CLI call the workflow directly.

These are reference/adoption operations, not field construction or a FieldBundle publication.
They neither copy/re-hash the external PA family nor authorize native use. The unchanged
public launcher must still hold the existing immutable-source guards before any vendor
consumer. Existing failed producers with completed field evidence retain their original
permitted prefix-reuse semantics; incomplete terminal publication still fails closed.
Historical owner labels, records and source hashes are not rewritten.

Scoped software and two ordinary wheel/sdist-rebuilt installed consumers passed, using
explicit inert owner records and the actual canonical manifest CLI. Final workflow-namespace
acceptance took 83.518 seconds and joined 434 payload members in source, both wheels and both
fresh installs; source family bytes stayed unchanged. Earlier backend-namespace acceptance
and the corrected test-owner identifier error are retained separately, without retagging.
No Refine, Fly, GUI, new HS1 trajectory/qualification or P11 placement acceptance occurred.

### Canonical manifest verification API

Existing-field metadata adoption calls `execution.manifest_verification.verify_run_manifest`
directly with the explicit SIMION retention factory. The existing CLI delegates to the same
checks and diagnostic; the consumption receipt retains that line and its newline. This removes
the metadata-only child process, 120-second child timeout/isolation and CalledProcessError
transport; actual integrity errors now propagate directly. The original eighteen PA records
remain metadata-only here, with native source guards still required before payload use.
The integrated verifier/field-reference suite passed 39 parents (101 records) in 28.559 seconds.
Twenty original-versus-current CLI parity cases passed separately. Fresh direct-wheel and
sdist-rebuilt-wheel acceptance passed with all 436 package payloads matching source and both
installations, including the actual API origin and missing-verifier refusal. These results
remain separate from the preceding ordinary-installation epoch and do not add a native
operation or scientific qualification.

### V8.4 canonical prescribed gas / HS1 software binding

The selected baseline remains the sole pressure, temperature, gas mass and geometry authority.
The component gas-region builder projects HP [guide, guide+hp) and LP from that interface to
the actual native PA query-domain end, with strict transverse bore boundaries. LP is not
clipped at its nominal210mm electrode end: the default domain includes211mm. Background
zero pressure is explicitly prescribed collision omission, not measured vacuum; out-of-domain
or missing support refuses instead of silently continuing as vacuum. Explicit zero HP or LP
pressure is allowed; other temperature/mass/cross-section, drive, source and timing checks remain.

Scientific materialization emits one canonical static gas_field.lua and freezes the backend
HS1 gas binding. Resolved configuration records the exact emitted file and
legacy_callback_sampling_v1. The official HS1 algorithm/lifecycle adapter is unchanged.
Batch preparation also freezes and copies both emitted gas files into each worker.
Dispatch identity, predecessor validation and read locks cover `gas_field.lua`
and `collision_hs1_gas.lua`; a predecessor missing either recorded input refuses
new reuse. Historical read-only records remain unchanged. Five focused parents
passed separately, and the combined gas/MR candidate passed 11 parents / 36
records with unchanged source. These are software closure checks, not a new
native collision or continuous MP-to-IP qualification.
Its position arguments are GU but the binding uses actual workbench ion_*_mm, applies the
existing rigid placement once and converts gas velocity m/s to official HS1 mm/us by1000.
No PA-pitch velocity scaling, cross-callback time/ID cache, new timestep truncation or RNG draw
is introduced. Actual Program activation/reset/seed, callback/event order and15electrodes stay.

Acceptance includes software preparation, emitted Lua and actual Program with inert
HS1 callback recording. An explicit zero-HP/LP software witness also loads the selected official
HS1 body through its prepared gas binding: zero pressure leaves velocity/timestep unchanged,
does not draw collision randomness, and out-of-domain queries fail. Its direct vendor initialization
does not validate the Program's configured seed or native random sequence. It does not establish
native collisions, boundary-resolved integration,
P11 arbitrary IP placement, new field/flight qualification or whole installed IP orchestration.
The existing root workflow still owns its genuine snapshot, seed, field and admission duties.

Independent review accepted the thirteen-file software slice, including unchanged
HS1 source/adapter and Program callback bodies. Focused private direct-wheel and
sdist-rebuilt preparation passed in 89.484 seconds with 444 exact payload joins,
explicit external HS1, source denial and missing-resource negatives. Earlier
fixture failures and their bounded successful corrections remain separate records.
On the composed successor, 38 parents and 202 records passed in 60.139 seconds,
covering actual generated Lua/Program wiring, detached preparation, architecture
and Changed selection. Combined full installation, native and Repository acceptance
remain open; these checks do not prove collision physics or step resolution.



### Software-only Lua test discovery

Seven IP software-test modules now select explicit SIMION_LUA_EXE first, then
PATH lua/lua5.1 before their original local vendor fallback. The skip guard and
actual subprocess keep the same selected interpreter. Callback/drive/replay,
field-probe and workbench tests use their existing inert resources and stub APIs;
this change does not select SIMION_EXE or authorize a vendor solver/GUI.

The original121 parents passed with no skips in50.081seconds unittest time
(51.398seconds harness). All464 original assertion ASTs, twelve subprocess call
ASTs and121 test identities are unchanged. A separate actual NativeDrive parent
confirms the pinned portable Lua5.1.5 process path/hash; task-only audit transport
capture initially missed Windows command-line encoding, so those empty captures
remain separate and are not relabeled as process-origin proof. The unchanged
tracked16,403,404-byte structural placeholder was verified against its original
Git blob in the private archive; no solved PA family was copied or produced. These results are
plain-Lua/software evidence, not native propagation or scientific qualification.
The composed successor also passed all seventeen drive/replay/workbench-path
parents in 2.383 seconds without skips. The other four modules retain the scoped
private evidence above; the complete Repository was not rerun for this selector slice.

### P4 installed analysis and diagnostic consumers

The existing event analysis and its diagnostics run from `msplatform.workflows.ion_processor`;
the root functional CLI and GUI replay delegate to that same owner. Continuation source
selection and already-bound diagnostic records use `msplatform.results.ip_continuation`.
RF and IP figures use the same deterministic `msplatform.analysis.particle_styles` map.
No event arithmetic, output order, terminal classifications, or physical qualification is
changed by the owner move. Historical runs continue to execute their own frozen closure.

New diagnostics record the executing producer source identity. Field diagnostics compare it
with `inputs/code/src/msplatform/workflows/ion_processor/field_diagnostics.py` in the selected
run. Existing frozen source context remains the Git authority; if it is absent, Git identity
is explicitly unavailable rather than inferred from an installed package's parent directory.
For a frozen Git SHA failure marker `unavailable`, the original marker and raw dirty
observation remain recorded; availability is false and the interpreted dirty state
is unknown (`null`). A separate unavailable worktree-status marker leaves a valid
SHA available but the dirty state unknown. Valid frozen contexts are unchanged.
Ordinary direct-wheel and sdist-rebuilt-wheel consumers exercised the actual legacy and
empty-upstream analyzer, all five diagnostic exporters, source origins and missing-owner
refusals against the captured software inputs. The coherent prepared analyzer with all
diagnostics and its native qualification remain OPEN P4; these checks do not establish
a new HS1 trajectory, GUI result or complete Repository acceptance.

### Complete RF–IP public stage software

The installed component factory accepts an explicit IP baseline with its
`physical_design_selection`; that selects the existing complete physical CSG, not
the later parent PA grid. All fifteen IP groups and both real ports remain.
The public SIMION compiler accepts one complete external RF and one complete IP,
their explicit connection/poses, parent domain, native mapping, grounded-face
boundary and fractional representation. It uses the existing geometry owner.

`prepare_model` consumes the explicit RF groups and IP baseline/operating point
under the same clock identity. It derives the existing native timing and freezes
the original fifteen-voltage Lua law. The IP path retains its existing zero-epoch
restriction; another identity with the same numerical zero is not silently joined.
`solve_fields` routes the single parent through the existing producer-owned
fractional family, checking every selected physical ID and producer identity.
The source-free model and field plan do not sample particles or imply a Fly.

The composed software candidate passed 124 affected tests and 314 successful
records in 279.894 seconds; both ordinary distribution arms passed public
geometry/model compilation and field planning outside the checkout, with 522
runtime payloads per arm (441.107 seconds overall). Native geometry/model creation,
Refine and field readback, continuous HS1 propagation, and complete Repository
acceptance remain open. The successor adds a software continuous RF–IP track
consumer through the same public owner, with explicit finite bath and outer gas
coverage, selected IP pose, original vendor/seed identity and sequential HS1 state.
Original particles retain IDs, clock and collision stream across gas transitions.
The API contract is documented at `msplatform.backends.simion.operations.trace_particles`;
no implicit vacuum, second geometry source or new gas-property catalog is added.
The integrated affected successor passed 39 parents / 81 records, including actual
managed-owner/frozen-input and rendered-Lua checks with inert native substitutes.
This is not a native HS1 or field qualification. Ordinary-install acceptance for
this successor is pending. Existing standalone diagnostics and their scientific
acceptance remain available; their exact force-audit/sample file layout is not
claimed by the joint consumer. A thin PowerShell and JSON adapter supplied
original births, an explicit complete field and typed HS1 inputs to that same
installed consumer. Eight focused parents passed with nineteen successful records,
covering CLI forwarding, relative vendor identity, invalid composition and
missing-vendor refusal. The old segmented producer and that dedicated adapter have
since been removed; current authoring uses the public SimulationRecipe. These
historical fixture results add no native field or flight claim.

The installed IP launcher now initializes the explicit research project root before
resolving its registry, runtime profile and configuration directory. A production-source
regression checks this resolution before native admission. Its extracted-source fixture now
derives the required package root from the actual Runner path before evaluating the selected
assignments, matching the launcher's existing initialization without changing production code.
The exact regression passed in 0.722 seconds and the complete native-guard module passed all
24 tests in 58.976 seconds. The two affected IP modules passed 67 tests with one existing
environment skip. Separately, the gate plan
transport fixtures copy the PowerShell 7 preflight from its installed execution-resource
path instead of the retired common path; their complete module passed 49 parents and
95 records in 360.003 seconds. These are source/software checks only, not a native
launcher run, coupled field, continuous flight or final Changed/Repository result.

The registered native-functional command now selects that installed launcher and supplies
the resolved repository root explicitly. Finalization recovery, the accelerator consumer
and execution compilation use the same path. The affected execution/finalization/binding
checks passed, including publication, seal and unknown-writer preservation. These checks
do not establish native execution or final acceptance.

### Component-owner retirement

The active scientific configuration and current documents now live beside the canonical component in
`src/msplatform/components/ion_processor/`. The sole functional launcher and
static verifier are installed workflow resources; tests and their unchanged witnesses live under
`tests/components/ion_processor/`. The former
`projects/ion_processor/` tree is absent. Complete 15-group geometry,
LP=80 mm defaults, the translation-only IP–MR LP=60 mm requirement, HS1/SDS behavior, native failure and
recovery, GUI replay, full mother cohorts and original source identities are unchanged. Existing artifact
project/run identities and frozen historical snapshots retain their original paths and ownership.
The migrated public `ip_verify.ps1` completed 388 parent tests with 642 successful records in
431 seconds under PowerShell 7, including publication/seal/unknown-writer recovery. No new SIMION
Refine, Fly, GUI confirmation or scientific qualification was performed.
