# 仓库架构与知识权威

本页定义仓库结构、知识归属、单向参数链和正式几何验收；操作见[操作指南](OPERATIONS.md)，产物与归档见[生命周期](LIFECYCLE.md)。

## 知识权威与写入路由

### 文档权威和冲突优先级

本仓库采用单一权威来源（Single Source of Truth, SSOT）。规范只在最高权威文档定义一次；下游
文档只链接该定义，并记录本项目的应用、例外或验证结果，不复制整段通用规则。

仓库使用者同时包括人类与AI。两者共享相同的项目入口、术语、机器契约和验收证据；不会为AI
另建一套内容不同的“简化真值”。`AGENTS.md`只额外规定Agent的执行行为，不取代面向所有使用者
的项目知识文档。

|文档|性质|唯一职责|
|---|---|---|
|仓库[`AGENTS.md`](../AGENTS.md)|规范性|Agent执行、权限、删除授权、测试报告与自主Git行为；发生执行冲突时优先级最高|
|根[README](../README.md)|导航|选择项目、结构变体、组装或公共任务，不维护规范副本|
|[文档任务目录](README.md)|导航|统一发现所有者、理论、方法、工具、参考和历史，不复制正文|
|本页|规范性|仓库架构、知识归属、参数派生和GUI/CAD验收|
|[生命周期](LIFECYCLE.md)|规范性|源码、run、artifact、history、保留与归档|
|[操作指南](OPERATIONS.md)|规范性|工具链、执行入口、验证与通用Git操作|
|[`docs/DEVELOPMENT_STANDARDS.md`](DEVELOPMENT_STANDARDS.md)|规范性|人类与Agent共同遵守的跨语言编码、合同实现、[术语作用域](DEVELOPMENT_STANDARDS.md#术语权威与作用域)、外部进程、性能、缓存和测试标准；不定义仓库架构或项目状态|
|[`docs/PLOTTING_STANDARDS.md`](PLOTTING_STANDARDS.md)|规范性|跨项目科学绘图、图形证据、可访问性、追溯、导出与图审标准；不定义指标或项目状态|
|项目`README.md`|规范性入口|项目导航、权威入口、项目特有硬规则；不重述根规则|
|项目`docs/PROJECT.md`|项目权威状态|当前参数、正式/候选边界、跨软件结论、开放任务|
|integration `docs/INTEGRATION.md`|集成权威状态|跨组件链路的当前配置、资格、限制和开放任务；不反写组件自身资格|
|integration 架构与运行文档|实施说明|连接语义、失效域和逐阶段运行；由 integration README 导航|
|项目实现文档|实施说明|按需说明跨软件共用的模型、运行合同与代码职责，例如`docs/IMPLEMENTATION.md`；不复制当前状态|
|项目软件文档|实施说明|单一软件的节点、接口、运行与独立验证；不定义跨软件结论|
|[公共机制入口](REPOSITORY_OPERATIONS.md)及各domain README|实现说明|公共API、实际调用边界与维护导航；不复制全仓规范或项目科学参数|
|[`docs/VISION.md`](VISION.md)|长期愿景|平台使命、目标闭环、能力边界和正式交付目标；不记录阶段顺序或当前状态|
|[`docs/ROADMAP.md`](ROADMAP.md)|跨项目规划|设计族、能力阶段、依赖顺序和阶段完成条件；不保存项目短期任务|
|获批跨项目架构决策|迁移目标|带明确状态、适用边界和替换门禁的跨项目目标架构；不是当前已实现能力或已验证通用参考|
|`docs/science/`与`docs/tools/`|通用参考|分别维护跨设计科学方法与已验证工具经验；提升条件见下节|
|[外部参考资料](references/README.md)|外部来源索引|`literature/`保存学术书目，`software/`保存供应商手册定位；原始资料不定义仓库当前能力、项目划分或运行输入|
|所属`docs/history/`的冻结记录|只读证据|科学里程碑、旧结论与必要迁移证据；时间语义按归档时点解释，导航索引可维护|

冲突处理顺序是：执行行为看`AGENTS.md`，仓库结构和知识归属看本页，项目当前事实看
`docs/PROJECT.md`，实现细节看对应软件文档。历史记录和README中的状态速览都不能覆盖
`PROJECT.md`。项目确有例外时，只记录“例外内容、原因、适用范围和失效条件”，不得复制后修改
通用规则形成第二版本。

### 新知识写入表

|新信息|权威写入位置|不得写入|
|---|---|---|
|组件统一几何、粒子源、指标定义、正式状态、跨软件结论、下一步|`src/msplatform/components/<component>/docs/PROJECT.md`|单个软件文档或历史日志|
|跨组件链路当前状态、整体资格和开放任务|`docs/INTEGRATION.md`；既有integration的冻结记录只供追溯|单一组件PROJECT或根ROADMAP|
|集成连接语义、接口权威与运行操作|[连接架构](COMPONENT_CONNECTION_ARCHITECTURE.md)定义语义，`docs/ASSEMBLY.md`及工作流邻近说明给操作，机器合同定义输入|组件软件文档中的第二套链路规则或已退役的ARCHITECTURE/RUNNING入口|
|跨项目统一组装的目标目录、配方、组件接口与切换合同|[连接架构](COMPONENT_CONNECTION_ARCHITECTURE.md#统一组装目标)；跨项目阶段归Roadmap，局部任务归参与方PROJECT／INTEGRATION|新建同义组装标准、把迁移目标写成当前执行能力|
|某项目的 COMSOL 节点、网格、求解、GUI 操作和独立错误|项目 `docs/COMSOL.md`|根通用文档，除非已跨项目验证|
|某项目的 SIMION PA/GEM、Program、Fly2、网格、GUI 和独立错误|项目 `docs/SIMION.md`|COMSOL/CAD 文档|
|某项目的 STEP、SolidWorks 零件/装配、坐标和保存验证|项目 `docs/CAD.md`|SIMION/COMSOL 文档|
|已关闭、被取代或达到明确里程碑且仍需追溯的长过程|所属项目或integration `docs/history/`|当前状态入口或活跃运行日志|
|全仓日期化审计、处置清单和一次性盘点|根`docs/history/`；稳定索引为[`docs/AUDITS.md`](AUDITS.md)|根`docs/`稳定参考层或项目PROJECT|
|机器必须共同读取的项目参数|项目 `config/`，优先 JSON|散落在文档中的多份数值|
|项目身份、设计族、机器能力和成熟度|项目 `config/project.json`；根注册表自动生成|Roadmap或人工维护的第二份项目表|
|工程需求字段、选择与规划规则|`src/msplatform/contracts/schemas/`中的共享Schema与规范校验器；仓库规划与运行校验归`tools/repository/`及`src/msplatform/execution/`，获批实例归目标组件`config/requests/`|自然语言对话、Roadmap或求解器脚本|
|项目设计变量、优化包络和候选参数派生|项目`config/design_variables.json`、`config/optimization_envelope.json`及邻近编译器|正式baseline、对话或优化器内部隐藏状态|
|跨项目稳定的 COMSOL API|`docs/tools/COMSOL_API.md`|单一项目参数|
|跨项目稳定的 COMSOL 排错策略|`docs/tools/COMSOL_DEBUGGING.md`|只验证过一次的项目个例|
|跨求解器通用的网格、统计、FWHM 与几何闭合方法|`docs/science/VALIDATION_METHODS.md`|某次运行的具体结果|
|跨项目编码、命名、复杂度、合同实现、进程、缓存、性能和测试规范|`docs/DEVELOPMENT_STANDARDS.md`|项目状态、物理参数或Agent权限|
|跨项目科学绘图、图形证据、色图、坐标轴、导出、caption和图审规范|`docs/PLOTTING_STANDARDS.md`|单次运行结果或项目状态|
|部件模型的理论、符号、电压约定和适用域|所属项目`docs/theory/`；多极杆见[统一理论](../src/msplatform/components/rf_multipole/docs/theory/index.md)|按使用者复制正文，或仅因被引用而迁入根docs|
|不属于单一设计的通用科学与数值方法|`docs/science/`中的对应专题|某次运行结果或项目独有假设|
|跨项目稳定的 SIMION GUI/PA/GEM/Program 经验|`docs/tools/SIMION_REFERENCE.md`|oa-TOF 专属尺寸|
|仓库长期使命、能力边界和目标交付形态|`docs/VISION.md`|项目PROJECT、Roadmap或history|
|学术书目、版次、原始资料身份与定向阅读定位|[参考资料](references/README.md)下的`literature/`或`software/`索引|项目状态页中的全文摘录或按教材建立的项目清单|
|跨项目设计族、未来项目和能力阶段|`docs/ROADMAP.md`|项目短期下一步或机器参数合同|
|获批但尚未实施的跨项目架构决策|根`docs/`中的具名决策文档，并在Roadmap和所有参与项目PROJECT登记迁移任务|把目标架构写成当前能力、只登记单侧项目或预建空实现目录|
|COMSOL可复用测试与其已验证范围|`docs/COMSOL_BACKEND.md`及`tests/comsol/`测试源码|根API或项目正式结论|
|其他可复用代码事实|源码和最邻近的短 README/注释|长项目历史|

### 跨项目知识提升条件

先确定模型所有者，再确定可复用范围。部件局部理论和领域实现由该设计项目维护；其他项目通过
明确接口和引用复用，不因消费者增多而迁入公共层。正交加速器的二区／三区和多极杆的四／六／八极
都适用这一规则。整机联合模型归其仪器设计，跨组件执行和联合证据归integration。

只有不属于单一设计、具有独立使用边界的方法才提升到`docs/science/`或公共机制。数值与排错经验
须有不同设计场景的实测支持；两个目录、两个变体名称或同一实现的重复调用不能自动算独立验证。
没有相称复用证据的经验先留在原所有者，不通过更换存放位置提高适用范围。
有固定权威来源、明确符号和适用域的通用解析理论可标记`provisional`；建立求解器无关实现和
相称自动理论测试后才可提升为`reference`。这一成熟度与项目具体科学声明验收相互独立。

项目README提供统一入口，按实际需要指向状态、理论、实现、软件和历史正文，不要求每个项目拥有同样文件。
软件文档可直接引用共同实现或术语的唯一说明，避免复制或迫使读者绕回入口。当前状态始终只归PROJECT；
跨软件结论必须先统一输入并验证，再写入PROJECT。导航可以交叉，正文权威不能重复。
## 总体目录与项目边界

### 可安装科学核心与迁移边界

新参考链采用模块化单体，领域端口与后端分开：`physics` 仅依赖公共常量合同；`recipes`
编译作者配置并依赖 physics/中立身份 I/O；`fields` 提供静态场端口；`tracing` 消费 fields、physics 与既有母群分析；
`results.particle_data` 只读科学表/数组及分析；`storage` 独立拥有文件/SQLite副作用；
`compute.reference_trace` 组合这些域，`compute.api.calculate` 接受直接领域请求，根 `cli`/`__main__` 转调公共 API。
有向依赖由 `tests/contracts/test_scientific_core_boundaries.py` 校验，不开放整个命名空间互相导入。

命名的本轮目标：自有公开动作统一 tracing（ParticleTracer、particle_tracer、trace_particles），
新合同只支持连续推进，无 transport_mode。组件目标为 single_reflection_tof（不含 OA）、
multi_reflection_tof、ion_processor；双锥保持独立 dual_cone_tandem_quadrupole；
不新增注册级 reflectron/drift_region，不给 MR/IP 造空 variant。SR-TOF/RF-MP/MR-TOF 仅显示。
真实 provider 迁移归 B/C，不能把目标名称写成已经取得的后端能力。
可读 Assembly 名按规范组件串接顺序自动生成（重复实例保留）；未支持图结构明确拒绝。
物理 assembly_id 是规范内容指纹，recipe_id、run_id、执行 owner 和 label 分开；
旧 instrument_assembly owner 含义保持，不注册 oa_tof 等友好解析 alias。

可安装科学实现由`src/msplatform/`维护；迁移阶段、已取得证据及开放出口统一查
[路线图](ROADMAP.md#科学核心与平台边界迁移)，本页只定义稳定职责与依赖边界。
科学合同/变换、源与状态、装配、分析和中立身份I/O分别拥有窄职责；纯核心不导入
仓库门禁、宿主探测或其他运行owner。提供者仍拥有器件知识，源码是否随发行包
交付不改变理论、参数和资格的项目所有权。后端、工作流与运行控制只按真实消费者需要迁移，
不得预建空框架。阶段与全部需求的出口见[迁移计划](ROADMAP.md#科学核心与平台边界迁移)。

安装命名空间不等于全部都是纯科学内层。选定真实链沿以下单向依赖交付，未知新域须显式审查，
不能通过允许任意`msplatform`内部导入来扩大边界：

| 域 | 允许依赖及副作用边界 |
|---|---|
| `contracts`／`assembly`／`analysis`／`ion_release` | 科学域与已声明依赖；不反向依赖器件、后端、运行器或宿主探测。 |
| `gas` | Pure static gas state sampling and declared ideal-gas views over `gas`, `contracts` and neutral `io`; no provider, backend, execution, host discovery or vendor dependency. Scientific analysis may consume gas; contracts do not import gas. |
| `io` | Explicit file identity, manifest records and read-only publication checks. Windows file handles and platform selection are limited to exact file reading/identity; no process, environment discovery, scheduler, ledger or publication writer. |
| `results` | Published-product reading over neutral I/O and data contracts; no execution owner, backend, provider or host discovery. Opening data does not confer scientific applicability or qualification. |
| `components` | 科学域及本链明确交付的器件实现；提供者拥有物理知识，不调用后端、求解器或执行owner。 |
| `backends` | 科学域、器件、只读results与唯一execution；纯编译和显式原生动作分开，不私建调度或运行状态机。 |
| `workflows` | Named scientific preparation/orchestration over domain, component, backend, results and the existing execution owner. It owns study ordering/policy, not another scheduler or duplicated solver implementation; scientific inner layers and results do not import it. |
| `execution` | 科学合同／I/O、只读results与执行实现；只消费外层传入的科学政策和回调，不反导器件、后端或API。 |
| `exporters` | 科学域、器件、只读results及execution；可选CAD内核只在明确导出动作使用，不进入科学内层。 |
| `applications` | 科学域、只读results及execution；仅`applications.operations`可导入具名SIMION模型读取、几何／视图准备与资源模块。显式原生应用适配可加载COM，具名worker可启动并持有自己的应用进程，继承显式子进程环境；资源、发布与外层观测仍使用唯一execution。不能改进程搜索路径、导入求场／轨迹编排或借此向科学域开放宿主能力。 |
| `capabilities`／`examples` | 能力查询只组合上述唯一实现；版本化例子只读包内展开数据。import不探测许可证、建工作目录或运行工具。 |

包资源与代码共同交付，冻结使用该次快照中的同一资源；不得在缺件时搜索作者checkout或当前安装。
组件默认值必须来自可查看的版本化科学定义。几何编译不构造假粒子源，不隐式求场、Fly或打开GUI。

公开ResolvedComponent携带本次完整已解析设计及由同一设计派生的接口；Assembly组合完整父布局和
全部提供者设计，局部scope保留父来源。布局视图不能替代内部几何，后端不得从checkout补数据。
对象对外承诺输入不变时，嵌套内容须实际只读或返回独立副本；冻结dataclass外壳不足以保证这一点。
组件复用按具名无环依赖声明，检查实际Python导入与声明图；内部OA不因复合关系被重复实例化。

发布的场／轨迹经显式manifest及record只读重开；数据闭包与再次执行所需代码／工具闭包分别验证。
重开不运行历史源码、不启动owner或求解器、不搜索latest。原生执行需要物化资源时，其有效期覆盖
实际消费者并确认writer退出；不能把临时解压路径当持久身份，不能由当前包补齐缺失历史快照。

本轮结构选择以可验证的职责分离为依据：保留已有源、布局、峰形及科学基础的数学实现，
因为独立 oracle 与真实消费者回归提供了有效基线；将这些实现搬到规范包，原文件改为有期限的单向桥。
File digests and Windows closed-file identity share the neutral I/O implementation. Resource admission,
run roots, publication/replay and writer lifecycle remain execution responsibilities.
使用标准 src 安装隔离当前目录与发行边界，完整 schema 单元随规范校验器交付；
算法、平台机制、资源和兼容调用分别验收，使现有输入/输出保证可逐项追溯。

已迁职责的活动算法只能保留一份，消费者直接使用规范API。旧顶层`common/`、`projects/`和
`integrations/`生产根均已退役，不再保留暂存桥、算法副本、双写或失败后回退。历史run继续使用自己的
冻结实现，当前安装包不能填补缺失快照。新源码冻结同时声明实际源码位置、资源与导入根，
安装边界和run身份分别验证。

本节定义目标与迁移约束，不宣称迁移、两种原生飞行或GUI/CAD资格已经完成。

下图说明当前已支持范围的职责，箭头表示输入、产物或只读引用的流向，不表示所有组合均已支持。
当前能力和未完成边界仍查项目PROJECT及[集成状态](INTEGRATION.md)。

```mermaid
flowchart TB
    Request["研究请求与所选动作"]
    Project["项目：器件物理模型与接口"]
    Assembly["集成：装配配方与连接"]
    Resolved["现有入口：统一解析并冻结输入"]
    Execute["公共执行与所选工具适配"]
    Prior["适用的已有资产"]
    Result["本次产物与只读资产引用"]
    Analysis["公共状态、损失与峰形诊断"]
    Decision["项目或集成：科学评价"]
    Request --> Resolved
    Project --> Resolved
    Assembly --> Resolved
    Resolved --> Execute
    Execute --> Result
    Prior -->|适用资产| Execute
    Prior -->|只读引用| Result
    Result -->|粒子事件与必要几何| Analysis
    Resolved -->|分析所需输入| Analysis
    Result -->|几何与场等证据| Decision
    Analysis --> Decision
```

器件提供者从[项目导航](../README.md#项目导航)进入；装配和正常运行从
[集成入口](ASSEMBLY.md#模拟路径选择)进入；执行、状态及诊断API从
[公共机制](REPOSITORY_OPERATIONS.md)进入。具体连接语义归[连接架构](COMPONENT_CONNECTION_ARCHITECTURE.md)。

```text
simulation_repo/
├─ README.md          # 人和 Agent 共用入口
├─ AGENTS.md          # Agent 执行行为
├─ config/            # 自动生成的项目发现注册表
├─ src/msplatform/    # 规范实现：components、assembly、workflows、backends、execution、contracts、exporters等
├─ tools/repository/  # 仓库门禁、规划、运行维护与资源调度入口
├─ tests/             # components、assembly、workflows、execution及simion、comsol等职责测试
└─ docs/              # 全仓规则、science、tools、references及历史索引
```

顶层旧根`common/`、`projects/`、`integrations/`已退役；当前生产代码与文档不得要求从这些根执行。
测试按实现职责归入根`tests/`，历史run和manifest中的原路径保持原字节，只用于追溯。

### 部件、实例与组装

“质谱仪设计与仿真平台”的使命见[愿景](VISION.md)。目录按实际职责划分。

| 对象 | 所有者与边界 |
|---|---|
| 部件设计及其独立能力 | `src/msplatform/components/<component>/`；维护参数、几何、物理模型、提供接口及自身验证 |
| 部件实例 | 在组装配方中引用提供者并绑定实例配置与身份；不为每个实例复制组件 |
| 跨组件组装 | `src/msplatform/assembly/`负责中立解析与装配，具名组合模型拥有共同匹配和联合物理 |
| 研究问题 | `research/` 中的普通作者输入、比较和说明。现有参考电场与注入条件研究使用同一公共计算和 Store。联合运行证据见 `docs/INTEGRATION.md` |
| 可复用机制 | 科学合同归 `contracts/`，执行归 `execution/`，技术实现归 `adapters/<technology>/`，独立计算接线归 `compute/`，科学产品归 `results/`。仓库门禁归 `tools/repository/` |

项目可以拥有完整分析器的物理设计，也可以拥有一个独立部件；“组装厂”不要求将现有项目按电极或
教材章节重新拆分。新增部件先检查已有设计、变体和工况能否表达需求；新增物理能力先明确模型与验证责任。
实例、端口、驱动、坐标、源和时钟的机器语义只由[连接架构](COMPONENT_CONNECTION_ARCHITECTURE.md)及其合同定义。
可发现、可布局、可运行与已验证是不同状态，项目和集成状态页各自记录，不由目录存在或愿景文字推定。

跨组件组装以声明式物理布局表达，中立解析归 `src/msplatform/assembly/`，公共计算接线归
`src/msplatform/compute/`。仍活动的旧应用和迁移接续见[架构迁移执行记录](development/architecture-migration.md)。
组装职责见[统一组装目标](COMPONENT_CONNECTION_ARCHITECTURE.md#统一组装目标)，
实施状态见[集成状态](INTEGRATION.md)。器件／仪器的物理设计与自身资格仍归组件提供者，跨组件联合证据归集成状态页。

目录保持浅层，新增层级必须承载明确职责。项目、变体、workflow与文档专题可按实际边界分层，
不为每个器件、软件或阶段建立同构空模板；不再以目录数量或统一深度代替职责判断。
根`docs/science/`、`docs/tools/`与`docs/references/`分别承载公共方法、工具经验和外部来源。

### 项目与软件平权

每个 `src/msplatform/components/<component>/` 是一个可独立理解、验证和交付的组件设计。组件可以按实际需要包含
`analysis/`、`config/`、`docs/`和邻近资源，但不要求空目录占位；求解器适配归`src/msplatform/backends/`，测试归根`tests/components/`等职责目录。
目录按知识对象和生命周期划分，不按“主软件/辅助软件”划分。选择结果以物理问题和统一契约
为准，不以某个求解器先完成为准。

项目ID对应一个边界明确、可独立设计、验证和交付的硬件设计概念，不对应没有明确接口的宽泛设计族。
共享设计生成逻辑、接口语义和主要用途的结构变体由同一项目维护，例如正交脉冲加速器的二区／三区
以及RF多极杆的四／六／八极。根入口和项目README显式列出变体，不能合并成无法按杆数或结构查找的总页。
各变体必须显式区分参数合同、resolved几何、验证状态和资产身份；结构变体不是仅改变工况的mode，
也不能以一个变体的通过代替另一个变体的证据。设计族仍通过机器元数据和Roadmap关联。
同一硬件只改变电压、频率、气体、粒子源或运行目的时使用mode；不同科学问题可有独立workflow，
参数扫描和优化候选使用run。改变杆数或加速区数属于结构变体，不能混入电气mode。
当主要功能、接口或验收与发布生命周期需要独立演进时，建立新的平级项目；不只按电极数量拆分项目，
也不只因共享公式或family名称合并项目。双锥气流接口、离子处理器、电子枪和EI电离源各自维护独立设计。
项目统一不要求把实现拼成大文件：几何、驱动、分析、求解器适配和专用workflow仍按职责分开。
独立组件可通过显式版本化接口向多个仪器设计提供领域实现，不复制到另一职责域。
`src/msplatform/`按组件、合同、装配、后端、执行与导出职责保留唯一实现；仓库级门禁与维护工具归`tools/repository/`，不建立双份权威。

项目发现见根[README](../README.md#项目导航)和[生成注册表](../config/project_registry.json)。

每个组件用`config/project.json`声明稳定项目身份、设计族、可选择能力及其真实成熟度；
`tools/repository/build_project_registry.py`据此生成根`config/project_registry.json`。根注册表只用于
项目发现和自动选择，不取代项目`PROJECT.md`、baseline/resolved参数合同或Roadmap，也不得手改。
发生行政改名时，活动源码、新run和新artifact只使用当前`project_id`。描述符`legacy_identities`保留
旧项目身份及唯一artifact位置合同：未迁移时`source_pending_relocation`只读旧根，完成逐文件身份复核
后原子切为`archived_verified`且只指向当前项目的具名`archive/`载荷；不得长期回退或搜索旧顶层路径。
旧manifest不改写、不追加新run，并始终按其recorded project identity验证；行政改名、设计整合和路径迁移
均不得改变原资格、状态或声明边界。多项目整合须显式映射原项目到新项目的结构变体、配置与能力，
不能将多个旧资格合成一个无条件项目资格；在途运行继续按其冻结身份完成和交接。
## 参数权威与单向派生

所有项目必须遵循同一条不可逆的数据流：

`物理输入参数 + 公式 + 明确精度规则 → 项目config中的baseline工程参数 → resolved参数化简化 CAD 几何 → COMSOL / SIMION / GPT / CAD交付`

- `baseline`不是任一软件当前文件的抄录，而是物理输入经公式计算后的唯一工程参数契约。
- 公式、输入量、单位和工程舍入位数必须机器可读并接受门禁；不得只把最终尺寸散写在代码或文档中。
- `resolved`参数化简化 CAD 是跨求解器的唯一几何中间表示：它必须保留决定电场、束路和接口语义的
  电极、孔槽、曲线、间隙、屏蔽和检测面；螺钉、倒角、支撑等不改变该语义的工程细节可省略。它应由
  同一合同生成或驱动 CAD、COMSOL、SIMION 和 GPT 的各自输入，禁止在不同软件中手工重画近似几何。
- 原始/遗留 CAD 只能作为经审计的机械尺寸、曲线尺度、包络和制造约束证据。它不能反向定义物理拓扑、
  坐标、焦面、电压或 `baseline`；若与理论合同冲突，保留证据并以理论生成新的 `resolved` 几何。
- COMSOL、SIMION、GPT、CAD及SolidWorks只能读取、生成或验证baseline/resolved，不得因网格、格式化、
  GUI显示、旧模型或某个求解器的现有数值而反向改写它们。
- 求解器文件中的几何仅是一次性离散副本：PA/IOB、MPH、场图、网格、STEP或求解器私有对象可以为运行
  而保存，但必须能够从同一冻结`resolved`完整重建，且不得保存独有的可调几何参数、成为下次生成的
  输入，或接受人工 GUI 几何编辑。求解器只读地接受冻结输入，输出只记录实际消费的派生身份与结果。
- 扫描参数也必须先形成候选契约，再联动生成各实现；禁止分别手改多个软件后凭肉眼判断一致。
- 序列化精度不得低于baseline精度。`%g`、Excel显示位数或GUI四舍五入不能充当工程参数定义。
- 若实现与baseline冲突，实现一律判为失效候选；在重新生成、跨软件门禁和正式CAD同步全部通过前，
  不得作为已验收实现。AI和人均无权为了迁就某一现有文件而擅自改变派生结果。

### 跨项目几何参数化标准

- 人工只维护`baseline`物理设计；项目解析器单向生成`resolved`，各软件不得重复推导或反写。
- `resolved`必须能导出可检查的简化 CAD，而不是只产生某一个求解器的私有脚本；各求解器的离散、
  网格和格式适配留在各自实现层，不得改变机械/物理几何语义。
- 数值模式与物理设计分层；候选运行参数不得反写物理baseline。
- 开发入口读取统一契约；SIMION等正式交付包可由该契约生成自包含文件，并接受过期门禁。
- 正式入口不得以缺失配置时回退到旧物理硬数字；候选覆盖不得反写baseline。
- 软件验证沿公共入口选择Changed、Owner或Repository范围，只注册实际拥有的检查职责；不要求每项目
  提供脱离具体职责的统一总门禁。不支持的能力在选择时立即拒绝并说明缺失条件，不能先跑完整套件。
- 范围、检查性质、环境与工具成本、科学模型和资格分别表达：语法与lint属于静态检查，动态行为回归不
  因无需商业软件就称为Static。普通运行自动做当前输入与资源准入，不先执行整套软件回归。
- 具体模型、输入、用途及资产按具名科学声明和发布合同验收，不设置跨声明的资格例外或总参数等级；
  软件检查通过不授予科学资格。正式几何仍按下文完成适用的COMSOL GUI与SolidWorks同步。

## 语言职责

- MATLAB负责既有COMSOL链的模型树、求解、GUI结果节点、MPH和验收用STEP导出。
- GEM/Lua/Fly2只负责SIMION几何、PA/IOB、粒子和运行时行为。
- Python负责求解器无关的数据规范、峰形/FWHM/统计、跨软件比较和正式分析图；可选外层CAD适配器
  可从同一完整Assembly导出候选STEP，不把CAD内核或商业应用依赖引入科学内层。
- PowerShell只负责Windows环境检查、进程调用和PASS/FAIL门禁，不实现物理公式。
- JSON/CSV是跨语言机器契约；Excel只允许人工导入和检查，不能作为唯一真值。

分析算法不得在MATLAB、Python、Lua和Excel中平行发展多份。某项目建立Python参考实现后，
软件内MATLAB图表只作为GUI展示和对等检查；正式跨软件指标以项目`config/`中的版本化分析契约
和Python参考实现为准。公共Python代码仍须经过第二个项目实际复用后才能提升为共享实现；科学核心与仓库运行机制分别按上述边界归属。
## GUI 与 CAD 门禁

- COMSOL：影响物理或数值结果的几何、选择、材料、物理场、粒子释放、网格、Study、Solver、
  数据集和派生值必须持久化为 Model Builder 中可见、可编辑、可保存的节点。必须重新打开 MPH，
  验证 GUI Compute 使用预期设置；只验证脚本 `runAll` 不足。
- SIMION：正式 IOB 的 PA 实例、坐标、电压、粒子定义和 Program 必须能在 GUI 中检查。关键
  物理不能只藏在命令行参数或外部后处理里；数值检测面也必须有 GUI 可见实体。
  独立几何和带驱动未求解模型按其实际阶段检查，不要求随机源或已求解场；必要原生格式控制项必须
  明确为零粒子。未求解模型的驱动必须有真实消费者与读回证据，不能仅保存装饰性电压JSON。
- 几何联动：迁移器件、间隙、电极厚度、孔径、屏蔽件和检测面尽量由统一参数派生。跨求解器
  测试必须证明坐标、有效面、粒子表和统计定义一致。
- SolidWorks：正式机械几何一旦确认，必须在同一任务更新正式 COMSOL MPH 和 SolidWorks
  零件/装配体，并验证数量、版本、变换、保存错误/警告和参数一致性；未同步不得称为正式完成。
  独立候选CAD出口不自动改变任何发布或科学声明状态，但须记录完整所选实体、理想项排除、单位、唯一位姿及来源，
  并独立验证目标SolidWorks版本冷打开。STEP可读不等于参数化原生特征树。

CAD和后端模型从同一Assembly并列投影，不互为隐含前置。导出／模型准备默认不打开GUI；显式打开
也不得隐藏Refine、Compute或Fly，须先核对缺PA与同名wgem、Program及初始化钩子等自动计算路径。
原生文件生成、只读重开、GUI查看、求场和飞行分别记录副作用及完成证据，不能相互代替。

## 文档维护与阅读体验

### 文档存放位置

先按知识所有者选位置，再按用途选文档；同一内容不因软件、Agent或一次对话重复保存。

| 内容 | 保存位置 | 留在入口中的内容 |
|---|---|---|
| 全仓使命、阶段及稳定规范 | 根`docs/`对应权威页 | 根README选任务，`docs/README.md`提供完整文档目录 |
| 跨设计科学与数值方法／工具经验 | 分别为`docs/science/`／`docs/tools/` | 任务目录链接专题，避免逐器件增加根级特例 |
| 项目当前事实与独立资格 | 项目`docs/PROJECT.md` | 项目README给用途、任务导航和特有前提 |
| 项目软件实现与命令 | 项目`docs/COMSOL.md`、`docs/SIMION.md`、`docs/CAD.md`，只建立实际使用的软件页 | 项目README统一导航，PROJECT只写跨软件结论及链接 |
| 项目专属推导、研究合同与发表材料 | 项目`docs/`既有专题目录 | 状态页链接，保留定义、假设和证据边界 |
| 跨组件当前状态与操作 | 根`docs/INTEGRATION.md`、`docs/ASSEMBLY.md`及`src/msplatform/workflows/`邻近说明 | 根组装入口统一导航 |
| 公共代码API与使用方式 | 科学核心与仓库机制的实际API由[公共机制入口](REPOSITORY_OPERATIONS.md)导航至`src/msplatform/`或`tools/repository/`的最近说明 | 根文档不复制调用细节 |
| 学术参考书与论文 | `docs/references/literature/` | 书目、来源身份、适用主题及页码；PDF本地保留 |
| 供应商原始手册 | `docs/references/software/` | 软件版本、官方来源及定向章节；PDF本地保留 |
| 科学里程碑、旧方案与必要审计 | 所属`docs/history/` | 每个所有者维护唯一索引；根用AUDITS，项目或集成README链接其索引 |
| 普通编辑历史与重复全文 | Git固定提交及原路径 | 不因调整篇幅、链接或目录再复制全本快照 |
| 文档示意图与再生成脚本 | 正文附近的`figures/` | 图的假设、来源和复现入口；运行结果图仍归artifacts |
| 冻结输入、求解结果、模型和运行日志 | 仓库同级`artifacts/`的所属owner | 文档引用必要证据，不复制载荷 |

文档示意图可以随文进入Git；科学结果图、模型、粒子表和运行报告由所属run管理。
可维护历史索引与冻结正文分开，普通编辑由Git追溯；旧owner退役的处理见生命周期，不保留第二套活动项目入口。
外部原始资料不属于仓库自产技术结论；引用它们不绕过知识提升条件。
PDF本地保存和历史冻结的具体规则见[生命周期](LIFECYCLE.md#外部参考资料)。
新增独立文档应能回答现有页面不能清晰承载的问题；增加一个入口后应同步上级导航。
无需为每个项目建立同样数量的文档，也不为减少文件数合并具有独立假设、接口或验收责任的专题。

软件名称用于定位实现；章节按输入、运行、验证和故障组织。COMSOL通用指南负责选择路线，API页负责
调用语义，排错页负责症状到检查的路径；项目软件页只记录本项目接线。SIMION通用参考与公共实现README
同样区分工具行为和仓库API。CAD页保留格式中立名称，SolidWorks桥接细节归公共实现，避免把机械交付等同于单一软件。
跨软件共用的项目代码职责归`docs/IMPLEMENTATION.md`；同一流程不在几个软件页中重复。

### 内容与篇幅

规范说明应当如何工作，机器合同定义输入与接口，冻结证据证明实际验证范围。三者不一致时记录差异、
核对实现与来源；不得只按文档优先级改写物理事实、预注册门槛或历史结果。

| 内容 | 维护方式 |
|---|---|
| 项目入口 | 用途、按任务导航、可执行入口；不复制资格和运行结果 |
| PROJECT / INTEGRATION | 当前能力、合同入口、资格及证据、限制、开放动作与关闭条件 |
| 操作说明 | 工作目录、前提、显式输入、命令、输出和成功含义；标明商业执行和占位参数 |
| 理论 | 问题、符号与单位、假设、推导、适用域、原始来源、实现及验证入口 |
| 发表材料 | claim定义与来源归claim registry；证据状态归evidence matrix；研究计划不复制结果 |
| 通用经验 | 区分官方支持、项目实现和workaround，说明版本与实测范围 |

更新当前答案时替换失效叙述；只有达到[归档条件](LIFECYCLE.md#history-冻结条件)的科学或迁移记录才冻结，
普通文字修订和重复段落合并由Git保留。
每个事实只维护一个正文；参数表优先链接机器合同，派生展示必须注明来源且可重建。
新增文件先确认已有位置无法承载独立职责，不按每次对话、重试、软件阶段新建说明。
合并前检查代码、合同、历史和外部消费者；短迁移路由允许保留，不能包含第二份公式或状态。

正文使用中文叙述和稳定领域术语；代码标识保留原名。一个段落解释一个问题，操作用编号、比较用表格。
表格以结论和证据短链接为主，长路径、时间线及长解释放到正文或原证据。代码块标明语言；公式统一使用
GitHub可渲染的math围栏或行内数学。标题表达内容，避免用日期或不断增加编号组织当前状态。
长文提供任务目录；历史索引可用details折叠，但保留可检查的链接。既有冻结材料不批量改排版。

根入口约100–150行、项目入口约50–100行、状态页约150–250行是编辑参考，不是硬门禁。
超长、重复段落和宽表触发职责审查；独立推导、预注册合同和必要技术说明可保持合理篇幅。
常见任务应从项目入口两次导航内找到当前状态、机器合同、操作与证据；检查源码也要检查渲染结果。

### 按任务读取与局部检索

入口按“要回答的问题”指向正文的具体章节，并说明继续阅读的触发条件；不要把全部理论或软件手册
串成固定前置链。开发任务的必读集合由[开发标准阅读导航](DEVELOPMENT_STANDARDS.md#阅读导航)维护，
项目入口只增加本项目的前提。适用域、禁止路径和失败条件放在对应命令或结论之前，不能只在文末补充。

搜索命中是定位线索：采用某段指令前，读其所属章节的状态、适用域和权威引用。被取代内容不得在活动
正文中继续使用“当前”“任何下一步必须”等无时间限定的执行语气；按生命周期冻结旧过程，在原入口
明确给出替代路径。尚未发布的工作区能力应明示候选状态，不能仅靠有无链接、文件存在或排版区别表达。

理论保留定义、假设、推导和可证伪条件；研究计划维护实验矩阵；阶段合同维护进入/退出门槛；证据矩阵
维护当前通过状态。其他页面引用该正文，不再次抄写样本量、阶段结果或待办。表格缺项应写明“不适用”
及原因、明确待定边界或引用权威章节，不能用空白让读者猜测。修订时间点绑定相关合同或审查修订，避免
把“当前有未提交修改”作为长期项目事实。

文档升级的人工验收使用真实任务：只给入口和问题，复核读取者能否找到输入权威、当前资格、执行前提、
停止条件与验证入口；同时记录读取文件/章节和遗漏、误取旧指令的情况。优先修复错误答案和漏约束，再
减少无关阅读。链接可达、行数下降或结构门禁通过均不能单独证明知识一致性或科学资格。
