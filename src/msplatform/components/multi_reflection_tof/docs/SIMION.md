# MR-TOF SIMION 实施说明

本页说明 SIMION 入口、输入和独立验收；当前工作点、资格、运行证据及开放任务见
[项目状态](PROJECT.md)，其他软件入口见[项目导航](../README.md)。
输入版本见[输入权威](PROJECT.md#输入权威与物理定义)，当前执行顺序见
[开放动作与关闭条件](PROJECT.md#开放动作与关闭条件)。
命令从仓库根 `simulation_repo/` 执行；尖括号为必须替换的占位路径。
工具版本、商业执行及资源准入统一遵守[操作指南](../../../../../docs/OPERATIONS.md)。

## 按任务查阅

| 任务 | 本页入口 |
|---|---|
| 确认几何、坐标与组件责任 | [输入与装配](#输入与装配) |
| 跨项目OA／IP准备和联合执行 | [统一集成入口](../../../../../docs/ASSEMBLY.md)；本页保留MR提供者及局部科学操作 |
| 选择 native 或 COMSOL 场消费 | [场输入与碰撞](#场输入与碰撞) |
| 构建 native bank、重载 IOB 或保留 GUI | [构建与独立验收](#构建与独立验收) |
| 发布源、完整飞行和 P/S 调节 | [源与运行入口](#源与运行入口) |
| 历史实测源分析或 finalization | [历史分析边界](#历史实测源分析与-finalization)；[恢复与资源](#恢复与资源) |
| 当前工作流断点续接或 N>1 批次恢复 | [恢复与资源](#恢复与资源) |
| 解释返回、碰撞及峰宽结果 | [事件与分析](#事件与分析) |
| 追溯旧工作台、结果和迁移过程 | [历史与来源](#历史与来源) |

## 输入与装配

### 加速器选择与接口准备

MR拥有分析器设计、匹配目标、场消费合同和P/S控制；跨项目装配、接口准备与联合飞行由
[统一集成入口](../../../../../docs/ASSEMBLY.md)拥有。接口准备只发布需求提案，不生成新源、场或IOB，也不启动Fly；
下一步是显式编写原出生 SimulationRecipe。设计收据不替代执行资格，当前支持范围与实际资格只查下表状态入口。

| 任务 | 权威入口 | MR侧须提供或核对 |
|---|---|---|
| OA／IP接口需求准备 | [接口准备与绑定](../../../../../docs/INTEGRATION.md#oaip接口准备与绑定)、[MR接口准备工作流](../../../../../src/msplatform/workflows/mr_design/accelerator_interface.py) | 显式provider与原始封存MR参考run；通过公共 ExecutionContext／ArtifactStore 只生成需求提案，不启动飞行或接收旧 finalization 恢复参数 |
| 已封存联合飞行的重新分析或发布恢复 | [历史联合记录](../../../../../docs/INTEGRATION.md#历史-ipmr-记录分析)、`msplatform.workflows.historical_joint_analysis.publish_joint_analysis` | 显式保护原 run 与上游 manifest，冻结合同后由 Store 发布；公共恢复只收尾，不启动出口重释放、新飞行或旧整批续跑。历史结果保留原ID、仪器clock和完整母群 |
| OA→MR完整飞行 | `msplatform.workflows.oa_mr.store_workflow` 及上述集成状态 | 显式科学请求、ExecutionContext、ArtifactStore；冻结CompositionPlan及显式局部范围，OA receipt、源与MR科学合同 |

[accelerator_interfaces.json](../config/accelerator_interfaces.json)只声明MR支持的provider选择与依赖，
[IP 电压依赖](../config/ion_processor_dependency.json)只绑定电压时序与共有波形资源；
当前请求明确声明装配位姿与匹配目标；旧匹配作者模板只属于历史交接记录。
几何与实测六维状态使用同一直接位姿，源变换只应用一次：位置旋转平移，速度只旋转，能量与绝对时间保持。
能量差应报告；需调压时由提供者重新求场／实测，不能在导入CSV中补加能量。
`preserve_measured_workpoint`保留来源抬升电压，`provider_voltage_and_geometry`派生候选；
两者均须核验实际源、候选配置、时序和场身份，设计收据不授予物理匹配或时间聚焦资格。
替换OA后的场必须来自新装配，不能混用旧OA父场、中央层或镜边界。
历史IP `state_handoff` 只用于读取既有分段结果；新跨组件运行通过公共 `msplatform run` 从原出生连续传播，
不在出口重新释放。历史完整母群包含上游未交接ID，不能以交接数替代分母。

### MR几何与OA提供者合同

[候选合同](../../../../../src/msplatform/components/multi_reflection_tof/simion_candidate_two_zone.json)提供 MR 物理输入和机械约束，
[resolved_geometry.py](../../../../../src/msplatform/components/multi_reflection_tof/resolved_geometry.py)生成求解器无关的毫米几何；
[native_system_geometry.py](../../../../../src/msplatform/backends/simion/native_system_geometry.py)及
[native_corridor_geometry.py](../../../backends/simion/native_corridor_geometry.py)只派生 SIMION 副本。
GEM、PA、IOB 和 GUI 不持有下一轮可调几何真值；旧 PA 不因源码修复自动恢复有效性。

New physical geometry requires explicit OA requirements, physical profile and profile ID.
The applicable native construction commands transport the selected authority through
`-AcceleratorComponentContractPath` and `-AcceleratorGeometryProfileId`; condition contexts
use schema 2 with `accelerator_component_contract_path` and `accelerator_geometry_profile_id`.
Native PA/grid checks belong to the [SIMION geometry backend](../../../../../src/msplatform/backends/simion/mr_geometry.py).
Prepared workbench operations keep their own parameter set and frozen geometry; unchanged
field reads do not acquire these construction inputs. New geometry from a historical source
without complete original OA authority fails explicitly rather than guessing a current profile.

坐标固定为 `z` 快速反射、`y` 慢漂移、`x` 横向聚焦。`z=0` 是中央注入／第一时间焦点
交接面，不代表最终质量焦点或必然的空间束腰。活动完整返回使用静态 P1/P2 和关于
`z=0` 的非重合镜像去回程；离子在 `z>0` 沿 `-z` 命中朝 `+z` 的探测面。
首次安全离开加速器后禁止重入；回程不进入 P1，不切换棱镜电压。

四块 Stripe 的物理电压分组为 `(11,12)→S1`、`(13,14)→S2`，曲线来自合同 B-spline。
Stripe、中央接地件和棱镜屏蔽由完整实体扣除有限槽，保留真实端部连接材料；
不能另加桥接盒或因离散化改变孔槽。接地件使用物理 ID18/20，旧拆分 ID19/21 已退役。
`geometry_receipt` 绑定 resolved 几何、单位、坐标、电极 ID 和孔槽。

加速器局部理论、几何、PA 和电压由独立 OA provider 拥有；MR 通过
[accelerator_dependency.json](../config/accelerator_dependency.json)及
[OA提供者入口](../../../workflows/oa_focus_component.py)消费统一
`mrtof_runtime_receipt.json`。出口、grid1、repeller 沿更大的 `+z` 排列，出射沿项目 `-z`。
组件验收直接调用该入口，显式传入本项目现有的
`--request-path config/accelerator_component_request_n100.json`与
`--release-spec-path config/accelerator_component_release_n100.json`（路径相对本项目根或使用绝对路径），并显式提供Store根、workspace及PowerShell路径。
OA PA 以 `x=0` 为镜像面，只存半域；实例原点必须保留镜像面，重载检查 `3dplanar[x]`。

`-AcceleratorProviderReceiptPath`传OA发布run的`results/mrtof_runtime_receipt.json`，
不是某次MR飞行`simion/`中的冻结副本：入口由收据位置定位原owner的manifest、plan及resolved campaign。
两份收据即使字节相同，也不能把MR副本的目录身份当成OA owner；子运行自行冻结消费副本。
`-BunchSourceReceiptPath`同样传原源发布run的receipt，绑定其CSV/Fly2；不传其他飞行中的收据副本。

加速器全局 y 由 `accelerator.focus_y_anchor.project_y_mm` 决定。装配读取 provider 的
实际 PA 原点及实体包络，并与 resolved Prism2 屏蔽件、Stripe 检查净间隙；
数值 PA 包络可为优先级而重叠，导体实体不得相交。位姿不属于独立 PA 的生成输入时，
只新建飞行身份并重新评估残差，不据此重建 corridor family。

### IP 出口记录的只读分析

旧 IP→P1 距离和轮廓生产链曾把出口/plane 状态改写成局部 source，再创建新场和 Fly。D1 已删除其
producer、Store 注册、PowerShell 调度和原生执行分支；旧 CLI 不得启动新运行。历史合同、原始母群、
终态和科学结论保持原字节，不把 `not_recorded` 改写成到达或损失。
原局部距离几何/GEM 生成器已删除；封存孔径对照只由 `results.ip_prism_records` 校验原记录的
有限板、孔形、坐标与电连接，不再导入可重建局部场的几何生产模块。该读取不创建电极、GEM 或 PA。

现行焦点分析和孔径比较分别由 `msplatform ip-prism-focus` 和 `msplatform ip-prism-aperture` 发布至 Store。
旧距离扫描的非轮廓观察记录由 `msplatform ip-prism-distance-observations --source-run <run> --artifact-root <store> --reserve-bytes <bytes>` 冷读，发布九张 Parquet 表和对应图。历史 `resolved_study` 只作为来源证据读取。
装配重放只加载已有 PA、核对源/身份并保存重开 IOB，不运行 GEM、Refine 或 Fly。需要新的跨组件科学结果时，
必须使用同一 Assembly 中保留原 ID、出生和时钟的公共连续追踪；不能用旧局部重释代替。

### 历史 IP 轮廓、时间焦点与接受度局部验证

以下生产机制描述只用于解释既有运行，不是当前可启动入口。活动 v6 及旧 v2–v5 的读取均不得创建新局部
source、场或 Fly；旧 `validate-fields`、Refine 和生产调度已删除。后文保留的 recorded analysis、孔径比较和
replay 是当前仍支持的只读/装配能力。

历史 schema version 5 的`ip_prism_contour_focus_experiment`合同曾以每行明确的来源、几何、网格及步长，
消费B／C／D各自完整出口与母群，而不是把旧平板场用于新轮廓。来源诊断失败时，只有完整物理事件和
实际消费记录通过身份核验才允许交接；保留原producer状态，不将其改为成功。
历史电压投影按原封存 Lua 时序及其 run 输入解释。当前 `config/ion_processor_dependency.json` 仅用于新准备提案的电压依赖。

每行还须显式声明`lens_elements`列表；空列表保持无透镜几何。
有限圆杆四极透镜逐项声明`name、frame_id、center_mm、length_mm、inscribed_radius_mm、rod_radius_mm、voltage_v`，
x杆对为+V、y杆对为−V，由真实有限电极GEM求场，不能用角度kick代替。
准备阶段校验实体接触、屏蔽孔口、局部域和镜像条件；同一场ID的透镜、全部GEM及电压身份必须一致。

`field_sources`必须精确覆盖全部`field_case_id`：每项为`{action:'build'}`或
`{action:'reuse',source_run:<sealed-run>,source_field_case_id:<field-id>}`。复用来源可为success或failed，
但必须具备manifest绑定的完整有限值／编码范围／网格验证，编译出的GEM、原生电压及Refine身份必须一致。
PA及实际surface经公共机制复制到本次独立目录并核验目标SHA；不修改来源状态，不复用失败的飞行记录。
完整`field_owners`与实际需新建的`build_cases`分开；全部复用时跳过求场，仍验证所有场。
每个`field_case_id`仅建场或物化一次，完整载荷有限性／网格校验后再调度只读共享PA的Fly；
半步对照共享对应场。`validate-fields`自动生成实际PA节点与连续CSG的截面对照和逐节点表；
新准备保留科学case表顺序，另冻结按场节点数降序的建场／飞行顺序；最大场的首个正式工况自然完成后，
再用完整进程的实测峰值自动规划余项并发，避免用粗网格或GEM早期观测代替细网格的完整内存需求。
这复用公共`WaitForNaturalCompletionAfterObservation`机制，不把PA文件大小伪装成实测内存；已启动冻结运行不回写。
节点截面包括中心XZ、auxiliary中面XY、束轴YZ及RF／内外辅助电极的几何派生YZ位置，保留请求面与实际节点面。
这些图展示离散表示，不把fractional求场表面视为Fly的精确碰撞表面。
已有 IP–棱镜场记录可通过 `msplatform.applications.ip_prism_field_theory.export_field_theory(source_run, output_directory)`
独立诊断。指定一个新的输出目录，生成无场协方差、逐面束腰、薄透镜权衡及实际 PA 的场与对角曲率探针。
规范表为 Parquet。用 `msplatform results export-csv --kind ip-prism-field-theory --reference <metadata.json> --table drift_covariances --output <csv>`
按需导出。该诊断读取指定记录和 PA，保留全部声明观察面与出生点。
场探针不是实飞或SIMION力插值；电极／越界stencil显式记录，局部场保持的速度变化尺度不是积分偏转量或误差界。
理想准直与指定下游面最小束斑使用不同透镜强度，不据此宣称实际电压可达性能；普通单工作点PA不能识别单电极调压响应。
飞行后自动输出全母群损失、沿程时间宽度、共同ID比较、统一法向面与全局z面的配对结果，
以及明确位置／尺寸的虚拟y狭缝和圆孔比较。采样最小值若位于范围边缘或群体缺失，必须显式标记。
`sampled_minima.csv`保留时间宽度极小值；`sampled_spatial_minima.csv`使用同一完整支撑区间机制，
分别给出全局z面的σx／σy与参考法向面的局部横向束宽最小值、位置和边界标记，不将损失后的窄群当作原群束腰。
`time_focus`和`transport_widths`的同指标列跨工况使用统一x／y范围，保留全部原始曲线与到达数，
避免独立自动缩放掩盖束斑或角宽变化。历史封存图不原地重画。
虚拟筛选不改变场，不能替代有厚度实体孔及其边缘场的独立求解；两者分开报告。
新合同每行必须显式给出`physical_aperture`，无孔为`null`；实体孔完整声明中心、world-z法向、
板厚、有限外尺寸、孔径及电位／连接。当前只支持x镜像对称的z法向圆孔和有限x宽的y狭缝，
孔板必须位于实际出口和末观测面之间，并核验与屏蔽的真实接触及与P1实体的分离。
GEM切孔工具沿z延伸到局部域外一个网格，避免等长切孔工具在板面留下端帽；实际板厚、孔径和连续CSG不变。
该方式依照[官方GEM交集示例](https://simion.com/info/gem_geometry_file.html#intersecting-within-and-notin-inside)，
已在SIMION 2020 8.2.0.11以两孔形、两网格实际GEM2PA与PA:point验证；仍须逐个新场检查全厚度节点。
数值比较忽略派生切孔工具／网格说明，但保留真实板和孔CSG；场复用继续严格核对完整GEM身份。
旧schema version 1／2／3／4仅由已启动运行的冻结源码继续消费或读取历史记录，不用于新的求场准备。
version 3删除未执行的作者`limits`目录限额字段：旧运行保存该字段不代表执行了硬上限或周期检查。
真实资源准入仍由公共CPU／内存调度及`committed_new_bytes`容量承诺控制，不将启动容量预留称为持续目录上限监控。
`aperture_comparison.frame`显式选择`global_z`或`reference_normal`；z法向实体孔应与相同z面、中心和孔径的
虚拟筛选比较，不能把平面定义差异算作孔边缘场效应。
已封存的观察记录可用 `msplatform ip-prism-focus --source-run <native-run> --artifact-root <store> --reserve-bytes <bytes>`
重新分析。可附 `--analysis-contract <selection.json>` 调整虚拟筛选和结论的范围。输入须保留原物理和数值身份。
分析保存原解析输入并发布规范 Parquet。原生 PA 和飞行均无需启动。
自动图包括时间焦点、法向面对照、虚拟接受度、出口相空间与时间—能量、共同时间空间云和沿程束宽／角宽／能散。
全程同时刻图按出生／终态及出口时刻自动取样，输出绝对XZ／YZ、生命周期状态和同active群的居中放大XZ／YZ。
`transport_time_census.csv`保留全部母ID与绝对位置，`display_zoom_centers.csv`记录仅供显示的均值与相同active ID；
未出生、上游未交接或已终止的粒子只有状态，不外推位置。居中显示不改变轨迹，也不证明冷却或聚焦。
局部重启不验证上游源对新场的反馈，也不授予完整MR分辨率或数值收敛资格。

跨运行的实体孔比较接口、科学结果与圆孔碰撞表示限制见[项目状态](PROJECT.md)。
使用 `msplatform ip-prism-aperture --request <comparison.json> --artifact-root <store> --reserve-bytes <bytes>`
比较已封存的无孔和实体孔案例。作者 `role` 为 `ip_prism_recorded_aperture_comparison`。结果发布规范 Parquet，
可用 `msplatform results export-csv --kind ip-prism-aperture` 按表导出。该分析不启动求解器。每项 `comparisons` 明确 `comparison_id`、
`baseline_case`／`physical_case`（各含`producer_run`及`case_id`）、`virtual_thin_plane`（front／center／back）
及`downstream_plane_name`；顶层还须给出schema version 1、`committed_new_bytes`与`claim`。
孔尺寸和三面位置只从实体案例的冻结几何派生；基线在声明孔面筛出的固定ID传递到同一实际下游观察面，
不在下游重新筛孔。未筛基线、虚拟群和实体群分别报告，并另列同ID配对结果及全部母群决定。
实体与薄虚拟孔的差异包含板厚与场变化，不能单独归因为边缘场；缺失状态不外推。

局部driver的`assemble`执行阶段只加载已有PA、检查源位置并保存重载IOB，不运行GEM、Refine或Fly。
Workbench保存会同时写伴随文件，driver按公共实现恢复并核验完整Lua及FLY2字节。
只在Fly前保存重载：本机8.2.0.11的headless命令接口Fly返回时会清空当前Workbench，
不得随后保存该空对象覆盖已验证IOB。该行为有实际三离子、两顺序case的生命周期证据；
保存前后同名Lua／FLY2仍按完整字节核验，GUI默认启用状态需另行独立进程复验。
程序在`initialize_run`飞行初始化设置合同Q值；独立GUI副本可显式声明
`frontend={schema_version=2,role='ip_prism_trajectory_display',trajectory_image_control=0}`显示并保留轨迹，
未声明的批处理输入保持原来的3。0／3含义来自安装版官方`examples/child_particles/child80.lua`及
[Trajectory Programming](https://simion.com/info/trajectory_programming.html)（2026-10-20核对，SIMION 8.2）；
这是显示配置，不改变物理输入。IOB默认Program启用状态仍须独立副本无CLI覆盖重放验证。
本机2020及在线官方资料包含在`load`设置Q的例子，但本次headless `wb:load`／保存重载上下文实际拒绝该写入；
因此采用已实飞通过的`initialize_run`路径，不把这个上下文差异表述成所有`load`均禁止写Q。
依据为[官方initialize_run权限说明](https://simion.com/info/workbench_program_extensions.html#segment-initialize-run)
与安装版`examples/collision_rs/test.lua`／`examples/child_particles/child80.lua`（2026-10-20核对）。
终止记录函数不写`ion_splat`；只有`other_actions`中的主动出口／超时请求停止，原生`terminate`只记录原生终态。
该权限边界依据上述官方停止粒子示例及安装版2020的`examples/count_transmission/count.lua`与
`examples/child_particles/child80.lua`（2026-10-20核对），并由真实Lua回调权限fixture复现原缺陷。
交付副本必须独立于封存的case目录，因为手动Fly会重新写events／samples；不能用封存证据目录作为GUI工作目录。

`msplatform ip-prism-assemble-replay --request <JSON> --host-context <JSON> --artifact-root <Store> --run-id <ID>`
接受 schema version 1 的 `ip_prism_replay_assembly` 作者合同，顶层必须声明
`schema_version、role、cases、frontend、committed_new_bytes、scope`；每个case显式选择
`source_run`和`case_id`，允许来自多个已成功封存的轮廓运行；也允许明确失败于自动诊断、但完整原生飞行阶段
通过日志、资源收据和逐母终态闭合核验的封存来源，原failed身份保留。它冻结母群、实测状态、原配置与电压投影，
按来源manifest的精确库存私有复制普通PA及实际存在的surface侧车，再重建全部IOB路径。
公共大文件复制验证目标 SHA，并保留原来源字节。Store 在复制前申领容量，实际小文件与所需 PA 总量
超过作者承诺时拒绝复制。SIMION 仅执行 `assemble`，工作台保存在独立的 Store 阶段中。
准备成功只证明独立文件装配完成；无`--programs`、粒子或Q覆盖参数的原生重放仍需另行验证，不能以准备状态代替。
各交付的默认重放、具名来源、全部损失及资格边界见[项目状态](PROJECT.md)。
该证明不等同于GUI人工显示验收，也不自动授予以后修改的交付；每次改变控制、场或粒子后应重新验证。


## 场输入与碰撞

完整飞行复用四个 Workbench 角色，优先级为
`global_fallback → native_corridor → accelerator → detector`。
保存后必须重载并用实际重叠区 `wb:find_at` 检查，不能只相信合同表或显示顺序。

| 消费方式 | 场的来源 | 输入与限制 |
|---|---|---|
| native Fast Adjust | 已发布全走廊 response-bank，加独立 OA/detector PA | `-NativeCorridorBankRunPath` 与 `-NativeSystemRuntimeBundlePath` 配套；电压表按实际 bank 通道映射 |
| native 静态父／局域 PA | 固定工作电压的原生 Refine 场，通过有序局窗消费 | `-FieldBindingPath`；完整数值身份与独立碰撞角色绑定，不能对已裁剪 PA 重求原问题 |
| COMSOL 标量场 | 已封存标量 V、valid mask 及有序局窗，通过原生 `field_array` 消费 | `-FieldBindingPath`；完整电压、几何、网格及装配身份必须相符，不可只改 Fast Adjust 代替更新外场 |

native 路径中 corridor 承担可调分析器场，global fallback 提供低优先级完整几何。
COMSOL 路径使用独立碰撞 PA；其电极标签、Workbench 场查询和事件 `ion_volts`
不代表实际 COMSOL 电势。外场、碰撞几何和 detector 命中必须分别验证。

原生静态 provider 请求通过 `numerical_contract_path` 引用实际数值合同；停止值唯一来自
`simion.numerical_profiles.native_static_field.refine.convergence_v`，父场与局域场各执行一次 Refine。
加载、封存投影及同电压复用同时核对该数值身份；改变停止配置不能继续静默复用旧默认 PA。
该`refine`对象可显式声明Boolean `skipped_point`，沿父场CLI和局域`pa:refine`贯通，
并以`refine_skipped_point`纳入场／响应身份；省略时保留安装版默认，显式策略不与省略策略混用。
finalize的`-ContractPath`可显式运输这一Boolean策略变化，在`native_refine_change`记录前后解析身份，
随后核对实际新场的全部层与所选执行合同一致。省略、true和false保持不同身份；
convergence、网格与其余物理／数值字段不在这项允许变化内，不能把旧场绑定到新策略。
依据为SIMION 2020安装手册`docs/simion.chm::/lua_simion.pas.html`、`refine --help`及
[官方高级Refine选项](https://simion.com/info/calculation_time.html)（2026-10-19查阅）；
该受支持选项是数值诊断控制，不代表已证明能消除NaN或达到场精度。
新Refine标量场发布binding前自动逐块核验全部节点的有限性和合法电压编码，
保存`results/pa_payload_validation.json`；原生日志完成或很小的Delta不能替代这项检查。
场描述文件按原字节冻结并核验原owner，不以JSON重新排版替代其封存身份。
复用场不重复扫描；组合路径沿用已有逐块检查，碰撞占据数组仍走独立格式边界。
当前接线与数值资格分别见 PROJECT，配置可执行不代表其精度已经验证。

历史算子祖先与当前实际消费PA分开验证：只有已完成、精确匹配公共退役收据且受原manifest绑定的历史标量／surface允许缺席。
读取器保留其原封存identity、几何、电压和完整算子来源；当前运行真正加载的PA仍逐项核验，不能用历史退役收据豁免。
历史binding原件及run-local冻结副本分别按各自实际owner的inputs／outputs封存记录校验bytes与SHA，随后要求完整JSON字典等价；
CRLF／LF等序列化差异须先通过各自字节身份，再比较完整JSON；不能冒用另一文件的record，也不能忽略身份。
该来源校验已完成真实退役后严格复验，算子及种子frozen_problem身份保持；后续运行manifest冻结所消费的来源投影。
IP完整五层普通场、已物化场及纯响应的历史证明可以递归经过混合owner的细场扩域／响应复用。
每个退役owner仍须有精确五组scalar／surface的十项删除身份与有效公共收据，保留的元数据逐项核验；
读取器按新细场owner定位扩域声明，不把其旧parent owner当作整个声明的owner。
这条路径不允许用已退役响应参与新的PA组合，也不适用于OA局部载荷退役。
这只维持非活动算子祖先的可追溯性；引用已退役PA的历史IOB须重新物化，不能据此宣称仍可直接重放。

探测器 GEM 使用 ID25 建立物质掩码；[build_component_pa.lua](../../../adapters/simion/resources/build_component_pa.lua)
在 `INITIALIZE=0` 时置零电势并保留电极标志，不把 ID25 当成 25 V。
该数值终止面不等同于已验证的物理探测器，原生终止与事件面须逐次核对。

### 局部数值域、碰撞与消费表示

以下是MR原生场提供者的请求合同，入口为
[run_native_static_field_provider.ps1](../../../../../src/msplatform/adapters/simion/resources/run_native_static_field_provider.ps1)；
该入口须用`-PythonExe <Python 3.11路径>`或`SIMULATION_PYTHON_EXE`显式消费调用者解释器。
未Approved调用只编译并核验请求，不创建run或PA；正式Approved运行必须消费父Store提供的`PackagePath`，
运行目录、保留策略、容量账和终态manifest均由该父作用域所有。accelerator_interface联合构场传递本次已解析解释器；
这不改变字段、商业授权或原生验收条件。
跨项目Finalize和飞行仍由[接口准备与绑定](../../../../../docs/INTEGRATION.md#oaip接口准备与绑定)负责。
原生场进程的墙钟观测阈值从冻结的`wall_clock_seconds_by_solver.simion`投影给公共观测器；
该阈值只产生告警，不改变Refine停止条件或中断健康进程。

provider科学动作保留源文件／run的share-read保护、GEM／Refine／crop、host lease和绑定核验；
收尾只写科学`summary.json`，不再调用`New-RunPackage`、旧容量session、retention／manifest writer或seal-only CLI。
父Store在writer停止和source guard释放后完成保留、终态发布及公共恢复；失败不得通过重入`-Approved`或另建父run修复。
`CompletedFieldProviderManifest`仍不是当前native provider的恢复参数。
本项目终态边界保留原始ErrorRecord，释放／guard／summary次错附在异常Data中。
正常或异常路径的host释放未确认为同token的`released`时，不清除租约引用，异常收尾再读取实际释放结果；
仍未确认时不写科学summary，由Store记录失败并保留恢复证据。
长期软件回归组合实际PowerShell终态边界与真实nested Store成功／失败／恢复夹具；
这不构成真实求场验收。

同一公共`run_native_static_field_provider.ps1`还接受ordinary IP细窗下游扩域请求：
在既有schema 1 provider request中声明
`reuse_source_levels=["parent","window_1","window_2","window_3"]`及
`ion_processor_local_domain_update={"solve_z_min_mm":-20,"active_z_min_mm":-10}`。
源必须是完整封存的ordinary IP候选；该模式禁止电压、响应库、几何、镜场或消费裁剪修改，
仅将IP细窗solve／active的z下界向下扩展，其余坐标、网格间距、优先级与停止条件保持原值。
新run只构建细场及同域IP碰撞PA，其余四层、普通碰撞及detector保持原owner和路径。
`local_domain_update`封存输入记录精确源binding与父manifest，加载器递归验证全部复用身份。
归一化binding的`manifest`仍是父PA owner，`descriptor_owner`则标识本次新细场／binding owner；
后续普通provider请求使用后者作为`source_field_manifest`。这是数值边界因果试验，
不授予连续捕获、接口一致性或匹配资格；新场须重新finalize准备baseline和IOB，再做受控验证。

扩域ordinary场所需的P1/P2纯响应可由同一provider仅重建fine：请求保留扩域ordinary的
`source_binding_path`、`source_field_manifest`和数值合同，声明`response_axis="p1"`或`"p2"`、
`reuse_response_basis_path="<原同轴完整response_basis.json>"`及上述四层`reuse_source_levels`。
该模式拒绝S1、候选电压、几何或额外域更改；先按旧bank自身来源严格验证，再核对复用四层的
几何、完整求解网格、父链、实际停止条件和全部纯激励电压。新fine以旧纯响应parent作Dirichlet边界，
其余四层保持旧owner；碰撞资产继承扩域ordinary场，不重建碰撞PA。新basis的source authority来自
扩域ordinary，`response_level_reuse`由新fine owner封存；最终仍须通过完整算子校验，且禁止直接Fly。

碰撞离散的局部修正沿同一`run_native_static_field_provider.ps1`声明`collision_overlay_update`：
指定`box_mm`、`pitch_mm`及金属／真空、盒内外的`priority_probes`，不与改压或几何请求混合。
原ordinary或materialized场先按原owner完整验证，新overlay独立封存源副本、完整分析器CSG、
网格、PA和fractional surface；只执行gem2pa，不Refine或Fast Adjust，不生成新的电场解。
补丁盒须在原碰撞域内，且不得与IP或检测器PA体积接触；禁止嵌套overlay或用单个疑似电极替代盒内全部实体。
新IOB须实际保存重载并核验第五实例的金属、真空和边界优先级；请求中期望值或纯测试不能代替原生验收。
方法依据为[官方多PA优先级说明](https://simion.com/info/multiple_pas.html)和
[GEM接口](https://simion.com/info/gem_geometry_file.html)，实际版本为SIMION 2020；这是基于官方接口的项目局部碰撞表示，
其适用范围由同源步长对照及修正后的真实飞行证据分别限定。

`build_native_corridor_iob.lua` 当前只接受原出生 OA–MR 的四角色
`global_fallback → native_corridor → accelerator → detector`。旧 measured-source、第五实例 overlay 及其
source runtime 已删除，不能通过历史请求创建新飞行。既有 IP 替换场、overlay 和碰撞记录仅作历史证据；
其网格表达和旧科学资格不转移到当前入口。

镜场可按冻结数值合同已有`stored_xmax_mm`派生显式`memory_consumer_crop`；源PA完整尺寸、
消费尺寸及完整插值halo均记录在本次收据。使用官方`pa:crop(...,false)`仅裁进程内的非Workbench镜场对象，
保留原active box、原点、实际pitch及fractional表面，不保存或Refine源PA；二次加载须复用裁后对象。
该消费范围不成为新的求解边界。指定`-TrajectoryEquivalenceReferenceRunPath`时，冻结已验证参考运行的首批记录，
在终态前比较同ID的全部事件和轨迹观测；这是消费表示验证，不代表Prism物理匹配。
依据为[官方PA API兼容记录](https://simion.com/info/lua_simion.pas.html)的8.1.1.22起crop表面信息保留／persist参数，
及本项目已实测的`crop_native_static_field.lua`路径（SIMION 2020，2026-10-16查阅）；不采用较新版本专有能力。

普通PA长度依据SIMION 2020安装包官方`lib/python/SIMION/PA.py`的load/save实现核对（Pulsar Physics，
2026-10-16查阅）：单位网格mode −1使用32字节头，非单位网格mode −2另存三个double间距，头长56字节。
场编译器据此预测节点载荷长度，保留严格长度核验；不因检测器单位网格而放宽格式检查。

### COMSOL 标量、响应组合与固定点物化

普通冻结标量消费、响应组合和固定点物化分别核验，当前证据与资格见
[电场表示与数值资格](PROJECT.md#电场表示与数值资格)；旧mesh3试验不能替代会聚mesh1/mesh2资格。
以下模块及runner接线随项目源码统一纳管；实际运行还须具备显式冻结的本机场资产。
复用命令前按冻结候选确认资产、模块和实际参数，不从源码可用推定物理资格。
`msplatform.backends.comsol.static_field_binding` reads sealed fields; its sampling
compiler selects `scalar_field_adapter.lua` from the installed SIMION backend.
The adapter queries only within verified support.
局窗按有序列表、包含边界、首个匹配窗口接管；必须保留梯度支撑 halo。
窗内未知值不回退基场、不补零；覆盖越界、未知 mask 或非有限值是数值失败。

普通`-FieldBindingPath`消费以冻结场的完整电压为权威；省略`-Stripe1VoltageV/-Stripe2VoltageV`时，
当前工作区入口先取该场的S值，再检查接地线性Stripe条件，不提前采用旧Stripe种子的偏压。
显式S参数须成对提供且与场权威相符；这一缺省行为不放开改压，也不修改其他电压、源或观察定义。

| 能力 | 与普通固定场消费的区别／资格 |
|---|---|
| 冻结标量场消费 | 读取既有V/mask及局窗，使用原trial真实飞行；成功终态不代表轨迹闭合 |
| 变压provider与响应组合 | 分别生产新电压场、或组合已验证增量；须有对应几何、离散和实际电压范围的独立证据 |
| 固定点物化 | 将选定组合表示保存为新标量PA；计划生成不等于物化已执行，物化成功也不授FEM／性能资格 |

电极仿射组合在既有binding内声明基场、单因素增量及目标电压；
系数由实际电压差派生，逐项保持网格、mask、sheet、窗口和固定物理身份。
场线性不代表轨迹线性；新电压必须通过同一完整飞行入口检验。
固定点物化复用公共 standalone composer，输出新标量 PA，保留原 mask 和所有局窗。
两种组合表示均明确标为探索性；实际对照、速度、内存及资格见
[电场表示与数值资格](PROJECT.md#电场表示与数值资格)，不由文件存在推定。

历史已准备联合包的准备收据继续绑定原准备合同、执行合同及实际记录身份，供封存分析和等价性复核。
旧 `-ContractPath` 不再提供新飞行准备或数值变更入口；不得通过改写历史合同恢复出口重释放。
新运行只接受公共 SimulationRecipe 当前合同，科学输入和数值设置由该链显式冻结。

以下命令只验证／解析 binding，或生成物化计划；不会运行 COMSOL、SIMION 或写 PA。
物化计划必须由受管运行执行和封存，再消费其 manifest；不得覆盖输入 PA。

```powershell
.\.venv\Scripts\python.exe -m msplatform.backends.comsol.static_field_binding --binding '<binding.json>'
.\.venv\Scripts\python.exe -m msplatform.backends.comsol.static_field_binding `
  --binding '<response-binding.json>' --composition-plan '<run>/inputs/composition-plan.json' `
  --composition-output-directory '<run>/simion'
```

同模块支持配对查询请求：`--compare-binding`、`--samples`、`--sampling-request`、
`--comparison-output` 必须成组提供，不能与物化计划混用；它只生成请求，不提供实际场对照。
GUI 对等不能由 `efield_adjust` 回调推定，最终交付仍须满足实际所用表示的独立验收。

## 构建与独立验收

`run_native_analyzer_coarse_raw.ps1`要求独立显式`StoreRoot`，由`pa_family_cache`的
`run-coarse-raw`操作进入现有`standalone_native_store`／`run_managed_stage`。PowerShell科学action保留原GEM、
原生重开验证、独立global-fallback成员和公共短PA复制；新缓存由Store schema 3资产持有精确成员清单及
原生重开证据，消费副本在Store claim内物化。发布中断沿`ArtifactStore.recover_publications`恢复，GC只由Store执行。
本入口不再创建旧run package、容量会话或第二缓存账本。corridor qualification与response-bank使用同一Store owner和
可恢复schema 3资产；构建期payload、scratch、receipt及member-recovery证据留在publishing资产内，不由另一GC管理。

[run_native_corridor_response_bank.ps1](../../../../../src/msplatform/adapters/simion/resources/run_native_corridor_response_bank.ps1)组织 native bank
生成，调用Store-native PA advance完成Refine、inventory、封存和发布。
底层 transaction 编排见 [run_native_corridor_qualification.ps1](../../../../../src/msplatform/adapters/simion/resources/run_native_corridor_qualification.ps1)。
[native_corridor_identity.py](../../../backends/simion/native_corridor_identity.py)定义项目 family 身份；
物理到局部 ID 映射和响应数量来自冻结 plan，不在本文固定某次 bank 的数量。

响应成员遵守原生 Fast Adjust 的 `10000 V` 参考归一化，不能把 1 V 文件当原生 `.paN`。
发布前在精确私有 family 上验证非零电压表及关闭／重开，最终 inventory 绑定持久字节和验证证据。
公共Store advance是payload、scratch、发布和恢复的唯一owner；
项目不维护第二份PA生命周期。缓存命中不得再做GEM、Refine或大PA复制。

原生响应固定点物化使用安装SIMION backend的
[`standalone_pa_composition.py`](../../../../../src/msplatform/adapters/simion/standalone_pa_composition.py)。
它按有界float64块组合普通`.pa`，保留电极标志，要求网格及fractional伴随数据一致；
不Refine、不读取原生family、不修改输入。新PA及sidecar关闭前各执行一次`flush()`和`os.fsync()`；
刷新失败由owner保留私有残留并失败收尾，不返回成功或重试。
[Python 3.11官方说明](https://docs.python.org/3.11/library/os.html#os.fsync)要求先刷新Python流，
Windows使用`_commit`（查阅2026-10-13）；这不保证硬件缓存持久化或场精度，发布仍由公共manifest负责。

[build_native_corridor_iob.lua](../../../../../src/msplatform/adapters/simion/resources/build_native_corridor_iob.lua)仅装配已封存四角色，
检查位姿、网格、对称性及真实重叠优先级。先保存 IOB，再做 Fast Adjust，
避免 Workbench 保存尝试回写脏 PA；日志中的保存错误即使进程 exit0 也判失败。
原生电压更新一次提交完整通道表，不逐区合成或保存 published PA。

`-RetainGuiWorkbench` 在共享 native runtime checkpoint 语境下保留
`simion/gui_workbench/` 的 IOB、Fly2、Lua 和小型收据，飞行后绑定稳定只读 PA。
没有要求的共享 checkpoint 时不得为 GUI 重建整套 family；实际模式限制以入口校验为准。
GUI 重载通过只证明装配可检查，不能代替场精度、飞行或性能资格。
当前 builder 只消费本次原始出生 FLY2 和四角色场；旧 measured-source 的输入改道已删除。批次合并收据继续
绑定实际 FLY2、逐批收据、日志及原 ID 覆盖，合法恢复不改写冻结输入。历史 measured-source 文件只供精确
只读分析，不得成为新 source 或启动旧生产链。

单中心步长对照使用 `msplatform mr-timestep-convergence --request <JSON> --artifact-root <Store> --host-context <JSON> --run-id <ID>`。
请求显式列出三份 `run_manifests`；要求三份 success
run 的几何、PA、电压、源、程序、脉冲和自然回程身份相同，仅最大 trajectory step 不同。
分析报告目标 K、回程转折及 detector 的相空间差，不自行设置通过阈值。
新产品状态为 `recorded_diagnostic`，不授予工作点或性能资格；原冻结记录的状态与字节保持。结果、失败和源码冻结使用同一个 Store 运行。
静态入口 [mr_verify.ps1](../../../../../tools/repository/mr_verify.ps1) 不启动商业软件；真实 SIMION、
GUI 重载及正式资格属于不同验证层，不能互相替代。

## 源与运行入口

所有入口消费本次冻结合同、源及 PA／field 身份；参数全集见各脚本 `param`。
下面标为飞行、建场或调焦的入口会运行商业软件；分析、源发布及计划生成不运行 SIMION。

| 任务 | 入口 | 必需输入与输出范围 |
|---|---|---|
| OA 组件验收 | [OA提供者入口](../../../workflows/oa_focus_component.py) | 显式使用本项目现有request／release；provider receipt不授予整机资格 |
| N=1 或 N>1 OA→MR完整飞行 | `msplatform.workflows.oa_mr.store_workflow` | 显式科学请求、ExecutionContext、ArtifactStore；冻结装配plan、几何、镜、Stripe、OA receipt、P1/P2电压及一种场消费输入；资格见集成状态 |
| 束团源发布 | `run_publish_bunch_source.ps1`（Candidate Store 作用域内的科学 action） | `-SourceDefinitionPath`、`-GeometryContractPath`、`-AcceleratorProviderReceiptPath`；原 CSV/Fly2/receipt 由嵌套 Store stage 发布 |
| P/S 四列单步审计 | `run_downstream_fixed_grid_workpoint.ps1`（Workpoint Store 作用域内的科学 action） | baseline 与四个独立单轴扰动 manifest，输出有界电压提议；原 GATE lease 与来源 guard 保留 |
| P/S 自动重闭合 | `run_downstream_workpoint_iteration.ps1`（condition/candidate Store 作用域内的科学 action） | 唯一初始工作点、seed 或 continuation；子飞行经显式 JSON 请求在同一父 Store 内执行，控制器记录与 checkpoint 保留 |
| native 束团筛选 | [run_native_corridor_bunch_screening.ps1](../../../workflows/resources/run_native_corridor_bunch_screening.ps1) | 同一 checkpoint、冻结静态 cohort；受控小样本不提供正式峰宽 |
| native Candidate／TE1 链 | `run_native_candidate_chain.ps1`（仅由 `mr_native_condition` 在当前 Store 作用域调用） | 已接受中心工作点、common 源及相同前缀的 baseline/调焦比较；不再创建独立 package/capacity owner |
| K/y campaign | [`mr_native_condition.py campaign`](../../../workflows/mr_native_condition.py) | [工况表](../config/native_candidate_campaign_k_y_scan.json)；发布统一 comparison |
| 源 z／能量／末段时序分析 | Candidate action 内的 `Invoke-Diagnostic` | 完整 success flight；标准绑定输出直接复用，历史缺件在同一 Candidate Store stage 内只读分析，无新飞行或第二 run owner |
| 固定关断时钟冻结 | [`mr_study_store --study freeze_bunch_pulse_schedule`](../../../workflows/mr_study_store.py) | 同源完整静态 pilot，发布 schedule；不证明脉冲已真实执行 |

P/S 单步审计的五个 manifest 参数为 `-BaselineManifest`、`-Stripe1PerturbationManifest`、
`-Stripe2PerturbationManifest`、`-Prism1PerturbationManifest`、`-Prism2PerturbationManifest`。
单轴场与轨迹须按该入口合同保持共同冻结问题；边界、尺度、信赖步及停机规则由
`downstream_fixed_grid_workpoint_profile` 派生，不从命令行另设一套数值。
提议不是通过资格，必须真实飞行检验。

自动迭代的 `-InitialWorkpointManifest`、`-SeedTrialManifest`、`-ContinuationRunManifest`
三选一。native 模式使用 bank/bundle；COMSOL 模式使用 `-FieldProviderRequestPath` 和冻结
`-CenterSourceReceiptPath`，不得混入 native family/checkpoint 或 OA pulse。
同目标已完成场可通过 `-CompletedFieldProviderManifest` 显式复用；
`-ResponseFieldBindingPath` 声明探索性 S 响应，不能据此外推其他未声明电压。
静态 seed 分阶段提取 P 前闭合、同锚 S 响应及完整返回；阶段通过不等于整机通过，
下游缺事件不补零，不把旧轨迹 Jacobian 当新锚点已验证导数。

native Candidate 链的受控焦点对及回退区间只供导数，不混入正式体积源峰宽。
实际 cohort、收集门槛和有限回退规则来自冻结合同；达到退出条件即停止该工况。
同一母队列前缀比较收集率、TOF 和 FWHM，不删损失、不去趋势、不凭单次最佳结果晋升。
活动任务的样本、TE1 范围及源参数见
[OA真实源与束团证据](PROJECT.md#oa真实源与束团证据)，不从历史配置推定。

解析电压链使用 [`msplatform.workflows.mr_study_store`](../../../workflows/mr_study_store.py)的
`--study target_operating_point_chain`，从同一合同串接镜 exact-K 与双 Stripe 反演。单独的
`mirror_exact_k_operating_point` 和 `dual_stripe_operating_seed` 也由该入口执行。
镜族用 `msplatform mr-mirror-family --request <request.json> --artifact-root <Store根> --host-context <host.json> --run-id <ID>`。
镜族请求 JSON 的 `contract` 必须显式指向所选物理合同。剩余链的请求 JSON 只含 `run_id`、科学 `arguments`
及可选 `committed_new_bytes`；Store 根、
workspace、Python和PowerShell是独立执行参数，不再从`ArtifactRoot`推导旧run位置。恢复使用公共
`msplatform recover-store-stage`，指定 Store、项目 `multi_reflection_tof`、精确 mode 和 stage asset ID
或父 Store run ID；stage 恢复还须提供 host context。恢复只完成已归属的终态或发布，不重放科学计算：

```powershell
python -m msplatform.workflows.mr_study_store run `
  --study target_operating_point_chain --request <request.json> `
  --store-root <ArtifactStore根> --workspace <工作区> `
  --python-exe <Python 3.11> --powershell-exe <pwsh>
```

P1/P2 分段射击由 `mr_native_condition` 在同一 condition Store 父作用域内
依次调用 `two_prism_segmented_coverage_action.ps1` 和 `two_prism_segmented_continuation_action.ps1`；两者只是科学 action，
不再接受独立运行或创建第二容量 owner。父 action 在 safe-exit 后冻结交接，两个子 stage 的 manifest 直接交给恢复段；
continuation 只追踪冻结的单一事件签名，理论覆盖点不能直接称为真实三维工作点。

### 控制器职责与普通S恢复策略

[downstream_workpoint.py](../../../../../src/msplatform/workflows/mr_design/downstream_workpoint.py)拥有物理残差、模型和有界提议；
[workpoint_controller_state.py](../workpoint_controller_state.py)统一计算电压档位、候选接受／回退、
档位复位及局部模型恢复状态转移。PowerShell负责身份验证、实际执行、冻结输入与检查点发布，不复制这些决策公式。
`Complete-StagedTrial`及其决策／provider核验helper显式接收Context；合同、目标、proposal、handoff、
run与artifact路径取自本次上下文，handoff复制后重绑冻结副本，不从同名脚本全局变量补取。

普通S局部模型恢复使用[local_model_recovery_policy.json](../config/local_model_recovery_policy.json)，
默认3轮、12探针预算；可由`-LocalModelRecoveryPolicyPath`显式选择经校验的策略，并冻结到本次run inputs。
步长与coarse／medium／fine的缩减比例仍由科学合同的`jacobian_relative_step_tiers`派生，
探针、预算和已接受锚点按检查点延续。该策略只服务当前Legacy P/S工作流，不恢复已退役的实测出口Prepared分支。
恢复版本与显式导入规则见[恢复与资源](#恢复与资源)。

### 历史实测源分析与 finalization

旧 `measured_population`／`centroid_probe` 出口重释放、Prepared acquisition 和 Prepared P/S 分阶段执行入口已退役，
包括旧 `PreparedJointWorkbenchRunPath`、响应／目标／重锚及整批续跑参数。新飞行只通过公共 `msplatform run`
和 `workflows.tracing` 消费显式原出生 Recipe；不得将旧实测出口状态重建为新源。

`msplatform.analysis.recorded_joint_trial` 仅保留纯轨迹表示比较；有明确封存输入的等价性参考冻结和 `analyze-probe`
历史分析归 `msplatform.workflows.mr_design.recorded_joint_trial`，由该 workflow 组合 manifest、COMSOL/SIMION backend
和 MR prism 合同。后验科学合同变更归 `workflows.mr_design.execution_contract`，实测出口／参考 MR 能量组合归
`workflows.mr_design.accelerator_interface`；旧 analysis 合同与能量模块无转发副本。
这些操作不创建新的原生飞行owner，不授予旧场或轨迹新的资格。当前 `publish_joint_analysis` 从封存记录建立 Store 分析run，
保护原 run 和显式上游、冻结合同，不复制PA、不重飞、不改写原run；公共执行／Store 恢复只重放既有收尾，
不重做准备、分析或Fly，也不接受新科学或原生输入。旧 `prepared_joint_execute.ps1` 已删除。

历史目标作者、工作点数学和原始科学记录继续按原身份只读使用。若后续迁移仍有科学价值的分析，
必须由明确owner接到当前记录合同；不得借此恢复旧飞行CLI。历史成功、失败、中断及已有运行证据均保持原终态。

### 源身份与诊断源

源表、Fly2、合同粒子数、预期 ID 及 SHA 在输入 manifest 中绑定；
母粒子数不能从已记录终态反推。改变释放分布只改变源／飞行身份，不重建 PA family。
正式体积源不夹受控参考粒子；Gaussian 的能量标准差、非正动能处理及共同母序列
由源合同和既有 publisher 定义，不在本文复制本次源数值。

| manifest source key | 诊断范围 |
|---|---|
| `mirror_internal_diagnostic_center_fly2`／`mirror_internal_diagnostic_bunch_fly2` | 分析器内释放，绕过 OA/P1/P2，只隔离镜／Stripe |
| `accelerator_focus_center_fly2`／`accelerator_focus_bunch_fly2` | 第一区由静止释放，检查加速器第一时间焦点，不能代替脉冲源 |
| `first_prism_entry_center_fly2` | 两区焦面处释放，只供首棱镜三维射击 |
| `full_mrtof_center_fly2` | 按审计工作点生成的完整源到 detector 链，N=1 与 N>1 使用同一事件定义 |

不同具名源不能合并统计。整机源位置须按 MR 装配与 OA provider release 合同派生；
位置、物种、速度、ID 和共同出生时刻原样继承。旧 schema 只能解释旧证据，不能补造新资格。


IP实测源保持逐ID六维状态和仪器绝对时钟。分析由`measured_component_analysis.analyze_measured_component`
按原始ID和全部母群闭合，不能再套OA批次offset恢复ID；z=0观察面不自动成为接地端口或时间焦点。
需要检测峰宽与时间等效分辨率时，在原`peak_analysis`中保持公共KDE的方法、settings和定义，
声明`time_basis="instrument_arrival_minus_common_extraction_pulse_us"`及`common_time_reference`：
它包含源的`clock_epoch_id`、原生`native_timing.json`的标准文件记录`timing`和`field="pulse_start_us"`。
准备与实飞入口校验该记录的字节、SHA、epoch及脉冲先于全部交接时刻；所有检测命中减去同一个脉冲时刻，
不逐离子减交接时刻，也不把捕获／冷却等待计入TOF分子。默认诊断在`results/diagnostics/population/`
输出 `detector_peak_samples.parquet`、可计算时的 `detector_peak_spectrum.parquet`、英文 PNG／SVG 和 metadata。需要 CSV 时使用 `msplatform results export-csv --kind mr-detector-peak`，以 `detector_peak.metadata.json` 为输入，选择 `samples` 或 `spectrum`。
R仅表示检测幸存子群的时间等效值，和母群／交接群透过率同时报告；少于三命中或零方差时明确不可计算。

官方接口依据（Pulsar Physics，SIMION在线说明／2020附带Lua，2026-10-16查阅）：
[Time](https://simion.com/info/time.html)定义TOB、绝对TOF及粒子年龄；
[User Programming Tricks](https://simion.com/docs/advanced_class/11-user_programming_tricks.pdf)的保留变量表限制TOF写入阶段。
本实现以FLY2保留逐离子TOB，在initialize只设置支持的初态／TOB，不写TOF；普通Lua回调测试不替代SIMION真实载入验收。
Workbench实际API沿现有装配入口复用，实际新包的重载证据按具名run收据查询。
实测源helper只接受显式ordinal并返回初态，保留变量的读写在Workbench的`segment.initialize`中执行；
普通`loadfile`模块不能假设继承Workbench环境。官方[Lua Variables](https://simion.com/info/lua_scope.html)说明环境隔离，
[变更记录](https://simion.com/info/changes.html)的8.0.4手册L-31条及本机SIMION 2020
`examples/collision_hs1/README.html`、`test2.lua`区分`simion.import`与普通加载（2026-10-16查阅）。
这里采用显式参数的纯数据模块，不让普通模块直接读写`ion_*`；在线页的较新标题不扩展为新版功能资格。

## 恢复与资源

当前跨项目完整束团执行和受支持整批恢复的入口／资格见[统一集成状态](../../../../../docs/INTEGRATION.md)。
已退役 prepared-joint 出口重释放不再接受整批续跑；其旧run只允许上述只读分析或 finalization。
receipt、状态表和Fly2必须是同一成功源run的唯一输出。
公共调度器选择资源和 batch，项目不设独立并发门槛；详见
[公共调度与恢复](../../../../../docs/SIMION_BACKEND.md#调度与恢复)。

任何已启动且健康的本项目 SIMION worker 在父阶段失败或观察预算告警后继续自然完成；父流程停止启动新worker，等待已启动worker的原生终态并保留其日志。只有入口明示的硬超时或公共调度器确认的持续物理内存危险才可停止受管进程。

每批是连续全局 ID 区间，SIMION 内局部编号 `1..n`；合并仅用计划的
`simion_particle_id_offset` 还原，拒绝缺失／重叠，保留全部非完成日志，
只生成一个全局 Fly-completion。各批共用冻结场及 IOB，不逐批构建或 Refine。
`-BunchParticleIdMin/-BunchParticleIdMax` 只选冻结源连续区间，结果属于源选择诊断。

启动前先发布checkpoint；只有实际执行initial-observation观察、可能重分批后才更新飞行前checkpoint，
已有资源profile且计划未变时不重复读写配置或写验。自然完成批次和最终发布仍完整验证；尚无端到端提速测量。
每个自然完成 batch 发布 manifest-bound checkpoint。新 run 使用
`-BatchContinuationRunPath` 导入连续完整批次前缀；未完成批次整批重放，
不更改原 run 身份、物理输入或调度规则。screening 的 pilot/cohort 分别传其恢复入口。
父 P/S workflow 恢复使用新 `RunId`。只有首个成功 child 时，可单独传
`-ResumeSuccessfulChildManifest`；后续轮须与 `-ResumeParentCheckpoint` 配对，
指定连续链末端；每个已完成的恢复 child 都必须在父 manifest 绑定的 `iteration_lineage.json` 中显式给出 manifest 和身份，缺项不按 run ID 或旧 runs 根补建。bootstrap 恢复使用父 checkpoint，不接受任意 child 覆盖。
恢复沿原状态机核对冻结输入、电压、观察和已完成 child，不扫描目录猜测可用结果，
不重飞已确认完成的步骤；精确参数组合由入口失败关闭。

普通S恢复的日常状态只接受`recovery_policy_version=8`。旧v5／v6／v7仅在显式
`-ResumeParentCheckpoint`路径导入：先将原文件冻结到新run的`inputs/imported_recovery_checkpoint.json`，
再核对同一anchor／trigger并按当前谱系纠正证据，随后规范化为v8；原run及原探针记录保持不变。
v1–4和未知版本明确拒绝，不在日常prepare中猜测升级。新run同时冻结控制器源码与恢复策略；
改变策略不能静默重解释已有恢复状态。已退役 prepared P/S stage检查点只作历史证据，不能导入当前v8 bootstrap或启动新飞行。

native bank 的 `-TransactionCacheKey` 只恢复／复用指定事务；已发布 family 只读。
`-RecoverMembers` 指定失败成员；`-RecoverRetainedInventoryMembers` 和
`-CorrectPublishedInventoryMember` 仅处理有原 journal 证明的 inventory 问题，
不得借此重写物理输入、重建发布成员或伪称新求解验证。
公共 owner 负责单写者、库存、封存及退休；身份不符保留证据并停止，不静默重建。
运行中断保留受管 checkpoint，恢复复用仍有效的 payload 身份和 Store 父作用域的进程／来源保护。
`native_corridor_runtime_support.ps1` 不再写旧容量台账或续租；continuation 的逐文件只读 guard 由外层
`oa_mr.store_workflow` 持续持有，私有 family 的 checkpoint manifest、只读成员和原 lease 身份检查保持。
Staged compose 的 provider reference 显式保存原 parent manifest 路径及带字节数／SHA-256 的 config record，恢复不推导旧 component runs 根。下游消费者只读核验既有 `solver_review_retirement_receipt.json`；它不再调用已删除的
`invoke_solver_review_retirement.ps1`、apply 新退休、轮换容量租约或执行 `finalize-ready`。尚未退休的 PA 继续
由原 owner 保留，直至对应 Store owner 接管其回收；缺件、篡改和只读验证失败仍停止下游消费。
Workpoint 主入口不再创建 `New-RunPackage`、容量租约或终态 writer；工作点与 OA–MR 子 stage 共用 condition
Store 父作用域，运行中的 checkpoint manifest 继续绑定恢复证据，成功封存 manifest 的科学状态仍可为
`summary.status=checkpoint`。显式输入、动态 field/flight 来源由终端消费锁和只读 OS guard 保护至 writer／host 释放。

长 PA 输入复用[公共短路径支持](../../../../../src/msplatform/adapters/simion/resources/short_pa_path_support.ps1)；
先查[已关闭的长路径结论](../../../../../docs/tools/SIMION_REFERENCE.md#长pa输入路径)，
不要另建项目私有实现。只读、Junction、硬链接或复制本身不保证 native family 写隔离。
published PA 不是 runtime 写目标；私有 family、standalone PA 的具体装配与封存由公共机制负责。
不反复复制／哈希已由受管只读机制保护的重型资产；容量、保留和清理由其唯一 owner 处理。

## 事件与分析

[mrtof_candidate.lua](../../../../../src/msplatform/adapters/simion/resources/mrtof_candidate.lua)及[mirror_cycle_counter.lua](../../../../../src/msplatform/adapters/simion/resources/mirror_cycle_counter.lua)
以 P2 后正镜转折定义快相位原点，后续每次真实镜转折增加半周期。
目标 K 与返回镜侧来自 `target_drift_period_ratio/fast_path_symmetry`，不在代码中固定数值。
中央 `z=0` 或提前 `y=0` 穿越仅作诊断；目标镜转折才产生严格相位返回。
返回应经 P2、必要的正镜转折后沿 `v_z<0` 命中 detector；只有解析镜区可以令 `v_z` 反号。

碰撞、程序拓扑拒绝、未知场支撑失败和未到达须分别报告，不能按终态坐标猜测部件。
实测源诊断以完整母群连接原交接状态、方向能量、首缺观察面及几何接触候选，输出`loss_acceptance.csv`；
无交接态或未到达观察面保留缺失，不补造轨迹。提前碰到detector仍不等于完整返回。
`mirror_domain_samples.csv`和`mirror_x_boundary_crossings.csv`保留细镜窗口内外状态及有符号跨界；
跨界本身不证明电场跳变，质心容差不作为整束接受度门槛。轮廓投影不冒充真实布尔截面。
缺 target-K 或完整返回的观察不得补造有效 Jacobian；完整通过与阶段观察分开保留。
`sim_segment_global=1` 用于捕获 PA 外终态，仍须逐粒子核对唯一结束和日志完整性。
[run_iob_flight.lua](../../../../../src/msplatform/adapters/simion/resources/run_iob_flight.lua)要求同名 Program/Fly2/operating-point/voltage-map/
mirror-cycle-counter 伴随文件，实际源必须匹配冻结字节；zero-exit 错误日志仍判失败。

同一进程先构建／重载IOB再Fly时，launcher按`simion.pas[1..#simion.pas]`的完整`path`
复用已加载的普通碰撞PA：零匹配才open，一个匹配复用，多匹配在Fly前拒绝；不只比较basename。
新载入与复用都只在内存设置`refinable=false`并保留`--remove-pas=0`，不保存、关闭或重新求场。
依据为[官方PA接口](https://simion.com/info/lua_simion.pas.html)及本机SIMION 2020 Help的
`pa.filename`／`pa.path`定义：前者仅为basename，后者为完整路径（8.1.1.18加入）；Help示例打印
`c:/temp/test.pa test.pa`。`examples/field_array/solidworks_to_pa.lua`说明`refinable=false`
（2026-10-16查阅）。launcher记录库存的实际`filename`、`path`及匹配结果，供真实运行核对；
冷启动及旧`.pa0`路径保持原行为。

检查已准备的工作台时，沿同一 launcher 使用 `load-workbench`，先复用上述碰撞预载，
再调用 `wb:load` 和 `wb:load_particles`。它只打开实例、Program 和指定粒子，不 Fly、
Refine、Fast Adjust 或保存 PA；装载后还核对碰撞 PA 仍是原来唯一的 RAM 对象且不可 Refine。
不要直接打开引用可 Refine 碰撞 PA 的 IOB，否则会绕过这项预载。先取得公共资源准入，
再使用 SIMION 2020／8.2 支持的交互 Lua 形式；以下路径必须指向已准备的工作台及其冻结来源：

```powershell
& '<SIMION-2020>/simion.exe' lua -i '<runtime>/run_iob_flight.lua' `
  '<workbench>/joint.iob' '<workbench>/joint.fly2' load-workbench
```

第三参数省略时仍执行同一 Fly 操作，粒子路径仍由第二参数或同名 Fly2 确定。
`lua -i` 是官方交互 GUI 形式，不能仅从省略 `--nogui` 推断脚本返回后的驻留行为。
官方依据（2026-10-27核对；在线标题较新，所用API均已在本机8.2.0.11支持）：
[8.1.2.8变更记录](https://simion.com/info/changes.html)明确交互形式，
[Workbench API](https://simion.com/info/lua_simion.wb.html)列出装载和8.2的粒子装载，
[CLI说明](https://simion.com/info/command_line_interface.html#fly-remove-pas-d)定义RAM保留选项。
该装载接口只保证同一运行设置；普通 PA 场查询仍不代表 `efield_adjust` 回调场，
不因此改变原生结果、数值精度或正式资格。手动 Fly 会写输出，仅为此准备独立可写的工作台
控制／日志目录并核对永久PA绑定；未变大PA继续只读复用，不因GUI装载而复制或重新求场。

```powershell
msplatform mr-recorded-event-report `
  --log '<run>/stdout.log' --output '<output>/event_analysis.json' `
  --recorded-input-manifest '<run>/simion/prototype_input_manifest.json' `
  --recorded-source-key mirror_internal_diagnostic_bunch_fly2
```

命令读取已记录的 SIMION 日志与来源清单。示例中的键是镜内诊断记录的原始成员，
其他记录须提供该清单实际保存的成员。报告写入显式输出文件。
目标 K 只从冻结 derived 合同读取。源身份变化、无唯一完成记录、计数不符、
缺失／重复／未知 ID 或截断事件均拒绝 PASS；完整性失败时性能字段为 null，CLI 返回 FAIL/1。
完整性通过返回 PASS/0 只代表该层检查，不自动授予分辨率资格。

镜像非重合支路诊断只对精确返回且内部 fast-turn 数为 `2K-1` 的事件首尾配对；
报告 y、`z_return+z_outbound` 及速度反向残差，未收敛前不臆定物理容差。
源 z／能量／末段时序分析的出口统计包含全部冻结粒子，下游配对只使用真实完整事件，
损失继续进入终态统计。斜率、相关和增量贡献是描述性诊断，不等于因果归因。
FWHM、分辨率和统计资格使用[统一验证口径](../../../../../docs/OPERATIONS.md#通用验证口径)。

### 积分与脉冲边界

逐步记录实现随项目源码纳管，资格与验证边界见PROJECT；完整逐步轨迹默认关闭。
需要时由同一`-ContractPath`的`simion.trajectory_recording`显式声明
`schema_version=1`、`mode=every_step`或`fixed_interval`、`retention_class=solver_review`、非空`reason`及正整数
`output_budget_bytes`；预算必须覆盖原始日志与CSV，不能沿用普通compact的轻证据承诺。
`fixed_interval`还须声明有限正数`interval_us`，选择每个绝对时钟桶跨界后的首个实际回调，
出生与终态必录；它不强制积分落点、不改变步长或关键事件，不声称记录精确等距。
该项目观测实现使用SIMION官方[轨迹回调](https://simion.com/info/trajectory_programming.html)
（8.1补充文档，2026-10-16查阅，SIMION 2020实测）：`initialize`记录出生，`other_actions`
逐积分步读取状态，`terminate`记录终态；不修改步长、场或粒子状态。
输出`results/trajectory_samples.csv`与收据，按实际回调顺序保留全局ID、仪器时间、三维位置和速度。
原生terminal若时钟回退且六维状态与末记录完全相同，保留原始次序及回退量；every_step仍要求精确前一回调时刻，
fixed_interval只接受回到相邻保留观测之间，稀疏记录不能证明该回退只有一个积分步。
不改写时钟或排序。旧完整性实测为N1，多离子交付还须核对全部预期ID集合。
开启模式通过公共owner封存dense载荷，封存成功后才报告入口PASS；封存失败单独报告并保留科学manifest。

积分设置由 `trajectory_profiles` 派生；`-TrajectoryProfileId` 选择具名 profile，
`-TrajectoryStepScale` 或 screening 的 `-TrajectoryStepScaleOverride`
以有限正比例调整最大步长，不改变源、场或调度；实际步长为冻结profile的base乘scale。
较大步长需有对应路径的敏感性证据，不因参数可接受就取得精度资格；当前默认及已测范围见PROJECT。
底层 `static`、仅 N=1 的 `initial_exit_triggered_single_center`、
`fixed_global_time` 三种模式互斥；静态场消费不能接受 OA pulse。

固定时钟通过 `-AcceleratorPulseSchedulePath` 读取身份收据；
`tstep_adjust` 落到计划边界，记录计划与实际时刻，电极实体和碰撞保留。
schedule 冻结要求全部粒子唯一负 z 安全出口，按 `max(exit)+guard` 派生；
`guard_us` 显式给定且覆盖 pilot 的最大步长，绑定 source cohort 和 solver problem。
源发布和 schedule 生成不证明真实脉冲已执行，也不授予整机性能资格。

## 历史与来源

旧局域五区／八实例、旧拓扑、逐轮 Jacobian、native 缓存修复和旧束团结果均为只读历史，
不能恢复为活动入口。完整整理前原文见
[场响应工程里程碑归档](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261008__field-response-engineering-milestone.md)；
其他历史入口由[项目导航](../README.md#历史补充索引)集中索引。
旧历史中的`simion/README.md`为当时活动说明路径；当前说明统一迁到本页，
`加速器选择与接口准备`和`事件与分析`锚点保留。冻结历史正文与运行输入不改写。
官方 API 与已验证公共边界见[SIMION 参考](../../../../../docs/tools/SIMION_REFERENCE.md)；
本次结果只从实际冻结 manifest 和原始日志读取。
