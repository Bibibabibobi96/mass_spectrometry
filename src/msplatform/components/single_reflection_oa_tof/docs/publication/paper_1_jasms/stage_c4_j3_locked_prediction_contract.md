# Paper 1 C4_J3：锁定三维预测合同

当前执行资格与下一道门槛只查[证据矩阵](evidence_matrix.md#基础与阶段)；本页维护阶段定义与进入条件。

C4_J3只检验已冻结的三区 `improve / zero / worsen` 预测能否在**未参与模型、方向或候选选择**的三维锁定源粒子上复现。它不能恢复已暂停的J2主张，也不闭合公平二区/三区比较或投稿资格。

## 进入条件

1. 先用 `msplatform oa-recorded-c3-compare` 取得版本 2 的 `C3_J3 / PASS_CONTINUE` 报告。分析入口用其中冻结的提交与参数重新核算 C3，在通过前拒绝读取探测器结果。归档五件套缺少原始字节绑定时继续保留供查阅。
2. 每个C4 case在启动前冻结`case_id`、source condition、三区身份、cohort salt、完整母cohort计数、最小检测计数，以及严格的预测分数`improve < zero < worsen`。
3. 三个真实SIMION run只释放同一批由该salt哈希得到的`locked_test`粒子ID；完整母cohort分母、pulse-eligible 完整覆盖、逐事件census、共同有效脉冲和直接峰形receipt必须保留。

## 唯一分析入口

```powershell
msplatform oa-recorded-locked-prediction --c3-report <report.json> --case <case.json> `
  --flight-manifest improve=<run_manifest.json> --flight-manifest zero=<run_manifest.json> `
  --flight-manifest worsen=<run_manifest.json> --output <result.json>
```

版本 2 case 的三个 Run ID 须与显式 manifest 一致。入口核验锁定 ID、母群、有效脉冲、检测数、直接 FWHM、尾部和模态、
bootstrap 区间及完整母群检测率。若“improve”靠降低完整母群检测率得到更窄峰，结果为 `INCONCLUSIVE_REVISE`。
`--output` 选择所有记录来源目录之外的路径。

## 阶段结论

`PASS_CONTINUE` 表示一个 C3_J3 方向族在一项冻结源条件的锁定三维母群上通过方向、分母和传输检查。进入 C5 或主张结构优越性以前，仍需完成两种源条件和预注册的结构与目标因子矩阵。

禁止声明：J2恢复、三区一般优越性、source-weighted优越性、多质量、Candidate、Formal或JASMS-ready。
