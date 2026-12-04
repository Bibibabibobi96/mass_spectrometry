# 架构迁移执行记录

本页是当前验收导航。固定提交的原记录和本机原始日志保留历次实现、失败及测试边界。

## 当前批次 D 检查点

- 任务分支 `task/architecture-migration-20261202`。本检查点的气流归属见 [`edd3aa5a`](https://github.com/Bibibabibobi96/mass_spectrometry/commit/edd3aa5af793b624bb357f057448bcc4144372dd)。规范表代码见 [`a71808e36`](https://github.com/Bibibabibobi96/mass_spectrometry/commit/a71808e36b3d8fdf107eaf5fdfe4710d5aeb990e)。RF 代码见 [`8dcd2ba4`](https://github.com/Bibibabibobi96/mass_spectrometry/commit/8dcd2ba40027e4940e9c352fa0487367459ec9a7)。STEP 退役代码见 [`a2c86ff79`](https://github.com/Bibibabibobi96/mass_spectrometry/commit/a2c86ff796a73135d07071f0b15e257091660c1d)。D0–D6 及 DA01–DA24 状态见下表。
- D0 对照 [`d904f3a5`][d-base]，Kimi 交接 [`9a61e17d`][d-handoff]。完整 D-r4 的 D0–D6 和 DA01–DA24 继续执行。
- **尚无 D 最终验收候选。Repository 尚未放行。** 已知缺口关闭后，固定干净 SHA，先完成两种普通发行离仓、实际调用链、必要原生证据和逐项对账，再由 Dot 独立审核。仅获准的同一 SHA 可运行 Repository，改代码后须重新送审。
- 当前阻塞是 MR/OA 等生产链职责与跨语言分派、最终规范载荷清单、真实连续 Fly、商业 OA 求解，以及同 SHA 的双发行、CAD 重开和最终门禁。初次定向分层检查 431 条诊断，早期复筛 401 条，去重后 196 个源码行／导入／执行点或 184 对源码与 owner。早一轮工作区重跑记录 391 条。最新轻量源码复扫仍失败，363 条不同诊断、83 份文件、8.275 s，明细见本机 `d-current-retirement-boundary-2265d1ef3.json`。跟踪中的追踪输入在隔离树已验证 reference 真实计算与 Store，以及 OA schema 4 作者与六面零法向边界。独立 RF、OA–TOF 和 RF+OA 的原生几何纯投影有定向证据。OA–TOF 加／不加 RF 的物理事实和 GEM 前后哈希一致。中立几何在 CAD 与 COMSOL 的 45 个成员一致。原生准备模型、场选择、受管 geometry build 与两路发行仍未闭合。继续逐项核实际依赖。明细见 `retirement-layer-recheck-adb926d52.{json,log}`，包含本机代码输入哈希。
- 远端 Changed `47230803556` 已通过文档检查，仍失败于 RF 来源与架构清单及 MR 棱镜准入，Repository 被跳过。[RF 定向修复](https://github.com/Bibibabibobi96/mass_spectrometry/commit/64e7018188c20d0e9b8612d38fc6e01e0c5e6629)核对 8 份原 witness 来源，保留原始 SHA 和科学断言；架构清单按实际 Python 和跨语言消费者选测。独立定向 2 项通过，原始和便携记录的两求解器实际 manifest 哈希均对账；双发行仍待。MR 棱镜与 OA–MR 冻结导入另随装配合同核对。原日志及补丁证据为本机 `github-changed-47230803556-failed.log`、`rf-changed-70d316-evidence/`。[远端 Changed](https://github.com/Bibibabibobi96/mass_spectrometry/actions/runs/47230803556)
- [双锥数值网格阶段](https://github.com/Bibibabibobi96/mass_spectrometry/commit/0d3621484b293180f70bb6c4ea9cdbe01faf999c)将 PA 网格与坐标平移归入 SIMION adapter，旧 compiler 调用同一实现并计入构建来源 SHA。6 项软件用例及 1 项选测回归通过，默认和非默认外域的 GEM 逐字节一致。新叶单路径 Changed 计划选到实际双锥消费者。SDS 应用和现有生产 backend 的其余退役仍待集成。本机证据 `dual-cone-grid-leaf-evidence.json`。
- [MR 棱镜准入定向修复](https://github.com/Bibibabibobi96/mass_spectrometry/commit/9649ac6fe5fdb7a8fd611c08d58cfefb9f38194f)复用已有 v2 夹具，原失败方法与六类负例通过。Changed PlanOnly 明确选择装配合同及仪器装配。本机原始记录 `prism-admission-70d316-targeted-v4.log`。OA–MR 冻结导入仍需现行装配和轨迹合同。
- 远端 Changed `47233143609` 越过 RF 历史来源对账，首次已安装 `msplatform --help` 在重定向 CP1252 控制台因五处损坏标签失败。[CLI 标签修复](https://github.com/Bibibabobi96/mass_spectrometry/commit/d359908e6942dd6ea5991e6c5a99d354a0805dd5)复现原 UnicodeEncodeError 后，用普通 wheel 安装，在源码树外以 CP1252 启动 CLI，根帮助及五个命令帮助均退出 0。该证据只覆盖帮助命令，完整双发行仍待。见本机 `cli-help-cp1252-wheel-bea4aef0b/`。[远端 Changed](https://github.com/Bibibabibobi96/mass_spectrometry/actions/runs/47233143609)
- [COMSOL 气流恢复准入](https://github.com/Bibibabibobi96/mass_spectrometry/commit/cb1f8b7c3151093da699d3ad3c24d5fc235c73de)以共有完成校验认证 `solve_gas_flow` 的实际退出及租约释放，并要求原已发布模型成员。恢复合同的两版 wire 共 20 个子例通过，此外部件原用例及软件替身下的实际 Store 出版与失败接续通过。Changed 单文件计划命中两处真实合同测试。未启动 COMSOL/MATLAB。见本机 `gas-resume-cloud-integration-12fcab9d4.log`、`gas-resume-public-owner-12fcab9d4.log`、`gas-resume-leaf-changed-plan.json`。
- [参考研究输入迁移](https://github.com/Bibibabibobi96/mass_spectrometry/commit/7b0ebb0a30fb4afe82052b906487cd4df62acc2e)将四份 TOML 逐字节迁至 `research/reference_trace/inputs`，同步研究请求、安装源清单和 Changed。源码树外的 `run-batch` 对两组研究各跑两点，终点时钟、位置和速度均通过解析匀加速及探测面交点对账。源清单验证新文件存在及旧路径缺席。原混合解析器的 native 消费者和普通双发行仍待。见本机 `reference-inputs-d3c251-evidence/`。
- [中立多边形谓词](https://github.com/Bibibabibobi96/mass_spectrometry/commit/be46d6bde100e98e7f21a6514675fff0e43547d6)由 `contracts.polygon_geometry` 唯一提供，MR 事件分析、网格编译与部件形状查询均使用同一数值实现。三函数 AST 相同，定向 6 项通过，覆盖边缘／孔、真实分析／编译和旧导入拒绝。冻结源码清单随 owner 变化，几何公差保持。见本机 `polygon-geometry-8e923b348-evidence.json`。
- 后续范围保持 M06–M08、完整 2D/3D、高级 AMR、自洽求解及新调度平台留待单独授权。普通推送只到任务跟踪分支，历史和研究产物保留。

- [封存 COMSOL 场来源核验](https://github.com/Bibibabibobi96/mass_spectrometry/commit/2beea22706ea1d5cb9d4cd2dca63973680e85a0d)迁至 `results.comsol_field_source`。普通场导出、标量采样、分区工作台和标量追踪使用同一只读实现。61 个不同用例最终通过，0 跳过，共 66 次调用。首轮五个标量追踪夹具未接收新参数，修正后通过。包括实际封存回执与篡改拒绝；未启动 COMSOL。见本机 `C:/Users/Liao/msd6/comsol-source-reader-stage-{tests,fixture-retry}.log` 和单文件 Changed 计划。DA08、DA14 仍为部分核验。
- [Wehnelt 显式构建入口](https://github.com/Bibibabibobi96/mass_spectrometry/commit/e0df203815b687d75fd90db540dc76994b0789e0)保留具名能力和未求解三阶段模型，经 `wehnelt-build-only --baseline ... --numerical-modes ... --particle-count ...` 接到同一 Store。旧执行 profile 已删除，旧 `--compiled-inputs` 拒绝，EI 技术实现与配置保持原状。11 个合同用例通过，受管惰性子进程与旧参数负例复验通过。双发行与商业复验待做。单文件计划见本机 `C:/Users/Liao/msd6/wehnelt-explicit-plan.json`。DA07、DA19 仍为部分核验。
- 公共 CAD 按需从仓库几何权威生成单一 STEP，部件用本地坐标，整机用实际位姿，保留内部层级。正常导出无需商业工具、原生模型或模拟产物。独立检出 `a457e3b255db37ca35fc7921b8870b22765e2231` 的 MR 工程冷读为 45 个实体、8 张薄面、40 条样条，见本机 `C:/Users/Liao/msd6/cad-mr-engineering-a457e3b/{inspect,exact}.log`。该工程冷读是隔离历史见证，现行公共 STEP 使用仓库解析几何。已保存 OA MPH 的专用几何未证明同源替换。先前商业冷开保留为原诊断版本证据。

- 当前发行基底的 OA 质量扫描示例修正了外部示例名，并同步引用它的 TOML 字节哈希。装配身份和原 3＋2 粒子保持。普通 wheel 在源码树外公开读取全部 5 个具名示例，随后解析作者 TOML 并核对粒子 ID 1–5。严格身份错配仍拒绝。源树外安装证据见本机 `C:/Users/Liao/msd6/d-mass-scan-wheel-9dffe01/offcheckout.log`，主工作区 v4 质量扫描两项定向通过。最终双发行仍待。

- [IP–Prism 距离场](https://github.com/Bibibabibobi96/mass_spectrometry/commit/016cb1c519a01170d2cfb8c5dfdf45bef2e73d8e)由应用提供已解析的几何切片，绘图冷进程无组件依赖。三类图像与旧图 RGBA 字节一致，8 个软件用例通过。 [记录焦点图](https://github.com/Bibibabibobi96/mass_spectrometry/commit/934a3f5d9f9aede15c59e57bde5d645d24ec68c9)交由应用调用同一 `export_figures`，保留图名、两格式、缺值和失败关闭行为。隔离验证共 10 个不同用例最终通过，0 跳过，含真实 CLI/Store 冷读和失败记录只读。两条 Changed 单文件计划命中实际测试。见本机 `C:/Users/Liao/msd6/ip-distance-field-isolated-{cold-,}a7a479d.log` 和 `ip-focus-export-isolated-{store-retry-,}016cb1c.log`。

- [唯一 STEP 出口](https://github.com/Bibibabibobi96/mass_spectrometry/commit/a2c86ff796a73135d07071f0b15e257091660c1d)使用仓库解析几何、Component 本地坐标和 Assembly 实际位姿。OA 已存 MPH 与 MR 商业写出入口、worker 和供应商保存胶水退出，旧交付按原记录读取。隔离源码定向 75 项通过，0 跳过，57.312 s。固定普通 wheel 在源码树外各发布并冷读一个 EI、RF＋OA＋TOF STEP，2／77 个具名成员，整机含 5 张理想薄面。8 个退出模块、5 项退出资源和 2 个旧 CLI 实测缺席。参考追踪禁用 CAD 执行、内核和查看器后与解析解对账通过。初次诊断额外封锁公共 CAD 请求类型，确认分派仍导入纯 Python 请求类型，原日志保留。未启动商业工具；最终同版双发行与符合 D 原判据的商业冷读仍待验。见 本机 `C:/Users/Liao/msd6/d-cad-retire-wheel-a2c86ff79/`、`cad-retirement-fixed-stage-tests.log`。

- RF L1 四个科学函数归 RF Component，AST 与原实现逐个相同。旧 analysis 模块已删除。主工作区 8 个定向测试通过，0 跳过，含真实受管软件 N100 三阶段与数值逐值核对。隔离发布基底上 6 个方法及离仓预检通过；另一个测试的旧目录缺席断言在修改前后均失败，保留原断言与结果。见本机 `C:/Users/Liao/msd6/rf-l1-scientific-owner/`、`rf-l1-scientific-owner-isolated-ee5.log` 和 `rf-l1-baseline-retirement-assertion.log`。DA08、DA19 仍部分核验。

- [RF 事件](https://github.com/Bibibabibobi96/mass_spectrometry/commit/f1d5c4e5220818f257872d8fe26c1b06f2ae6f8c)经应用调用同一 Component 协议，结果层只解码合同。[RF 数值对照](https://github.com/Bibibabibobi96/mass_spectrometry/commit/8dcd2ba40027e4940e9c352fa0487367459ec9a7)在应用核配对来源身份，结果层读取并核对记录。固定隔离检出最终 12 个不同方法通过，0 跳过，共 13 次执行。首轮有一次装载语法错误，另一次 Store 子进程误从在途树导入，固定来源后通过。四个 Changed 单路径选中实际 RF 用例。较早已发布结构检查仍记录事件应用的三条 SIMION ION11 读入诊断，本机现行规则的定向检查通过，待最终候选复核。见本机 `C:/Users/Liao/msd6/rf-event-owner-fixed-tests.log`、`rf-numerical-convergence-owner-{fixed,store-retry}.log` 和 `rf-current-readers-selected.log`。

- [OA 和 MR 规范表](https://github.com/Bibibabibobi96/mass_spectrometry/commit/a71808e36b3d8fdf107eaf5fdfe4710d5aeb990e)在隔离检出最终 11 个不同方法通过，0 跳过，共 18 次执行。MR 归档缺少普通 FileRecord 的存在标志，定向纠正后冷读通过。OA 工作树原受管比较失败续跑重用同字节，斜率三个 N100 工况通过。冻结旧 CSV 历史读入仍核原科学身份，原物理常数不同时拒绝复用。双发行最终候选待验。

- [气流应用归属](https://github.com/Bibibabibobi96/mass_spectrometry/commit/edd3aa5af793b624bb357f057448bcc4144372dd)的固定隔离检出 8 个正反例通过，0 跳过，3.563 s。本机另用同一应用和技术执行的真实软件替身证明已存失败 MPH 重导出，49.675 s。原恢复读取和 native 执行函数 AST 保持，业务边界不授予商业求解资格。证据见 `C:/Users/Liao/msd6/comsol-gas-owner-evidence.json`。

### D0–D6 状态

| 阶段 | 当前状态 | 下一验收动作 |
|---|---|---|
| D0 基线与接手 | 原始清单通过固定 Git 内容 SHA 核验。干净 `a9eea6ce4` 的现行归属清单 1,591 项，重新生成和核对通过 | 候选冻结后重新验证现行清单并更新逐链实际消费者账 |
| D1 公共科学合同 | 常量、N₂、物种和连续出生有定向证据 | 最终发行复验和原生能力边界 |
| D2 装配与技术适配 | 分体装配、STEP 与多条 field/trace 接缝已切换 | 逐条清退剩余真实技术依赖，验证同版原生消费 |
| D3 公共计算和实际退役 | 已发布独立 IP 计算、整批重放、Store 出版恢复与 RF 六个具名执行入口。MR 工作点迭代与评估由当前应用选择 | 核 OA 理论／峰分析与 PA 家族的实际旧执行，核 RF 静态场两端同版原生，再核现行说明和双发行实际分派 |
| D4 规范数据与分析 | OA 截断、IP 母群、MR–IP 棱镜场和 RF 三源质量响应采用规范表。RF 原生来源与事件、部分 OA 规范表仍在集成 | 核全体默认 writer、按需导出和恢复用途 |
| D5 正确选测 | 已按原故障和真实消费者做定向修复 | 同代码 Changed 及获准后的 Repository，分开记录成本和覆盖 |
| D6 最终交付 | 未完成，暂无正式候选 | 固定 SHA、普通双发行、必要商业验证、最终 CLOC、Dot 复核和同步 |

### DA01–DA24 逐项验收

状态描述当前 D 证据范围。下文的本机证据名相对于 [本机证据定位](#本机证据定位) 中的 D 根，另有标注的除外。

| 编号 | 状态 | 已证实事项 | 待验事项 | 证据出处 |
|---|---|---|---|---|
| DA01 | 部分核验 | C0 实测和历史 observer 原件可复查。C-F02、03、04、07、08 有定向纠正 | C-F01 商业闭环、C-F05 最终文档和 C-F06 IP 原生边界；完成 C 原 CA 对照 | [C 记录][c-delivery]、`c0-field-validation/`（C 根）、`gate-d5-repository-followup/` |
| DA02 | 部分核验 | AMU/e 跨语言同源，N₂ 以 0.364 nm 现行科学输入冻结；三类粒子保持身份与有符号电荷 | 同版发行和支持域原生复验。历史 0.370 nm 保留在原记录 | [C 记录][c-delivery]、[D 详细记录][d-detail]、`direct-native-input-contracts/` |
| DA03 | 部分核验 | Component 预检、STEP 准入及不支持输入有明确拒绝。八项目注册表重建并校验，20 项通过。工作树 MR 声明已指向实际 `mr-condition-grid` 的 `condition_grid` | 固定候选实查各域实现、主机可用性和验证范围 | [组件发现提交][d-capability-gaps]、`capability-descriptor-gaps-worktree-check.log`、`native-assembly-current-contract/` |
| DA04 | 部分核验 | OA 二区解析场与 DOP853 已同独立运动学对账。原 100 Th 焦距检查仍失败并阻止二区比较。有界独立二区比较为目标未达。已发布具名三区调节量、搜索与稳健性比较，按 Store 身份与显式审批读取上游并拒绝未经授权的后继 | 固定发行、边缘场和商业精度分别验证。定向结果不代表原研究通过 | [OA 理想场发布][d-oa-ideal]、`oa-named-calculation-cut-plan/stage-source-targeted-v3.log`、`oa-named-design-apps/manifest.json` |
| DA05 | 部分核验 | 同源 45 成员及粒子 1–3。整机粗 PA 两档实际 Refine 后独立冷读 86 个电位。TOF 和 OA 局部两档从同背景重求完成。SIMION v7 冷开实际命中背景、OA、TOF 三槽，核对五个原位栅节点。单栅小试实际切换 PA、穿栅并撞实板 | 完整五栅运行未到接缝或栅面。两端同版的实际贯通与耦合证据仍待验 | `five-grid-background-cold-audit/execution.json`、`five-grid-simion-local-tof-refine-v2/{freeze,execution}.json`、`five-grid-simion-local-oa-refine-v1/freeze.json`、`five-grid-simion-public-trace-v7/freeze.json` |
| DA06 | 部分核验 | 已迁移多条 CAD、COMSOL 和 SIMION 技术消费者。RF 网格报告和 GUI 种子已按职责迁移。工作区移除 `msplatform.workflows` 及其打包规则。两处 COMSOL 旧路径匹配均为原始源码哈希和模型来源核验，当前重新提取执行新运行冻结的当前适配器 已发布 RF 六个 worker 从当前安装资源冻结命令。仍保留其他链实际调用的旧目录。 配对场 identity 与采样投影逐字节迁至 SIMION adapter，唯一消费者已切换。主工作区 analytic ground 资源由唯一应用冻结，7 项定向通过；未固定发布。 已发布 OA 的四个 PA0、几何及当前资源由应用持有到 Store 发布结束。SIMION 适配器使用显式记录，四槽构建、冷开和观察顺序保持。COMSOL 已存模型、装配几何和飞行身份也由应用守护至 Store 发布，11 项定向通过；本次未重跑 COMSOL。SIMION 五个几何／计划／产物数据类型迁到 `adapters.simion.model_types`，8 项定向通过。IOB 坐标投影由单一 SIMION 技术叶实现，五个实际消费者切换。12 项通过，覆盖真实 RF+OA 几何、坐标旋转及冻结来源篡改。`CompiledPreparedModel` 同归此技术类型模块。旧 `backends.simion.artifacts` 已移除，字段、解析和原字节语义保持。十项定向通过（27.278 s，0 skip），覆盖模型冷读、实际场准入和被篡改的算子与来源。SIMION Program 质量规则由追踪和配对脉冲四处调用共享，现绑定追踪复用与脉冲分派指纹。五项定向通过，质量范围不变。其他旧生产模块仍待迁移。 SIMION 开孔离散、OA 几何投影和 GEM 渲染归 adapter，函数 AST 不变。组件声明和实际调用同步切换，18 项软件测试通过（0 跳过，1.838 s），3 个旧模块路径缺席。 OA–TOF 几何解析和 SIMION 数值投影迁至现行应用与适配器。旧解析和投影入口拒绝导入。22 项软件测试通过（含随新归属复验的 20 项，0 跳过，1.233 s），固定几何和两端既有基准相同。 | 固定 SHA 清查 Python、内嵌脚本及 MATLAB/Lua 发布资源；两路发行均验证禁用命名空间和旧路径 | [RF 网格检查提交][d-rf-mesh]、[RF GUI 种子提交][d-rf-gui-seed]、`simion-native-compiler-cut/`、`mr-named-offcheckout-source-copy.log`（源码复制 5 项，通过；发行待验）、[RF 执行资源][d-rf-six-workers]、`rf-six-worker-isolated-installed-hook-targeted.log`、[配对投影提交][d-paired-static-identity]、`analytic-ground-current-admission-and-layer.log`、[OA 源守护][d-oa-saved-source-guard]、`oa-sampling-boundary-ast.json`、[COMSOL 源守护][d-oa-comsol-source-guard]、本机 `oa-comsol-sampling-fixed-app-guard.log`、[SIMION 类型归属][d-simion-model-types]、本机 `simion-types-subset-evidence/fixed-06ea1bda7.log`、[IOB 坐标投影][d-simion-iob-placement]、本机 `simion-iob-placement-evidence/`、[prepared-model 归属][d-simion-prepared-type]、本机 `simion-prepared-type-actual-contracts.log`、`simion-prepared-type-file-plan-v2.json`、[Program 质量规则][d-simion-program-quality]、本机 `simion-program-quality-{fixed-integration.log,file-plan.json}`、[SIMION 几何提交][d-simion-aperture]、本机 `simion-aperture-geometry-current-test.log`、`simion-aperture-geometry-module-absence.log` 和 `simion-aperture-geometry-changed-request.json`、[OA–TOF 解析提交][d-oa-resolved-projection]、本机 `oa-current-resolver-stage-tests.log` 与 `oa-current-resolver-changed.json` |
| DA07 | 部分核验 | [已发布代码][d-code]有参考、OA、RF、CAD、气场等公开入口。两端 RF 有限显式请求经真实 CLI 和 Store 消费受控软件 worker。[OA 纵向闭合][d-oa-longitudinal]公开 Store 入口保留三轴输入和诊断公式，旧模块不能启动，定向 11 项通过。本机 `5e6df8c8` 的 MR 具名镜族及 Stripe 分派、重型入口准入 2 项通过（13.751 s）。镜族旧运行标签在本机现行准入拒绝 [独立 IP 入口][d-ip-native-replay]提供具名计算和整批重放，已切换公开 CLI 与实际 PowerShell。 [IP GUI][d-ip-gui-replay]两种具名请求分别准备独立工作台和冷读已完成回放。 本机 OA 已存轨迹具名 CLI 真实冷读成功；SIMION 轴场已有适配器定向接线证据。 RF 公开有限传输、接口、质量过滤及受管 L1 已切换具名请求。OA 工作树的 `oa-saved-axis-field` 的 COMSOL、SIMION 分派 已通过真实离仓 CLI 冷读和 Store 发布，两端均未求解。 [已整合 OA 代码][d-oa-saved-observations]有 `oa-cross-solver-reanalysis`、`oa-saved-trajectory`、`oa-saved-axis-field`、`oa-saved-vector-field`。用 18／52／97 号粒子离仓运行实际历史重分析，发布三份报告。。RF 数值收敛与三源响应通过具名 calculate 请求进入原应用，CLI 参数和产物保持。4 项真实 Store 软件定向通过，0 跳过，47.666 s | 退出剩余父容器和同义入口。OA 已存模型和 MR 商业 CAD 写出已退出，独立 STEP 由公共请求执行；镜族已由 `mr-mirror-family` 读取显式物理合同，exact-K 与 Stripe 消费同一个当前读入。MR 步长诊断已发布 `mr-timestep-convergence`。显式三份来源经真实 API 与 CLI 写入各自的 Store，结果逐值一致，只有新产品状态和解释更新。MR 束团脉冲调度经具名 CLI 与 API 使用公共 Store。对应旧 Study 选项及旧后端调度入口已退出。N100 调度仍在 1.803 µs 关脉冲，完整 JSON 逐字节一致。14 个定向用例通过，无跳过。原源生成器和其余三项 Study 操作尚待退役。隔离诊断树的 OA–TOF／RF＋OA–TOF（SIMION）和 OA–TOF（COMSOL）均经公开 validate 完成科学编译，仍标记 native_verified=false。冻结作者、公开计算分派及 Store 失败关闭五项通过。隔离树四个装配与连接 CLI 及被替代旧模块拒绝已定向，来源篡改拒绝，局部 PA 结构种子负例复验通过。固定发行的实际分派、RF 有限原生和 MR 原生整链待验 固定检出不含旧 IP 模块；普通双发行及真实 SIMION 待验。 真实 GUI Load/Fly 待验。 OA 轴场和矢量五叶的完整现行 Store 组合与旧原生调度退役待验。 | `oa-longitudinal-isolated-owner.log`、`rf-finite-current-direct-inert/freeze.json`、`rf-finite-native-leaves/release-manifest.json`、`mr-mirror-named-owner-v2/{freeze.json,targeted.log}`、`ip-native-calculation-fixed-stage-targeted.log`、`ip-gui-public-dispatch-focused.log`、本机 `C:/Users/Liao/msd6/oa-saved-trajectory-native-tags/invocation.json`、[RF 执行][d-rf-six-workers]、[现行声明][d-rf-direct-declarations]、[MR CAD 具名入口][d-mr-cad-current]、`mr-cad-isolated-evidence.json`、[镜族具名入口][d-mr-family-current]、`mr-mirror-current-evidence.json`、[MR 步长诊断][d-mr-timestep-current]、本机 `mr-timestep-{current-evidence,scientific-parity,current-changed-plan}.json`、[束团调度][d-mr-bunch-schedule]、本机 `C:/Users/Liao/msd6/mr-bunch-stage-{evidence,parity,current-plan}.json`、本机 `mr-mirror-fixed-integration-fd12abd03.log`、本机 `oa-axis-{comsol-managed,simion-managed-classified}/invocation.json`、本机 `oa-recorded-current-offcheckout/{invocation,stdout}.json`、本机 `C:/Users/Liao/msd6/trace-leaf-logs/native-current-*.json` 与 `native-current-public-contract-v1.log`、本机 `assembly-connection-slice-{four-cli,old-entry}.log` 和 `trace-leaf-logs/assembly-connection-authoring-geometry-recheck.log`、[RF 公开请求](https://github.com/Bibibabibobi96/mass_spectrometry/commit/b80c1650240cc47ed4f9210c0f97962813652ee1)、本机 `C:/Users/Liao/msd6/rf-typed-recorded-request-{fixed,selected}.log` |
| DA08 | 部分核验 | EI／Wehnelt 共用严格 JSON，50 项通过。气场 CLI 使用显式 Store，7 项通过。MR 二区复用 OA 理想场，9 项通过。双锥工作区由应用只解析一次源位姿，SIMION 输入和规范结果共用同一位姿。双锥隔离检出中，应用将已准入的气场和来源记录交给 SIMION 编码器，同一编码器也服务显式气场转换。四阶段 Store 软件回放通过（21.168 s），保留原缺转接错误。主工作区四个定向用例分别通过，覆盖 CLI 字节对账、跨 Store、坏源拒绝和保存场输入。均未启动商业求解。纯形状查询在源码树外禁止 Assembly 导入仍通过，MR 几何继续使用同一多边形判据。工作树单独 IP 准备已在冷子进程封锁 Assembly 和 MR；组合渲染继续消费同一 MR 几何生成器。IP 场数学与图形冷进程封锁 Component、Assembly 导入，实际拟合及绘制通过。IP 提取力由组件给出 E5/E14 平面，纯数值核和绘图各有唯一归属，六张规范表逐值保持。15 项定向通过，冻结包移除原作者目录后仍通过四源码身份检查。应用解析坐标和截面，三种原生已记录来源输出的 PNG、Parquet 及科学摘要与基线对账一致。RF 独立编译对默认／显式驱动只认证一次，7 项定向通过 有序组件名与轨迹时钟／脉冲验证由公共 Assembly 和合同实现，原动态 phase=0 技术限制保持。隔离现行旧调用共 16 项及主工作区现行调用 5 项通过。 OA–TOF 解析几何由 Component 单处校验，输入渲染和几何发布直接调用。迁移前后函数 AST 相同，20 项定向通过（0 跳过，0.302 s），含冻结输出字节和错误合同。单文件 Changed 只执行计划，选中 OA–TOF 静态和实测项目范围。 COMSOL 受封存标量导出由适配器单处读取。原采样绑定沿用其文件归属与数值校验，5 项定向通过（0 跳过，0.690 s），Changed 单文件计划核到 MR 静场实际测试。。RF 事件与同求解器数值对照移除两条结果层反向依赖，保持合同冷读、单一科学验证和配对源准入。MR 镜族两轮 L1 顺序调度由现有镜族应用与 L0 共用。Component 保留排名、Gamma 续接及科学失败。隔离 8 项通过，0 跳过，含真实 Python 进程的 L0 和 L1 与实际受管接线。COMSOL 气流应用持有准入、阶段预算、来源保护与发布，适配器保留原执行和失败模型重开。适配器和包级旧写出入口均拒绝 | OA、RF 局部投影和 MR 装配仍需在上游消费已准入的几何事实。IP 原生完整切换与固定发行待验。固定基底仍接受气流旧编译输入，随当前作者准入清退。气流技术执行内职责仍待切分 | [JSON 共享发布][d-json]、[气场 Store 变更][d-gas-store]、[MR 二区理想场][d-mr-shared-focus]、`sealed-comsol-source-reader-stage.log`、`dual-cone-placement-current-store.log`、`sds-current-store-gas-seam.log`、 本机 `C:/Users/Liao/msd6/sds-current-main-runtime-{handoff,cli-negative}.log`、[形状查询][d-component-polygon]、`component-shape-ownership-isolated.log`、[IP 几何归属][d-ip-gem-owner]、`ip-gem-adapter-isolated-evidence.json`、`ip-shape-query-no-assembly.log`、[IP 场诊断分层][d-ip-field-boundary]、`ip-field-boundary-{current-parity.json,provenance-final-tests.log}`、`rf-prepared-once-final.log`、[追踪基本合同][d-trace-author-contracts]、本机 `C:/Users/Liao/msd6/trace-author-contracts-evidence/`、`current-trace-timing-and-identity-sync.log`、[IP 提取力归属][d-ip-force-owners]、本机 `ip-force-owner-{values-final,frozen-final}.log`、[几何校验提交][d-oa-resolved-validator]、本机 `oa-geometry-validation-stage.log` 和 `oa-geometry-validation-changed-plan.json`、[标量导出读取提交][d-static-export-reader]、本机 `static-export-reader-stage-tests-v2.log` 和 `static-export-reader-stage-changed.json`、[RF 事件](https://github.com/Bibibabibobi96/mass_spectrometry/commit/f1d5c4e5220818f257872d8fe26c1b06f2ae6f8c)、[RF 数值对照](https://github.com/Bibibabibobi96/mass_spectrometry/commit/8dcd2ba40027e4940e9c352fa0487367459ec9a7)、[镜族调度](https://github.com/Bibibabibobi96/mass_spectrometry/commit/332be508fed87616f3df3422c2369fe474dc2ee2)、本机 `C:/Users/Liao/msd6/mr-l1-dispatch-fixed-{software,process,selection}.log`、[气流应用归属](https://github.com/Bibibabibobi96/mass_spectrometry/commit/edd3aa5af793b624bb357f057448bcc4144372dd)、本机 `C:/Users/Liao/msd6/comsol-gas-owner-{fixed-software,fixed-cli,fixed-selected}.log` |
| DA09 | 部分核验 | IP–Prism 旧局部几何、网格生产器已发布退役。原记录孔径比较、局部场图和旧入口拒绝在两次隔离验证共 25 项通过。本机 MR 旧工作点、重建、镜族和接口模块已实删，旧工作点 runner 102 项通过，另外两项陈旧夹具修正后复验通过。固定普通 wheel 的 OA 保存模型与 MR 商业写出旧入口均拒绝 | 剩余旧 IP–Prism 记录与原生重开编排、MR 原生科学控制及同义入口需切换。固定候选双安装逐项核实 | [IP 冻结读取][d-ip-frozen-runtime]、[IP–Prism 几何退役][d-ip-prism-leaf]、[网格退役][d-ip-prism-mesh]、`prism-aperture-retirement-stage.log`、`prism-mesh-retirement-stage.log`、`d_mr_workpoint_actions_runner{,_retry}.log`、[STEP 退役](https://github.com/Bibibabibobi96/mass_spectrometry/commit/a2c86ff796a73135d07071f0b15e257091660c1d)、本机 `C:/Users/Liao/msd6/d-cad-retire-wheel-a2c86ff79/` |
| DA10 | 部分核验 | 通用重释 writer 与旧参数退出，保留原出生、粒子 ID 和合法原批复用 | 同版真实连续原生与双安装重释负例 | [接手提交][d-handoff]、[C 记录][c-delivery]、`current-oa-tof-native-v4/` |
| DA11 | 部分核验 | `particle_release`、追踪动词、MATLAB RF 自有字段及探测器角色已有定向 | 所有现行自有名称逐域核对；只读冻结数据和第三方固定 ABI 精确列账 | [C 记录][c-delivery]、[D 详细记录][d-detail] |
| DA12 | 部分核验 | 规范粒子、IP 工程观测、谱、配对观察与 RF 产品逐步类型化，SQLite 仍为索引及控制 RF 接口评估由具名请求消费已记录来源并经 Store 发布，保留独立的科学失败状态。同求解器 census 通过公共显式 CSV 读取唯一 Parquet。已发布阶段定向 6 项通过，0 跳过，13.159 s，含真实 CLI 和旧入口负例。 | 最终核对原生 wire、出生/终态/采样完整性及局部观测的出入 | [OA 截断发布][d-truncation]、`d4-canonical-rf-mr-managed-v4/`、`agent5-rf-native-response-products-release.json`、[RF 评估代码][d-rf-assessment-store]、本机 `rf-current-assessment-stage-fixed.log` 和 `rf-current-assessment-stage-changed.json` |
| DA13 | 部分核验 | MR 实测轴向与 L1 响应数学对账。OA 线性控制族与有界设计变体移到 Assembly。非线性焦点保留五点纯推导，两条无来源绑定的研究准入已删除，阶段定向 12 项通过，历史冷读保留。新场选择在本机公共 `calculate` 发布一份 scores Parquet | 用户确认非线性焦点研究执行缺资格。OA 两区新保存身份和旧封存冷读已区分。阶段 12 通过、2 项因基准缺 stage wire 错误，两条公开路径在集成工作树用软件 worker 复验通过，实际商业求解仍待验 | [OA 物理控制提交][d-oa-physical-control]、[非线性准入退役][d-oa-nonlinear-admission]、`nonlinear-control-admission-retirement/stage-targeted.log`、`oa-source-control-closure/manifest.json`、[新保存身份][d-oa-saved-identity]、`oa-two-zone-current-saved-identity-{stage,integrated-owner}.log` |
| DA14 | 部分核验 | Run 并发登记和 OA COMSOL 受管目录已发布。本机 COMSOL 超额失败阶段可受控重放，冷开原 MPH。阶段策略严格 JSON 7 项通过。共享 Store 恢复按已封存回执区分自产与借用阶段，独立检出 2 项、真实配对软件回放 2 项通过。已发布现行场与 PA 消费者接同一阶段回执解码。原格式与严格 v2 正反例通过，真实短进程成功、失败、中断及实际发布恢复已验证，保留首轮三条缺精确版本的夹具失败，修正后三项通过。IP–MR Lua 单独尾段仍未测。RF 相位与 OA 截断共用现有执行 owner 的记录分析发布，覆盖输入锁、预算、取消、首错和拒绝覆盖。工作区 MR 独立发布 PA 家族，v3 工况向迭代、筛查和连续飞行传同一已发布身份。定向软件验证覆盖保留源资产、拒绝异源或篡改、停止后保留首错，具名资源切换后 24 + 3 项通过 现行独立 IP 使用共享 v2 执行。真实软件发布和重放涵盖中断、篡改拒绝、活写者、失败保留与复用来源回收保护。 GUI 回放使用公共来源准入及恢复；软件验证发布后回收保留实际 ready 基线，历史输入按原证据核验。 配对场隔离 3 项（78.807 s），确认 GEM 不符拒绝、实际 Store 的 miss／hit／缺件局部重算与旧叶无法启动。RF checkpoint 的显式前后级惰性路径和坏来源拒绝已验证。 MR 两个私有恢复子命令及包装已删除，共用 `recover-store-stage`。实际 Store 成功幂等、失败保留、发布中断复验及错误 mode 拒绝通过。CAD 测试由旧 package 字段改为验证现行 v2 模式、预算与冻结 action，原方法复验通过。 本机隔离整合树中，配对静场已发布样本准入通过，公开配对脉冲 prepare 保留 100 个粒子的原始顺序。PA Store 的复用、缺件与篡改拒绝、中断恢复 5 项定向通过；配对与 PA 其余生产调用仍在整合。 | RF interface assessment 在工作树已接同一 owner，阶段检出缺现行 schema 2 的模式 validator；发布须与 RF 模式编译及读取共同切换。固定候选复验；MR 商业 PA 生成与真实连续计算未运行，历史不合格结论保留 5000 软件记录原分区 715，复用 1／3／5／6／7，重做 2／4／8；商业飞行未运行。 GUI 对照尚无商业实跑。 | [登记提交][d-store]、[策略读取][d-stage-policy-json]、`store-recovery-produced-borrowed-frozen-stage.log`、`paired-scope-holds-borrowed-store-recovery-v2.log`、[共同分析发布][d-recorded-analysis]、`rf-phase-shared-publication-isolated.log`、`recorded-analysis-three-closures-isolated.log`、[阶段回执读取][d-stage-wire-readers]、本机 `C:/Users/Liao/msd6/stage-wire-readers-evidence/validation.txt`、[v2 发布][d-stage-wire-writer]、`stage-wire-writer-isolated-{first,fixture-retry,alias-recovery}.log`、`mr-family-independent-public-targeted.log`、`mr-named-{assessment,phase}-targeted-v2.log`、`five-grid-comsol-pilot-coarser-mesh/terminal-publication-replay.json`、`ip-native-calculation-fixed-stage-targeted.log`、`ip-native-closure-fixed-unit-test.log`、`ip-native-ready-source-dependency-retry.log`、`ip-gui-closure-evidence.json`、`paired-identity-projection-leaf-63290.log`、`rf-stationary-checkpoint-closure-evidence.json`、[MR 共享恢复][d-mr-shared-recovery]、`mr-shared-recovery-c839-{focused,cad-mode,cad-mode-v2}.log`、本机 `paired-owner-static-store.log`、`paired-public-prepare-cli.log`、`pa-family-current-owner-focused.log` |
| DA15 | 最终未测 | 公共 CSV 发布时注册表与 MR Core 60 项通过。OA 截断、棱镜焦点与孔径、MR 筛查、PA 家族、工作点评估和四个 RF worker 单文件计划选到实际测试。IP 场表单文件计划明确派发当前 `ip_verify.ps1` 的真实消费者。配对场测试迁入 Assembly，独立检出 12 项通过。其余旧测试根已清空，独立检出 10 项通过、四次单文件计划选中实际 owner。工作树中 12 个配置脚本路径全部可解析，无旧配置执行槽。原 Changed 选测红项 4 项原样通过，另一组 3 项通过、1 项修复 RF Owner 输入漏选后定向通过 独立 IP 计算固定代码 19 项通过、0 skip，unittest 40.667 s，墙钟 43.058 s。单文件 PlanOnly 选中三项直接消费者模块。 GUI 迁移 10 次定向测试成功，0 skip；两次早期启动／测试环境故障保留并定向重试。单文件计划选中四个直接测试模块。 OA 真实选测入口接受已迁 Assembly 模块，12 项通过、0 skip，8.496 s；旧模块被拒绝。 RF 项目 Freshness 三结构通过，17 个 PowerShell 文件语法通过。57 项中 3 条旧行为断言失败，改为现行真实来源与前置校验后，原三处对应定向复验通过。装配工作树 41 个显式测试依赖均存在，11 个未跟踪，须与新脚本一起进候选。 隔离 OA 软件定向 33 项通过（40.799 s），公开注册 2 项通过，超时参数修订后的旧入口负例单测 1 项通过。单文件计划实际命中 5 个直接 OA 模块。早期远端 Changed 的 IP／单反射脚本路径与集成分类两项失败保留。[对应修复][d-changed-owner-scripts]按实际 catalog 读取脚本后，在真实 Git 检出的四个成功／故意失败子例及集成分类共 2 项通过（23.945 s）。同版远端复验仍待。 RF 静态场及 checkpoint 的固定检出公共定向 6 项通过（2.302 s）。Changed 计划点到三项静态场模块和一个 checkpoint 模块。 固定 OA 分箱 5 项（2.332 s）、独立静态取场准入 11 项（1.166 s）通过，0 skip。分箱结果单文件计划选中实际规范化合同。 | IP 几何单文件 Changed 计划确认 IP 和 MR 装配消费者；仍需同版 Changed 与获准后的 Repository。记录调用、唯一检查、重复、skip、wall 和环境 首轮启动参数未显式加入检出测试根，8 个测试模块加载错误保留。[远端 Changed][d-ip-remote-changed]另因四个未用导入失败，已定向修复，原受检 Python 路径 Ruff 与两条原用例通过（3.908 s）。 当前分层断言仍失败，最新一次定向 9.460 s。远端 Changed `47192868321` 在 `0fc4cbaa` 失败，Repository 跳过。对应 RF 实际诊断四分支及使用真实 MR 注册的原 Changed 选测在 [修复提交][d-changed-probe-fixtures] 定向复验通过（1.267 s、9.819 s），同版远端待验。 | `changed-select-*.json`、`recorded-output-changed-selection.log`、`mr-named-source-changed-routing-v2.log`、`rf-application-worker-changed-routing.log`、`changed-gate-{four-before,next-four}.log`、`changed-rf-domain-owner-exact-input.log`、`paired-test-move-frozen-changed-plan.json`、`retired-test-owners-isolated-stage.log`、`test-owner-isolated-*.json`、`retired-test-gate-catalog-file-closure.json`、`ip-field-typed-isolated-changed-plan.json`、`ip-gem-adapter-isolated-changed.json`、`changed-d904-to-9a61e17df.log`、`ip-native-calculation-fixed-stage.log`、`ip-native-calculation-fixed-stage-targeted.log`、`ip-native-calculation-fixed-changed.{json,log}`、`ip-native-calculation-fixed-ruff-and-batch-retry.log`、`ip-gui-public-adapter-plan.json`、`oa-migrated-selected-owner-real-partition.log`、`retirement-layer-recheck-63a77d478.log`、`rf-six-worker-{freshness-project,all-changed-ps-parse,hook-corrections}.log`、`rf-simion-{retired-test-corrections,volume-source-test-correction}.log`、`oa-recorded-current-closure-fixed-tests.log`、`oa-saved-fields-stage-changed.json`、`ip-gui-github-changed-47168970733.log`、`github-changed-47168970733-git-verified.log`、`rf-static-fixed-public-tests.log`、`rf-static-fixed-changed.json`、`oa-bins-fixed-public-tests.log`、`oa-bins-fixed-changed.json`、`oa-sampling-fixed-app-guard.log`、本机 `github-changed-47192868321-failed.log`、`installed-rf-primary-diagnostic-fixed.log`、`project-registry-live-profile-id-nested.log` |
| DA16 | 双发行未闭合 | 阶段普通 wheel 在源码树外完成参考追踪、冷读、错误 Run ID 拒绝，10 项定向通过；本机诊断树补 30 项精确旧安装路径负例。双发行共用探针已在工作区加入研究 TOML 两点 zip `run-batch`，确认展开顺序、作者和请求哈希、速度与位置解析解。离仓 editable 探针和隔离源码 CLI 均通过。两点终态位置最大绝对残差 `4.34e-18 m`，速度 `1.82e-12 m/s`。尚属源码证据 | 固定干净 SHA 的普通 wheel、sdist 重建 wheel 实跑完整适用范围、资源缺件与旧入口负例 | [冷读提交][d-trace]、`stage-trace-inspection/offcheckout-proof.json`、`installed-retired-owner-readiness/manifest.json`、本机 `installed-run-batch-zip-focused-final.log`、`reference-zipped-trace-stage-v1.evidence.json` |
| DA17 | 商业同版未验 | 五栅 COMSOL 与 SIMION 分别独立求两工况并从公共入口追踪。两端均为 3 条 unknown 终态、0 穿栅、0 命中，粒子在 OA 槽于 21.23–23.60 µs、80.051 µs 脉冲前结束。跨诊断版本终止位置差 6.70–11.84 µm，终止时间差绝对值 2.02–3.97 ns。固定诊断树 `c3e7fa10` 的公开 OA STEP 在 SolidWorks 2022 SP5 真实冷开，6 个具名实体、位姿逐项一致，体积差绝对值最大 `9.09×10⁻¹³ mm³`。原件未改，模板设置恢复且进程正常退出。历史 OA 模型实际只读重开，`dset1→sol1→std1` 为非空稳态解，九点 V/E 读出，与原 1,353 行轴场表对位，最大残差为 3.20×10⁻¹⁴ mm、5.00×10⁻¹² V、4.37×10⁻¹⁰ V/m（轴向），原件哈希一致，完整静态 ON 资格仍未知 本机诊断中 COMSOL 从同一封存 MPH 冷读 pdset1。18／52／97 各 1,443 行，三轴坐标、时间与历史逐值一致，原件哈希未变。SIMION 由相同四个封存 PA0 重建无源 IOB 并冷开，1,353 行坐标相同。单栅面点差 27,275.15 V/m，取样相差一 ULP 落在栅面两侧。 工作树两端 `oa-saved-axis-field` 各发 1,353 条观测。COMSOL 与原表各字段零残差。SIMION 坐标零残差，最大 Ez 差 27,275.15 V/m。栅面两侧均选槽 3，工作台与实例三分量逐值相同，中心节点 1,760 V 为电极。静态取场保留该差异。 已存 COMSOL `pdset1` 的历史 4,329 条轨迹观测逐值一致。联合矢量 CLI 的两端各 75 点（每粒子 25），历史坐标键和各自有符号 Ex/Ey/Ez 零残差。原工况、源文件和模型哈希保持，两端冷开而未求解。。固定普通 wheel 的 EI 与 RF＋OA＋TOF STEP 可由公开 API 冷读 | 缺实际贯通与原生焦点证据，最终同一候选的两端原生和商业 CAD 待验。隔离源码 OA 焦点软件链从公共入口运行，四阶段产物可冷读，同份请求四项复用且零重算，随后通过独立分析。惰性过程与 Lua 观察不授予商业资格。保留 v6 终态缺证及 v3／v4 输入保护原始证据 原生诊断树源身份见回执。五栅原时序贯通仍未验；轴场同点差不判等价或倒设阈值。 | `five-grid-comsol-public-trace-v4/freeze.json`、`five-grid-simion-public-trace-v7/freeze.json`、`five-grid-terminal-residuals-v7.json`、`five-grid-iob-source-byte-audit.json`、`cad-solidworks-v4-readback-comparison.json`、本机 `C:/Users/Liao/msd6/cad-solidworks-native-diagnostic-v4/evidence.json`、`oa-formal-axis-readonly-probe-20261204/{binding,command,evidence,input_before,input_after,axis-dense-comparison}.json`、本机 `C:/Users/Liao/msd6/oa-saved-trajectory-native-tags/historical-comparison.json`、`C:/Users/Liao/msd6/oa-axis-simion-proof-bound/{evidence.json,region-residuals.json,grid-plane.stdout.log}`、本机 `oa-axis-{comsol-managed,simion-managed-classified}/compare.json`、`oa-axis-signed-field-proof/probe.stdout.log`、本机 `oa-saved-trajectory-native-tags/historical-comparison.json`、`oa-saved-vector-managed-coordinates/{invocation,compare}.json`、本机 `C:/Users/Liao/msd6/d-cad-retire-wheel-a2c86ff79/` |
| DA18 | 部分核验 | 权威架构明确 SIMION 背景最低优先级，并区分局部取场窗与人工求解边界。文档检查 323 份、0 链接错误。已封存 OA 冷开日志核对 104 条断言、700 条观察。四槽实际选中 PA 的五个软件子场景通过 `0141c25f7` 的远端 Changed 首错是 OA PROJECT 的旧几何解析链接；已修正，并在同基底复验 323 份 Markdown，0 链接错误。 | 现行完整装配的原生覆盖及显式重叠 IP–MR 的冷开取场待验。固定发行复验当前文档和命令 | [优先级说明][d-simion-priority]、[取场窗说明][d-simion-window]、[实际 PA 校验][d-simion-probe]、`simion-pa-effective-priority/report.md`、本机 `oa-resolver-doc-link-0141c25f7-fixed.log` |
| DA19 | 台账待终验 | 旧根、入口、实际新 owner 与保留原因有阶段记录。已发布旧测试根、IP 旧几何叶、OA 旧纵向诊断执行模块及 SIMION 混合分批模块移除。六个 PowerShell 消费者已切分，分区与合并的离仓源码探针实际运行并拒绝旧模块。D0 原件与现行清单分别核验。本机 RF 的 SIMION／COMSOL 质量过滤 worker 已从缺少三个旧根的视图冻结并离仓启动 独立 IP 的四个旧执行模块、旧分批叶与旧 PowerShell 已退，现行适配器冻结新资源。 旧 IP GUI 两个执行模块已退，现行离仓源码探针可启动新 CLI 并拒绝两条旧模块。 RF 旧 campaign/研究执行与所在模块、脚本已按实际消费者退役。已存的 RF 旧证据只按冻结版本读，RF 静态场及其他组件仍需对账。 OA 旧诊断总控、两个可执行比较模块和旧 PowerShell 同步移除，当前注册只投影 Python 的显式来源比较。原命名仅保留精确历史读取，峰分析实际旧 owner 随后处理。 RF 静态场及 checkpoint 两个旧执行 owner 已退。配对两旧叶已退，完整配对 Store 链仍待切换。SIMION 类型切片的 17 项通过、三个真实旧 tracing 消费者尚未迁完，隔离补丁未进入任务分支。 MR 的 `run --study` 仍在，七类计算和其跨语言调用需一起切到具名入口。 | 一份固定 SHA 四列表，逐项对照真实调用与双安装正反例。MR 两个串行实际调度仍待退役 OA 已记录诊断总控已退役，仍需双发行的实际旧入口负例。 同版普通双发行仍待验。 | [D 详细记录][d-detail]、`mr-fixed-grid-closure/`、`rf-mass-filter-no-legacy-package-closure.log`、[旧测试根退役][d-test-roots]、[SIMION 分批][d-simion-batching]、`particle-batch-isolated-{unit-final-v2,recovery,rf-consumers,offcheckout-probe}.log`、`inventory-clean-a9eea6ce4b0a681476ec3624cf300047e0c49ba1.json`、[独立 IP 新入口与退役][d-ip-native-replay]、`oa-recorded-real-witness-20261204/combined-historical-v2.log`、`ip-gui-fixed-offcheckout-source.log`、[RF 代码][d-rf-six-workers]、`rf-transport-current-closure-stage-evidence.json`、[OA 冷读退役提交][d-oa-saved-observations]、`oa-recorded-current-registered-entry.log`、[RF 静态场][d-rf-stationary-observations]、`C:/Users/Liao/msd6/model-types-evidence/evidence-manifest.json`、[MR 恢复切换][d-mr-shared-recovery] |
| DA20 | 阶段同步 | 已发布阶段正常快进。`18139b745` 推送后本地和 GitHub SHA 一致。完整 CLOC 阶段样本固定在干净 `a9eea6ce4` | 最终生产、测试、安装、文档及 CLOC 用最终 SHA 对账 | [SIMION 分批][d-simion-batching]、`cloc-d904-to-a9eea6ce4-complete.log` |
| DA21 | 部分核验／有原失败 | 参数冻结、zip/乘积/显式对、MR Jacobian、气场前解有定向证据。工作树 MR 中心复用唯一观测来源，准入核冻结数值配置及合同哈希，缺 tiers 或哈希不符在后续计算前拒绝 | 余下研究迁移、停止条件；原 OA 低对比解析失败保持并补原因证据 | `mr-fixed-grid-closure/`、`oa-ideal-source-probe-v2/`（Store 根）、`oa-three-zone-oracle-owner/`、`test_native_candidate_chain_runner.py` 定向用例 |
| DA22 | 部分核验 | 显式合格场与生成请求均为当前计算形态；真实样本与先生成后衔接有定向 | 最终同版代表链的既有产物、生成、衔接与失败边界 | [D 详细记录][d-detail]、`managed-rf-round-rod-v1/`、`current-oa-tof-native-v4/` |
| DA23 | 部分核验 | 五栅 SIMION v7 原诊断重提复用七个资产。`cadc8e26d` 工作区只读复核六项几何／场及轨迹均可打开。33 个场／几何成员约 10.45 GB，七份 manifest 哈希保持。通用追踪恢复器拒绝没有通用单元索引的 v7 装配脉冲回执。随后现行工作区真实入口核对六份封存几何与场的来源、当前装配身份和 OFF/ON 场，得原三粒子的同源追踪计划（52.806 s）。在 Store 认领和原生派发前停止。工作区 MR 工况、工作点恢复和 OA–MR 飞行消费同一独立发布的 PA 家族引用。定向证据覆盖只读领用、哈希和错场拒绝、受控进程失败后保留源资产 | 已发布分支仍有旧链。旧 MR 响应库的 generation 已失去，当前真实大型家族、登记响应库与批准预算未证实。IP–MR 隔离树四个标量用例已通过，仍须清退旧追踪与中立场实际调用。固定候选还需验证真实容量、借用及原生诊断，以及代表性失效恢复 | `five-grid-simion-v7-guarded-reuse.{py,stdout.json}`、`mr-family-acceptance-scope.json`（23 原始日志，56 个可识别的唯一测试，31 个 ID 重复）、`rf-l1-stop-v2/`、`current-rf-mass-response-v2/`、本机 `C:/Users/Liao/msd6/five-grid-v7-readonly-20261204/{inspection,preflight,source-records,current-sealed-field-admission}.json`、本机 `trace-leaf-logs/trace-stage-oa-focus-public-v7-result.json`、`C:/Users/Liao/msd6/ipmr-current-slice-evidence/source-identity.json` |
| DA24 | 部分核验 | RF 三源 7／7／29 网格离仓 43 行逐值一致。IP 提取场 11 张表 93 行一致。OA 二区软件 N100、理想接受度四表 667 行与原 CSV 对账。OA 截断经公共计算发布到 Store，冷读保持 v3 旧表；新 v4 相对引用经离仓 CLI 验证，显式 CSV 8 行×18 列逐值一致，输入和发布原件未改。IP 装配坐标场表仅发布 Parquet，同一独立提交的实际选测 17 项通过、0 skip，离仓 CSV 逐值核对、拒绝重复写，原生 CSV 和规范表未改。IP 提取力六个新表共 916 行与历史 CSV 逐值一致，全部旧 CSV SHA 与固定见证一致。离仓 CLI 保留空单元格。 本机工作区用原批准的 18／52／97 号粒子经真实 OA CLI 发布三份规范报告，原件保持不变。 实际 OA 已存轨迹发布 4,329 行单份 Parquet，临时交换 CSV 在转换后移除。 轴场工作树发布单份 Parquet，显式公共 CSV 不改源文件。IP 诊断在任何写入前拒绝既有目标，固定检出正例和 12 个冲突子例通过。 轴场、轨迹、矢量各一份规范表。矢量原首轮因运行内已保护交换文件删除被 Windows 拒绝，保留失败回执；复验只保存原生坐标交换证据及规范科学表，未默认写科学 CSV。 RF 两端静态场各发布一份 Parquet 和带哈希的 v3 引用。v2 索引与历史 CSV 只供重读比较。公共显式 CSV 按 2 行批逐值对账，拒覆盖且原件不变；重哈希后的错配场工况拒绝。 OA 现行单份峰分析和历史 COMSOL 新重分析共用一份分箱 Parquet 格式，核验证零计数、NaN、逐值与原字节，显式公共 CSV 拒绝覆盖及篡改。 主工作区 Reflectron 轴响应改为唯一 Parquet，惰性受管 Store 定向拟合通过，公共显式 CSV 对账。固定分支该项尚未发布。。IP 棱镜删去无生产消费者的私有 CSV writer。定向 3 项通过（3.363 s，0 跳过），实际 Store 发布规范表、公共按需 CSV 值对账和原始记录字节保护通过，Changed 单路径命中实际两个测试模块。OA 理想比较与斜率研究每工况一份母群双臂 Parquet。两个实际 N100 Store 工况按需 CSV 导出 7／8 列，逐值保持且原件未改。MR 峰样本和可计算时的时间谱各一份 Parquet，4,001 点 CSV 冷读逐值对账，缺谱、坏哈希和重算身份拒绝 | 最终双发行、OA 商业飞行、RF 上游和剩余默认 writer 及恢复对账。OA 场诊断逐粒子表已有工作区定向证据，固定发布复验待完成。理想源比较和斜率研究另核 该历史软件回放的代码尚未发布，独立原生再采集另验。 该软件链与原生冷读仍是工作区证据，待固定候选和双发行。 | [OA 截断 Store 发布][d-oa-truncation-store]、`oa-truncation-managed-frozen-stage-v2.log`、`oa-truncation-offcheckout-store-cli.log`、[IP 场采样规范表][d-ip-field-samples]、`ip-field-typed-final-target-gate.log`、[IP 提取力六表][d-ip-force-tables]、`ip-force-budget-format-proof.log`、`ip-force-typed-isolated-{stage,cli-retry,install-section}.log`、[OA 理想接受度表][d-oa-ideal-tables]、`oa-ideal-raw-format-comparison.json`、[RF 三源响应][d-rf-canonical-response]、[OA 二区规范表][d-oa-two-zone-table]、[IP 截面提交][d-ip-section]、`oa-recorded-real-witness-20261204/`、本机 `C:/Users/Liao/msd6/oa-saved-trajectory-native-tags/command-output.log`、[IP 已有目标保护][d-ip-diagnostic-destination]、`ip-diagnostics-output-preflight-fixed.log`、本机 `oa-axis-comsol-managed/explicit-export*.log`、本机 `oa-saved-vector-managed/stderr.log`、`oa-saved-vector-managed-coordinates/compare.json`、`rf-static-typed-product-evidence.json`、`rf-stationary-public-export.log`、[OA 分箱规范表][d-oa-source-bins]、`oa-bins-fixed-public-tests.log`、本机 `reflectron-axis-public-export-contract.log`、[IP 导出退役](https://github.com/Bibibabibobi96/mass_spectrometry/commit/573b9e8989357aa318c1c65fdea7fd0c27c80478)、本机 `C:/Users/Liao/msd6/ip-prism-retired-diagnostic-writer-fixed.log`、[OA 和 MR 规范表](https://github.com/Bibibabibobi96/mass_spectrometry/commit/a71808e36b3d8fdf107eaf5fdfe4710d5aeb990e)、本机 `C:/Users/Liao/msd6/oa-ideal-canonical-case-fixed.log`、`oa-ideal-actual-case-exports.log`、`mr-detector-peak-fixed-cold-retry.log` 与 `d-typed-case-peak-selected.log` |

### 尚未关闭的工作

1. **活动旧架构与依赖。** 按真实消费者核 Python、PowerShell 内嵌、MATLAB/Lua、命令参数、配置/注册、打包和现行说明。MR condition/campaign、剩余工作点和筛选、OA 理论与 Paper 1 发布、RF 余下科学操作是具体待办。逐链保留唯一科学实现，禁止在新名称下延续旧执行容器。
2. **默认数据。** 核 IP 工程截面与 vendor wire、RF L1 真实检查点及 OA 余下默认表。一份规范载荷、一份明确身份。MR–IP 七种诊断表已做定向验证，普通两种安装仍待同版验收。独立图、不同语义产品、原生 wire 和有证据的恢复资料分项记录。历史原数据只读。IP 场采样原生交换 CSV 与装配坐标规范数据含不同坐标语义，仅后者经公共结果入口按需导出。
3. **真实原生与 CAD。** 保留五栅原时序与未验证贯通。固定候选先核五栅 v7 的整飞适用性和封存几何、场的身份。仅在需要时按原时序补追踪，复验精确复用。按 D 原判据关联公共 STEP 的冷开证据。旧商业 STEP 写出已退出，现行导出按需且独立于科学运行。旧 MR 精确工程曲面与仓库多边形等价尚未证明，OA 原 MPH 专项几何继续以封存原件为证。
4. **未通过的科学检查。** 原低对比焦距差 `6.9568×10⁻⁹ mm` 超过 `1×10⁻¹⁰ mm` 容差。`msplatform oa-three-zone-oracle --input FILE --artifact-root STORE` 发布科学 `FAIL`，退出 1。原容差与原件保留。具名入口的定向组合用合格独立夹具，不对原研究作通过结论。
5. **最终发布门槛。** 固定干净提交并核验双发行实跑、旧入口负例、新入口正例、资源清单、来源保护、适用 Changed、原生和 CLOC。提交完整 SHA 与证据给 Dot，等同一 SHA 明确放行后才启动 Repository。

五栅的原冻结工况沿用用户确认的 80.051 µs 脉冲时序，贯通保留未验。三粒子的出生速度沿 +x，等速到达 OA 接地屏蔽的 +x 内壁（55.986378 mm）需 21.23–23.60 µs。COMSOL 停止点与该内壁重合，SIMION 停点距内壁 6.70–11.84 µm。此项由只读几何及原生终态对账得到，保留原报告的 `unknown` 分类。见本机 `five-grid-shield-stop-diagnosis.json`。

### 证据状态口径

- **部分核验**表示有具名提交或固定诊断检出的实际证据，表中的待验事项仍然开放。
- **未测**表示对应操作未执行，或运行未抵达目标边界。预检拒绝、惰性子进程和历史商业输出各按其实际范围标注。
- **失败**保留原输入、输出和错误。原验证失败仍阻断依赖它的操作，复验须覆盖实际失败边界。
- 最终逐项报告还应注记已声明的不支持及真正不适用的能力，保留原始状态与原因。

### 现行职责与退役账入口

| 链 | 现行职责 | 退役证据与当前余项 |
|---|---|---|
| 参考／原生追踪 | `compute.reference_trace` 计算，`applications.tracing` 准入 Store，`results.managed_trace` 负责重新统计与 provenance | [已发布代码][d-trace]删除旧冷读入口并保留剩余执行迁移。诊断树继续清退旧追踪包；最终双发行及真实连续原生见 DA06、DA10、DA16 |
| OA/TOF | 二区场和飞行各从公共计算进入。STEP 独立消费仓库解析几何。工作区中栅比较由应用准入 Store，结果模块只核对冻结科学数据。合格产物的当前复用要求具名 Store 登记，历史输入仍按原只读链核验 | 比较冷读 11 项通过，当前产物准入 6 项通过，离仓 CLI 完整读回且拒绝篡改。见 `oa-midgrid-store-read-boundary.log`、`oa-midgrid-current-source-guard-v2.log`、`oa-midgrid-offcheckout-cold-read.log`。新径向两臂缺批准，原生和固定发行待验。见 DA04、DA07、DA17 |
| MR | 具名工作点、场、确定性束团及冷读应用共用执行/Store。组件保有科学策略，应用拥有控制器 JSON 传输和对应的原生调用 | [MR 工作点传输][d-mr-control-transport]隔离 38 项通过（6.172 s），旧模块不能启动，原脚本冻结当前来源，见 `mr-control-wire-frozen-{stage,negative}.log`。[镜周期][d-mr-mirror-period]及[走廊资源][d-mr-corridor-task]已迁移。原生复验、其余工况及安装待验 |
| IP/双锥／配对场 | IP–棱镜焦点、孔径、距离观察、仅装配重放由具名请求消费封存输入。距离分析使用已准入记录，应用处理原始读取和接触证据。重放由 `results.ip_prism_replay` 校验，`applications.ip_prism_replay` 在 Store 发布 | [IP–棱镜发布][d-ip-prism-recorded]隔离测试 122 项通过、1 项历史资产跳过。距离观测 39 项定向通过。[重放读取边界][d-ip-prism-replay-reader]隔离复验 18 项通过（42.662 s），覆盖坏哈希、保留失败原件、受控进程发布及中断恢复，见 `ip-prism-recorded-replay-reader-stage-v2.log`。当前 IP batch/GUI 已共用冻结 metadata 读取，原格式明确只读，首轮 39 项通过，严格 JSON 三项补核通过，见 `ip-frozen-runtime-{stage-tests.json,strict-edge-tests.log,isolated-changed.json}`。商业重放和最终双发行待验 |
| RF | 现行求解输入、适配器、结果读取和分析各承担真实职责。工作区四个具名 Python worker 由应用持有，原冻结的 L1 模块标签仅用于核对历史回执 | 四个单文件计划见 `rf-application-worker-changed-routing.log`。实际受管 L1、冻结源码改动和缺件负例在独立 GATE 主机上下文中 2 项通过（113.760 s），见同级本机 artifacts 的 `rf-l1-worker-focused.log`。本机工作区的显式来源比较已由真实 CLI 发布，拒绝旧票据、异源或改写 Store 封存文件。匹配相位源从具名配置到两端启动器，冻结 CSV／证明／母源和可选参考，校验原相位、能量和数量；31 项源软件测试及真实 PowerShell 冻结和拒绝重绑通过。商业运行、现行部署的旧选项和相应分支仍待合并验收。见 `rf-recorded-comparison-{final,sealed-source}.log`、`rf-matched-source-frozen-native-inputs-final.log` |
| CAD 与历史 | `calculate(CadExportRequest(...))` 单一写出。历史发布保留只读解码。显式 SolidWorks 查看只服务已有几何的外部检查 | [代码](https://github.com/Bibibabibobi96/mass_spectrometry/commit/a2c86ff796a73135d07071f0b15e257091660c1d)、本机 `C:/Users/Liao/msd6/d-cad-retire-wheel-a2c86ff79/`。最终同版双发行、实际冷开范围与原历史几何等价性待验 |
| 执行限额 | `execution.stage_policy.read_stage_policy` 读取当前共享限额，由同一 Store 执行所有权 | 删除只有自身测试调用的旧 PowerShell 预算加载器。当前声明、拒绝及来源身份见 `stage-budget-retirement/` |

本机固定诊断树也有完整 SHA。RF 比较与 MR 场定向证据为 `997ac2d3b868568c7fe43ea36078c88bb7bacf21`，先前 RF census 定向证据为 `c2ef01ecb25b15c6c37aa6605fa22e46741c3e1b`。本机 manifest 标为 `WORKTREE` 的证据按其中的文件哈希识别。两类证据都不代表任务分支代码基准已包含相应变更。

### 验证成本与范围

| 运行 | 实际记录 | 适用范围 |
|---|---|---|
| Kimi 初始显式 Changed `d904f3a5→9a61e17d` | FAIL，4406.356 s；18 PASS、6 FAIL、9 BLOCKED、22 N/A。16 次调用，4196 条键检查，4171 唯一，25 重复，27 skip | 原红项和失败明细，未被分批复验改写 |
| `af31311cc` Repository | 6495.585 s 外层，33 PASS、14 FAIL、4 BLOCKED、12 N/A。35 次调用，5899 条有键 unittest 检查，5650 唯一，249 重复，15 skip | 部分子进程使用了另一检出。作为集成诊断，不作为同版终验 |
| `9a49323fe` Repository | 受控取消前 6 PASS、4 RUNNING、41 PENDING、12 N/A | 原日志及取消证据保留，无通过结论 |
| 近期局部复验 | `d4-canonical-rf-mr-managed-v4` 五项通过（215.924 s）；`rf-l1-stop-v2` 七项通过（39.813 s）；`mr-controller-wire-cut/stage-targeted.log` 38 项通过（9.325 s） | 本机定向证据。RF L1 真正扫 29 点（72.222 s），冷读重分析（36.25 s）仅启动分析。修正便携读取后，三路 43 点比较（18.81 s）和 CSV 导出（3.23 s）通过，COMSOL 和 SIMION 为夹具 |
| 两电极原生边界 | 本机 SIMION 114.296 s。COMSOL 首次模型阶段及复现均因 MATLAB 将 junction 展开为长目录而受控停止，修复后复用几何，模型与独立求解及冷开 234.708 s。命令见两份 `freeze.json` | 同一物理源 SHA-256 `5ce3e9f4…`、盒 `[-5,-5,-5]` 到 `[20,5,5]` mm、电极 1.25 V 和 0 V。没有发射粒子，未验证完整 OA＋TOF。阶段代码另有 3 项 launcher 软件测试（39.220 s） |
| 五栅原生诊断 | COMSOL 首次缺显式网格预算，第二次 6,277,920 单元超预算。调整离散后 469,788 单元、两个非空解，333 MB 的 MPH 超过原外层 256 MiB 预留。终态重放保留失败，受控冷开 73.402 s，公共追踪 182.539 s 返回 0 | 小型 SIMION 单栅右侧电极 100→200 V，近侧电势响应为粗场 1.2813 V、细参考 2.4044 V、同工况局部重求 2.2034 V、去栅反例 31.8061 V。未设置验收阈值 |

RF L1 当前实践来自固定诊断树 `e6054ff88442d263a3b04d1c9c3cd953075a1531`，比较修复复用其实际规范检查点，来自 `d0ea13b242839a1d7f795b84c2e8861ff7c21ef8`。原失败比较及修复复验分别保存在本机 `current-rf-mass-response-v1`／`v2`。比较判定为 `NOT_EVALUATED`。
MR 确定性束团与固定网格子任务通过父 Store 实际分派和发布。本机 `mr-fixed-grid-broker-v2` 的固定树 `9181c2ef3f41d226d52220c2f611d42167348549` 定向用例通过（200.131 s），已覆盖原冻结目录误作文件的失败边界，未启动求解器。

不同环境或覆盖范围的墙钟不计算加速比。最终报告保留调用总数、真实唯一检查与重复、skip、实际 wall 和覆盖范围。

### CLOC 同口径摘要

CLOC 2.10，固定提交 [D 基线][d-base] → [清单核验提交][d-inventory-current]。全口径 `code` 列包含源脚本和数据，以下四类互斥。完整语言、功能分类、空行、注释和过滤见 `cloc-d904-to-a9eea6ce4-complete.log`。开发／门禁脚本沿用 `tools/repository/` 中的 Python 与 PowerShell 口径，见 `cloc-dev-d904-to-e35a8d041/base.json` 和 `cloc-dev-a9eea6ce4-worktree.json`。

| 范围 | CLOC 计数行 | 实计文件数 |
|---|---:|---:|
| 生产执行及科学源码 | 237,915 → 237,424（−491） | 1,081 → 1,240（+159） |
| 测试源码 | 212,565 → 216,088（+3,523） | 949 → 994（+45） |
| 开发／门禁脚本 | 8,091 → 8,985（+894） | 23 → 29（+6） |
| 配置／数据（含夹具、生成清单和其他数据） | 135,027 → 231,556（+96,529） | 321 → 342（+21） |
| 全部 | 593,598 → 694,053（+100,455） | 2,374 → 2,605（+231） |

JSON 单项 134,227 → 230,729 行（+96,502），其中含基线清单与历史几何、输运夹具。分类器未分类为零。此快照只计指定提交和规范过滤内的文件，本文的 Markdown、在途工作区和历史运行产物不进入增量。

### 本机证据定位

| 标识 | 本机位置 |
|---|---|
| D 根 | `C:/Users/Liao/mass_spectrometry/artifacts/architecture-d-20261202`。优先看命名目录下的 `freeze.json`、`manifest.json`、实际命令和原始输出 |
| D Store 根 | `C:/Users/Liao/msplatform-artifacts/architecture-d-20261202`。`current-oa-tof-native-v4/reference-model-diff.json` 与 `rf-round-rod-transport-probe-v1/` 等保留独立实际结果 |
| D 独立 MR–IP/OA 数据证明 | `C:/Users/Liao/Documents/ChatGPT/Mass spectrometry repository/` 下 `mr-ip-prism-*-evidence.json`、`mr-ip-prism-theory-DA24-schema-catalog.json` 和 `oa-truncation-parquet-roles-evidence.json` |
| 独立 C-r2 评阅 | Nutstore `Anyeep/md file/MS system modification/ms_phase_d_guidance_20261201/acceptance_report_C.md` 和同目录 `evidence/` |
| 压缩前历史 | [整份已提交旧记录][d-detail]。本机 D 根 `ledger-condensation/before.json` 与 `uncommitted-ledger-before.patch` 固定整理时尚未提交的记录差异及哈希 |

## 批次 A 最终验收

科学代码 [`8ba6a4e9`][a-code]，交付 [`dad49d1c`][a-delivery]。AC01–AC14 在 A 参考链范围验收。
直接 wheel 与 sdist 重建 wheel 均在仓库外验证实际公共 CLI/API、独立 E 解析值、冷读、复用、回收和局部重算。
本机可复制包 `C:/Users/Liao/msplatform-artifacts/architecture-a-delivery-8ba6a4e9`。

B 前收尾代码 [`991feedb`][a-close-code]，详见[固定收尾记录][a-close]。失联 writer、单次作者读取及已认证旧 OA electrode binding 各有报告。
原 `common_ground` 在 `b94e0818` 的失败按原记录追溯。收尾的最小版本化读取修正不外推所有历史 schema 和全仓 owner 资格。

### B 最终交付记录（2026-11-27）

最终代码 [`90d6d5e8`][b-code]，原交付 [`78144e45`][b-delivery]，本机证据在 `C:/Users/Liao/msplatform-artifacts/architecture-b-20261127`。
声明范围的普通双发行参考验收通过（360.732 s），该次 B 发行部分没有商业计算。原生结果按自身来源、复用和 worker 证据另列。
B 在 C 包独立验收为带整改项接收。原宽 Changed、深路径失败和未授予的整机资格保留在固定交付记录。

## 批次 C 最终交付与独立复核

执行方以科学代码 [`34a316d37`][c-code] 完成在 [`d904f3a5`][c-delivery] 记录的交付，执行方记录将 CA01–CA19 标为 PASS。
同一交付的独立验收限定接受部分成果，整轮未通过。C-F01–C-F08 及其证据边界保留在独立 C-r2 评阅，D 按 DA01 和对应项整改。
原始 V/E 五点 OFF/ON 共十行；OFF 残差零，ON 最大绝对残差 `0.16526093241736817 V`、`5.701606175017332`、`33.001305745218815`、`55.00354663125472 V/m`。
按用户修订仅报告残差。早期真实 N3 连续运行的三个 `time_limit` 仍为未知结果。本机证据在 `C:/Users/Liao/msplatform-artifacts/architecture-c-20261127`，含 `c0-field-validation/`。

[a-code]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/8ba6a4e91c86df8b68913b2209e12dc552363c4a
[a-delivery]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/dad49d1c9049a5c3ba349003af4998d50ec9082e/docs/development/architecture-migration.md#L210
[a-close-code]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/991feedb805fc8278394fc5cc036983c162601cf
[a-close]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/a9d76aa4dcdbaf8099c9ce5aa0585d6fce18c3be/docs/development/architecture-migration.md#L366
[b-code]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/90d6d5e8b67e5b0bfe3e823b0130c30c266eea2b
[b-delivery]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/78144e456f6141374853233e958b2b91723ea54f/docs/development/architecture-migration.md#L1896
[c-code]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/34a316d376244c2530542d3e6ec3040929fc75cb
[c-delivery]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/d904f3a56fcc0191838a639eab54d9f9cfc80026/docs/development/architecture-migration.md#L838
[d-base]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/d904f3a56fcc0191838a639eab54d9f9cfc80026
[d-handoff]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/9a61e17dfbdd7c35e419331fa7b2fca4fa2259b1
[d-checked]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/542266c8be904591cc7ef4cbc642beb370961748
[d-code]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/e35a8d0412ed6e8e3c1363ea8c05c3e503070119
[d-ip-prism-leaf]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/fba9f4f19cc1b658721e2c75a943a29be086dea6
[d-ip-prism-mesh]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/ed8b6708f06aeecd3ab8f2b39c5a0600361dc54f
[d-ip-prism-recorded]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/d84371fa2f5ebbc3fa031d45be2166e34d88b172
[d-oa-two-zone-table]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/a3a5b031c807617906a93f8f0b22bddafa0c512c
[d-mr-shared-focus]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/80f198ed87da828d9de57b82ebe866ee4b857a46
[d-shared-manifest]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/5dab301fb0d39d1f611949a978d9f5140a446be0
[d-oa-saved-identity]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/17798652441e34831752077ff9235986332e6372
[d-capability-gaps]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/0da9fe03b40f14c934b291c86b678191fa832459
[d-ip-section]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/2d5411e4b60682351fb9700c92446a582a3f4d8c
[d-ip-prism-admission]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/95a081a7b2e279ecf0ec673c27b0e0c5d866fb2b
[d-ip-prism-replay-reader]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/33c402a489a860582440a1c44665e7af99bf9c0f
[d-stage-policy-json]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/189b3db0e2e2d043622d8a6fa8fa7e28ce852b43
[d-oa-ideal-tables]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/f4971235aff53b74f04860b2628f0811185e935e
[d-mr-mirror-period]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/2dfe0983cc2686eea6dfcc0cfd22448ab6e2aae9
[d-mr-corridor-task]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/4f8eda69b932fc139a2c834cc2a14ebd43051c86
[d-oa-nonlinear-admission]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/de28e6d47bfc2d9b061d62d1c76c8941eb58a786
[d-rf-canonical-response]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/3933b99abf41d6845ac6320edb70b8229957fe4e
[d-oa-physical-control]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/24691f33fadb71e17146b70bd99abbb75c915c07
[d-ip-recorded]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/1886351a7b7fbd60befaf19728b66082028eca0e
[d-simion-priority]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/d4a5b2bf321b517d67edd9164f271a43c579ed6e
[d-simion-probe]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/65bec170df1d57f124a7b78029e791157ad0ef98
[d-simion-window]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/85ae8c021d6f8dedebe32ffc57d496303375dd0d
[d-detail]: https://github.com/Bibibabibobi96/mass_spectrometry/blob/e6b5fe21d1bfcd38dec5fa2fdfb6abeb13829ccd/docs/development/architecture-migration.md
[d-rf]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/cd08be9efa3cb25d7535e8f422d3648b33dc1f68
[d-truncation]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/bae0bce301bd9c8a2026270dcb2bdbafe09b046e
[d-oa-truncation-store]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/9a377f09d9df6083e809db888d59f8ce1c2c302c
[d-csv]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/c77adb49f2b8e9a78d17252368f799f370bc50bc
[d-store]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/d58baffcfc330f3a68d1f12033cb2dbd721fdd42
[d-trace]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/e246375cf0eee9118099e351386045c7d87d9afe
[d-oa-ideal]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/6c1816bdd731b6dced6c9749f0952614618522a8
[d-json]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/a4912e273714b7857295ab7ef25fbca6dfe2e5ab
[d-oa-results]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/187204085d1eb26cdb2fd24cbc3754988c11cc04
[d-gas-store]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/e0d7d78297146fcf3f6828918d076089cdebd4ca
[d-ip-geometry]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/84f6b244c669597610646e073e0ebd13f502277d
[d-rf-mesh]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/85d8257d81ab7226455bd38744d1754ca482189c
[d-mr-sampled-axis]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/597aa5bf6126fd6bac18b307cf00e7d374808f20
[d-mr-sampled-l1]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/e2d92170272f03fc14489ca6ea7856e46b89e202
[d-mr-control-transport]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/57c49047b6326ced5415bf974268c7da3c6a799a
[d-rf-gui-seed]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/57913fab8d46c00bd7da5794699b965a4c1c7d37
[d-oa-connector-residual]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/c20b55db499ec78d3284f20fcf663ac1a51df077
[d-oa-sensitivity]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/4900afeefb280e1b3d6ccab81e7a26bc008b770e
[d-oa-saved-transverse]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/ce0860b1d858d2f0264b53b1e709b7bb0dc47792
[d-ip-post-extraction]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/032c58b02acfbfa293e2acd3e4297378eaadf159
[d-comsol-frozen-bootstrap]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/ebbe19c9780773dd999486b45a40bc9f39da8146
[d-comsol-zero-charge]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/11a1d31602c900322c72f2817c4f8df559ae8389
[d-comsol-bootstrap-path]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/681a517f542bd478b16c6d43315c1ecc24e88de0
[d-oa-recorded-point]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/34bb5d1d237461469a05444dde2b367aebf9f494
[d-doc-authority]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/bad9fb7841b57e093d0ca05d9fecd32f9a61f249
[d-tools]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/e6b5fe21d1bfcd38dec5fa2fdfb6abeb13829ccd
[d-ip-field-samples]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/b8fcb99c31ff60ba153f29c272b8a923676b0f89
[d-paired-test-owner]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/4d46a02922e7691d192cb0284c57503a6d561246
[d-owned-stage-recovery]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/fdc8665434198679040fe1484d9f3bc9b9d888a7
[d-ip-force-tables]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/80c4186c92e59604341da59b75c56e7e8aff6ed8
[d-test-roots]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/677393093bfa37df14748bca05655588ce27820d
[d-recorded-analysis]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/8da0c1f8d2e0277b61bc999045e58f0569cfd6df
[d-component-polygon]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/a1eafba2aaf7345921a19c9dec77b321ec025abc

[d-ip-gem-owner]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/36ce5fd1734178b866c9ce7a89c23885c7a58ee8
[d-oa-longitudinal]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/bcd422172001eb138b8be5d4766bbffa088345d7
[d-inventory-current]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/a9eea6ce4b0a681476ec3624cf300047e0c49ba1
[d-ip-frozen-runtime]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/adb926d52c4d047632325b2229e73b104761d5b3
[d-stage-wire-readers]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/a09a6ad157a32075956fdc9ff70fd8c27ba8f3ea
[d-ip-field-boundary]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/c1659b8ee4f9f40d2ba4d0e527826795dac64504
[d-stage-wire-writer]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/0d6f116d426df002c7c9d86a13264013443191fc
[d-simion-batching]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/18139b745ef2c42aeaca05c62bf925477077e25b
[d-ip-native-replay]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/c5c737a70c1f7881557aea3575cd60a5303e5fd2
[d-ip-remote-changed]: https://github.com/Bibibabibobi96/mass_spectrometry/actions/runs/47167093021
[d-ip-gui-replay]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/20fd1de25f93ac2a52dee98e29dbbe235ba43554

[d-rf-six-workers]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/d8aa3db16e5b256d772d03ea8637b86713c0b045
[d-rf-direct-declarations]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/1d5c7d4ee95b4ae89ede7d9b736119037467e23d
[d-ip-diagnostic-destination]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/502d7735bee1b8727244c929053242286067b1a2
[d-oa-saved-observations]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/f0289f91f61a67df47e1282c7066d706f33d3059
[d-changed-owner-scripts]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/085bdd029d48aa7231d51458dfd2d27e1f30ca13
[d-rf-stationary-observations]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/1e748ef62e4d496eb121a4bb7b6543ab3ce4b792
[d-paired-static-identity]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/b5a9fbea76261c780d27e4c00bc8f244e1f53520
[d-oa-saved-source-guard]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/a72fc80d0aca3661c44941d88ed3387a10ee9268
[d-oa-source-bins]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/4d469720e6affeae87cab0b8fe423c93cc9d451c
[d-trace-author-contracts]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/f615b62986eaf430065a917a37d55def8f0ca104
[d-mr-shared-recovery]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/e5f0ac15b57dbfe4678553b05ff26d1c3a1d1812
[d-oa-comsol-source-guard]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/582843da63af08d08ecd53ffc4aed8e5140926d8
[d-simion-model-types]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/06ea1bda75095c79eed62443672b064ffc73efbc
[d-mr-cad-current]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/d1039781ea71295b55151162659733fef799a4dc
[d-simion-iob-placement]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/efa05aa21ba8d28464723ef1ca7d5f22136c0366
[d-ip-force-owners]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/e312d4f0ef4724773932aa73ab5f61ecb5de4a9d
[d-mr-family-current]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/fd12abd033707d4df90208761e976dfe78726e68
[d-simion-prepared-type]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/28122441f9805078bb67f17d25b01390e8bed444
[d-simion-program-quality]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/31062e1eba666299602128a3113c1356b409b67b
[d-changed-probe-fixtures]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/1f3a4efc712b95002b0208fa0703dd255e51fd53
[d-mr-timestep-current]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/4da37657efbc2281edbc040a05a664b87f8c6530
[d-mr-bunch-schedule]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/32294dd8f6c0c4e6dc348fd520f03a18e27d50f2
[d-oa-resolved-validator]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/5350efbb7ab922c681445a3a1bb79e8d9eb3b008
[d-simion-aperture]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/958ffe865decbe45077b89751623de8dbc3909aa
[d-rf-assessment-store]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/32136a195c3f3a4a54d51dbc46b0b33444aa5b67
[d-oa-resolved-projection]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/2d9d00fe0b0d42cbf5676e313a09a73e230c0c04
[d-static-export-reader]: https://github.com/Bibibabibobi96/mass_spectrometry/commit/57eed5b2fbce55ee5ad76427557b8821c5e3da3f
