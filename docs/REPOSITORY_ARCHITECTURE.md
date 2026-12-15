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
|集成连接语义、接口权威与运行操作|[连接架构](COMPONENT_CONNECTION_ARCHITECTURE.md)定义语义，[装配操作](ASSEMBLY.md)及[显式文件命令](CONNECTIONS.md#installed-explicit-file-inputs)给出当前入口，机器合同定义输入|组件软件文档中的第二套链路规则或已退役的ARCHITECTURE/RUNNING入口|
|跨项目统一组装的目标目录、配方、组件接口与切换合同|[连接架构](COMPONENT_CONNECTION_ARCHITECTURE.md#统一组装目标)；跨项目阶段归Roadmap，局部任务归参与方PROJECT／INTEGRATION|新建同义组装标准、把迁移目标写成当前执行能力|
|某项目的 COMSOL 节点、网格、求解、GUI 操作和独立错误|项目 `docs/COMSOL.md`|根通用文档，除非已跨项目验证|
|某项目的 SIMION PA/GEM、Program、Fly2、网格、GUI 和独立错误|项目 `docs/SIMION.md`|COMSOL/CAD 文档|
|某项目的 STEP、坐标和保存验证|项目 `docs/CAD.md`|SIMION/COMSOL 文档|
|已关闭、被取代或达到明确里程碑且仍需追溯的长过程|所属项目或integration `docs/history/`|当前状态入口或活跃运行日志|
|全仓日期化审计、处置清单和一次性盘点|根`docs/history/`；稳定索引为[`docs/AUDITS.md`](AUDITS.md)|根`docs/`稳定参考层或项目PROJECT|
|机器必须共同读取的项目参数|项目 `config/`，优先 JSON|散落在文档中的多份数值|
|项目身份、设计族、机器能力和成熟度|项目 `config/project.json`；根注册表自动生成|Roadmap或人工维护的第二份项目表|
|领域请求字段与输入校验|所属`inputs`／科学领域的类型和校验器、`contracts/schemas/`；作者文件引用唯一科学定义，执行准入归`execution`|自然语言猜测、第二执行Plan或求解器脚本中的隐藏默认|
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

可安装实现采用模块化单体。普通计算接受明确的领域请求或已发布产物引用，由现有公共 API／CLI
提交；不以 Study、Case、Recipe、Workflow 或可执行 campaign 作为前置容器。作者可以在
`research/<科学问题>/` 使用普通文件组织输入、参数展开、比较与结论，也可直接调用 API。
研究目录、标签和轮次不决定算法、执行顺序或科学缓存身份。

`inputs` 解析作者输入并调用唯一领域校验；组件和科学域拥有模型与方法，`assembly` 表达物理组合，
其具名模型拥有真正跨组件的联合科学。`compute` 与现有具名应用接线复用这些能力和唯一 execution／Store，
`adapters/<technology>` 负责实际技术实现。参考路径使用 `ReferenceTraceRequest`、
`compute.api.calculate` 及 `calculate_many`；其它能力以当前已发布的具名合同和入口为准，不能由架构示意推定支持。

组件、实例、源母群、物种、坐标和唯一时钟必须保持可追溯。Assembly 的物理内容身份、请求身份、
run 身份与显示标签分开；未支持的组合明确拒绝，不增加友好别名或空组件来制造支持。
当前合同、迁移证据和未闭合边界查[架构迁移执行记录](development/architecture-migration.md)及
[集成状态](INTEGRATION.md)。本页定义稳定职责，不将工作区中的实现或局部通过写成整体迁移完成。

安装命名空间不等于全部都是纯科学内层。选定真实链沿以下单向依赖交付，未知新域须显式审查，
不能通过允许任意`msplatform`内部导入来扩大边界：

| 域 | 允许依赖及副作用边界 |
|---|---|
| `contracts` | 中立类型、单位、身份与数据合同；不导入组件、应用、技术实现或执行层。 |
| `inputs` | 作者文件、引用和显式选择的解析及准入；调用所属领域校验，不因读配置而求解或发布。 |
| `physics`／`fields`／`gas`／`tracing`／`particle_release`／`analysis` | 所属科学定义、算法及已声明的中立依赖；不导入研究目录、应用、Store、宿主探测或商业 SDK。 |
| `components`／`assembly` | 组件公开科学合同、物理实例和组合语义；具名联合模型只消费实际需要的公开科学接口，不管理进程或发布。组件内部不反向依赖联合装配模型。 |
| `io`／`results` | 中立文件身份、规范产品与精确版本的只读记录；读取不授予科学适用性，不启动执行、补算或搜索当前源码。 |
| `compute` | 稳定的 Python 入口、具名请求及确有语义的计算组合。`compute.api.calculate` 只分派已经支持的请求；没有额外语义且不属于稳定入口的转接不单独保留。 |
| `applications` | 领域应用操作是准入、产物衔接和执行协调的唯一所有者。复用科学层与 execution／Store，不反向导入 compute，不复制公式、接受条件或生命周期。 |
| `adapters/<technology>` | 消费已准入事实和中立技术合同，编码厂商输入、调用工具、解析原生输出；不重建装配权威、选择研究政策或依赖另一厂商内部科学实现。CAD 及导出也按实际技术归属。 |
| `execution`／`storage` | 唯一运行、资源、writer、保护、恢复、发布与保留机制；消费显式科学政策和回调，不制定科学残差或接受条件，不反导应用、组件或 adapter。 |
| `visualization` | 消费已提供的数据和显示设置；不反向导入组件、装配、Store 或求解器，不为绘图触发补算。 |
| `research`／`presets` | 研究组合已公开的计算能力；预设只提供显式选择的版本化作者输入。公共入口接收解析后的请求或明确的输入引用，不导入研究代码、不按项目名查找预设，也不从研究目录补默认配置。 |
| 能力发现与示例 | 查询现有描述符、读取唯一版本化输入；import 不探测许可证、建工作目录或运行工具。 |

这条边界适用于所有下游，而不只求解器。Component 和 Assembly 提供当前操作确实需要的几何、位姿、物理参数或科学判据；同一物理输入可以分别供求解、CAD 导出、分析和显示使用。文件格式、归档路径、缓存、进程和绘图由对应下游管理。保持数据合同和物理语义不变时，替换下游实现不得要求 Component 或 Assembly 改代码；需要新的物理输入时，由应用明确传入，不从项目私有规则或目录反向推断。

以上游可更换的联合模型为例：Assembly 负责装配和连接；换注入组件或增设上游导引件后，同一分析器调压流程仍消费由当前装配提供的入口粒子、坐标和时钟，不读取旧装配的预设或默认值。是否支持具体组合，以该组合的已验证合同为准。

每个 Component、Assembly、功能模块和具名 compute 能力只依赖声明过的公开接口。
跨模块传递公开类型、参数或显式产物引用。Assembly 负责组合、位姿及具名连接的科学准入；
通用几何、求解器和执行机制消费已准入事实，不识别具体装配。保留必要科学校验。

**独立性验收**按受影响能力抽取最小真实请求，从安装包在源码树外验证三步：

1. **导入**。让无关组件、未选适配器和研究目录不可用，公开入口仍能加载。
2. **调用**。经公共入口提交该请求，分派时不得为判断类型而依次加载无关能力。
3. **运行**。执行到可核对的结果，交给真实消费者读取。缺少必需依赖时应明确拒绝；
   装配准入还须对照合法组合和违反当前合同的冻结快照。

归属清单只用于定位。抽查时跟踪实际调用，核对谁定义判据、谁控制进程、谁持有产物以及谁消费；
不要用目录名、字段齐全或静态导入通过替代运行证据。依赖规则见[共享职责](DEVELOPMENT_STANDARDS.md#共享职责与依赖方向)。

CLI 只把用户输入转成具名请求并报告结果，与 Python 入口共用同一个领域应用操作。新增能力不用同时新增 CLI、通用分派和具名转发；只增加明确需要的入口，已承诺的导入路径、签名和拒绝行为不因减层而破坏。不为分派新建注册平台或抽象层。

目录名不提供额外导入权限；具体已声明依赖由
`tests/contracts/test_scientific_core_boundaries.py` 校验，不以整包白名单代替真实职责。
旧 `workflows`、`backends` 等路径若仍有活动调用，必须按实际职责继续迁移，不能作为另一套正式分层；
其路径、消费者与未完成证据在迁移执行记录中逐项说明，不用改目录名、转发或长期双实现代替迁移。

包资源与代码共同交付，冻结使用该次快照中的同一资源；不得在缺件时搜索作者checkout或当前安装。
组件默认值必须来自可查看的版本化科学定义。几何编译不构造假粒子源，不隐式求场、Fly或打开GUI。

公开ResolvedComponent携带本次完整已解析设计及由同一设计派生的接口；Assembly组合完整父布局和
全部提供者设计，局部scope保留父来源。布局视图不能替代内部几何，后端不得从checkout补数据。
对象对外承诺输入不变时，嵌套内容须实际只读或返回独立副本；冻结dataclass外壳不足以保证这一点。
组件复用按具名无环依赖声明，检查实际Python导入与声明图；内部OA不因复合关系被重复实例化。

Component 用稳定的几何区域名称记录加密的位置、目的及推荐默认尺度。Assembly 负责整机几何、坐标、物理边界及数值方案，发起整机求场；两端由各自的适配器建模、划网格和求解。

SIMION 在 D 轮由 Component 各自定义一张 PA 的用途、网格与几何，Assembly 负责包含全部必要电极影响、外边界和跨部件耦合的整机粗 PA。五栅 OA＋TOF 代表例允许粗 PA 对原位零厚度栅采用有记录的场离散近似。粗 PA 必须保留栅的宏观电势和屏蔽作用，粗栅近似只用于求场和背景电势。
该代表例的精确栅在所属 Component 的局部 PA 上按实际装配位姿对齐节点。局部计算用同一工况粗 PA 的插值电势作为人工边界，保留真实电极及物理边界后重新求解。验证接缝、有效范围和粒子通过后，局部 PA 在指定区域替换粗场。粒子碰撞使用真实几何，粗栅的近似节点与人工求解边界不作为碰撞面。
[历史 OA 前端覆盖](https://github.com/Bibibabibobi96/mass_spectrometry/commit/eac37992b846d00492cc9b13e80d78db78d98c8e) · [现有 SIMION 局部场求解资源](../src/msplatform/adapters/simion/resources/build_dirichlet_patch_basis.lua)

有效电场选择以整机背景 PA 为最低优先级。经验证的局部 PA 在声明的有效范围内取代背景，范围外使用背景。重叠位置只使用选中的电场。Assembly 解析局部区域的覆盖关系，明确的子区优先于父区。同级或交叉区域的覆盖关系不明确时拒绝装配，直到给出明确解析。SIMION adapter 将解析结果转换为实际工作台优先级并记录，以局部内、局部外、边缘和适用的重叠点确认取场，冷开工作台后应得到相同选择。这里规定装配局部场的准入条件，多处、多级覆盖仍属后续范围。[SIMION 工作台重叠电场规则](https://simion.com/info/particle_trajectory_calculation.html#overlapping-pa-instances)

局部 PA 的人工求解边界和有效取场窗分别定义。在实际切换面两侧验证场选择、真空通行和真实电极命中。人工 Dirichlet 边界可由 PA 电极节点实现，工作台必须在粒子到达这些节点前切回背景场，保持真实挡板和电极的碰撞语义。[历史 OA 切换面设计](https://github.com/Bibibabibobi96/mass_spectrometry/blob/eac37992b846d00492cc9b13e80d78db78d98c8e/docs/COMPONENT_CONNECTION_ARCHITECTURE.md#L79-L88)

COMSOL adapter 按 Assembly 的整机网格策略和 Component 的推荐区域，在同一装配模型中细化指定区域并联合求解。公共层统一几何、物理条件和命名区域语义，各求解器管理自己的网格、算法及原生标识。

后续的数值配置采用 Assembly 全局策略与 Component 默认细化。显式配置可在装配实例上替换指定区域的默认值或追加区域，未指定区域继续使用默认。部件内和部件间的多处、多级加密属于后续范围；无法明确解析的重叠应拒绝，并记录实际采用的离散设置以便复现。D 轮仍以上述整机物理边界和已定验收为准。

发布的场／轨迹经显式manifest及record只读重开；数据闭包与再次执行所需代码／工具闭包分别验证。
重开不运行历史源码、不启动owner或求解器、不搜索latest。原生执行需要物化资源时，其有效期覆盖
实际消费者并确认writer退出；不能把临时解压路径当持久身份，不能由当前包补齐缺失历史快照。

职责迁移保留已验证的物理算法和数值基线，切换真实消费者，并删除被替代的活动实现；不保留单向桥、
双写或缺件后回退。源码、资源与完整 Schema 随同一发行版本交付，标准 src 安装用于验证发行边界。
来源、算法、格式与执行变化分别验收；路径变化不自动继承原资格，也不能悄然改变源、时钟或精度。

旧顶层 `common/`、`projects/` 和 `integrations/` 生产根已退役。历史 run、manifest 和冻结源码
保持原字节，只通过其版本化记录作受限冷读；不能执行旧源码作为新运行或由当前安装补齐缺失快照。
已启动的冻结运行按既有合同收尾，不授权从旧入口发起新计算。新冻结声明实际源码、资源和导入根，
数据完整性、科学适用性与可再次执行的当前能力分别验证。

本节定义目标与迁移约束，不宣称迁移、原生飞行或GUI/CAD资格已经完成。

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
├─ src/msplatform/    # 领域与Assembly、inputs、compute/applications、adapters、results、execution/Store
├─ research/          # 普通研究输入、比较规则、说明和证据引用
├─ tools/repository/  # 仓库门禁、能力查询与维护工具
├─ tests/             # 按真实科学、技术和执行职责组织的验证
└─ docs/              # 全仓规则、science、tools、references及历史索引
```

顶层旧根`common/`、`projects/`、`integrations/`已退役；当前生产代码与文档不得要求从这些根执行。
测试按实现职责归入根`tests/`，历史run和manifest中的原路径保持原字节，只用于追溯。

### 现行模块盘点与隔离边界

下表是 `e4530aeb` 的 Git 跟踪盘点：名称表示当前落点，职责表示应守的边界，不代表已通过隔离验收。列出全部安装顶层包与直接模块、全部 Component 包及 Assembly 分组；下钻仅在有独立职责处列名，不把每个实现文件当成新模块。活动实现与冻结历史分开。

| `src/msplatform/` 当前落点 | 职责与隔离边界 |
|---|---|
| `__init__.py`、`__main__.py`、`cli.py` | 包身份及命令入口；只解析、分派既有 API、呈现结果，不拥有科学或执行策略，不因 import 启动工具。 |
| `capabilities.py` | 查询版本化能力与缺口；调用现有准入声明，不运行工具，不把支持能力等同验证资格。 |
| `components` | 部件物理设计、几何、电极、端口与专属科学；只公开合同，不读取其他部件私有实现或应用执行。 |
| `assembly` | 声明实例、位姿、端口、覆盖与具名联合科学；消费部件公开合同，不复制部件模型，不调用商业软件。 |
| `compute` | 公开类型和稳定的计算入口；只保留有语义的组合，分派给正式应用，不承担过程、归档或物理定义。 |
| `applications` | 唯一领域准入与调用编排；连接明确请求、科学所有者、适配器和产物，不另造公共机制。 |
| `contracts` | 类型、schema、单位及可复验身份；不得反导应用、部件或供应商。 |
| `inputs` | 解析并校验显式作者输入和产物引用，不默认扫描仓库及作者目录，不触发求解。 |
| `examples` | 随安装包交付的最小示例和共享见证配置，显式选用；不等于研究默认配置。 |
| `physics` | 共享常量及物理量关系；只消费中立数据，不知道几何所有者或运行环境。 |
| `fields` | 场表示、编排所需的中立采样说明及数学操作；不从项目名推断模型或发布范围。 |
| `gas` | 共享气体状态和气体物理合同；不反导某组件、输出存储或厂商碰撞实现。 |
| `particle_release` | 根据显式参数生成／校验初始粒子；不读取某组件的私有源默认值，不承担追踪。 |
| `tracing` | 共享追踪模型、运行语义与物理状态；消费已声明场、边界及源，不认识具体流程。 |
| `analysis` | 纯分析算法及共享数值判据；输入明确，不为缺数据触发补算或反查项目。 |
| `visualization` | 由给定数据及显示参数生成图表；不反导科学项目、Store 或求解器。 |
| `io` | 通用 I/O、文件身份及可验证读写；不定义科学产品、装配、计划或归档策略。 |
| `results` | 规范产品和已封存结果的公开冷读；不重新求解、发布或判断科学适用性。 |
| `adapters`（`cadquery`、`comsol`、`simion`） | 独立技术实现：分别编码 CAD、COMSOL 与 SIMION 原生接口；只接收已准入的几何、物理、数值和输入记录，不识别命名装配或反导另一适配器。 |
| `execution` | 宿主、启动、资源过程、writer/恢复和受管发布；消费显式操作、约束及回调，不做科学选择。 |
| `storage` | Store 身份、登记、引用、保留、容量与清理；不解释组件、场模型或结果科学含义。 |

| 当前 Component 包 | 独立物理职责（组合仍归 Assembly） |
|---|---|
| `orthogonal_accelerator` | OA 二区／三区的几何、驱动与独立源/聚焦合同。 |
| `single_reflection_tof` | 单反射 TOF 漂移、反射镜、命名电极及探测面。 |
| `single_reflection_oa_tof` | 历史复合身份和仍有真实消费者的联合科学／记录入口；**不是**新装配可注册的复合部件，不给旧执行增兼容。 |
| `multi_reflection_tof` | MR 反射镜、棱镜、条带及其电压/几何权威；可替换入口的物理匹配由具名装配负责。 |
| `rf_multipole` | 四／六／八极杆模型与 RF 场、相位、杆组合同；不拥有其他部件的粒子事件。 |
| `ion_processor` | 双压力区、RF 导引与捕获/释放、独立 IP 事件；通过已声明入口接收上游状态。 |
| `dual_cone_tandem_quadrupole` | 双锥串联四极杆及其结构、气体/传输物理；不接管通用杆组或执行。 |
| `apertured_tube_electron_impact_ion_source` | 开孔长管 EI 源机械与物理参数；不拥有公共 COMSOL 执行。 |
| `transverse_helical_filament_wehnelt_electron_gun` | Wehnelt 与横置灯丝实体、机械/电学合同；不规定通用电子终态。 |
| `__init__.py`、`catalog.py`、`model.py`、`registry.py`、`cad_geometry.py`、`geometry_members.py`、`round_rod_geometry.py`、`shape_query.py` | `components/` 共享门面、公开组件对象、已知 provider 注册和中立形状/成员投影；不是研究分派或装配策略宿主。 |

| 当前 `assembly/` 分组 | 职责与隔离边界 |
|---|---|
| `__init__.py`、`factory.py`、`model.py`、`identity.py`、`resolve_assembly.py` | 显式组装、独立快照、物理身份与通用投影；只在具名准入处做专有匹配，投影不反调具名模型。 |
| `connection.py`、`port_mating.py`、`containment.py`、`geometry_primitives.py` | 配对、孔口、包含和位姿几何规则；RF–IP、RF–OA 具名入口在此核对应真实连接，不让通用求解器重新推断。 |
| `electrode_binding.py`、`electrostatic_domain.py`、`detector_surface.py`、`scalar_domain_coverage.py`、`scalar_interiors.py`、`scalar_representation.py` | 投影电极、探测面与连续场作用域/覆盖事实；只输出合同，不决定供应商网格或结果。 |
| `accelerator_interface.py`、`ip_mr_connection.py`、`ip_mr_scalar_basis.py`、`ip_mr_collision_priority.py`、`dual_cone_source_placement.py` | 加速入口提案、IP–MR 配对/基底/碰撞优先级及双锥源位姿；各只负责选定组合的科学事实，不能被无关装配默认加载。 |
| `models/` 的 `models/__init__.py`、`models/oa_mr.py`、`models/oa_mr_flight.py`、`models/oa_mr_observations.py`、`models/mr_cad.py`、`models/mr_static_field.py` | OA–MR、IP–MR（及 RF→IP→MR）相关具名机械与飞行观察、MR CAD/静场投影；不混同不同组合的证据或引入运行状态。 |
| `models/oa_tof/` 的 `__init__.py`、`frontend.py`、`layout.py`、`mechanical_contacts.py`、`split_geometry.py`、`split_fields.py` | OA–SRTOF 及 RF 前端组合选择、几何与局部/全局场合同；消费部件，不跑场或追踪。 |
| `models/oa_tof/` 的 `accelerator_reflectron.py`、`axial_focusability.py`、`axial_ideal.py`、`conditional_focusability.py`、`design_compilation.py`、`finite_interval_design_compiler.py`、`ideal_root_solver.py`、`ideal_time_of_flight.py` | 联合加速－反射的解析/理想设计与求根；纯科学实现，不受 Solver 或运行配置目录控制。 |
| `models/oa_tof/` 的 `ideal_acceptance_density.py`、`ideal_acceptance_design.py`、`ideal_acceptance_experiment.py`、`ideal_acceptance_linear_design.py`、`ideal_acceptance_theory.py`、`ideal_source_comparison.py`、`ideal_source_working_points.py` | 联合接受度和源/工作点数值比较；只接收入参，不以某次研究或运行名选方法。 |
| `models/oa_tof/` 的 `paired_control_derivative.py`、`paired_static_field.py`、`physical_control.py`、`real_field_selection.py`、`real_field_sensitivity.py`、`three_zone_numerics.py`、`three_zone_oracle.py`、`three_zone_resolved_design.py`、`three_zone_response.py`、`three_zone_robustness.py`、`three_zone_search.py`、`two_zone_benchmark.py` | 具名联合静场选择、响应、敏感度及二区/三区对比；不负责原生调度、发布或全仓默认设置。 |

| 当前 `compute/` 公开请求与门面 | 独立能力边界 |
|---|---|
| `__init__.py`、`api.py`、`inputs.py`、`capability_planning.py` | 稳定入口、类型及显式预检；不复制分析算法、资源执行或物理设定。 |
| `cad.py`、`sampling.py`、`simion_layout_registration.py` | 几何导出、场采样和显式技术登记请求；不读取某研究的默认网格或装配。 |
| `trace_input.py`、`reference_trace.py`、`trajectory_analysis.py` | 连续追踪输入、独立参考追踪及结果分析；以类型和产物相连，不互相绕过准入、重开写入。 |
| `gas_flow.py`、`ion_processor.py`、`wehnelt_model.py`、`rf_transport.py`、`rf_mass_filter_l1.py` | 具名部件/物理能力请求；只保留已承诺的公开入口，不为同义转发增加实现。 |
| `oa_focus.py`、`oa_design.py`、`oa_acceptance.py`、`oa_ideal_grid.py`、`oa_mr_timing.py`、`reflectron_compensation.py` | OA、反射器及装配联合计算的公开输入和必要组合；科学判据各归自身所有者。 |
| `oa_cross_solver_reanalysis.py`、`oa_field_diagnostics.py`、`oa_field_reanalysis.py`、`oa_two_zone_comsol.py`、`oa_two_zone_simion.py`、`paired_accelerator_pulse.py`、`paired_static_field.py` | 具名场诊断、对照和执行请求；分别复用公共产物与适配器，不把技术细节反向带入科学或组件。 |

| 仓库作者、构建与验证区 | 现状及边界 |
|---|---|
| `research/` | 仅 `reference_field_response`、`reference_injection_velocity`、`reference_trace`：6 份 TOML、2 份 Markdown。由作者选入现有 API，未发现运行时反向扫描。 |
| `presets/` | 该快照无 Git 跟踪目录或文件；如确需出现，只持有显式选择的共享作者配置，不自动发现或执行。 |
| `pyproject.toml`、`requirements-lock.txt`、`requirements-cad-step-lock.txt` | 构建和依赖锁定；只描述可安装性，不能为求解或科学行为补隐式依赖。 |
| `tests/` | 行为、边界、隔离安装及必要原生对比；运行时不依赖测试夹具。 |
| `tools/repository/`、`.github/workflows/`、`.githooks/`、`.agents/` | 开发、CI、提交检查及协作；不能成为已安装计算的依赖。 |
| `docs/`、`README.md`、`AGENTS.md`、`CLAUDE.md`、`.gitattributes`、`.gitignore` | 导航、规范、冻结历史、协作规则与 Git 元数据；不承载生产可执行入口。 |

现行软件隔离的已验证范围：普通装配不加载 MR 私有资源；仅实际选中的 OA–MR 连接调用其专属校验；IP 事件使用公共粒子事件合同。IP–MR 已发布场的准入直接使用同一份 IP–MR 场绑定实现，不读取 RF Program；独立 RF 也不加载 IP–MR 场传输。已用含 RF 的 17 基底 HDF5 v2 封存场核对新旧冷读等价，此证据不扩大无 RF 碰撞或原生追踪资格。MR 参考配置仍显式绑定 OA 几何，不是可替换上游的通用合同。DA08 仍按实际入口核查跨语言、离仓及适用原生证据，不以目录盘点替代验收。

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

目录保持浅层，新增层级必须承载明确职责。项目、变体、科学模型与文档专题可按实际边界分层，
不为每个器件、软件或阶段建立同构空模板；不再以目录数量或统一深度代替职责判断。
根`docs/science/`、`docs/tools/`与`docs/references/`分别承载公共方法、工具经验和外部来源。

### 项目与软件平权

每个 `src/msplatform/components/<component>/` 是一个可独立理解、验证和交付的组件设计。组件可以按实际需要包含
`analysis/`、`config/`、`docs/`和邻近资源，但不要求空目录占位；求解器及CAD技术适配归`src/msplatform/adapters/<technology>/`，测试归根`tests/components/`等职责目录。
目录按知识对象和生命周期划分，不按“主软件/辅助软件”划分。选择结果以物理问题和统一契约
为准，不以某个求解器先完成为准。

项目ID对应一个边界明确、可独立设计、验证和交付的硬件设计概念，不对应没有明确接口的宽泛设计族。
共享设计生成逻辑、接口语义和主要用途的结构变体由同一项目维护，例如正交脉冲加速器的二区／三区
以及RF多极杆的四／六／八极。根入口和项目README显式列出变体，不能合并成无法按杆数或结构查找的总页。
各变体必须显式区分参数合同、resolved几何、验证状态和资产身份；结构变体不是仅改变工况的mode，
也不能以一个变体的通过代替另一个变体的证据。设计族仍通过机器元数据和Roadmap关联。
同一硬件只改变电压、频率、气体或粒子源时，使用该能力支持的明确输入；
不同科学问题使用领域请求与普通研究文件，参数点和优化评价沿用实际执行记录。改变杆数或加速区数属于结构变体，不能混入电气mode。
当主要功能、接口或验收与发布生命周期需要独立演进时，建立新的平级项目；不只按电极数量拆分项目，
也不只因共享公式或family名称合并项目。双锥气流接口、离子处理器、电子枪和EI电离源各自维护独立设计。
项目统一不要求把实现拼成大文件：几何、驱动、分析、技术适配和应用接线仍按职责分开。
独立组件可通过显式版本化接口向多个仪器设计提供领域实现，不复制到另一职责域。
`src/msplatform/`按上表的科学、应用、技术和执行职责保留唯一实现；仓库级门禁与维护工具归`tools/repository/`，不建立双份权威。

项目发现见根[README](../README.md#项目导航)和[owner 合同工具](../tools/repository/README.md#项目发现)。

每个组件用`config/project.json`声明稳定项目身份、设计族、可选择能力及其真实成熟度；
`tools/repository/owner_contracts.py`直接校验并查询源合同，不另生成索引。科学权威仍以对应的
`PROJECT.md`、baseline/resolved 参数合同及实际资格证据为准。
发生行政改名时，活动源码、新run和新artifact只使用当前`project_id`。描述符`legacy_identities`保留
旧项目身份及唯一artifact位置合同：未迁移时`source_pending_relocation`只读旧根，完成逐文件身份复核
后原子切为`archived_verified`且只指向当前项目的具名`archive/`载荷；不得长期回退或搜索旧顶层路径。
旧manifest不改写、不追加新run，并始终按其recorded project identity验证；行政改名、设计整合和路径迁移
均不得改变原资格、状态或声明边界。多项目整合须显式映射原项目到新项目的结构变体、配置与能力，
不能将多个旧资格合成一个无条件项目资格；在途运行继续按其冻结身份完成和交接。
## 参数权威与单向派生

部件工程设计遵循同一条不可逆的派生链；直接理论、场或结果分析请求不为套用此链建立空 CAD 或 baseline：

`物理输入参数 + 公式 + 明确精度规则 → 项目config中的baseline工程参数 → resolved参数化简化 CAD 几何 → COMSOL / SIMION / GPT / CAD交付`

- `baseline`不是任一软件当前文件的抄录，而是物理输入经公式计算后的唯一工程参数契约。
- 公式、输入量、单位和工程舍入位数必须机器可读并接受门禁；不得只把最终尺寸散写在代码或文档中。
- `resolved`参数化简化 CAD 是跨求解器的唯一几何中间表示：它必须保留决定电场、束路和接口语义的
  电极、孔槽、曲线、间隙、屏蔽和检测面；螺钉、倒角、支撑等不改变该语义的工程细节可省略。它应由
  同一合同生成或驱动 CAD、COMSOL、SIMION 和 GPT 的各自输入，禁止在不同软件中手工重画近似几何。
- 原始/遗留 CAD 只能作为经审计的机械尺寸、曲线尺度、包络和制造约束证据。它不能反向定义物理拓扑、
  坐标、焦面、电压或 `baseline`；若与理论合同冲突，保留证据并以理论生成新的 `resolved` 几何。
- COMSOL、SIMION、GPT 和 CAD 只能读取、生成或验证 baseline/resolved，不得因网格、格式化、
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
  软件检查通过不授予科学资格。按下文分别核验适用的原生 GUI 与中立 STEP。

## 语言职责

- MATLAB负责既有COMSOL链的模型树、求解、GUI结果节点与 MPH。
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
- CAD：从同一装配权威按需导出一个中立 STEP，独立冷读核对所选实体、薄面、单位、分组、位姿及来源。
  旧原生机械文件只保留为封存证据，不需要同步更新或由仓库启动商业查看器。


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
| 跨组件当前状态与操作 | 根`docs/INTEGRATION.md`、`docs/ASSEMBLY.md`及实际具名能力的邻近说明 | 根组装入口统一导航 |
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
同样区分工具行为和仓库API。机械交付采用公共按需 STEP 出口并独立冷读；历史工程文件仅保留证据。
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
