# 架构迁移执行记录

本页只提供当前检查点、待验收项及固定证据入口。阶段日志、旧版目录和旧任务说明只供追溯，不是现行执行指南。

## 当前批次 D 检查点

- 任务分支：`task/architecture-migration-20261202`。本页证据锚点：[0fe2e04d][d-current]，该次核查时 Windows 正式树与 GitHub 一致；D 开始前对照为 [d904f3a5][d-base]。核对新进展时先取实际 HEAD，再按本页列的证据边界复核，不以历史快照代替当前目录或测试结果。
- `src/msplatform/` 内旧 `workflows/`、`backends/`、`recipes/` 已无跟踪文件，原 59 条架构检查诊断已归零。旧目录不存在不等于所有旧名称、动态执行和反向依赖已退役。
- **D 未完成，本机 Repository 未放行。** 依次核对现行入口和依赖、固定干净 SHA、Changed、两路离仓安装和适用原生证据；由 Dot 独立核对同一 SHA 后再放行本机 Repository。提交、选测计划、软件定向和原生飞行各自记账。
- [0fe2e04d][d-current] 的 HDF5 续跑和 IP–MR 软件准入 3 项、已知 Changed 夹具 4 项 Windows 定向通过；这些不是原生验收。
- 同一 SHA 的 [GitHub Changed][d-changed] 失败：普通 wheel 的 Installed Scientific 探针首先在 IP 当前分析处失败，夹具未提供私有类型化事件输入。已执行的参考及历史探针不是两路完整离仓结果；第二路未取得完整结果，远端 Repository 未执行。独立交接 `70cf` 及其定向结果不计入正式树或同版门禁。
- 同一实验的几何、位姿、边界和物理输入必须一致。SIMION 和 COMSOL 可以使用不同网格及算法。只判断已提交证据的范围，不把旧五栅的调查结果当现行装配已经贯通。

### D0–D6 状态

| 阶段 | 当前证据 | 还要做什么 |
|---|---|---|
| D0 接手与基线 | C 交付与 Kimi 失败记录已固定 | 最终树对照原整改项、运行入口和同口径代码量 |
| D1 科学合同 | 公共常量、气体、物种和连续出生有定向证据 | 复核两路安装和适用原生行为；禁止以重释代替连续追踪 |
| D2 装配与适配 | STEP 有独立出仓导出和冷读；分体外场、表面证明已切新机制 | 同源实际场、有效 PA 接缝和粒子终态的双求解器证据 |
| D3 公共计算与退役 | 旧根清空，RF、IP 等具名入口和 Store 保存恢复有阶段证据 | 核动态执行、命名、反向依赖和旧入口负例；删除无语义重复转发，保留稳定 API |
| D4 规范数据 | COMSOL→SIMION 分体场发布 HDF5；MR 场裁切、RF 结果、SIMION 表面表有 Parquet 正式软件证据 | 仍需逐个核实其他现役默认入口，完成 MR Corridor 冷读与同场恢复、适用原生消费 |
| D5 精确选测 | 多批 Changed PlanOnly 已验证受影响叶路径 | 验证跨语言正负例、同范围覆盖及反馈时间；最终 SHA 做实际 Changed |
| D6 最终交付 | 有若干固定范围的局部软件、安装和历史原生证据 | 同一干净 SHA 完成两路安装、适用原生证据、门禁及交付对账 |

### DA01–DA24 逐项验收

下表是关闭条件，不代表已通过。历次运行证据及详细路径只在[原始迁移记录][d-detail]和对应固定提交引用。

| 编号 | 关闭条件 |
|---|---|
| DA01 | 对账 C 独立验收的剩余整改和原生范围 |
| DA02 | 核公共常量、气体和各物种的发行与适用原生行为 |
| DA03 | 固定发行中复核 Component 能力、预检和不支持拒绝 |
| DA04 | 区分 OA 算法对照、已知科学失败和商业验收，不将其互代 |
| DA05 | 五栅同源几何与两求解器现场核对有效场、接缝及连续粒子证据 |
| DA06 | 核 Python、PowerShell、MATLAB、Lua 和包资源的现行入口及退役负例 |
| DA07 | 清查剩余父容器和同义入口；STEP 按需并独立于求解 |
| DA08 | 核应用只消费上游准入几何，不在适配器内重建权威 |
| DA09 | 核 IP–Prism、MR 原生科学控制及切换后的实际冷开和执行 |
| DA10 | 固定版证明连续追踪和双安装拒绝分段重释 |
| DA11 | 按活动消费者核统一命名；冻结事实和第三方固定名称单独列账 |
| DA12 | 核真实跨语言 wire、出生、终态、采样及未观测语义 |
| DA13 | 核 OA 保存身份、历史冷读与研究执行资格相互隔离 |
| DA14 | 核 RF 计算、传输和分析由唯一现行所有者承接 |
| DA15 | 同版执行 Changed；仅获明确批准后执行本机 Repository |
| DA16 | 普通 wheel 与 sdist 重建 wheel 两路完整离仓实测，保留缺件和旧入口负例 |
| DA17 | 两求解器及 STEP 冷读按适用同版范围验收，不以软件夹具代替 |
| DA18 | 核装配覆盖、重叠域、有效 PA 及交叠点实际冷开 |
| DA19 | 交付旧职责→新入口→已删项→必需剩余引用的实际调用对账 |
| DA20 | 报告、发行、统计与本机及远端以最终 SHA 对齐 |
| DA21 | 核研究入口、停止条件和必须保持的原科学失败 |
| DA22 | 同版覆盖独立执行、既有产物、生成后衔接及失败边界 |
| DA23 | 核真实 PA 家族、恢复／工作点和仍有活消费者的历史结果 |
| DA24 | 核规范发布、真实恢复、默认 CSV 清退和明确的私有例外 |

### DA24 补充验收：清退默认 CSV

正式采样及结果表用 Parquet，完整场网格用 HDF5，小型合同及索引用 JSON；厂商要求的 CSV 只在本次运行私有区，CSV 公开出口按需。见[生命周期](../LIFECYCLE.md)。

[eb212e7b][d-simion] 的通用 SIMION 批撤掉重复终态投影；共同工作台只传实际生效的表面见证。Windows 软件定向：静态公开路径 2 项（含原故障和无表面场景）、终态 12 项、来源 2 项；没有运行商业飞行。RF 同场实际恢复、MR Corridor 完整原生及私有 PA 冷开仍待。此前已推送的 Parquet 或 HDF5 写入不等于这组恢复与原生已完成。

### 尚未关闭的工作

1. 按实际调用复核余下反向依赖、旧执行和同义或重复实现，连同解决的独立证据记入问题与改进清单。
2. 核对 RF 与 MR 的原生输入、场和恢复凭据；五栅需复核实际命中 PA、接缝和粒子终态，未抵达不等于该行为通过。
3. 同一候选 SHA 做真实 Changed、两路完整离仓安装、适用原生及失败恢复。涉及 Windows 原生运行时，按实际请求复核磁盘准入及受保护输入；不把腾出的空间、交接或排队当验收证据。审批后才运行本机 Repository；不重复执行已知失败且未改变的 SHA。

### 验证成本与范围

测试区分独立数值／行为、跨语言真实接线、必要静态边界及可替代的形状约束。只有能证明同样故障由实际测试阻止，才移除局部变量或整段源码匹配。门禁改动按同输入比较选测原因、选中方法、跨语言正负例和可比较条件下的反馈时间；检查少不等于覆盖更好。计数分开显示生产、测试、开发脚本、配置数据及文档；旧 CLOC 快照仅供历史对照。

## 固定历史索引

- [A 最终交付][a-delivery]、[B 最终交付][b-delivery]、[C 交付及 D 对照基点][d-base]。
- [Kimi 交接][d-handoff]。当时 Changed 失败，不代表当前提交；原失败仍按其记录追溯。
- [迁移详细历史及本机原证据索引][d-detail]。旧目录计数、旧工作区和历史运行只对应记录自身的 SHA，不能作为现行任务状态。

[d-current]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/0fe2e04d548fffe9c3703848ca5f9d21f5e7e7c3
[d-changed]: https://github.com/Bibibabibobi96/mass_spectrometry/actions/runs/47627866971/job/146013362602
[d-simion]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/eb212e7b5fa3eba701bb866cfe44a4ded35f3db4
[d-base]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/d904f3a56fcc0191838a639eab54d9f9cfc80026/docs/development/architecture-migration.md
[d-detail]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/eb212e7b5fa3eba701bb866cfe44a4ded35f3db4/docs/development/architecture-migration.md
[d-handoff]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/9a61e17dfbdd7c35e419331fa7b2fca4fa2259b1
[a-delivery]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/dad49d1c9049a5c3ba349003af4998d50ec9082e/docs/development/architecture-migration.md#L210
[b-delivery]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/78144e456f6141374853233e958b2b91723ea54f/docs/development/architecture-migration.md#L1896
