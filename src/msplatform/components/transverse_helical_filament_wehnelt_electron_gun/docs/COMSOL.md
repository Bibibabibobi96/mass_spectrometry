# 横置螺旋灯丝Wehnelt电子枪：COMSOL实施与验证

本文只说明COMSOL三阶段模型、活动入口和GUI验收。当前组件资格与开放任务只见
[`PROJECT.md`](PROJECT.md)；历史选型与旧数值见[`../../../../../docs/history/projects/transverse_helical_filament_wehnelt_electron_gun/PROJECT_HISTORY.md`](../../../../../docs/history/projects/transverse_helical_filament_wehnelt_electron_gun/PROJECT_HISTORY.md)。

## 活动入口

- 受治理商业入口：`python -m msplatform.cli wehnelt-build-only --baseline <baseline.json> --numerical-modes <numerical_modes.json> --particle-count <count> --execution-environment <deployment> --environment-profile <profile> --workspace <directory> --artifact-root <store>`；运行身份由后端 Store 生成。
- Submit `msplatform.compute.wehnelt_model.WehneltBuildRequest` with `msplatform.compute.api.calculate`. The API and CLI accept an explicit `ExecutionContext` and `ArtifactStore`, then use the same COMSOL builder, managed owner and LiveLink launcher.
- 几何：[`phase1_geometry_coil_transverse.m`](../../../../../src/msplatform/adapters/comsol/matlab/phase1_geometry_coil_transverse.m)
- 静电：[`phase2_electrostatics_coil_transverse.m`](../../../../../src/msplatform/adapters/comsol/matlab/phase2_electrostatics_coil_transverse.m)
- 热发射CPT：[`phase4_thermal_emission_coil_transverse.m`](../../../../../src/msplatform/adapters/comsol/matlab/phase4_thermal_emission_coil_transverse.m)
- 合同绑定：[`apply_wehnelt_contract_parameters.m`](../../../../../src/msplatform/adapters/comsol/matlab/apply_wehnelt_contract_parameters.m)
- Run paths: each canonical stage requires `(resolvedContractPath, runDirectory)` from the existing owner; no environment or checkout discovery.
- Read-only cold verification: [`verify_wehnelt_model.m`](../../../../../src/msplatform/adapters/comsol/matlab/verify_wehnelt_model.m) targets only the final unsolved phase4 MPH and never sets parameters, Compute or saves it.
- 组件门禁由仓库工具 [`electron_source_verify.ps1`](../../../../../tools/repository/electron_source_verify.ps1)（`-Component transverse_helical_filament_wehnelt_electron_gun`） 执行。

版本与启动见[操作指南](../../../../../docs/OPERATIONS.md)。三阶段脚本不包含COMSOL安装路径或`mphstart`，只能由仓库统一
LiveLink入口调用。

## 合同与阶段边界

公共 CLI 严格读取显式 baseline、数值模式和粒子数。组件解析器在创建部署和 Store 前拒绝非法输入。
受管执行冻结作者输入和唯一解析结果，三个 MATLAB 阶段读取同一份冻结文件。实际 MATLAB 和 launcher
资源从所选安装包冻结并保护。科学输入不含测试、仓库构建配置和门禁工具。

| 阶段 | 职责 | build-only允许 |
|---|---|---|
| phase1 | 横置灯丝、Wehnelt、阳极几何 | 建几何并保存中间MPH |
| phase2 | 材料、选择集、静电、网格、Study和结果节点 | 构建树，不运行静电求解 |
| phase4 | 热发射CPT、瞬态Study、粒子数据集和轨迹图 | 构建树，不运行粒子求解 |

编号保留phase1/2/4以维持实验谱系；旧phase3冷发射不属于活动流水线。

## 运行证据

科学和部署准入通过后，`msplatform wehnelt-build-only` 在显式 `ArtifactStore` 登记运行。
现有`run_managed_stage`持有writer锁、捕获入口源码、保存冻结输入和checkpoint，并在真实native writer
与资源释放证据闭合后发布成功或失败；CLI不再写第二份终态、manifest或恢复记录。启动、原生异常、
报告不匹配、输出缺失及冷读篡改均失败关闭，失败run不包含`prepared_model`产品。

成功产品包含三个原始MPH、build/verify报告及resolved合同；build-only不调用`.runAll`，不执行静电
或粒子求解。独立冷读必须为第二个native operation，确认解数据为空、Compute为零且源MPH未改写。
发布中断和失联writer分别沿用Store的`recover_run_publication`／`recover_interrupted_runs`合同；
本组件没有旧PowerShell `ResumeFinalization`旁路。当前证据与未运行的求解层级见
[PROJECT 的资格状态](PROJECT.md#资格状态)。

## GUI与功能验收

未来`functional_reference`至少必须：

1. 冻结N=100可复现粒子源和seed；
2. 运行静电Study与CPT Study；
3. 保存并重开最终MPH；
4. 由GUI `Study → Compute`等价复算；
5. 核对电子质量、电荷、发射分布、`Freeze`壁面、收集面和完备终态；
6. 输出逐粒子状态、summary、manifest与资产SHA。

在这些步骤完成前，build-only不得表述为Candidate、Formal、收集效率或性能闭合。
