# oa-TOF CAD与SolidWorks同步

本文件只记录STEP/SolidWorks实施与独立验收。正式几何、资格和当前资产身份由
[`PROJECT.md`](PROJECT.md)及机器合同定义。

## 入口与资产

- CAD导出：`../cad/ms_export_oatof_to_solidworks.m`
- 动态实体清单：`../cad/oatof_cad_export_manifest.m`
- STEP实现：`../cad/export_oatof_cad_step.m`
- CAD测试：`../tests/cad/OaTofCadExportTest.m`
- Candidate同步：`../workflows/design_candidate/run_candidate_cad_sync.m`
- 历史资产只读证据：`msplatform.execution.owner.publish_historical_release_evidence`（ArtifactStore；不修改历史目录或授予新资格）
- Formal资产身份：[`../config/formal_assets.json`](../config/formal_assets.json)

历史Formal位于项目descriptor登记的只读archive；路径、文件名和SHA只认asset manifest。既有主装配
`oa_tof__model_physical_components.SLDASM`是清单记录的命名例外，不得擅自重命名。

## 工具链

版本和启动方式见[仓库操作指南](../../../../../docs/OPERATIONS.md)，共享导出桥接见
[SolidWorks 入口](../../../../../docs/SOLIDWORKS.md)。

`load_only` 只加载 MPH 并解析动态实体，不创建目录、导出 STEP、运行求解器或保存模型。
导入期间桥接器临时绑定零件／装配模板，结束时恢复用户设置。

## 数据流与隔离

CAD不直接解析候选JSON：

`candidate contract → candidate MPH → dynamic CAD manifest → STEP → SLDPRT/SLDASM`

候选MPH不存在或未通过同步门禁时，CAD必须阻塞。Candidate只写本次
`runs/<run_id>/cad/`；历史 release CAD 始终只读，任何事务或环境变量都不能授权覆盖。

导出器从实际COMSOL几何动态发现实体，不能用固定数量白名单。加速器屏蔽若新增侧孔、法兰或连接件，
必须先进入候选MPH，再由同一链导出；不能只在SolidWorks手工修改形成第二几何真值。
`oatof_cad_export_manifest(featureTags)`必须接收完成几何的实际tags，统一发现OA和两段反射器环，
按提供者连续编号自然排序；布尔辅助体和理想栅不列为机械实体。

## 硬规则

- 正式机械几何确认后，同一事务同步COMSOL MPH和SolidWorks零件/装配。
- 不能只更新STEP；必须验证SLDPRT、SLDASM、组件、世界坐标、保存错误和警告。
- 迁移装配使用Pack and Go、Save As或自动化接口保持外部引用，不能只移动文件。
- 动态manifest必须覆盖全部可制造实体。
- SIMION detector数值终止层不是机械厚度，不触发CAD同步。
- Python冻结源码不得产生`__pycache__`或`.pyc`。

## 历史发布证据验收

1. COMSOL与SIMION几何合同通过。
2. STEP数量、名称和坐标与当前resolved几何一致。
3. 每个STEP成功保存对应SLDPRT。
4. SLDASM引用有效且组件完整。
5. 组件世界中心满足坐标容差。
6. 零件和装配保存错误/警告均为0。
7. 报告、资产和SHA进入run manifest；历史发布证据由精确只读reader复核。

任一项缺失时，`PROJECT.md`必须保持候选或阻塞状态。

## 当前边界

当前Formal CAD由vNext原子发布绑定，SolidWorks 2022独立evidence已通过；精确组件数、revision、路径、
SHA和来源run只认`formal_assets.json`与Formal manifest。已完成Candidate闭合、模板故障和旧load-only
探针的运行时间线保存在
[`../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/`](../../../../../docs/history/projects/single_reflection_oa_tof_mass_analyzer/)及2026-07-28文档快照，current不复制run ID或结果表。
