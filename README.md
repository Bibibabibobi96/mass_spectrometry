# 质谱仪设计与仿真平台

Mass Spectrometer Design and Simulation Platform

本仓库持续积累可复用的质谱部件与仿真能力，支持部件独立研究和仪器组合模拟。带电粒子轨道、
电磁场、气压、分子流及所需耦合物理按实际需求与证据逐步扩展。部件设计由项目维护，
结构变体分别验证。[装配作者合同](docs/ASSEMBLY.md#装配组成与计划)显式声明组件实例、位置与连接，求解器承担各自适用的计算。
这是[建设定位](docs/VISION.md)，不表示任意组合或物理域已经可用；当前能力与资格查相应状态页。

## 开始任务

1. Agent 先读[执行规则](AGENTS.md)。项目任务从下表进入 README 和 `docs/PROJECT.md`，
   组装任务查[集成状态](docs/INTEGRATION.md)，公共工具查[公共机制](docs/REPOSITORY_OPERATIONS.md)。
2. 解释结果先确认模型假设与适用域；修改或审查代码先读[开发标准](docs/DEVELOPMENT_STANDARDS.md#阅读导航)。
3. 创建文件、运行或归档前查[生命周期](docs/LIFECYCLE.md)，执行与提交前查[操作指南](docs/OPERATIONS.md)。

## 项目导航

项目身份和能力来自各组件的 `config/project.json`；[仓库工具](tools/repository/README.md#项目发现)直接读取并校验这些源合同。
下表提供稳定导航；同一项目中的结构变体分别保存配置、能力和资格，不能相互继承验证结论。

| 设计项目 | 入口与可见变体 |
|---|---|
| RF多极杆离子光学 | [项目](src/msplatform/components/rf_multipole/README.md)；[四极杆](src/msplatform/components/rf_multipole/variants/quadrupole/README.md)、[六极杆](src/msplatform/components/rf_multipole/variants/hexapole/README.md)、[八极杆](src/msplatform/components/rf_multipole/variants/octupole/README.md) |
| 正交脉冲加速器 | [二区／三区加速器](src/msplatform/components/orthogonal_accelerator/README.md) |
| 单次反射飞行时间质量分析器 | [单反射 TOF 部件](src/msplatform/components/single_reflection_tof/README.md)、[OA–TOF 联合科学与记录](src/msplatform/components/single_reflection_oa_tof/README.md) |
| 开放路径平行镜双条带多次反射飞行时间质量分析器 | [MR-TOF](src/msplatform/components/multi_reflection_tof/README.md) |
| 双压力区矩形射频离子处理器 | [Ion Processor](src/msplatform/components/ion_processor/README.md) |
| 双锥串联四极杆离子传输接口 | [双锥接口](src/msplatform/components/dual_cone_tandem_quadrupole/README.md) |
| 开孔长管电子轰击离子源 | [EI离子源](src/msplatform/components/apertured_tube_electron_impact_ion_source/README.md) |
| 横置螺旋灯丝Wehnelt电子枪 | [电子枪](src/msplatform/components/transverse_helical_filament_wehnelt_electron_gun/README.md) |

## 按问题查阅

| 要解决的问题 | 入口 |
|---|---|
| 安装后运行单项计算，读取或复用结果 | [粒子追踪](docs/TRACING.md)、[产物库](docs/ARTIFACT_STORE.md) |
| 用 `calculate_many` 或 `msplatform run-batch` 做研究 | [电场响应](research/reference_field_response/README.md)、[注入速度与飞行时长](research/reference_injection_velocity/README.md) |
| 配置实例、跨部件连续追踪 | [组装入口](docs/ASSEMBLY.md)、[联合连续模拟](docs/ASSEMBLY.md#联合连续模拟) |
| 核对物种、原生后端与 D 轮验收证据 | [架构迁移记录](docs/development/architecture-migration.md) |
| 文件放哪里、项目怎样划分、谁拥有知识 | [仓库架构](docs/REPOSITORY_ARCHITECTURE.md) |
| 查理论、验证方法、软件操作、规范或参考资料 | [文档任务目录](docs/README.md) |
| 查长期目标和建设顺序 | [愿景](docs/VISION.md)、[路线图](docs/ROADMAP.md) |
| 追溯已完成全仓审计 | [审计索引](docs/AUDITS.md)；项目历史从所属README进入 |

## 工具链与执行入口

版本、启动方式、连接生命周期及验证层级见[操作指南](docs/OPERATIONS.md#工具链与执行入口)。

## 维护文档

更新事实时修改它的唯一正文；入口只负责导航。理论随其模型所有者保存，公共方法、工具经验和
外部资料由文档任务目录统一发现。[文档维护规则](docs/REPOSITORY_ARCHITECTURE.md#文档维护与阅读体验)
定义归属与阅读体验，[历史规则](docs/LIFECYCLE.md#history-冻结条件)区分可维护索引、冻结证据和普通Git编辑历史。
验证和完成条件见[操作指南](docs/OPERATIONS.md#任务完成定义)。
