# COMSOL 测试与证据

本页用于选择共享测试和查找保留的证据。测试设计、实际运行和仪器验收是三回事。模型构建和运行设置见 [COMSOL 公共实现](COMSOL_BACKEND.md)。

## 测试分组

|主题|测试入口|证明范围|
|---|---|---|
|共享连接冒烟|`test_livelink_connection.m`|确认统一入口连接真实COMSOL服务器并读取版本/模型标签；不创建模型、不运行求解器|
|多极杆几何与静电场|`test_multipole_geometry.m`、`test_multipole_es.m`|偶数多极杆几何、交替电位和近轴场|
|四极稳定性|`test_quadrupole_stability.m`、`test_multipole_stability.m`|特定理想条件下的稳定/不稳定工作点|
|Einzel透镜|`test_einzel_lens.m`、`test_einzel_cpt.m`|静电透镜最小几何、场与轨迹验证|
|线性离子阱|`test_lit_geometry_es.m`、`test_lit_cpt.m`|RF径向与DC轴向约束的最小组合|
|磁场与线圈|`test_magnetic_coil.m`、`test_cpt_magnetic_force.m`|Numeric Coil和CPT磁力最小链路|
|磁扇形场与ICR|`test_magnetic_sector.m`、`test_icr_cell.m`|回旋半径标度和组合捕集最小模型|
|碰撞|`test_collision_cell.m`、`test_resonant_charge_exchange.m`|碰撞父/子特征及可观察碰撞效应|
|空间电荷|`test_space_charge.m`|粒子间库仑作用的开启/关闭对照|
|Wien过滤器|`test_wien_filter.m`|交叉电磁场的速度选择条件|
|GPU对照|`test_collision_cell_gpu_comparison.m`|同一小型测试中CPU/GPU结果与耗时对照|

这些文件是组件验证基线，不是生产脚本，也不代表任一正式仪器已经完成。新的共享测试必须有
明确理论对照或开启/关闭对照，生成GUI可检查的MPH节点，并说明适用边界。

### 源码覆盖与运行证据

上表描述测试设计覆盖，不是逐文件最近一次 PASS 清单。本索引未建立全部组件测试的独立 run 与
GUI 验收映射；选择测试时须读取其判据，并核对对应冻结输入、summary 和 manifest，不能由名称、
注释中的“验证”或现存 MPH 推定实际运行。关键调用的现有小模型证据在
[关键能力证据索引](#关键能力的证据索引)集中定位，不在这里复制数值结论。

| 要查的层级 | 现有入口 | 证据的含义 |
|---|---|---|
| 替身／纯逻辑 | `test_livelink_resource_stages.py`、`test_livelink_failure_classification.ps1`、`test_livelink_environment.ps1` | 分别检查调度与清理、重试分类、环境预检；运行结果须另存，不证明真实 COMSOL 求解 |
| 真实连接 | `test_livelink_connection.m` | 只连接与读版本；不能替代模型创建或 Compute |
| 真实组件 Compute | [关键能力证据索引](#关键能力的证据索引)中的场／CPT／插值记录 | 核对模型、唯一变量、解析或对照判据；有负结果时保留，不将整组改称 PASS |
| 保存重开 | 同一索引中的 Time 属性检查 | 当前证据是空模型属性持久化；不是求解精度，也不是 GUI 点击 Compute |
| 项目功能与 GUI Compute | 根 [项目导航](../README.md#项目导航)→目标项目 README→PROJECT／验证合同 | 必须绑定具体资产、输入与验收；不从共享组件测试继承项目资格 |

### 关键能力的证据索引

本表只索引已保留证据的范围，不发布新的通用数值设置或仪器资格。真实 Compute 指脚本中的
Study/Solver 执行；GUI Compute 指 Desktop 重开后操作，二者不能互换。项目参数、功能精度和资格
仍由各项目 README 导向其 PROJECT 与机器合同。

| 能力 | 官方语义与本地实现入口 | 已登记验证 | 尚不能证明 |
|---|---|---|---|
| 活动 Time 步策略 | [Time API](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_api_solver.51.51.html)；[活动键映射](tools/COMSOL_API.md#time-节点的活动步策略) | [OA 修复记录第 2 节](history/projects/single_reflection_oa_tof_mass_analyzer/20261021__oatof-cpt-fixed-policy-reference-and-full-flow.md#2-已完成的实现验证及其边界)：GA/BDF/DP5 空模型写入、保存重开、回读；DP5/GA 小模型另有真实 Study.run 前后回读 | 空模型不是轨迹求解；诊断配置未完成正式资产保存重开与 GUI Compute 晋升 |
| 固定网格的代数停止误差 | [CG-AMG](tools/COMSOL_API.md#稳态cg-amg与电势阶次)；[场探针冻结结果][api-field] | 同一 4,879 四面体、7,292 DOF 的线性电势模型，真实 CG 默认/加严及 PARDISO 参考三案，保存活动引用与采样误差 | 未做仪器空间收敛；不能据此规定全仓 stol 或直接法 |
| 原生粒子读取 | [mphparticle 官方参考](https://doc.comsol.com/6.4/doc/com.comsol.help.llmatlab/llmatlab_ug_ref.9.51.html)；[数值提取](tools/COMSOL_API.md#数值提取) | [输出双通道小模型][api-output]核对默认 p/v 与显式坐标/速度；[OA README](../src/msplatform/components/single_reflection_oa_tof/README.md)导航到真实 N100 配对与事件回归 | 数组有限不代表数值准确；固定 t 查询不能自动获得精确壁面位置或停止时间 |
| 原生插值函数驱动 CPT | [函数 API](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_api_general.47.34.html)；[小模型结果][api-interpolation] | 规则线性表、显式单位、范围外行为和解析轨迹的真实 Compute | 非均匀三维仪器场的采样收敛、能量一致性及整体提速仍未验证 |
| Freeze 与停止时间 | [粒子状态](https://doc.comsol.com/6.4/doc/com.comsol.help.particle/particle_ug_math.06.02.html)、[Freeze](https://doc.comsol.com/6.4/doc/com.comsol.help.particle/particle_ug_math.06.38.html) | [平面常速小模型][api-wall]核对全部 N100 的解析停止时间；后续具名曲面阶次及原生事件对照从 [OA 项目入口](../src/msplatform/components/single_reflection_oa_tof/README.md)追溯，稀疏固定 t 查询的负结果保留 | 具名解析夹具不授予任意曲面、多壁面或实际仪器资格，不能直接替换整机检测器 |
| 装配内存选项 | [Windows 命令](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_ref_running.38.31.html)；[共享入口边界](COMSOL_BACKEND.md#正式启动入口) | [冻结启动与恢复配置][api-assembly]：本机拒绝 on，auto/matrix 已完成真实小模型；原始拒绝日志已绑定 | 官方页和当前 wrapper 枚举不等于本机均可启动；没有大型装配峰值或 MR 断言修复结论 |

上述场、插值和输出小模型由 OA 容器承载，仅用于组件诊断；不能算作第二个仪器项目验证。
共享组件测试的源码分组见[测试分组](#测试分组)。

后续[原生回读与 Counter 五案](history/projects/single_reflection_oa_tof_mass_analyzer/20261022__native-event-readback-and-counter-validation.md)
另验证了普通时刻库存、实际停止时刻查询，以及 Counter 的求解前／后创建与输出敏感性；
其中稀疏 Counter 两案为 failed。它补充接口证据，不授予生产检测器资格。

[后续原因隔离与原生事件候选](history/projects/single_reflection_oa_tof_mass_analyzer/20261022__sparse-counter-cause-and-native-event-reader.md)
区分了保存状态、Counter、原生 st 查询与辅助变量记录：GA／Newtonian 稀疏终态候选通过两真实壁面及重复，
DP5 晚期辅助表和交点身份路径保留失败。evaluate 数量抽样、all-solnum 缺 t、Particle expr 单字符串等
接口实证见[数值提取](tools/COMSOL_API.md#数值提取)。这仍不是第二个仪器项目或整机性能验证。

[api-field]: ../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261021_102831__test__comsol__field-and-cpt-followup__r02/results/field_followup_summary.json
[api-output]: ../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261021_104700__test__comsol__quick-unknown-closure__r03/results/output_controls_summary.json
[api-interpolation]: ../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261021_104700__test__comsol__quick-unknown-closure__r03/results/interpolation_summary.json
[api-wall]: ../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261021_104700__test__comsol__quick-unknown-closure__r04/summary.json
[api-assembly]: ../../artifacts/projects/single_reflection_oa_tof_mass_analyzer/runs/20261021_104700__test__comsol__quick-unknown-closure__r03/run_config.json

### 组件测试的输出上下文

使用 `common_artifact_paths` 的组件测试以 `runDir` 为第一个必填参数，其余物理参数及默认值不变。
调用方传入现有的 `<ArtifactRoot>/components/<component>/runs/<run_id>` 或 `<ArtifactRoot>/components/<component>/scratch/<task_id>`；已发布终态目录不能用作输出。
测试仅在其 `comsol/` 保存模型、`results/` 保存图表，不再写共享 `common/models`、`common/results`。
求解器启动仍使用上述统一入口，launcher 的 `TaskScript` 脚本负责传入该上下文，不新增启动器。

同一测试链的构建和消费阶段必须传入同一个目录，例如任务脚本中的
`test_multipole_geometry(runDir, 4); test_multipole_es(runDir, 4);`。
Einzel 和 LIT 的构建、CPT阶段同样共享上下文，以读取该次生成的模型；不得从全局目录选取旧模型。
独立试验使用不同容器，禁止向已发布终态run追加或覆盖模型。可引用运行仍由调用方按
[生命周期](LIFECYCLE.md)冻结输入、summary与manifest；临时测试在scratch执行后按该规则清理。
[路径回归说明](PATHS.md)提供组件显式上下文的静态检查和独立 MATLAB 路径行为测试；
两者均不代表真实 COMSOL 求解已经验收。
