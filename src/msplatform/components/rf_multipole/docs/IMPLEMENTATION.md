# 多极杆实现与运行合同

本页解释统一多极杆项目的设计编译、求解器投影、输入冻结和传输分析。四、六、八极共用机制，
专属配置和资格分别声明；入口及变体范围见[项目README](../README.md)，当前结果只见[PROJECT](PROJECT.md)。
联合执行与联合证据由[组装层](../../../../../docs/ASSEMBLY.md)拥有。

按任务阅读：[设计](#设计合同)、[实体与端口](#simion实体与独立pa)、[术语](#统一术语)、
[源与运行选择](#粒子源与runtime-profile)、[证据](#证据和资格)、[求解器执行](#求解器投影)、[GUI模板](#单pa-gui模板)。

实现按职责分开：规范 RF 组件负责物理模型，`inputs` 解析作者输入，`applications` 组合当前运行，
`analysis` 计算指标，`results` 校验已发布记录，adapter 做求解器投影；项目 `config/` 维护机器合同、具名单次运行输入和源声明。
通用主机调度、粒子释放、状态合同和缓存复用公共 execution。

## 当前单次有限传输入口

`FiniteRFTransportRequest` 接受显式 `solver` 和 `resolved_runtime_profile`；SIMION 另需同 Store 的
`layout_template_reference`，COMSOL 不接受该布局输入。两端都以独立工程预算核对实际 run ID、solver 与冻结文件哈希。
请求解析或支持声明不批准商业执行；原未授权、变量范围、失败关闭及科学资格限制继续有效。

```powershell
python -m msplatform rf-finite-transport --request <explicit-request.json> `
  --execution-environment <environment.json> --environment-profile <profile> `
  --workspace <workspace> --artifact-root <store> --run-id <authorized-run-id>
```

这是参数形状，尖括号均须替换为已核准原件；不提供新的运行授权或示范生产配置。
研究在启动前冻结所有单次请求，不经旧研究选择、Status／Diff／DryRun 或旧 schema 分派。

## 设计合同

设计解析入口只接受`ProjectId + DesignProfileId`；本项目的owner为`rf_multipole_ion_optics`。[`inputs.rf_design`](../../../inputs/rf_design.py)从项目注册表定位
项目并解析具名profile；[`design_request_files.py`](../design_request_files.py)把以下三类输入单向编译
为`multipole_resolved_design_do_not_edit`：

1. 完整机械request；
2. design-variable catalog；
3. 绑定request SHA的optimization envelope。

编译器验证类型、单位、范围、JSON Pointer、约束、enclosure role和segmentation topology，再发布杆
阵列、接口、屏蔽、RF/DC、分段、电位和来源SHA。solver runner不得接受任意resolved文件或物理标量，
COMSOL/SIMION也不得反向改写设计。

求解器无关杆阵列由[`round_rod_geometry.py`](../round_rod_geometry.py)统一生成和判定。`build_rod_array`
省略`cross_section`时保持既有圆杆输出；椭圆杆必须显式声明长短半轴及长轴为径向或切向，
同一 resolved 杆合同由 SIMION GEM 渲染器和项目 COMSOL 杆生成器消费。COMSOL 圆杆仍使用历史
`Cylinder` 分支，显式椭圆杆使用顶底比例为一的 `ECone`（椭圆柱），
`points_inside_rods`对两种截面提供同一批量点内判定。既有`build_round_rod_array`仍是圆杆兼容入口。
[`ideal_transport.py`](../ideal_transport.py)同时提供与标量参考公式一致的NumPy批量RF波形和理想多极场适配，
项目不得另存同义批量公式。

typed operating-mode registry 只声明同一机械 base 上的电气差异。允许模式由对应项目的机器注册表
解析；模式名不能隐式改变几何、源或数值设置，本页不复制模式枚举。

### 变量与长度的共享边界

统一的 `config/design_profiles.json` 是设计选择入口；四／六／八极入口直接定位各自配置，
不另建解析或编译实现。每个 profile 显式绑定变量目录、机械 request、约束包络和结构身份。
变量名称、单位、坐标约定、派生公式及通用校验共用；可调变量集合、范围和实际值属于对应设计域，
资格仍绑定具体设计、模型、求解器与工况。相同数值不自动构成共享配置的理由；只有语义、适用域和
维护责任相同才共用，发生真实差异时利用现有 profile 路径绑定专属目录。

杆长统一定义为 `rod_z_max - rod_z_min`，由端点派生，不再另存可独立改写的同义长度输入。
杆长、外壳长度和装配位姿各有含义；装配层只放置已解析的部件，不替项目改长。
现有家族机械参考的共同杆长是对照设计条件，不是四／六／八极所有设计的固定要求。
需要同长比较时，在该研究的请求与约束中明确绑定；其他设计可在自身合法范围内选择长度。

## SIMION实体与独立PA

[`rf_geometry.py`](../../../adapters/simion/rf_geometry.py)的`render_physical_gem(resolved, cell_mm_xyz, electrode_ids=...)`
与独立器件运行的`render_gem`共用同一实体生成器。前者只输出提供者局部mm坐标下的真实杆系与
显式壳体／端盖，不包含`pa_define`、PA原点平移或数值吸收面。当前组件API接受裸杆或显式接地圆柱壳，
支持连续及分段杆；矩形专用reference保留独立workflow，不作为组件API的隐含光学或兼容外壳。

`electrode_ids`是完整、互异的原生SIMION电极编号到装配求解器编号映射，省略时保持原编号。
同组多个杆使用一个电气编号，不把它误称为每根杆的机械身份。`cell_mm_xyz`仅沿用原渲染器在金属外延长
布尔减孔的padding，不改变实体表面或成为第二份尺寸权威。装配只在完整原生实体外应用一次显式位姿，
不能再次按杆或壳体实体分别重算坐标。

同文件的`physical_electrode_view(resolved)`发布圆柱提供者的完整物理电气组：原生SIMION ID、
科学身份、金属角色及指向resolved的电位／drive来源。连续杆和任意已有分段拓扑共用渲染器的编号，
不把数值census／absorber列为物理电极。同一电气编号的多个金属角色合并，冲突电位明确拒绝；
视图不复制驱动数值，也不代表整机已支持多套独立驱动。

当前schema 3提供者默认`bare`，显式接地壳采用`cylindrical_grounded_shell`。壳内半径、壁厚和物理
z端面属于几何；数值域与observations分别声明。唯一编译器冻结`enclosure_layout.bodies`及真实ports，
SIMION和COMSOL消费相同实体尺寸，不从旧板、connector或数值bounds重建物理壳。
`endcaps`的入口／出口共用环形构造，端盖外缘与筒壁内缘接触，同一0 V电极，无重复体积。
裸杆不创建接地壳或虚构ground ID；孔径等于壳内径的退化端盖被拒绝，缺盖只用缺省表达。

2026-10-22核对SIMION 2020随附官方`docs/simion.chm`中的
`gem_geometry_file.html#locate-or-project-project-it-transform`及`rotate_y`、`rotate_z`章节；在线定位见
[官方GEM参考](https://simion.com/info/gem_geometry_file.html#locate-or-project-project-it-transform)。
`locate(x,y,z,scale,az,el,rt)`先按`rt`绕X轴、`el`绕Z轴、`az`绕Y轴旋转，再缩放和平移；嵌套变换由内向外。
第4参数`1`是单位缩放。对于`R=[[0,0,1],[1,0,0],[0,1,0]]`，完整原生实体使用
`locate(tx,ty,tz,1,90,90,0)`；非轴对称点`(2,3,5)`投影为`(5,2,3)+t`。
只写`locate(tx,ty,tz,1,90)`不能表达该完整旋转。已有按杆中心单独投影的helper保持原行为，不据新API
重写其历史科学输出。此处参考向量及实体序列化回归不代替新装配的原生GEM栅格、求场或飞行验证。

## 外部光学与运行边界

多极杆不再拼装`downstream_terminal`。旧catalog、registry绑定、composer和仅服务这些入口的campaign
随消费者一并退役。外部孔板、透镜与OA归各提供者；配方声明直接位姿和连接，不把外部器件写回多极杆设计。
旧研究执行容器及其 schema 7 不再接受新运行。现行请求显式绑定设计、来源、数值与独立 run／solver 预算；冻结旧记录仅按原身份只读。
杆系RF/DC、源身份与唯一时钟机制保留，旧冻结run不改写。

<a id="轴向部件与物理面术语"></a>

## 统一术语

下列对象即使坐标重合，也不能互换名称或证据职责：

| 术语 | 职责 |
|---|---|
| 带孔接地端盖 | 与接地筒壁连续连接的可选壳体实体 |
| 独立孔板／透镜 | 外部提供者拥有的光学组件，电压为0 V也不归并为壳体 |
| 源释放面 | canonical粒子初态所在轴向位置 |
| 出口孔穿越面 | 判断粒子是否真实穿过出口接口孔 |
| 规范交接面 `handoff` | 发布跨部件canonical状态；跨求解器主评价面 |
| 近接口统计面 | 描述器件紧邻下游的传输与发散 |
| 数值终止标记 | GUI可见的一网格吸收对象，不是机械探测器 |

`source`是粒子集合与分布；`release`是求解器放置动作；`terminal`是撞壁、超时或数值终止等事件。
SIMION无场投影terminal与COMSOL继续解析边缘场的terminal不得混入跨求解器能量或发散结论。

## 粒子源与runtime profile

canonical CSV列固定为：

```text
particle_id,birth_time_s,x_mm,y_mm,z_mm,vx_m_s,vy_m_s,vz_m_s,mass_amu,charge_state
```

[`source_validation.py`](../source_validation.py)在商业软件启动前验证列、单位、ID、有限值、
时钟、释放面、质量、电荷和动能，并绑定 CSV 与 resolved SHA。家族母样本、允许前缀、精确路径与
SHA 由项目 `particle_source_profiles.json` 绑定；粒子数等级由公共机器政策定义。

新平面源可在项目 `particle_source_profiles.json` 的具名profile声明
`{"release_spec":"config/sources/<name>.json"}`，与现有CSV `path/sha256` 形式互斥。
JSON使用公共 `repository_particle_release` 的disk／filled-cone／RF策略，显式声明native coordinate ID、
完整母群N、质量／电荷、释放盘、能量、RF频率、锥角和种子；RF／几何不随质量隐式调整。
runtime和预算只验证请求与声明N，不采样。SIMION runner先冻结该JSON及 `src/msplatform/particle_release` 执行源码，
再由现有source preflight的 `--materialize-release --release-spec <frozen.json> --release-receipt <receipt.json>`
一次生成run-local canonical CSV和receipt；输入均进入同一manifest。完整与分批投影只消费该CSV，
核验冻结spec、receipt、质量／电荷和时钟，不重新采样。不得与family operating point、volume receipt、
显式 matched-source 相位／能量证明或外部CSV覆盖组合；COMSOL尚未接入该物化模式并明确拒绝。

RF 家族母样本的随机圆盘位置、filled-cone 方向和 RF 相位出生时间由
[`src/msplatform/particle_release/mt19937_disk_cone_rf_phase.py`](../../../particle_release/mt19937_disk_cone_rf_phase.py)
的受注册 disk 策略生成；本项目的 family builder 只选择冻结参数并发布既有的嵌套 CSV，不能再维护
第二份随机采样实现。

样本生成器提供家族N=100／1000／5000嵌套重建，以及`--output-sample --sample-count --seed`独立母样本入口。
分批消费同一冻结母群并使用公共粒子ID映射；生成器只负责发布母样本。

`ideal_transport.py` 也只投影该公共注册表的
`mt19937_uniform_disk_sqrt_cone_rf_phase_v1` 状态到 SI 传输状态；该策略保留 L1 历史的五次 MT19937
取样序列和 `sqrt(u)` 圆锥角，因此不改变既有理想场对照的粒子序列。

默认源仍必须位于唯一的规范释放面并满足设计的单能源模型。唯一受支持的例外是由
[`src/msplatform/particle_release/continuous_axial_volume.py`](../../../particle_release/continuous_axial_volume.py)生成、且其receipt与CSV
哈希互相绑定的连续轴向体积快照：它表示离子源内部的一个同一时刻圆柱体状态，位置与三向速度独立采样，
不预设`z-vz`相关；它不能被解释为已经通过多极杆后的出口束流。

`load_validated_source` 对同一份 CSV 字节完成哈希、解析和完整物理校验，并把 metadata 与已验证 rows
交给 SIMION 投影；metadata-only 消费者继续调用 `validate_source`。投影不再次读表或重验释放面。
每个独立入口仍验证其实际输入，非法列、ID、能量、释放面和批区间继续拒绝；没有跨调用缓存。
同一次 runtime 解析复用已算出的源和具名配置哈希，保留配置绑定和陈旧身份拒绝。

完整具名 runtime profile 由 [`inputs.rf_runtime`](../../../inputs/rf_runtime.py) 唯一解析源身份、数值注册表和设计序列化；
普通 profile 在一次解析中只读一次 runtime 注册表。连续体积源的文件字节身份复用
`src/msplatform/io/file_identity.py`，不另维护哈希算法。

[`inputs.rf_runtime`](../../../inputs/rf_runtime.py) 核对运行配置、科学结构和求解器选择，计算应用直接使用解析后的输入。
三个 native 准备脚本通过 [`applications.rf_profile_authoring`](../../../applications/rf_profile_authoring.py) 的内部四参数 JSON 协议输出同一设计解析记录；作者解析本身没有独立 CLI。
显式来源状态由应用从同一 Store 选择并持有占用保护，再交给
[结果读取器](../../../results/rf_run_status.py) 核对所选终态、config、inputs 和 outputs。
缺少目录、未发布、失败或不可用仍保留真实状态，不查找其他来源，也不启动计算。

solver/runner 边界验证显式profile身份、单次解析、数值传递和非法输入拒绝；
基础合同门禁保留机器数据验证，不再读取 wrapper/support 源码计数或限定等价的调用拼写。

有限三维计算使用具名 runtime 完整绑定设计、粒子源、两端数值定义及独立资源预算。
显式 applied values 必须同时给出 catalog 内的窄范围限制；派生匹配源必须带原源和证明的 FileRecords。
SIMION 的显式数值文件仍使用现有数值注册表及精确 profile ID。源、设计和数值的解析不授予商业执行权限；
实际 solver、run ID、预算与冻结输入身份分别在计算准入校验。

当前八极杆的平面源—连续轴向体积源成对传输由
[`applications.rf_source_comparison`](../../../applications/rf_source_comparison.py)分析。它只接受两个
已验证的成功 manifest，要求项目、求解器、设计、数值、下游终端和完整粒子 ID 母队列完全一致，
并且要求两臂的 source authority SHA 不同；输出传输/出口差值、可用的损失原因普查与冻结资源指标。
该分析能力目前只接受八极结构，统一owner不会让四极或六极自动取得此能力。它是描述性来源模型比较，
不授予收敛、探测器或完整器件验收结论。

单次执行使用 `msplatform rf-finite-transport --request <JSON>`，由公共计算和 Store 发布。
同一研究的多个显式请求在启动任何一个之前冻结，按声明顺序调用相同计算；失败不派发后继。
算后比较使用 `msplatform rf-recorded-comparison` 的显式已发布来源，不消费研究选择票据。
历史输入和分析证明仅按冻结原件读取；它们不能重新选择或授权新运行。

## 证据和资格

[`functional_transport_acceptance.json`](../config/contracts/functional_transport_acceptance.json)只评价共享功能传输。
[`engineering_progression_acceptance.json`](../config/contracts/engineering_progression_acceptance.json)只允许工程推进；
其PASS不代表数值收敛、求解器等价、绝对精度或完整器件验收。

旧三模式分散结论仅属于冻结旧几何及原分析合同，相关活动入口已经退役。
当前统计研究必须在运行前冻结比较对象、共同母群、非变化数值、接受尺度和预算；
缺少预登记设置的既有run只能发布描述性结果，不能继承为新裸杆或壳体资格。

项目分析始终保留全源ID、各arm损失ID和共同幸存者。传输用全源统计，配对连续量只在共同幸存者上
统计；无批准阈值时输出`UNQUALIFIED`或`INCONCLUSIVE`。

项目当前状态只查[PROJECT](PROJECT.md)，跨器件状态只查
[integration当前文档](../../../../../docs/INTEGRATION.md)。

## 求解器投影

原生辅助检查包括[定常求解器 smoke](../../../../../tests/components/rf_multipole_ion_optics/domain/test_comsol_stationary_solver_smoke.m)与
[定常场采样测试](../../../../../tests/components/rf_multipole_ion_optics/domain/test_export_comsol_stationary_field_samples.m)。前者是公共COMSOL启动器的任务脚本，
后者通过已配置LiveLink的MATLAB测试框架执行；测试与生产采样器均消费安装后的
`msplatform/adapters/comsol/matlab`资源路径，原生交换CSV由`applications.rf_stationary`接线到`applications.rf_stationary_samples`验证。L1/L2不运行这两项原生检查。

[杆系与接地壳几何检查](../../../../../tests/components/rf_multipole_ion_optics/domain/test_comsol_enclosure_geometry.m)通过公共COMSOL入口消费冻结case，
直接调用生产杆系和壳体构建器，检查实体干涉、接地连续性、通孔及可选STEP冷导入。
该长期检查仅构建几何，不求场、不飞行，也不保存MPH；实际证据及资格范围见PROJECT。

本项目在冻结预算边界解析一次 `Limits` 并交给公共观察器；原工程预算随输入冻结，
Python→PowerShell的派生预算经临时JSON传递并由finally清理，不另存run内的同义预算文件。
观察器 API、普通预算告警与持续物理危险的处置只见[进程观测与预算](../../../../../docs/REPOSITORY_OPERATIONS.md#进程观测与预算)，
COMSOL阶段接线见[公共入口](../../../../../docs/COMSOL_BACKEND.md#主机资源阶段)。

`msplatform rf-finite-transport` 接受 [有限域请求](../../../compute/rf_transport.py) 中显式选定的求解器。
应用为所选 worker 传入冻结的
`ResolvedRuntimeProfilePath`；worker 内部的 `ProjectId`、`RuntimeProfileId`、`DesignProfileId`、
`ParticleSourcePath` 和 `EngineeringBudgetPath` 由该 resolved authority 投影，不作为手工调参入口。
Python ArtifactStore 独占 package、路径、输入保护与发布。执行后检查 summary 的实际状态与 manifest，
不能仅凭退出码或结果文件存在声明成功。

SIMION在原生状态完整后遇到正式科学判据FAIL，会正常发布`failed`、原checks、资格状态和
`native_execution_complete`；释放运行许可后仍以退出码1告知调用者。PASS为0。执行或发布异常仍走
通用失败收尾记录求解器实际状态。出口准备和 IP 准入读取已发布结果的实际出口、母群和时钟证据。
科学判据失败继续保留供诊断。

两入口同时冻结主机调度 facade、Python 核心、策略和 PowerShell 7 检查四个公共依赖，并向冻结执行链传递已选 Python 路径；预算与继承规则见[主机资源调度](../../../../../docs/OPERATIONS.md#主机资源调度)。
源码清单以解析后的复制根目录计算相对路径，避免 Windows 8.3 短路径与长路径拼写不同导致依赖项
漏列；文件内容仍按原始 SHA-256 校验，不以路径规范化代替内容身份。

COMSOL 父 runner 先持普通轻任务 `prepare`，在启动冻结公共 launcher 前释放自己的许可并恢复继承环境；
子 launcher 独立管理准备、求解和清理阶段，终态后父 runner 重新申请普通轻任务 `postprocess` 完成校验与发布。
若调用方已持许可，runner 不释放或清除别人的 token；继承轻许可不能启动重求解，必须由调用方正确安排阶段。
原预算计量、失败 summary/manifest 和终态通知继续保留。

SIMION 的输入复制、GEM→PA、已确认仅构建 IOB 的 Lua、cache 物化与发布使用普通轻任务 `prepare`。
仅 `refine` 前将同一租约切至重任务 `pa_refine`，进程结束后回到 `prepare`；所有选定 case 共用一个
重任务 `flight` 阶段，随后重新准入普通轻任务 `postprocess`。轻任务仍遵守现有资源预算与实时压力检查，
未知峰值不作为判重依据。case 间的合并和指标分析保留 flight 许可，避免重复切换。
有 dispatch plan 的单批 flight 也通过公共批执行器检查实时 CPU 和完整内存安全预算，临时不足时等待。
观察时长、启动间隔、内存余量和恢复次数由 `msplatform.execution.simion_dispatch` 生成的冻结
dispatch plan 传递；PowerShell 检查合法范围及恢复闭合关系，不另锁定默认数值。资源压力回执记录
实际 critical 阈值和持续时间。
内部批次复用外层重任务许可，不增加 allocation 文件或
逐 case 重规划；首批正式进程只在所属 case 内复用，不能跳过后续 control 的首批。

主工况与控制工况的资源回执各自独立：`resource_usage.json` 记录 primary，
`resource_usage__<case_name>.json` 记录对应 control；`case_name` 和
`measurement_scope=single_transport_case_not_all_run_cases` 标明作用域，不能把其中一份当作整次 run 的资源总量。

`msplatform rf-ideal-transport` 使用理想多极场。`msplatform rf-round-rod-transport` 读取显式的原场筛选 manifest。
两条命令使用相同的受管发布和原串行积分。运行提供 `--design-profile-id`、`--run-id`、`--reserve-bytes`、
`--execution-environment`、`--environment-profile`、`--workspace`、`--artifact-root`，以及圆杆场的 `--field-screen-manifest`。

两端消费同一resolved hash、杆阵列、接口、屏蔽、segmentation和完整drive。数值profile与物理设计分层；
SIMION使用`cell_mm_xyz`，COMSOL显式声明电势单元阶次。普通收敛点默认`compact`，只有事前授权的
最终参考或GUI复核可保留重型求解器资产。

SIMION杆电压只消费[公共RF驱动kernel](../../../../../docs/SIMION_BACKEND.md#rf驱动)，生产run冻结
[`rf_drive.lua`](../../../adapters/simion/resources/rf_drive.lua)后加载，wrapper和integration不另存RF公式。
独立多极杆Program传`ion_time_of_flight`，连续single-flight Program传规范`birth + ion_time_of_flight`；
每个Program只保留一个`fast_adjust`和`tstep_adjust`包装，在`initialize_run`编译一次驱动。
纯数学回归使用SIMION官方`simion.exe --nogui --noprompt lua`入口执行
[`test_simion_rf_drive.lua`](../../../../../tests/components/rf_multipole_ion_optics/domain/test_simion_rf_drive.lua)，不加载Workbench/PA，不refine、不Fly。

SIMION PA basis 的当前复用通过明确的已发布场 checkpoint 进行，
由[复用应用](../../../applications/rf_field_reuse.py)核验来源和封存记录，
结合 [PA 技术检查](../../../adapters/simion/rf_field_checkpoint.py) 和
[`simion_field_checkpoint_support.ps1`](../../../adapters/simion/resources/simion_field_checkpoint_support.ps1)
核验完整字节库存、数值身份和实际输入；Store 负责发布与占用保护。
缺失、改变或身份不符必须拒绝，不能隐式重新生成、覆盖或把旧缓存协议作为执行回退。
GEM、IOB、Lua 等实际 run 输入与科学证据仍各自冻结；性能复用不授予科学资格。

运行器统一发布canonical状态、metrics、轻量诊断图、summary和manifest。SIMION与COMSOL的传输率、出口
RMS、输出能量统计、成对差和指标JSON均由Python分析器从canonical状态/事件生成；MATLAB仅输出原始
求解器元数据、状态和事件。PowerShell只编排已冻结的输入与外部进程。跨run图必须共享坐标与分箱；
图和工程metrics本身不授予资格。资源预算告警与健康求解保护遵循上述公共观察器边界。

共享SIMION阶段与资源回执已通过一次四极杆N=100主臂/控制臂真实复验：
运行manifest（本机历史证据：`C:/Users/Liao/mass_spectrometry/artifacts/projects/rf_quadrupole_ion_optics/runs/20260914_161823__sim__simion__quad-dispatch-acceptance-a-n100/run_manifest.json`；不随代码检出分发）
完整验证64项输出，两臂均保留全部100个粒子身份，主臂首批观测与控制臂回执独立。
该运行实际完成refine升降级及CPU压力暂停后继续飞行；仅证明共享执行链贯通，不授予物理收敛或Formal资格。

## 单PA GUI模板

四、六、八极杆共用一个不含器件物理的SIMION单PA Workbench模板：

- 手工 GUI 种子准备：[`build_simion_layout_placeholder.ps1`](../../../adapters/simion/resources/build_simion_layout_placeholder.ps1)。只生成非物理占位 PA 与来源记录；不登记现行 Layout、不生成求解场，也不能直接用于 Fly。操作者仍须在 GUI 创建并重开 IOB／CON 后显式登记。
- GUI 登记：`msplatform register-simion-layout --layout-kind rf_multipole_single_pa`，显式传 `--source-iob`、`--source-con`、`--source-artifact-project-root`、`--confirm-gui-created-and-reopened`、`--host-context`、`--artifact-root`、`--run-id` 与 `--reserve-bytes`。

生产请求通过 `layout_template_reference` 指定登记发布的引用 JSON。应用核对同一 Store 中的返回产品与 IOB、CON、结构报告及 manifest，并冻结实际输入。
适配器重绑运行内 PA，更新实例尺寸并恢复 Program/Fly2。登记仅检查结构，不执行 Refine 或 Fly。

## 理论与项目状态

共有解析理论见[多极杆理论索引](theory/index.md)，出口评价见
[出口相空间控制](theory/exit_phase_space_control.md)。理论文档不得保存项目当前首选参数；
本页也不复制当前运行表或故障时间线。
