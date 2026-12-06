# 双锥串联四极杆离子传输接口

本项目维护大气压采样端之后的双锥差分抽气接口、椭圆杆前级 RF 四极导引器和圆杆后级 RF 四极
导引器。它是三重四极杆质量分析器 Q1 之前的独立离子传输组件；当前公开尺寸与 SCIEX QJet/Q0 类
前端相似，但尚无足够证据绑定厂商或型号。

Installed SIMION preparation uses `msplatform sds-prepare-collisionless` and `msplatform sds-prepare-uniform`.
Managed fresh transport and independent geometry/model/field/tracing software
operations are described in [`docs/SIMION.md`](docs/SIMION.md); their actual native
acceptance and remaining limits are recorded in [`PROJECT`](docs/PROJECT.md).

Installed gas-flow operations and explicit deployment/profile usage are described in
[`docs/COMSOL.md`](docs/COMSOL.md); project parameters remain explicit research inputs.

Installed same-source declared CAD uses the `dual_cone_tandem_quadrupole` provider
and the existing Assembly/STEP exporter; see [CAD usage and profile limits](docs/CAD.md).

当前资格、参数解释与开放问题只以 [`docs/PROJECT.md`](docs/PROJECT.md) 为准。

## 固定阅读顺序

1. 先读仓库根 [`README.md`](../../../../README.md)。
2. 再读 [`docs/PROJECT.md`](docs/PROJECT.md)。
3. 操作 COMSOL 时读 [`docs/COMSOL.md`](docs/COMSOL.md)。
4. 操作 SIMION 时读 [docs/SIMION.md](docs/SIMION.md)。
5. 修改代码时按[开发标准阅读导航](../../../../docs/DEVELOPMENT_STANDARDS.md#阅读导航)读通用章节及任务触发专题。
6. 只有追溯已退役 Python 筛选时才进入 [历史索引](../../../../docs/history/projects/dual_cone_tandem_quadrupole_ion_interface/README.md)。

## 机器权威

| 职责 | 入口 |
|---|---|
| 项目身份与能力 | [`config/project.json`](config/project.json) |
| 用户尺寸与暂定解释 | [`config/baseline.json`](config/baseline.json) |
| 单向派生几何 | [`config/resolved_geometry.json`](config/resolved_geometry.json) |
| COMSOL 气流物理 | [`config/gas_flow_science.json`](config/gas_flow_science.json) |
| COMSOL 数值 | [`config/comsol_solver_numerics.json`](config/comsol_solver_numerics.json) |
| COMSOL→SIMION 气体场接口 | [`config/gas_field_interface.json`](config/gas_field_interface.json) |
| 均匀后端 400 Pa 原型场 | [`config/uniform_rear_gas_field.json`](config/uniform_rear_gas_field.json) |
| SIMION 离子输运物理 | [`config/ion_transport_science.json`](config/ion_transport_science.json) |
| N=100 圆柱离子释放 | [`config/cylindrical_particle_source.json`](config/cylindrical_particle_source.json)，由 `msplatform.particle_release` 物化和签收 |
| SIMION 数值 | [`config/simion_solver_numerics.json`](config/simion_solver_numerics.json) |

## 执行入口

| 任务 | 入口 |
|---|---|
| 几何新鲜度 | 仓库工具 [`dual_cone_verify.ps1`](../../../../tools/repository/dual_cone_verify.ps1) 向组件显式传入 baseline/resolved 路径 |
| 计算气流、导出和校验 | [COMSOL 实施说明](docs/COMSOL.md#运行) |
| SIMION 阶段能力与准备 | [SIMION 实施说明](docs/SIMION.md#当前能力与验证边界) |
| 规定均匀场对照／GEM smoke | [SIMION 实施说明](docs/SIMION.md) |

SIMION 的正式准备与运行实现归安装包；fresh 和独立阶段的软件入口使用现有公共 owner，
保留 fractional 表面与原始场族保护。四个旧原生 wrapper 和旧执行 profile 已退役，不恢复旧名或阻断 stub。
成功原生 Fly 及独立阶段的原生验收仍未完成；失败事实和历史资格见
[PROJECT](docs/PROJECT.md#当前资格)。已退役 Python 压力—阻尼积分器只从历史索引追溯。

## 目录职责

```text
src/msplatform/components/dual_cone_tandem_quadrupole/
├─ config/                 # 唯一科学、几何、数值、mode和执行定义
└─ docs/                   # 当前PROJECT与软件说明
src/msplatform/applications/dual_cone_native.py
                            # 具名原生操作接入公共执行与 Store
src/msplatform/adapters/simion/dual_cone_stage_operations.py
                            # 原生阶段的技术投影与执行
src/msplatform/applications/dual_cone_trajectory_projection.py
                            # 已记录轨迹的投影诊断
tests/components/dual_cone_tandem_quadrupole/
                            # 静态、合同、装配和失败/恢复回归
```

现役轨迹用 `msplatform dual-cone-trajectory-projection --source-manifest <run_manifest.json> --artifact-root <store> --output <png>`，从同一个 Store 读取 HDF5 轨迹、Parquet 终态和被冻结的装配位姿。
`--trajectory <csv> --final-state <csv>` 仅用于按 `--placement` 或 `--historical-translation-only` 显式读取历史资料。未知终态保留为未知。

SIMION 电极及场族投影归 `adapters.simion`，具名阶段由 `applications.dual_cone_native`
接入公共 Run 和 Store。组件配置提供双锥科学、几何及数值输入。

不存在的实现目录不为空占位。大型模型、场、PA/IOB、轨迹、结果和日志只进入工作区
`artifacts/components/dual_cone_tandem_quadrupole/`，不进入 Git。

## History索引

[历史索引](../../../../docs/history/projects/dual_cone_tandem_quadrupole_ion_interface/README.md)集中列出已冻结实验、迁移和旧方案；需要追溯证据时按需进入。

`msplatform run` accepts a native tracing input. The Python entry is
`calculate(NativeTraceRequest(...))`. The same Store verifies existing stage products
and binds them to the new request. See [PROJECT](docs/PROJECT.md#explicit-stage-inputs).
