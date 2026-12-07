# 双压力区矩形射频离子处理器

以简化实体电极和原生 SIMION 求场复现多极引导、捕获、碰撞冷却、聚集、整体抬升与正交引出。
本器件复用公共释放、RF、资源调度和运行证据合同；不继承其他器件的验收资格。

## 阅读与执行

- [项目状态](docs/PROJECT.md)：当前科学参数、坐标、证据边界和待完成动作。
- [SIMION 实施](docs/SIMION.md)：软件入口、官方依据和运行边界。
- 科学输入：[baseline](config/baseline.json)、[原生电压](config/native_operating_point.json)、[释放](config/source.json)、[验收](config/acceptance.json)。
- 来源与诊断：[尺寸来源](config/geometry_sources.json)、[全过程诊断](config/diagnostics.json)、[原生场诊断](config/field_diagnostics.json)。
- 执行输入：[numerics](config/numerics.json)、[公共执行登记](config/execution_profiles.json)、[内部运行预算](config/runtime_profiles.json)、[项目身份](config/project.json)。
- 仓库规则：[根入口](../../../../README.md)。

注册生产入口为`python -m msplatform.cli ion-processor-native`，由公共execution profile提供显式deployment与ArtifactStore；
[`compute.ion_processor`](../../compute/ion_processor.py)接入原生计算和独立分析，实际群体分析和诊断由
[`applications.ip_population_analysis`](../../applications/ip_population_analysis.py) 读取并发布规范人口结果，组件的[人口分析内核](population_analysis.py)计算科学判据。
按任务查[执行与验收边界](docs/SIMION.md#执行与验收边界)、
[原生场复用与分批](docs/SIMION.md#自动分批与单工作台重放)或[GUI准备](docs/SIMION.md#gui准备与批处理区别)。
在仓库根目录运行 `pwsh -File tools/repository/verify.ps1 -Scope Owner -Owner ion_processor` 执行仓库门禁。功能与确认结论见 PROJECT。
该门禁通过公共计时runner即时报告失败及逐测试耗时，保持完整测试发现范围。

公共规划的`native_functional`只支持固定524 Da／+1功能源及capture/extraction fraction指标，证据请求限`plan`。
普通研究通过同一`msplatform.cli ion-processor-native`消费实际输入、资源及显式Store；`applications/resources/ion_processor_native_stage.ps1`只是其受管原生科学资源，不再是独立owner或恢复入口。
源码修改另做相称软件验证，不接受设计变量、真实上游状态或私有预算的隐式绑定；
完整配置边界见[公共执行登记](config/execution_profiles.json)，科学资格仍按PROJECT判断。

`msplatform ip-geometry-compare --request <request.json> --artifact-root <store> --reserve-bytes <bytes>` 比较显式选择的已记录来源并发布结果。
`msplatform ip-extraction-response --request <request.json> --artifact-root <store> --reserve-bytes <bytes>` 比较四份同源记录中的长度与 Lift 电压效应。请求显式指定两个因子的水平、参考记录和粒子数。结果发布到同一 Store，CSV 通过 `msplatform results export-csv --kind ip-extraction-response` 按表导出。
请求含 `cases`、`reference_case_id`、`particle_count` 和降序 `extraction_planes_z_mm`。
每个 `cases` 成员给出 `case_id`、`label`、带绝对路径和 SHA 的 `source_manifest`、`contour_mode` 及声明的 `configuration_changes`。
可显式追加时间聚焦和孔径诊断。失败来源的停写证明须由所选 Store 验证。
Python 使用 `inputs.ip_geometry_comparison.IonProcessorGeometryComparisonRequest` 和 `compute.api.calculate`。
比较只读取已记录观测，不启动求解器。
从发布的 `summary.json` 按需导出，例如 `msplatform results export-csv --kind ip-geometry-comparison --reference <summary.json> --artifact-root <store> --table stage_statistics --output <new.csv>`。

## 所有权

`config/`拥有科学与数值权威；IP 应用接入准备、分析和诊断，组件与装配定义共同物理事实。
`msplatform.adapters.simion`负责原生协议、资源和求解器投影，运行及发布由公共执行层和 Store 管理。
续跑记录读取由`msplatform.results.ip_continuation`负责，共享粒子图形样式由`msplatform.analysis.particle_styles`负责。
`tests/components/ion_processor/`拥有静态、失败与恢复回归。
旧解析规定场已退出活动源码，历史只读记录保留其解释。COMSOL后续消费同一科学配置；
上游器件提供真实几何／出口，跨组件装配和状态交接由[统一集成](../../../../docs/ASSEMBLY.md)维护。
本器件的抽象引导段不表示已消费真实上游端口。旧`projects/ion_processor/`已退出活动树。

运行产物进入工作区 `artifacts/components/ion_processor/runs/`；当前状态统一见 PROJECT。

## History 索引

[历史索引](../../../../docs/history/projects/dual_pressure_rectilinear_ion_processor/README.md)集中列出已冻结实验、迁移和旧方案；需要追溯证据时按需进入。

科学CSV的冻结与读取边界见[结构化记录](docs/PROJECT.md#结构化记录与默认诊断)。
