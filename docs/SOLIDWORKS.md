# SolidWorks 只读查看

SolidWorks 提供显式选择的外部 STEP 冷重开。项目按需输出使用[公共 STEP 导出](ASSEMBLY.md)，科学计算独立于 CAD。
原商业写出和原生零件装配的记录按历史清单保存。

## 按任务查阅

| 任务 | 入口与职责 |
|---|---|
| 解析受支持的安装 | [PowerShell 解析器](../src/msplatform/adapters/solidworks/resources/resolve_solidworks_2022.ps1)、[Python 解析器](../src/msplatform/adapters/solidworks/installation.py) |
| 查看已发布 STEP | `msplatform.applications.open_model(..., application="solidworks", artifact_store=store)` |
| 核对项目交付与资格 | 项目 README 中的 CAD 文档和交付 manifest |

## 调用边界

2022 的默认零件与装配模板分别由
`swDefaultTemplatePart=8`、`swDefaultTemplateAssembly=9`管理；`swAlwaysUseDefaultTemplates=111`
使用这两种默认值。装配STEP不能仅设置零件模板后就宣称不再需要装配模板。
新查看请求显式提供`part_template`与`assembly_template`，复制、记录并保护实际模板，临时设置后逐项恢复；
文件存在不证明模板无附加几何或适合全部导入任务，实际冷打开仍需验证。

显式查看由调用者提供的 `ArtifactStore` 或同一 Store 的已保护父运行负责发布。
查看阶段通过公共来源 guard 持有原 STEP、检验报告或 SIMION 模型成员，复制到本次私有工作目录；
原进程及其 immutable 输入保护、自然退出和发布仍由既有执行 owner 负责。
该路径不再启动旧容量账本事务，也不凭一次窗口关闭授予几何资格。
这些COM调用改变同一用户的系统选项，不是单次导入的隔离设置；修改期间可能落盘，正常清理后须验证恢复。
进程崩溃或同用户并发修改时不能承诺自动恢复或完全隔离，原异常与未恢复事实必须保留。
依据为2026-11-04核查的SolidWorks2022 SP5本机`api/redist/SolidWorks.Interop.swconst.dll`（30.5.0.49）
及`api/sldworksapi.chm`／`swconst.chm`的默认模板主题；在线[默认模板选项](https://help.solidworks.com/2022/english/api/swconst/SO_DefaultTemplates.htm)
可能仅返回新版外壳，不将其当作已读取的2022正文。

本机2022 `ISldWorks::LoadFile4`正文规定：3D Interconnect启用时`ArgString`使用空串；
小写`r`位于未启用3D Interconnect的非DXF／DWG、非Pro/E导入分支，表示导入到新文档，
不是只读标志，也不能据此保证消除全部提示。当前查看profile临时启用691并保留空串，不混用两分支。
同页指出空串可能出现翻译对话框；因此官方接口选择正确不等于已证明无人值守或模板初始化正确。
回执记录实际ArgString、111／691读回、8／9配置与读回、受控模板文件record及mtime、
原PID与导入前PID一致性。模板record证明所读字节身份，不证明模板内部无附加几何；外层owner的
原件／副本保护和原进程句柄仍是生命周期权威，不由mtime或COM PID读回替代。
这次仅补可核查诊断；真实NewDocument／LoadFile对照及无协助冷打开仍需另行原生验收，
不把官方`r`分支或软件替身测试称为已修复本机启动提示。

Toolbox数据库缺失是独立环境问题。官方`swHoleWizardToolBoxFolder=52`是目录设置，不是通用警告抑制开关；
不得自动改指安装目录中的factory数据库、修建用户库或关闭所有警告。启动时早于COM连接的提示也不能由
导入后设置模板来保证消除；保留原始提示及是否需要手动协助，不将一次成功打开表述成无人值守启动已完成。

## 安装发现与验证

PowerShell 入口通过[`resolve_solidworks_2022.ps1`](../src/msplatform/adapters/solidworks/resources/resolve_solidworks_2022.ps1)、Python 入口通过[`../../src/msplatform/adapters/solidworks/installation.py`](../src/msplatform/adapters/solidworks/installation.py)解析同一
SolidWorks 2022 安装。默认读取系统注册表；非标准或便携安装可以设置`SOLIDWORKS_2022_ROOT`，其值
必须直接指向包含`SLDWORKS.exe`和2022 PIA程序集的安装目录。调用者不得复制安装盘符或PIA路径。

显式选择 SolidWorks 冷重开时，分别核对实际加载、原件哈希、引用和会话退出。
