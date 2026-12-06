# 单次反射正交加速飞行时间质量分析器

本部件维护正交加速、双级环栈反射镜oa-TOF分析器。原顶层项目源码树已退役，科学项目ID、Formal资产和历史run身份不变。
当前状态、资格与开放任务只以[`docs/PROJECT.md`](docs/PROJECT.md)为准；本页只负责导航。

二区／三区加速器的局部理论与复用实现由独立
[`orthogonal_accelerator`](../orthogonal_accelerator/README.md)项目维护；本项目仍负责反射器、整机
布局、加速器—反射器联合聚焦与检测分析。既有 Formal 和历史运行按原身份保留，不随代码迁移转移资格。

## 固定阅读顺序

1. 先读仓库根[`README.md`](../../../../README.md)。
2. 再读[`docs/PROJECT.md`](docs/PROJECT.md)。
3. 修改时间聚焦、场强、电压或轴向长度时，读[`docs/theory/README.md`](docs/theory/README.md)。
4. 评估论文主张、证据边界或JASMS/Analytical Chemistry分工时，读
   [`docs/publication/README.md`](docs/publication/README.md)。
5. 涉及COMSOL实现、事件读取或数值审查时，按[`docs/COMSOL.md`](docs/COMSOL.md)开头的任务表选章节；
   通用API、排错与误差预算从[COMSOL阅读入口](../../../../docs/tools/COMSOL_GUIDE.md)选择，不作为无关任务的前置阅读。
   SIMION或CAD任务只进入相应[`docs/SIMION.md`](docs/SIMION.md)或[`docs/CAD.md`](docs/CAD.md)。
6. 只有追溯旧结论、run ID或失败链时才进入[历史索引](../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/README.md)。

## 机器权威

| 职责 | 权威入口 |
|---|---|
| 项目身份与生命周期 | [`config/project.json`](config/project.json) |
| 人工物理设计 | [`config/baseline.json`](config/baseline.json) |
| 当前设计科学合同 | [`config/modes/current_design.json`](config/modes/current_design.json) |
| 求解器数值合同 | [`config/solver_numerics.json`](config/solver_numerics.json) |
| 整机布局 | [`config/single_flight_layout_profiles.json`](config/single_flight_layout_profiles.json) |
| 程序几何发布 | [`config/resolved_geometry.json`](config/resolved_geometry.json) |
| 下游集成required port | [`config/interfaces/required/oatof_accelerator_entry.json`](config/interfaces/required/oatof_accelerator_entry.json) |
| 分析定义 | [`config/analysis_contract.json`](config/analysis_contract.json) |
| 已冻结Formal验证记录 | [`config/formal_validation.json`](config/formal_validation.json) |
| SIMION资产身份 | [`config/simion_stable_entry.json`](config/simion_stable_entry.json) |
| 理想源比较与历史发布诊断的编译入口 | [`config/execution_profiles.json`](config/execution_profiles.json) |

参数不在文档复制：可调性、类型与约束只查[`config/design_variables.json`](config/design_variables.json)，
默认值只查[`config/baseline.json`](config/baseline.json)，数值设置只查
[`config/solver_numerics.json`](config/solver_numerics.json)；执行入口见下表。

## 活动入口

| 用途 | 唯一入口 | 合同或资格边界 |
|---|---|---|
| 理想场残差、仿射斜率与束宽设计比较 | [统一分析入口](docs/ANALYSIS.md#自动理想场比较) | 同一 workflow 按科学配置选择比较；配置角色、运行方法及声明边界在分析说明维护 |
| COMSOL 几何及场准备 | [`run_oatof_model.m`](../../adapters/comsol/matlab/run_oatof_model.m) | 显式 resolved 合同及 `GeometryOnly` 或 `FieldDesignOnly` |
| 二区 COMSOL 保存模型 | `msplatform oa-two-zone solve-comsol`／[`OaTwoZoneComsolRequest`](../../compute/oa_two_zone_comsol.py) | 冻结原 N=100 释放表及分析合同，独立发布保存模型和已完成阶段证据 |
| 二区 SIMION 传输评估 | `msplatform oa-two-zone evaluate-simion`／[`OaTwoZoneSimionEvaluationRequest`](../../compute/oa_two_zone_simion.py) | 可读取与 COMSOL 相同的出生输入；已登记模板、N=100 和 Q8 为本评估的合同 |
| 已记录的 SIMION 探测计数 | `msplatform oa-simion-census`／[`SimionDetectorAnalysisRequest`](../../inputs/oa_simion_detector.py) | 读取同一批原生日志和 ION。CLI 输出 JSON 摘要，Python 同时返回粒子表 |
| 按需 STEP 导出 | [公共 CAD 请求](docs/CAD.md) | 使用仓库解析几何，独立生成一个具名 STEP |
| 已封存 COMSOL detector 数据分析 | `msplatform.applications.oa_historical_detector` | 使用显式历史清单与 Store，保留原失败状态和未确认探测 |
| 中网格电压与传输比较 | `msplatform oa-midgrid-comparison`／[单点计算](../../applications/oa_midgrid.py) | 显式参数表、选点、布局登记及各独立计算的 Store 结果。封存结果保持原身份。 |
| 历史资产证据 | `msplatform.execution.owner.publish_historical_release_evidence` | 显式选择历史资产记录并发布至 ArtifactStore；不授予新科学资格 |
| 历史质量谱重分析 | `msplatform.applications.historical_mass_analysis.analyze_recorded_mass_spectrum` | 仅读取已成功封存的历史来源，通过 ArtifactStore 发布分析 |
| 已导出场和轨迹的跨求解器重分析 | `msplatform oa-cross-solver-reanalysis` | 显式选择导出和原飞行两份 manifest、粒子 ID 与 Store 预算，消费原数据并发布新分析 |
| 已存粒子轨迹冷读 | `msplatform oa-saved-trajectory` | 显式历史飞行、资产清单与粒子 ID；只读取已存解并发布 Store 结果 |
| 已存轴场冷读 | `msplatform oa-saved-axis-field --backend comsol\|simion` | 显式选择后端与资产；COMSOL 同时需要原飞行和诊断清单 |
| 已存矢量场同点比较 | `msplatform oa-saved-vector-field` | 消费同一 Store 的合格已存轨迹；SIMION 选择 0–2 µs 及加速器 PA 域内点，COMSOL 读取同点 |
| 加速器横向场均匀性 | `msplatform oa-sample-saved-transverse-field --model-reference FILE --execution-environment FILE --workspace PATH --environment-profile NAME --artifact-root STORE` | 读取显式已发布的两区保存模型及其冻结物理合同，在现有 Store 发布横向场诊断 |
| OA–TOF 径向记录重分析 | [`evaluate_recorded_radial_mode` 和 `reanalyze_radial_whole_unit`](../../applications/oa_radial.py) | 读取明确封存的运行证据。启动新的两臂计算需要绑定布局、几何及物理目标的研究批准 |
| 反射器电压场补偿 | `msplatform reflectron-compensate` 和 `msplatform reflectron-compare` | 使用已发布轴响应，固定端点并比较同一母群。真实原生全链尚待验证 |
| 项目软件验证 | [`tools/repository/verify.ps1`](../../../../tools/repository/verify.ps1) `-Scope Owner -Owner single_reflection_oa_tof_mass_analyzer` | 一次前置检查及完整测试的计权分片；不代表物理资格 |
| 原生理想网格核验 | `msplatform oa-ideal-grid --evaluation-reference '<reference.json>' --host-context '<host-context.json>' --artifact-root '<store>' --run-id '<run-id>' --reserve-bytes <bytes>` | 在原两区 OA 评估的完整 PA、布局和文本资产上做具名检查 |
| OA 软件验证 | [`oatof_verify.ps1`](../../../../tools/repository/oatof_verify.ps1) | 静态来源、几何合同和定向软件测试 |

软件验证通过公共计时runner即时报告失败和逐测试耗时。完整Owner／Repository及源码影响范围保持原freshness与理论前置，并沿公共计权机制执行完整tests范围；candidate设计／工作流／旧证据复用按职责拆为独立模块，公共目录计权为4片，预算由现host准入决定实际并发。单独选定现存测试模块的Changed请求按真实影响执行。详见[项目状态](docs/PROJECT.md#完整软件验证分片)。

反射器补偿的拟合输入和来源随当前请求冻结。已完成的 Store 资产按实际身份复用，缺件由公共执行链局部重算。
历史结果按显式来源校验，发布恢复沿同一个 Store 所有者执行。真实三臂 SIMION 验证仍待完成。

命令行细节由各入口的 `--help` 给出。二区计算与导出的离仓命令和产物关系见
[二区独立计算](docs/PROJECT.md#二区独立计算)。旧 PA producer handoff 经身份验证仍可供现行 SIMION 请求使用。
径向紧凑化的显式前驱及范围见[当前状态](docs/PROJECT.md)。
中网格比较用具名点表和显式 Store。以 `msplatform oa-midgrid-comparison --inspect-run RUN --artifact-root STORE`
冷读比较结果及已绑定的独立计算产物。历史选点凭据保留在[历史冷读入口](../../results/oa_midgrid_selection.py)，供原件复核。

RF多极杆离子光学→单次反射oa-TOF的新装配与整机运行从
[统一集成入口](../../../../docs/ASSEMBLY.md)进入；目录与职责遵循
[连接标准](../../../../docs/COMPONENT_CONNECTION_ARCHITECTURE.md)。本项目required port描述
对上游粒子、入口面、公共电位、场边界和时钟的接受要求。当前连接状态、oracle结论与资格边界只查
[`docs/PROJECT.md`](docs/PROJECT.md)和
[统一集成状态](../../../../docs/INTEGRATION.md)，
本入口不复制运行结论。

## 目录职责

```text
src/msplatform/
├─ components/single_reflection_oa_tof/  # 科学合同、纯部件实现与当前文档
├─ applications/oa_radial.py             # 径向研究的当前执行入口
├─ applications/oa_two_zone_comsol.py    # 保存二区 COMSOL 模型的独立计算
├─ applications/oa_two_zone_simion.py    # 二区 SIMION 传输评估
└─ adapters/{comsol,simion,cadquery}/  # 当前技术实现及资源
tests/components/single_reflection_oa_tof_mass_analyzer/  # 全部项目测试与冻结witness
```

产物定位与历史身份见 [PROJECT](docs/PROJECT.md#产物与历史)；生命周期见
[仓库生命周期](../../../../docs/LIFECYCLE.md)。求解器专有操作要求在对应实施说明维护。

## History索引

[历史索引](../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/README.md)集中列出已冻结实验、迁移和旧方案；需要追溯证据时按需进入。

补偿入口沿公共 workspace context 冻结产物根与主机状态；原生参数、工作目录、环境及日志由运行包的公共执行 context 投影，未知释放保留保护与原始失败。
