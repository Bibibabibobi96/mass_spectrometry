# 架构迁移执行记录

本页只提供当前检查点、待验收项及固定证据入口。阶段日志、旧版目录和旧任务说明只供追溯，不是现行执行指南。

## 当前批次 D 检查点

- 任务分支：`task/architecture-migration-20261202`。本页引用 [51dd6a6c][d-current] 只为定位已核查的历史证据，不代表任务分支现状。D 开始前对照为 [d904f3a5][d-base]；验收时解析实际 HEAD，并记录与结果绑定的完整 SHA。
- 旧 `src/msplatform/workflows/`、`backends/`、`recipes/` 已无跟踪文件，原 59 条静态诊断已归零。旧目录不存在不等于所有旧名称、动态执行和反向依赖已退役。
- MR Corridor 主场及窗口已按规范发布 HDF5；RF N100 与 OA 探测器两条链已用 Parquet；MR 已删无消费者的旧 CSV 前置模块，OA 源诊断已区分未观测和适格。本页锚点已实测普通 wheel 离仓的 HDF5 失败续跑，只补缺失单元、已完成不重跑；不代表完整两路或原生验收。
- **D 未完成，本机 Repository 未放行。** [bda7dedfe 的 Windows Changed][d-push]通过、Repository 跳过；该次只核推送增量，不替代以 D0 作对照的累计 Changed。[旧累计 Changed][d-changed]是 59ff6a47 的文档阶段失败，不是该锚点的新结果。[旧版两路离仓安装][d-previous]也不能替代后续提交。最终在同一干净 SHA 上核现行入口、累计 Changed、两路完整离仓、失败恢复及适用原生；本机 Repository 只在独立审核放行后执行。
- 同一实验的几何、位姿、边界和物理输入必须一致。SIMION 和 COMSOL 可以使用不同网格及算法。只判断已提交证据的范围，旧调查不证明现行 OA–SRTOF 装配已经贯通。

### D0–D6 状态

| 阶段 | 当前证据 | 还要做什么 |
|---|---|---|
| D0 接手与基线 | C 交付与 Kimi 失败记录已固定 | 最终树对照原整改项、运行入口和同口径代码量 |
| D1 科学合同 | 公共常量、气体、物种和连续出生有定向证据 | 复核两路安装和适用原生行为；禁止以重释代替连续追踪 |
| D2 装配与适配 | STEP 已离仓冷读；OA–SRTOF 已有代表性原生场、过缝和撞击归属 | 在最终 D 提交复核同源证据及终态边界 |
| D3 公共计算与退役 | 旧根清空，RF、IP 等具名入口和 Store 保存恢复有阶段证据 | 核动态执行、命名、反向依赖和旧入口负例；删除无语义重复转发，保留稳定 API |
| D4 规范数据 | 典型场网格已发 HDF5；正式采样、RF 与 OA 探测器表已发 Parquet，并有分项软件验证 | 核余下默认入口、同场恢复和适用原生；历史只读不回到现行执行 |
| D5 精确选测 | 多批 Changed PlanOnly 已验证受影响叶路径 | 验证跨语言正负例、同范围覆盖及反馈时间；最终 SHA 做实际 Changed |
| D6 最终交付 | 有若干固定范围的局部软件、安装和历史原生证据 | 同一干净 SHA 完成两路安装、适用原生证据、门禁及交付对账 |

### DA01–DA24 逐项验收

下表是关闭条件，不代表已通过。历次运行证据及详细路径只在[原始迁移记录][d-detail]和对应固定提交引用。

| 编号 | 关闭条件 |
|---|---|
| DA01 | 对账 CA01–CA19 与 C-F01–C-F08 的剩余整改和原生范围，保留可复核的 C0 原证据。 |
| DA02 | 常量、气体和单位各有唯一来源；所有现行前后端同源，历史值仅在具名边界使用。 |
| DA03 | 从实现查询 Component 的模型、域、选项与能力；预检拒绝不支持项，能力与验证资格分开。 |
| DA04 | 至少一个真实 OA 或 RF 组件场进入统一 FieldProvider／tracing；证明差异可判定、成本受控，明确支持范围。 |
| DA05 | 同一 Assembly 真正供几何、场、追踪和 CAD 消费；核成员、位姿、电极／边界，保留 OA／TOF 及独立科学模块旁路的同源实现。 |
| DA06 | 供应商技术归具名 adapter；应用注入实现，移除通用 backend 与旧路径，不在部件内保留供应商实现。 |
| DA07 | 正式操作统一使用类型、schema 和直接 CLI／API；research 是普通文件，presets 只含配置，复用 Run／stage／results，无第二执行体系。 |
| DA08 | 全仓模块隔离及实际调用按[可安装科学核心与迁移边界](../REPOSITORY_ARCHITECTURE.md#可安装科学核心与迁移边界)验收；范围见[模块盘点](../REPOSITORY_ARCHITECTURE.md#现行模块盘点与隔离边界)。 |
| DA09 | 删除 OA 已审及同类旧执行体、入口、脚本、配置、重复产物与引用；需要的科学行为有新路径承接。 |
| DA10 | 现行连续追踪保留原始粒子 ID、出生、时钟和母群，退出分段重释；合法批、观测、科学衔接和 checkpoint 仍可用。 |
| DA11 | 现行接口、脚本、桥接、配置和文档统一 tracing／trace、particle_release；冻结历史与供应商固定 ABI 明确例外。 |
| DA12 | 按科学产品规定唯一规范表示、访问方式和读写示例；核冷读、删减份数及 CSV 角色，SQLite 仅用于索引／元数据。 |
| DA13 | 分析按实际产品归属；共享纯数值和比较算法，调度归 compute、供应商／格式／绘图接入各归其位；谱校准与峰宽指标同源。 |
| DA14 | 统一 Store／execution 生命周期及归档；保护活动写入、claim、pin、恢复与证据，不在研究侧另建回收／恢复。 |
| DA15 | 按[验证职责与成本](../DEVELOPMENT_STANDARDS.md#软件验证的职责与触发成本)对照应选、漏选与过选，区分安装和 native 边界。复核顺序污染时保留[单跑与正反序结果](../DEVELOPMENT_STANDARDS.md#8-测试)。 |
| DA16 | 同一固定提交验收普通 wheel 和 sdist 重建 wheel 两路离仓；核实际来源、行为、删除和负例，按需才接触商业 SDK。 |
| DA17 | 必要 native、CAD 和粒子实测按同合同、同输入和范围记录；缺工具准确标未测并给恢复条件。 |
| DA18 | 当前规范、入口、目录和文档一致；DEVELOPMENT_STANDARDS 写明研究组织、compute、衔接／复用与失败边界，区分 Run／stage 和 Store 实际布局，历史原字节不改。 |
| DA19 | 对照旧职责、新入口、删除项及剩余引用，列真实消费者和安装证据。用 execution、storage、applications 的实际样本核对清单中的执行、数据与科学归属。 |
| DA20 | 报告、安装／门禁、同口径 CLOC、本机和远端绑定同一干净 SHA；准确区分全仓、未测及 M06–M08 范围。 |
| DA21 | 显式展开、冻结请求／种子与比较口径，区分科学分支和执行重试；核观测、状态、停止／预算、续段角色，保留失败分支。 |
| DA22 | 核独立操作、直接输入和成功产物复用，以及确有需要时先跑 A 再衔接 B；两入口共用科学和执行机制，不为探针另建执行体系。 |
| DA23 | 复用前校验来源、几何、科学状态和时钟等真实身份；保护有效前序产物和中断前沿，仅补缺失单元，拒绝失配或不完整证据。 |
| DA24 | 按实际默认 writer／清单核每产品每版本只留一份规范表示；CSV 按需导出，私有交换、恢复与唯一冻结证据明确保留。 |

### DA24 补充验收：清退默认 CSV

格式与例外见[生命周期](../LIFECYCLE.md)。

在 [51dd6a6c][d-current]，定向软件验证确认：通用 SIMION 的 RF 与单飞事实已移出 `collection.json`，分析、脉冲先导及配对恢复读取绑定的规范 Parquet；COMSOL RF 质量筛选不再正式发布厂商状态 CSV，摘要不再复制原始群体与终态；RF 检查点复用原记录，不再默认发布重复坐标 CSV。最终仍须验证实际入口的默认发布、同场恢复及适用原生证据。

### 尚未关闭的工作

1. 全仓模块隔离尚未闭合，按 DA08 收口，记录实际依赖及独立验收；同步复核旧执行和同义或重复实现，记入问题与改进清单。
2. 核对 RF 与 MR 的原生输入、场和恢复凭据。OA–SRTOF 的代表证据已补：SIMION 的 `run-0597` 在脉冲中记录到同一粒子从 OA 局部 PA 进入背景 PA；COMSOL 的 `asset-0629`（本机 `e27037ddf`）复用准备模型和网格设置，执行原生划网、求场和追踪，三粒子的撞击均归属到 TOF 反射镜背板，且规范 Parquet／HDF5 可冷读。SIMION 的 `run-0607` 证实 16 µs 截止时三颗仍在飞；COMSOL 的 11 µs 诊断 `asset-0633` 证实 1、3 号仍在飞，2 号约 10.966 µs 撞到同一背板。COMSOL 两轮具有相同初态、网格设置与脉冲时序，只改截止就改变了 2 号撞击时刻（相差约 1.108 µs）；分类证据和数值一致性须分别判定，后者待隔离检查。局部证据不替代最终 D 提交的验收。
3. 同一候选 SHA 做真实 Changed、两路完整离仓安装、适用原生及失败恢复。涉及 Windows 原生运行时，按实际请求复核磁盘准入及受保护输入；不把腾出的空间、交接或排队当验收证据。审批后才运行本机 Repository；不重复执行已知失败且未改变的 SHA。

D 轮保留代表性装配同源贯通（DA05）和适用原生证据（DA17）；RF–IP–MR、OA–MR、IP–MR 等具名装配的进一步联调（包括 LP60 重叠选场）留待 D 后独立验收，不在本轮据此扩展受支持范围。

### 验证成本与范围

测试区分独立数值／行为、跨语言真实接线、必要静态边界及可替代的形状约束。只有能证明同样故障由实际测试阻止，才移除局部变量或整段源码匹配。门禁改动按同输入比较选测原因、选中方法、跨语言正负例和可比较条件下的反馈时间；检查少不等于覆盖更好。计数分开显示生产、测试、开发脚本、配置数据及文档；旧 CLOC 快照仅供历史对照。

## 固定历史索引

- [A 最终交付][a-delivery]、[B 最终交付][b-delivery]、[C 交付及 D 对照基点][d-base]。
- [Kimi 交接][d-handoff]及 [0fe2e04d 的 Changed 早期失败][d-early-changed]都只对应当时版本，不代表当前结果。
- [迁移详细历史及本机原证据索引][d-detail]。旧目录计数、旧工作区和历史运行只对应记录自身的 SHA，不能作为现行任务状态。

[d-current]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/51dd6a6c31e77f296528e58491def2bcc9767ada
[d-changed]: https://github.com/Bibibabibobi96/mass_spectrometry/actions/runs/47707210076
[d-push]: https://github.com/Bibibabibobi96/mass_spectrometry/actions/runs/48474194080
[d-previous]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/45271a166d05102dbd463cf3aaa4b6cb0d1981f0
[d-early-changed]: https://github.com/Bibibabibobi96/mass_spectrometry/actions/runs/47627866971/job/146013362602
[d-base]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/d904f3a56fcc0191838a639eab54d9f9cfc80026/docs/development/architecture-migration.md
[d-detail]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/eb212e7b5fa3eba701bb866cfe44a4ded35f3db4/docs/development/architecture-migration.md
[d-handoff]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/9a61e17dfbdd7c35e419331fa7b2fca4fa2259b1
[a-delivery]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/dad49d1c9049a5c3ba349003af4998d50ec9082e/docs/development/architecture-migration.md#L210
[b-delivery]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/78144e456f6141374853233e958b2b91723ea54f/docs/development/architecture-migration.md#L1896
