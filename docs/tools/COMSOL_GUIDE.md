# COMSOL 按任务阅读指南

本页是 COMSOL 专项的阅读入口，不定义参数、项目资格或验收阈值。不涉及 COMSOL 的任务无需
读取本页及其分支；涉及已有结果解释或数值审查时，即使不启动软件，也应读取对应专题。
项目任务先按根入口读项目 README 与 PROJECT，再只进入本次需要的实施章节。

## 阅读路径

```text
仓库 README
└─ 本页：判断任务
   ├─ 通用方法：VALIDATION_METHODS / TOF_ERROR_BUDGET
   ├─ 接口实现：COMSOL_API
   ├─ 异常定位：COMSOL_DEBUGGING
   ├─ 仓库启动器、构建原语与组件测试：docs/COMSOL_BACKEND.md / docs/COMSOL_VALIDATION.md
   ├─ 官方语义查证：docs/references/software/README
   └─ 项目 README
      ├─ PROJECT：当前结论、资格、限制与开放任务
      ├─ COMSOL：活动实现、节点及独立验证
      └─ history：仅在追溯实验、负结果或复现时读取
```

各分支按问题选择，不顺序通读。接口事实、项目结论和原始证据分别在其所属正文维护；
从专题链接到所依据的合同或证据是查证路径，不是要求遍历全部链接。

| 本次要回答的问题 | 读取正文 | 何时继续读取 |
|---|---|---|
| 哪些网格、积分误差需要分别控制，怎样判断收敛 | [网格与时间误差预算](../science/VALIDATION_METHODS.md#网格时间步与误差预算)、[局部网格与计算量](../science/VALIDATION_METHODS.md#网格建设与计算量控制) | 选实际网格档位时进入项目数值合同与实施说明 |
| 1、10、100 ps 是否足够，怎样按分辨率计算预算 | [TOF 查表与唯一计算入口](../science/TOF_ERROR_BUDGET.md) | 参考峰非高斯、多个峰或有截断时，使用项目直接 FWHM 与配对粒子指标 |
| 如何创建节点、设置活动属性、读数据 | [API 按专题定位](COMSOL_API.md#按专题定位) | 不确定类型、合法值或物理含义时查官方语义；采用前核对已有验证层级 |
| 设置不生效、无场、异常停止、崩溃或漏计 | [快速分诊与案例](COMSOL_DEBUGGING.md#快速分诊) | 先确定失败阶段，再读该故障专题及对应项目证据 |
| 怎样启动或接入仓库的构建原语、资源阶段、组件测试 | [公共后端](../COMSOL_BACKEND.md)、[验证入口](../COMSOL_VALIDATION.md) | 实际执行前读取操作指南；修改实现时再进入对应 API 或测试源码，源码存在不等于测试已运行 |
| 需要核对供应商原始定义 | [官方资料定位](../references/software/README.md) | 只读问题对应的目标版本章节，不通读全部 PDF |
| 某项目现在通过了什么、还缺什么 | 下表的项目入口 → PROJECT | 改 COMSOL 实现再读 COMSOL；追溯完整过程再读项目 History 索引 |

## 先选实际计算路线

下表仅帮助选择项目，不维护各项目当前数值、资格或待办副本。项目路线改变时以 PROJECT 和机器
合同为准。共享小模型不能替代某一仪器的独立验证。

| 对象 | 路线与阅读入口 | 首要区别 |
|---|---|---|
| 单反射 OA-TOF | [OA 项目](../../src/msplatform/components/single_reflection_oa_tof/README.md)：静电 FEM、原生 CPT、事件导出和 Python 分析 | 固定 FEM 上的时间一致性不能授予电场空间收敛；诊断配置不自动成为 Formal |
| MR-TOF | [MR 项目](../../src/msplatform/components/multi_reflection_tof/README.md)：独立静电 FEM → 标量电势导出／PA → SIMION 追踪 | 场求解、转换、返回链的失败不能直接归因于 COMSOL 原生 CPT |
| RF 四／六／八极杆 | [四极](../../src/msplatform/components/rf_multipole/variants/quadrupole/README.md)、[六极](../../src/msplatform/components/rf_multipole/variants/hexapole/README.md)、[八极](../../src/msplatform/components/rf_multipole/variants/octupole/README.md)：有限三维场与粒子传输 | 传输功能、连续相空间等价、过滤及下游 TOF 是不同资格 |
| Ion Processor | [IP 项目](../../src/msplatform/components/ion_processor/README.md)：按项目状态确认 SIMION RF/DC／脉冲／碰撞链与 COMSOL 对照范围 | 不从 OA 无碰撞时间门推导 IP 的数值配置或已验证能力 |

其他器件从根 README 的项目导航进入，不根据软件目录是否存在推断物理能力。

## 把功能要求变成配置选择

先找到需求，再分配允许的观测误差，最后通过受控比较选择数值设置。计算器能计算声明假设下的
预算，不能自动从分辨率推导合格的 `rtol`、内部步长或局部网格。

| 任务 | 先声明的功能要求 | 实际比较 |
|---|---|---|
| TOF | 有效飞行时间、参考峰来源、最低分辨率、外标质量偏差及未计入展宽 | 相同事件集合、直接 FWHM／峰形、共同漂移、逐粒子差与参考重复差 |
| MR 返回 | 正确分支、目标圈数、孔径裕量、束团接受度及计时预算 | 全程事件身份、损失位置、共同与相对时间及检测峰 |
| RF 传输 | 下游孔径／观察面、半径、发散、能量、相位和最小有效改善 | 共同粒子 ID、全部损失、连续量及其下游影响 |
| IP 捕获／冷却／引出 | 事件、能量、接受度、气体与碰撞模型、统计目标 | 传输、束斑、发射度、尾部、碰撞和电场作用 |

每次选档记录需求来源、冻结输入、唯一改动、参考稳定性、精度结果和完整成本。缺少需求时发布
差异与成本，不发布“自动推荐合格配置”；项目数值继续维护在原有机器合同。

## 先定位慢在哪一阶段

COMSOL 与 SIMION 的性能比较须统一物理、源、精度、终止条件和统计目标。先分开几何／释放
构造、建网／场求解、粒子求解、读取／分析，以及排队／启动／封存；完整流程计时与各阶段计时
都要保留。资源不足、构造中断、求解失败和提取失败分别记录，不能互相替代。

粒子求解占比高只定位到阶段，不能证明内部场评价、拒步或事件处理的各自耗时。计数不是计时；
内部计时不可直接取得时，报告受控对照的净变化、伴随变化和无法分离的部分。局部读取倍率也不能
称为整机加速比。内存必须注明进程范围、采样周期和统计方法。

实际 OA 配对、原生事件候选、RF 释放负结果、MR 场成本及尚未闭合的问题，统一从上述项目入口
查 PROJECT，再按需要读取 COMSOL 实施说明和 History 索引。本页不再复制运行数字和开放任务。

## 追溯已有调研

跨项目原始来源与历史案例汇总保存在[网格与粒子性能调研](../history/20261021__comsol-mesh-and-particle-performance-research.md)。
它是冻结证据，不是当前执行步骤；项目实验与负结果从各项目 README 的 History 索引进入。
旧 scratch 路径不能作为现存执行入口，旧配置也不能覆盖当前机器合同。
