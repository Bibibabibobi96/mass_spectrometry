# ArtifactStore 实施说明

生命周期唯一规则见[新参考链合同](LIFECYCLE.md#新参考链-artifactstore)。
`msplatform.storage.ArtifactStore` 的受管根必须在所有 Git 工作树外，且为空或属于本 Store；
不会导入或调用旧 GC，不接管既有研究数据。当前本地同步 SQLite，不是分布式服务。

## API 与实际消费者

`new_work()` 创建当前实例私有写区；`put_asset_claimed(kind,key,work)` 在发布 ready 的同一事务取得保护；
`claim_key(key)` 校验全部文件并在消费期间持权，损坏/缺件/并发回收为 MISS。
`claim(asset_id)` 适用于已知精确身份；`pin` 与必要 run 引用阻止回收。
`publish_run(work, required_assets=(), provenance_assets=())` 固定月桶和独立 JSON manifest；
`inspect_run` 复核 SQL/JSON 及载荷；`discard_work` 只清当前实例创建的精确私有写区。
新 run 在 `begin_run` 登记时固定 `runs/<scope>/<operation>/run-<number>`，跨月发布或恢复仍使用该登记路径；
单步 `publish_run` 在其创建运行身份时固定月桶。资产采用
目录编号由同一 Store 的 SQLite 台账分配，与稳定 run/asset ID 和内容校验值分离；
历史目录通过台账按登记路径读取，不自动移动或改写已封存清单。可用
`msplatform results list --artifact-root <store> --scope orthogonal-accelerator-single-reflection-tof` 查找，
或加 `--asset-kind native_stage` 查看原生阶段资产；
`msplatform results inspect run-0042 --artifact-root <store>` 复读同一份发布。

`assets/<kind>/<sha256(key)前两位>/<asset_id>`，写区为 `work/<operation>-<number>`，元数据保存在
`catalog.sqlite`。历史 Store 的登记路径由数据库作为权威，读取、恢复和回收不重排旧文件；
manifest 当前的 `created_utc` 记录发布时刻，不能据此反推已经登记的创建月桶。
`reference_tracing` 的 run 自含证据，因此其性能缓存用 provenance 引用。
`inplace_asset(kind, key, run_id=...)` 为需要稳定绝对路径的原生 owner 提供原位写入基础：先登记
publishing 与持有 claim，返回最终路径，调用者证明所有 writer 和 native binding 已停止后
才能 `seal()`；失败时可明确记录失败原因，未完成的原位资产不可命中缓存或被 GC。
控制进程失联后的 `recover_managed_native_store_stage` 仅接受已完成的原 terminal、writer 和
绑定证据，成功与失败按原 completion 恢复；未知状态保持 publishing，不以父退出或 TTL 猜测。
原生 `run_managed_stage` 只接受显式 `ArtifactStore` 或匹配的现有 `managed_native_store` scope；
缺少 Store、跨 Store，以及 standalone 携带旧 `protected_paths/protected_cache_keys/source_references`
而没有受保护父 scope 均失败关闭。显式 Store 且当前无 scope 时仍由同一 `standalone_native_store`
建立父 run、预留和发布；已有父 scope 必须复用同一 Store。旧 workspace/artifacts 自动创建、
capacity ledger/session、writing registry、capacity finalization、accounting hold 和
`pressure_maintenance` 已退出该公共 owner，不存在 no-Store 生产别名。来源仍由调用方在整个
作用域外持有精确 Store claim 或历史文件 guard，action freeze、writer proof、retention、manifest
和 stage/outer publication 恢复仍由原实现负责。
原生 `run_id` 在同一 Store 内原子唯一，失败或缓存回收后也不重用；相同科学 cache key 的不同
run 仍可合法并发。首次写入升级只在原 token OS 锁与绑定证明可停写后回填已登记阶段，
原目录与字节不改，冲突明确拒绝；同一 SQLite 协议阻止旧版本漏登记写入。普通只读打开不升级。
已经删除且无登记证据的旧 ID 无法追溯恢复，不能据此承诺阻止所有历史名称重用。
`begin_run/mark_running/finish_run/run_status` 提供运行前身份和独立的执行/发布状态；
未准入的 queued 输入和原因可查询，当前没有后台自动派发器。
调用 `mark_running` 前须进入 `with store.run_writer(run_id):`，持锁覆盖计算、异常收尾及发布；
`run_status` 的 `work_path` 可定位尚未发布的冻结输入和部分证据。

`reserve(peak_bytes)` 与 `reservation_written(token, remaining_bytes)` 表达未落盘增长，
高低水位由部署提供；参考链以每样本64字节、发布双副本及每粒子1MiB容器开销保守估算，
可用 run 的 `--reserve-bytes` 提高峰值预算。不是实测峰值上界，扩大样本前应核对部署预算。
`--high-water-bytes/--low-water-bytes/--safety-bytes` 是存储策略，不是科学参数。
`collect(target_bytes)` 回收明确合格 cache 并报告实际释放及失败。
原生操作成功或失败返回、回执落盘后，通过同一 `store_growth_accountant` 实测私有写入增长；
真实路径与执行别名合并记账，其他任务的 reservation 不变。未来未知增长保留，
不将共享旧载荷重复收费。这是操作写入边界的更新，不宣称原生进程内逐毫秒监控。

历史原位来源用 `guard_historical_run`、精确 v1 `guard_formal_v1` 以及产品 `guard_native_source`
保护原 manifest 和实际文件，不调用旧容量账本。后者可收集真正持权的递归 Store 资产闭包，
由发布方显式列入必要依赖；provenance 不自动永久 pin。`guard_failed_store_evidence` 只读已封存
失败阶段的选定文件，并核对原状态、worker 和正式释放证据，不提升为 ready 或成功缓存。
历史 release 的发布/重读 API 只保存所选角色的原文件引用与证据，不写旧 `formal/`、不授总等级。

`execution.capacity_session` 旧生产工具已退役。solver-review 对封存来源的验证由明确版本 1 的
`execution.historical_capacity_evidence.read_historical_capacity_owner` 承担：它只读终态 manifest、
run config、stopped receipt/administrative envelope 与实际 ready pinned ledger entry，核对 owner、
路径和字节身份；不导入或提供 writer、seal、finalize、resume 或 GC。两种历史行政 envelope 及
`owner sealed stopped payload; ` 证据格式保持不变。测试构造旧证据使用 `tests/test_support` 的固定
版本 witness，生产 reader 不反向依赖测试。`run_capacity_lifecycle` 的旧 writer 及其专属生产入口已删除；
历史角色与封存字节只由上述 reader 和现有历史 guard 解释，不启动登记、收尾、恢复或GC。
`execution.capacity_protection` 同样只读：保留历史lease parser、decision lock、legacy closure/commitment、
路径与8.3语义；create/renew/refresh/delete及pending-disposal writer已删除。测试lease/deletion证据由
`tests/test_support/capacity_protection_witness.py` 固定版本构造，不能回调生产writer。

## 恢复和未实现边界

发布中断保留 publishing 状态和原 work/destination；管理员确认所有 writer 已停止并独占操作后
调用 `recover_publications()` 重放同一状态机。删除中断由后续 collect 重放 delete_pending；
OS 锁随 GC 进程退出释放。句柄/权限失败留下失败原因，不宣称已释放。
单个运行可调用 `recover_run_publication(run_id)`：只读取该 run 的登记来源/目标，取得原 writer
token 的 OS 锁并确认无 active native binding 后恢复发布；缺失锁证据、活 writer、双份或改动载荷
明确拒绝。ready 运行复核原文件后返回 `False`，成功恢复返回 `True`，不扫描其他 run/asset。
原 failed/cancelled 执行状态和原因保留，不能被旧 manifest 中的 succeeded 覆盖；
发布恢复不重做分析或 Fly。原 writer token 在 publishing 时保留供该证明使用。
claim 和预留持有独立 token 的现有 OS 文件锁；`recover_controls()` 仅在取得原 token 锁后释放
精确控制记录，活进程持有的保护保持。未知旧控制记录保守留存，无 TTL。
`recover_interrupted_runs()` 先恢复失联控制，再逐个尝试取得原 writer token 的 OS 锁；
只将尚未进入发布的失联 running 标为 failed，并记录 `writer interrupted before publication`。
原 run ID、私有 work 和已有字节保留；不生成终态数据或成功缓存。活 writer、publishing、ready
均不受影响；重复恢复不再修改。没有 writer token 的历史 running 不猜测退出状态，须人工调查。
当前参考求解没有原生子进程；后续独立/native 消费者须各自持权，不能只凭父进程退出释放后代使用。
后台自动调度及完整索引重建/其余旧 owner 接管属剩余 M03/C。数据库控制状态不能当缓存删除。
这里的恢复是资产发布/完整批重算，未实现求解器内部 checkpoint。

## 离线整库备份与异址验证

整库备份不是发布恢复。目前没有在线备份、自动迁移或专用 CLI。只在独占维护期间备份：
先暂停新任务，确认所有 Store 客户端、GC 和原生写进程已经退出，且没有活跃或停写不明的绑定、
持有的 claim／预留，以及未处理的 running、publishing 或 delete_pending 状态。仅看到父进程退出、
拿到 GC 锁或经过一段时间，都不能证明 Store 已静止。不满足前置条件就停止，不通过备份流程
自动回收、恢复或清理控制记录。

将一致的 SQLite 目录索引快照和完整受管目录一起保存到独立暂存位置，包括所有权标记、登记的
run、资产、私有写区和控制证据；不混入其他目录，不跟随链接或重解析点。只备份
catalog.sqlite 或只复制产物，都不构成整库备份。记录相对路径、大小和 SHA-256，验证完整后才
把暂存副本认作备份；不覆盖现有 Store，也不改写原 manifest、哈希或停写回执。

异址验证在新的隔离目录进行：打开恢复副本，使用现有 `inspect_run` 和明确 ID 的资产认领复核
普通运行及必要资产。小型合成验证中，原位置不可访问时，普通产物仍可读取，必要资产、固定资产
和已注销原生运行 ID 的记录仍保留。**这不代表原生产物可异址接续。** 有些原生清单、配置和停写
证据绑定原绝对路径；即便复制字节完全相同，也不能据此启动求解、重写封存身份或将失败结果改为
成功。原生异址消费需单独验证。
