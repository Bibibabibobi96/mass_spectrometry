# MR-TOF CAD 实施说明

本页提供当前工程交换的操作入口与验收边界；参数、有效证据和开放任务以
[PROJECT](PROJECT.md)为准，不维护第二份电压或坐标表。
旧平行镜53件交付、审批及失败处理全过程保存在[只读交付里程碑](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261015__cad-exchange-delivery-milestone.md)。

## 历史封存交付与适用范围

历史封存交付为[163154发布恢复][delivery]：40个独立命名电极STEP、6个可选C0参考面及一个装配总览，
不是旧平行镜53件包。该恢复仅逐字节再发布已完成的倾镜CAD，不是一次新的商业冷读或几何计算。
实际文件、电位、坐标、部件映射和验收记录以包内索引及来源manifest为准。

- 镜保持冻结的对称会聚位姿；正负镜不因同电压合并，空间不连续部件保持独立。
- 只对已验证的同电势局部接触组做精确union，避免跨独立STEP的未解决接触；不同电位不能接触或合并。
- Stripe沿用原始准确B-spline实体及完整装配变换，不用模拟采样折线或重新拟合代替。
  模拟外发版省略全部安装圆孔，保留束槽及端部；原始CAD归档不写回。
- 所有STEP使用共同世界坐标。装配总览用于一次查看空间关系，不替代单件电位索引，也不授予SolidWorks参数化mate。
- C0为零厚边界参考面，不是带壁厚、开孔的制造外壳；开放BEM省略C0属于另一边界模型，
  不能仅因它远离束路就宣称等价。OA理想网格保持零厚透明sheet，不封堵束流孔。
- 5 μm是用户批准的STEP有限工程交换验收精度，不是仿真场、制造精度或全曲面的严格误差上界；
  体积偏差单列。原native/Parasolid严格验收口径未因此改变。

第三方BEM消费尚未验收；mixed-dimensional的网格sheet与实体框需由消费端正确支持。
当前倾镜版[英文模拟交接包][pulsar-handoff]已精简为2页并完成渲染检查，包含逐积分步真实轨迹与40电极STEP边线叠图、完整电压及离子初态；
STEP复用163154封存字节，未新增商业CAD冷读或第三方消费资格。邮件草稿未发送；旧平行镜说明不作为配套文档。
交付不包括自行补造的MCP内部、绝缘件、紧固件、材料、公差或加工图，不授予制造或数值Formal资格。

## 资产与坐标权威

| 对象 | 入口与边界 |
|---|---|
| 原始用户CAD | 历史交付 manifest 与 CAD 审计记录；保留原身份和引用，只读使用 |
| CAD—项目坐标 | [坐标合同](../config/cad_to_theory_frame.json)；位置用完整变换，方向只应用旋转 |
| 当前物理几何 | 显式解析的 Component 或带位姿 Assembly；不从旧仿真 run、旧 CAD 或当前可变配置推断 |
| 曲线恢复与被否定构造 | [原始审计](CAD_AUDIT_20260902.md)及[交付里程碑](../../../../../docs/history/projects/parallel_mirror_dual_stripe_mr_tof/20261015__cad-exchange-delivery-milestone.md)，不授当前资格 |

原始ion foil零件名、电极编号或同为接地都不能替代物理部件身份。
五个曲线实例须按namespace及完整父子变换映射；mirror shield不因ID相同就成为central foil。
历史 SolidWorks API 使用米，项目使用毫米；原交付的转换与冷读仍按其实际实例矩阵读取，不启动旧 writer。

## Current STEP export

Use the shared `CadExportRequest` with the resolved Component or placed Assembly.
MR geometry resolution, field solving and flight do not require a CAD export or
the retired SolidWorks writer. A prior simulation run is not a new export input.
An engineering reconstruction using the sealed historical MR neutral bodies uses
`FrozenCadAssembly` and its explicit ArtifactStore asset in the same request,
with `exchange_geometry` to include the ideal sheets. The exporter validates
the frozen geometry sources and retains member names, positions and electrical
identities. It writes one STEP under the managed run, with a separate evidence
report. The standard `physical_solids` representation excludes sheets.

The separate-member historical STEP/Parasolid and native CAD deliveries linked
below are archived evidence. They do not serve as commands, alternative
exporters, or publication/recovery mechanisms. The run manifest and sealed
bytes remain unchanged. A reconstructed STEP does not inherit experimental,
machining, or solver qualification from an old report.

[delivery]: ../../../../../../artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs/20261014_163154__build__cad__mrtof-tilted-step-publication-recovery/delivery_publication.json
[pulsar-handoff]: ../../../../../../artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs/20261016_140921__build__python__pulsar-trajectory-handoff/summary.json
