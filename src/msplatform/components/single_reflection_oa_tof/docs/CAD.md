# OA–TOF STEP 导出

STEP 只读取仓库已解析的 Component 或 Assembly 几何。独立部件使用本地坐标；装配使用冻结的实际位姿并保留具名层级。一次导出一个 STEP，可选择机械实体或含明确声明理想面的交换几何。

把已解析几何交给 `msplatform.compute.cad.CadExportRequest` 并调用公共 `calculate`。安装 CAD 可选依赖即可；不需要 COMSOL、SIMION、MATLAB 或 SolidWorks，不读取原生模型、仿真配置、Research 或 Presets。模拟不生成 STEP。

[历史 CAD 资产](../config/formal_assets.json)只用原封存清单冷读和核对，不可重新启动旧导出。已有 STEP、SLDPRT、SLDASM 的记录不因本次切换改变。
