# oa-TOF 三区加速器与反射器联合理论

> `ASSESSMENT_STATUS: POST_PILOT`
>
> `EVIDENCE_LEVEL: FUNCTIONAL / PROVISIONAL`
>
> `EXECUTION_SCOPE: SOLVER_FREE_ONE_DIMENSIONAL_IDEAL_FIELD_ONLY`
>
> `THEORY_ROLE: FOUNDATIONAL_MULTIZONE_SPECIAL_CASE / PROJECT_ORACLE`
>
> `PUBLICATION_NOVELTY: NONE_BY_ITSELF`

<details>
<summary>章节导航</summary>

- [1. 职责和资格边界](#1-职责和资格边界)
- [2. 局部坐标、单位和源接口](#2-局部坐标单位和源接口)
- [3. 精确局部时间与二区退化](#3-精确局部时间与二区退化)
- [4. affine 源链和整机导数](#4-affine-源链和整机导数)
- [5. 精确全宽和失效关闭](#5-精确全宽和失效关闭)
- [6. 全局焦面与长度策略](#6-全局焦面与长度策略)
- [7. 科学模型与工程拓扑边界](#7-科学模型与工程拓扑边界)
- [8. 理想场计算与研究依据](#8-理想场计算与研究依据)
- [9. 晋级与停止条件](#9-晋级与停止条件)
- [10. 有限束宽接受的理论设计（理想场，不是机械约束）](#10-有限束宽接受的理论设计理想场不是机械约束)

</details>

## 1. 职责和资格边界

三区局部加速器公式已归属独立项目的
[`three_zone_accelerator_ideal_theory.md`](../../../orthogonal_accelerator/docs/theory/three_zone_accelerator_ideal_theory.md)。
本文维护它与单次反射 oa-TOF 的反射器联合闭合、适用域验证及整机有限束宽设计。阈值、种子和输入
来源由具名计算合同冻结。联合时间和导数由
[`ideal_time_of_flight.py`](../../../../../../src/msplatform/assembly/models/oa_tof/ideal_time_of_flight.py)计算。外部输入的审阅与处置记录见
[`20260817__three-zone-accelerator-external-document-review.md`](../../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260817__three-zone-accelerator-external-document-review.md)。

这里的验证范围包含一维精确时间、解析导数和已声明的离散域。`PROVISIONAL` 表示先导试验后冻结的受控理论评估。
三维场、栅透过、真实传输和制造可行性需要各自的求解或工程验证。

项目当前524 Da、+1、`5±0.4 eV`双区Formal release、baseline、resolved几何、求解器资产和既有
Formal验证全部不变。此次理论评估冻结的是100 Th集成问题身份；该身份及2.2 mm先导观察不得外推为
项目Formal事实，也不得反写Formal资产。

## 2. 局部坐标、单位和源接口

局部提取坐标、$\chi$、$\beta$、$p$、$w_2$ 和SI换算由独立项目
[三区局部理论第2节](../../../orthogonal_accelerator/docs/theory/three_zone_accelerator_ideal_theory.md#2-坐标单位和不冲突符号)
统一定义。各具名计算冻结质量、电荷、粒子批、源与时钟，局部轴和能量公式沿用独立加速器定义。

## 3. 精确局部时间与二区退化

精确三区时间、$B_1$—$B_4$、$E_2=E_3$ 与 $g=0$ 恒等退化由独立项目
[三区局部理论第3节](../../../orthogonal_accelerator/docs/theory/three_zone_accelerator_ideal_theory.md#3-精确三区时间和退化恒等式)
维护。本项目调用其局部 oracle，再叠加且只叠加一次后续无场路径和反射器时间。

## 4. affine 源链和整机导数

$A_1^{(3)}$—$A_4^{(3)}$ 由独立项目
[局部源链导数](../../../orthogonal_accelerator/docs/theory/three_zone_accelerator_ideal_theory.md#4-affine-源链的局部导数)
计算，不再在本文件维护另一份局部公式。

多项式展开系数等于相应原始导数除以阶乘；两者不得混用。整机时间包含加速器、焦面到反射器入口的
上行漂移、双级反射器和下行漂移。令其余部分的原始能量导数为 $R_n$，则

```math
D_n=A_n^{(3)}+R_n.
```

三阶候选不是先局部调加速器再拼回旧反射器，而是用反射器两个原生变量与第三方向一次联合闭合
$D_1=D_2=D_3=0$。联合Jacobian必须满秩且尺度化条件数受控。沿 $D_1=D_2=0$ 流形，第三方向的
有效控制量为

```math
\Gamma_3=\partial_gD_3-
\begin{pmatrix}\partial_{\rho_1}D_3&\partial_{\rho_2}D_3\end{pmatrix}
J_R^{-1}
\begin{pmatrix}\partial_gD_1\\\partial_gD_2\end{pmatrix}.
```

$\Gamma_3\approx0$ 表示第三方向被低阶补偿抵消，不支持“三区提供有效第三自由度”的结论。即使
$D_3=0$，仍必须报告 $D_4$、精确有限宽度时间、峰模态和混合项；局部三阶闭合不是2.2 mm全宽充分条件。

## 5. 精确全宽和失效关闭

能量包络、内部驻点、源到能量反演与后向折返点使用独立项目
[完整源可达性条件](../../../orthogonal_accelerator/docs/theory/three_zone_accelerator_ideal_theory.md#5-精确全宽和失效关闭)。
本项目另外检查后续漂移长度、目标反射器级的进入和折返深度、总时间有限性及冻结的全宽指标。
加速器穿越通过不能替代这些下游判据；所有阈值必须在运行前冻结。

## 6. 全局焦面与长度策略

项目当前坐标把加速器精确一阶时间焦面固定为 $z_{A,f}=0$。对每个候选先由
$A_1^{(3)}(\mathcal W_c)=0$ 派生 $D_A$，再整体平移加速器，使

```math
z_{A,\mathrm{out}}=-D_A.
```

若反射器入口的全局坐标不变，$L_{\rm up}$ 始终是从固定焦面 $z=0$ 到反射器入口的正路径长度，
因此保持不变；变化的是加速器出口到反射器入口的机械距离。不得同时冻结旧出口位置、旧机械距离和新
$D_A$，也不得把“焦面固定”误写成 $D_A=D_A^{\rm old}$。后续若要移动硬件或改变接口坐标，必须另开
工程Candidate。

外部分析没有指定 $\ell_1,\ell_2,\ell_3$ 或 $\lambda$ 的数值。它的首选路线是保留Stage1、冻结原
Stage2总长 $\ell_{23}$ 和预选 $\lambda$，只把 $g$ 作为新增电学变量。当前项目的隔离评估则显式把
$\ell_1,\ell_{23},\lambda$ 和第一段压降作为受控外层离散域；这是本项目的post-pilot试验设计，不能
倒写成外部文档的固定尺寸要求。某个等分值或 `8.4/8.4 mm` 只在被campaign显式选中时才成立，不是
理论默认值。

## 7. 科学模型与工程拓扑边界

本文的三区命名是 `zone1/zone2/zone3`，边界角色是
`repeller/intermediate1/intermediate2/exit`。既有双区resolved几何、SIMION电极语义和
`FULL_DOMAIN_PIECEWISE_IDEAL_FIELD` schema v1仍只认识
`accelerator_stage1/accelerator_stage2`、`repeller/grid1/grid2`及 `accel1/accel2`；其中现有
`grid2` 是双区出口，不是三区新增中间边界。

`msplatform oa-three-zone-design --working-point FILE --output FILE` 将显式已选工作点转换为 v3 resolved design，发布归属为 `instrument_assembly`。
作者输入写明源、外层尺寸、选定内根和反射镜。参考[工作点输入](../../config/experiments/three_zone_working_point.json)。
integration region-field schema v2只在显式
`three_zone_accelerator_ideal_v1`拓扑下接受三区region/plane/field；电极拓扑注册表保持旧双区
`0..19`不变，仅为三区新增ID `20`。隔离理论不得直接复用双区profile，也不得把现有`grid2`静默改成
中间电极。successor布局、真实PA与N=1/N=100完成结果只查
[冻结完成快照](../../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260823__three-zone-completed-results-snapshot.md)；当前资格查[PROJECT](../PROJECT.md)。

## 8. 理想场计算与研究依据

每项计算校验并冻结自己的作者输入。模型、尺度、源、焦面、离散域、根初值和阈值沿用各具名合同。
结果通过 `ArtifactStore` 发布。可直接使用符合身份和科学条件的既有结果，作者审批文件绑定所审阅结果及其哈希。

| 公开计算 | 依赖及物理含义 | 结果与继续条件 |
|---|---|---|
| `oa-three-zone-oracle` | 独立检查精确公式、SI 换算、$g=0/\eta=0$、$\beta=0$、导数、能量极值和后向折返 | 已发布的 100 Th 算例仍报告焦距超差。适用容差保持原值 |
| `oa-two-zone-benchmark` | 使用同源、反射镜、能量和实现身份的通过解析验证，在显式域中寻找最佳可行二区结果 | 原研究只有基准目标未达后才审议第三方向 |
| `oa-three-zone-response` | 检查低对比锚点、$\Gamma_3$、条件数及有限束宽。原研究固定 `32+8+1` 比较面板，使用合格二区基准和明确的人工授权 | 独立响应可指定自身参照。原研究可决定授权第三方向、停止或修改科学合同 |
| `oa-three-zone-search` | 粗扫、邻域细化和全域扩展使用同一评价和排名。原研究粗扫包括 625 个格点，筛查选点参加排名且单独计数。邻域细化使用排名前八 | 原研究细化后可锁定首选、停止，或在边界或覆盖不足时一次授权全域扩展。扩展使用冻结域并按同一规则选点 |
| `oa-three-zone-robustness` | 比较锁定三区工作点、最佳可行二区、同几何二区和当前精确基线，报告有限束宽与采样稳健性 | 输出一维理想场证据。选择合格的既有设计后可单独比较 |

原研究全域扩展的 `32,955` 表示下列离散格点数。

```math
13\;(\ell_1=3.00{:}0.25{:}6.00)\times
13\;(\ell_{23}=5{:}1{:}17)\times
13\;(\lambda=0.20{:}0.05{:}0.80)\times
15\;(\Delta V_1=150{:}25{:}500)=32{,}955.
```

该值只反映声明的解析域，对应实际完成与失败点数以发布报告为准。普通粗扫和邻域细化可独立执行，
全域扩展需要显式请求及人工授权。理想场计算不启动 SIMION 或 COMSOL，真实模型建造接收明确的设计参数。

### 已完成结果的历史边界

2026-08-17已完成的canonical solver-free链、真实SIMION PA后继、observed-source顺序归因、全部数值、
run身份和限制已冻结在
[`20260823__three-zone-completed-results-snapshot.md`](../../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260823__three-zone-completed-results-snapshot.md)。
本理论正文不再复制日期化结果。

该历史证据最高仍为100 Th、N=100真实PA或求解器无关post-pilot结论，不改变524 Da Formal，也未完成
条件源模型、source-weighted受约束重优化、N≥1000、多质量、独立求解器、COMSOL/CAD或工程资格。
它可以支持提出[`条件相空间可聚焦性`](conditional_phase_space_focusability.md)问题，不能直接支持
Paper 1投稿结论。

## 9. 晋级与停止条件

每次计算保留完整失败行、全部根和分支选择依据，不得按低FWHM后筛选。branch选择只按baseline
连续性和参数距离，不按性能。先导结果只作为高对比上界和post-pilot设计输入，不能作为warm start或
确认数据。

稳健性比较只支持求解器无关的理想场结论。工程验证须以显式工作点为输入，分别核对三区拓扑、
电压包络、真实边缘场、栅网、传输和容差，并复验 COMSOL、SIMION 和 CAD。

## 10. 有限束宽接受的理论设计（理想场，不是机械约束）

本节扩展精确理想场理论的有限接受模型。场区边界表示分段均匀场的作用范围；旧
电极尺寸、孔径、厚度和边缘场不得成为这里的理论上限。有限接受设计应先解聚焦方程，再用精确时间
和独立粒子检验，而不是先按峰宽寻优、再倒推解释。解析展开的维护入口为
[`ideal_acceptance_theory.py`](../../../../../../src/msplatform/assembly/models/oa_tof/ideal_acceptance_theory.py)。

### 10.1 直接在位置域展开，保留残差投影

令 $y=x-x_c$，$v=v_c+\kappa y+\epsilon$，均匀位置全宽为 $W=2h$，条件速度残差标准差为
$\sigma_v$。在固定的源到检测器模型中写

```math
t(y,\epsilon)=t_0+\sum_{n\ge1}a_ny^n+b(y)\epsilon+O(\epsilon^2),
\qquad a_n=\frac{1}{n!}\left.\frac{d^nt(y,0)}{dy^n}\right|_0.
```

局部三阶聚焦要求 $a_1=a_2=a_3=0$，不要求、也不保证 $a_4=0$。当局部能量反演成立时，这与
$D_1=D_2=D_3=0$等价；位置域精确时间在能量斜率穿零时仍可定义，不能把能量反演失效误判为粒子
物理损失。近似总方差为

```math
\operatorname{Var}(t)\simeq
\operatorname{Var}_y\!\left[\sum_{n\ge1}a_ny^n\right]
+\sigma_v^2\,\mathbb E_y[b(y)^2].
```

这只改变固定源残差对到达时间的投影，不改变上游源残差。若仅保留四阶且位置均匀，

```math
\operatorname{Var}(a_4y^4)=\frac{16}{225}a_4^2h^8.
```

因此束宽增大时，高阶展宽可以比固定速度残差迅速增长。该方差式不是FWHM式，不能把高斯等效宽度
当作有尾峰的实际FWHM，接受判据仍须用精确时间分布和既有峰宽算法验证。

### 10.2 先增加展开的有效范围，而非机械地拉长间隙

第一场区出口处的中心动能为

```math
K_{1c}=\mathcal W_c-V_{G1}
=E_1(\ell_1-x_c)+\chi_c^2.
```

精确时间含 $\sqrt{K_{1c}+py+\beta^2y^2}$。其中心二项式展开在
$|py+\beta^2y^2|<K_{1c}$内收敛；接近该比值的一侧，四阶后的项不可忽略。低中心动能近似下，
该比值约为 $h/(\ell_1-x_c)$。所以增加源中心到第一场区出口的理想场距离，可以减缓高阶项增长；
仅取消三阶项不能保证宽束仍处于有效展开范围。

另一方面，在中心一阶聚焦成立时，令 $\alpha=\sqrt{m/(2q_e)}$，长度用mm，速度用m/s，则

```math
b(0)=10^{-3}\frac{m/q_e}{p},
\qquad p=-E_1+2\chi_c\beta.
```

故在相同源条件下，保持第一场压降却增大长度会降低 $E_1$，通常增大残差的时间投影。理论设计必须
同时考虑展开范围与提取场强，而不能把“更长”单独当作充分条件。该局部恒等式不是整个仪器的物理
分辨率下限；高阶项、全宽 $b(y)$、事件可达性和精确FWHM仍需检验。

### 10.3 用线性聚焦方程反求场强与场区长度

给定 $E_1$、源中心到第一场区出口的距离 $a$、中心静电能 $V_0$，有
$V_{G1}=V_0-E_1a$。再给定 $0<V_{G2}<V_{G1}$和反射器第一级电势 $U_1$，设
$u_2=1/E_2$、$u_3=1/E_3$、$u_R=1/F_2$。固定反射器第一级长度 $L_1$和总无场路径 $D$时，

```math
\begin{aligned}
\tau(y)={}&H(y)+u_2P_2(y)+u_3P_3(y)+u_RP_R(y),\\
H(y)={}&\frac{2}{E_1}[\sqrt{\mathcal W-V_{G1}}-\chi]
+\frac{4L_1}{U_1}[\sqrt{\mathcal W}-\sqrt{\mathcal W-U_1}]
+\frac{D}{\sqrt{\mathcal W}},\\
P_2(y)={}&2[\sqrt{\mathcal W-V_{G2}}-\sqrt{\mathcal W-V_{G1}}],\\
P_3(y)={}&2[\sqrt{\mathcal W}-\sqrt{\mathcal W-V_{G2}}],\\
P_R(y)={}&4\sqrt{\mathcal W-U_1}.
\end{aligned}
```

取这四个函数的一至三阶Taylor系数，$a_1=a_2=a_3=0$成为一个三乘三线性方程组，直接解出
$u_2,u_3,u_R$。正场解对应的长度随后由

```math
\ell_2=(V_{G1}-V_{G2})u_2,\qquad
\ell_3=V_{G2}u_3
```

得到。这是从时间聚焦条件反求理想设计，而非按粒子峰宽盲调电压。矩阵奇异、逆场非正或完整源不能
跨越/折返时，该理论分支不适格。可进一步以 $a_4=0$作为剩余电势参数的方程，但必须实际找到正场
根；不能仅按自由变量数量宣称必然能消除第四阶。若无根，应报告该分支上的非零高阶余项。

若要隔离“重新分配场区”与“加长飞行时间”的贡献，可增加总加速器长度方程：

```math
\ell_1+(V_{G1}-V_{G2})u_2+V_{G2}u_3=L_{\rm accelerator}.
```

在前三阶线性解上对剩余的 $U_1$求此方程的根。必须排除矩阵极点、负场与不满足长度残差的伪根，
保留全部检测到的正场根。固定旧总长只是公平对照，不是理论设计的普适尺寸限制；有限电压网格没有
检测到根也不能证明连续域无根。实现见
[`ideal_acceptance_linear_design.py`](../../../../../../src/msplatform/assembly/models/oa_tof/ideal_acceptance_linear_design.py)。

### 10.4 “最大接受尺度”的范围必须明示

需分别报告：某一冻结设计的最大已验证全宽、某一理论设计族中找到的最大已验证全宽，以及是否存在
全局上界证明。数值扫描终点、旧几何范围、求根失败或未找到更好设计都不是全局上界证明。

若同时把整个理想仪器长度乘 $s$、电势乘 $\mu^2$、初速度乘 $\mu$，精确飞行时间乘 $s/\mu$。
保留源的线性斜率要求 $\mu=s$，但同时必须处理中心速度与随机残差的缩放；不能在固定这两者时
直接套用相似变换。该关系说明不声明长度、能量及源条件时，“绝对最大宽度”缺少唯一比较定义。
当前无三维场计算时，“实验接受”只指独立数值粒子实验，不能称为真实仪器或实测接受尺度。

### 10.5 总体峰宽与有限粒子峰宽不能混为一谈

有限粒子的canonical KDE带宽与样本标准差、粒子数有关。长尾会增大样本标准差，从而把主峰平滑得
更宽；所以某一粒子数下的KDE分辨率未通过，不等于连续总体的真实主峰未通过。粒子对照仍使用同一
canonical口径，但理论接受另用源分布的精确推前密度验证。

对均匀 $y$与Gaussian残差，令 $\epsilon_k(t,y)$为精确时间方程 $t(y,\epsilon)=t$ 的各根，则

```math
f_T(t)=\frac{1}{W}\int_{-W/2}^{W/2}
\sum_k\frac{\phi_{\sigma_v}(\epsilon_k(t,y))}
{|\partial t/\partial\epsilon|_{\epsilon_k}}\,dy.
```

当前维护实现[`ideal_acceptance_density.py`](../../../../../../src/msplatform/assembly/models/oa_tof/ideal_acceptance_density.py)在显式有限残差
包络内检查每个位置积分节点的残差到时间映射单调性，反演唯一根并积分，不使用KDE带宽。映射折叠时
明确报告模型方法不支持，不删除该位置，也不冒充无粒子损失；位置求积、时间网格和概率积分须检查
收敛。包络外Gaussian尾概率单独报告，不能称无限Gaussian严格全体可达。

用与粒子分析相同的表观质量定义 $M=m_0(T/\bar T)^2$，密度变换为

```math
f_M(m)=f_T\!\left(\bar T\sqrt{m/m_0}\right)
\frac{\bar T}{2\sqrt{m_0m}}.
```

质量FWHM沿用canonical半高交点定义，$R=m_0/\Delta m_{\rm FWHM}$。这不是更换有限粒子的指标，而是
把连续理论峰与有限粒子估计分开；总体积分收敛、有限粒子种子重复和粒子数收敛是三种不同证据。

### 10.6 200 mm 实用长度约束下的已测范围

200 mm 科学配置和边界加密是上述方法的冻结实例；完整参数、数值结果、负结果与来源见
[200 mm 扫描快照](../../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260827__200mm-ideal-acceptance-scan.md)。
当前允许结论见[PROJECT](../PROJECT.md#理想场探索的已验证范围)，不在理论正文维护第二份结果表。

### 10.7 300 mm 对照：长度是有价值的设计自由度，但非单调定律

300 mm 配置只改变总长，并保持主扫描的源、离散宽度、控制域与数值／粒子合同；
完整比较见[300 mm 扫描快照](../../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/20260827__300mm-ideal-acceptance-scan.md)。
该实例不能外推长度单调律、连续域最大宽度或工程接受度。
