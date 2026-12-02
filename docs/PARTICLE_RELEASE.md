# 公共粒子释放

粒子释放的规范实现与安装 API 由 `msplatform.particle_release` 唯一提供，仓库回归测试归 `tests/particle_release/`。源定义、随机序列、粒子身份、单位与既有格式合同保持。
## 安装后的显式文件调用

安装方式由[操作指南](OPERATIONS.md#工具链与执行入口)维护。`release.json` 是调用者提供的有效冻结请求，
策略、物种、frame、时间和单位沿下文合同；输出路径由调用者显式给出。仓库外可直接执行：

```python
import json
from pathlib import Path
from msplatform.particle_release.release import materialize_release, validate_materialized_release

spec = json.loads(Path("release.json").read_text(encoding="utf-8"))
materialize_release(spec, Path("states.csv"), Path("receipt.json"))
receipt = validate_materialized_release(Path("receipt.json"))
```

接口生成规范状态，不负责项目资格判断或原生求解器输入选择。



`generate_halton_cylinder_phase_space` 的显式 `kinetic_energy_distribution="gaussian"`
接受 `kinetic_energy_sigma_ev`（eV），此时 `kinetic_energy_full_width_ev=0`。
它把既有 base-7 Halton 分位值经标准正态逆CDF转换；不同 sigma 保持相同位置、方向、ID及标准化能量序列，
不重定中心、不重标样本方差、不裁尾或重抽。出现非正动能时失败。该功能是动能分布，不是
`seeded_independent_gaussian_cylinder_v1` 的速度分布；调用方负责声明该动能对应哪个物理方向。
默认 uniform 分支保持原序列不变，正式体积队列与受控参考队列继续分开。

canonical `center_first_halton_cylinder_v1` 请求也接受
`kinetic_energy={"distribution":"positive_truncated_gaussian","mean_ev":5,"sigma_ev":1}`。
这两个参数是截断前正态分布的均值和标准差；通过条件逆CDF限制 `E>0`，不裁成零、不重抽，
不强制有限样本的均值或方差恰好等于参数。首个中心诊断粒子保留请求均值，其余使用原母集Halton分位。
位置、方向和ID不随能量分布改变，较小粒子表仍是相同母集的精确前缀。

规范包拥有与项目、几何和求解器无关的粒子释放采样、canonical CSV 和 receipt 身份。`msplatform.particle_release.release` 是 canonical
状态物化的唯一公共入口，使用闭合的 `(geometry.shape, sampling.strategy)` 注册表分派；连续轴向体积源保留其
既有的闭合 `(source_region_model, method)` key。未知几何、策略或连续源 key 均失败关闭，不使用插件发现或项目回调。需要保留既有求解器表序列的 sampler 在规范包显式具名，返回 solver-neutral 的
latent 或 phase-space 值，不绕过 canonical materialization 合同。

需要保留动能和方向、再由项目适配至特定求解器的调用方使用
`generate_center_first_halton_cylinder_phase_space`。它复用同一 centre-first Halton 圆柱采样核，不写文件、不选择
场或 FLY2 表示；MR-TOF 的确定性束团以此生成后仅投影为既有项目状态表。项目提供冻结的
局部 Cartesian `frame_id`、位置、物种和相空间请求；项目适配器负责把该状态映射到 SIMION、COMSOL 或其他
求解器，公共层不选择释放面、场、器件坐标变换或物理验收阈值。

需要在同一次完整束团飞行中辨识某一坐标的一阶响应时，使用
`generate_center_axis_pair_halton_cylinder_phase_space`。它仅将粒子 2、3 固定为中心状态在指定轴的负、正边界，
其余粒子继续使用相同 Halton 包络；因此受控坐标对可作诊断，最终统计仍使用完整束团。

`cylinder` 由 [`cylinder.py`](../src/msplatform/particle_release/cylinder.py) 实现三种完整圆柱体积策略：

- `center_first_halton_cylinder_v1`：首粒子精确位于中心，后续粒子覆盖完整圆柱、能量和角度区间。只改变
  `particle_count` 时，较小表是同一母队列的精确前缀，适合 N=100/N=1000。
- `seeded_independent_gaussian_cylinder_v1`：均匀空间圆柱与独立 Gaussian 三维速度；沿请求轴应用正速度截断。
  它表达某一时刻的源体积快照，不宣称已经经过下游场。
- `center_first_halton_cylinder_thermal_transverse_v1`：沿 `geometry.axis` 正方向保留同一 base-7 正能量 Gaussian，
  另两 Cartesian 速度分量分别为 `N(0,kBT/m)`，使用 base-11/base-13 正态分位，按横向坐标索引升序对应。
  sampling 严格包含 `strategy`、`axial_kinetic_energy={distribution:positive_truncated_gaussian,mean_ev,sigma_ev}`
  和正值 `transverse_temperature_k`；不接受方向、角宽或总动能参数。位置与旧 centre-first Halton 核一致，
  首个中心诊断粒子横向速度为零，轴向能量为请求均值。增加横向热运动后总动能等于轴向能量加横向能量，
  不重新归一总能量；有限低差异样本不强制均值零或方差恰好等于 `kBT/m`。N=10 是同一母群 N=100 的精确前缀。
  质量和 Boltzmann 常数来自公共 particle physics 权威，温度只作为调用方冻结输入，本层不选择实际装置温度。

[`mt19937_disk_cone_rf_phase.py`](../src/msplatform/particle_release/mt19937_disk_cone_rf_phase.py) 注册 `disk` 的
`mt19937_uniform_disk_filled_cone_rf_phase_v1` 策略。它保留 RF 多极杆家族源的五次 MT19937 抽样顺序和 CSV
字节序列；公共层物化和验证 receipt，项目只选择冻结请求。

同一模块还注册 `mt19937_uniform_disk_sqrt_cone_rf_phase_v1`。它是 ideal transport 的历史 L1 对照：严格保留
圆盘半径、位置方位、`sqrt(u)` 圆锥半角、速度方位、RF 周期内出生时间的五次取样顺序；它不能替换
filled-cone 策略，因为两者的角度统计语义不同。

[`dotnet_gaussian_box_ion11.py`](../src/msplatform/particle_release/dotnet_gaussian_box_ion11.py) 保留 OA-TOF 历史 ION11
盒状 Gaussian 源的固定 `.NET Random` 序列兼容实现。它同样是公共采样器；项目只传入源参数，
不再保有生成算法。

[`numpy_box_cone.py`](../src/msplatform/particle_release/numpy_box_cone.py) 提供矩形横向位置、均匀能量、filled-cone
方向与 RF 相位的确定性 NumPy 释放。它返回不含项目坐标映射的相空间；L1 四极杆
质量过滤器只将其投影为 SI 积分状态。

[`continuous_axial_volume.py`](../src/msplatform/particle_release/continuous_axial_volume.py) 拥有注册的
`particle_source_volume_cylinder_v2` 连续前端源。当前 schema2 使用明确的 `species`、particle 角色和 source-region 身份；保持 seeded 随机抽样顺序，
对应相同物理参数生成的 canonical CSV 保持相同；消费者通过 `materialize_release_from_file` 调用注册表，不再导入多极杆
项目内 sampler。

每次物化都写入仓库 canonical 列序：

```text
particle_id,birth_time_s,x_mm,y_mm,z_mm,vx_m_s,vy_m_s,vz_m_s,mass_amu,charge_state
```

receipt 绑定完整版本化请求、canonical 状态、顺序粒子 ID、CSV 字节数和 SHA-256。`validate_materialized_release`
重新生成表并拒绝任一身份或内容差异。该层不运行求解器，也不构造 FLY2；SIMION 使用者可在通过验证后调用
[`src/msplatform/adapters/simion/particle_source_wire.py`](../src/msplatform/adapters/simion/particle_source_wire.py) 的纯渲染器。

圆柱 receipt 校验和连续轴向体积源物化均只生成一次完整状态，并复用该状态计算表与身份，避免为同一
请求再次采样；CSV 与 receipt 的字段、数值和身份语义保持不变。

新增 plane、sphere 或其他 shape 时，必须新增自己的完整 schema/几何边界验证与确定性 sampler，再在
`release.py` 注册明确的 `(shape, strategy)`；不得通过宽松的可选字段把不同几何混入 cylinder 合同。

## 物种与历史边界

当前释放规范使用 schema2、`repository_particle_release`，在 `species` 显式声明 `species_kind`、
`mass_amu` 和有符号 `charge_state`。`ion` 的正负电荷由 charge_state 表达；`electron` 明确为单电子，
电荷态为 -1、质量等于版本化电子常量导出的 `mass_u`，不从负号或小质量推断种类。重量属于粒子统计，
不改变单粒子质量或电荷。`sample_release` 保留调用者的 species_id、权重、原始 birth 和实验时钟。

连续体积快照使用 `continuous_axial_volume_particle_beam_source`、
`independent_spatial_velocity_particle_source_snapshot_v2` 与 `particle_source_volume_cylinder_v2`。
旧 schema1 receipt 仅读取并核验原身份、源文件和状态表哈希与状态身份，不调用旧或新采样器，
不补写粒子种类，也不接受旧 schema
作为新生成请求。更早缺少 release_spec 的历史 receipt 无法以此接口完整重算，应保留原字节与已有证据。
历史 ION11 box 采用原文件精度，会截断当前电子质量；该策略对 electron 在物化前拒绝，不能据此宣称
该格式支持电子。其余具体后端与碰撞模型的粒子支持范围单独声明；通用采样成功不构成原生或碰撞模型资格。
