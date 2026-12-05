# SIMION IOB 实例种子

Workbench 的 1–10 槽 IOB 种子随 [SIMION 适配器资源](../../resources.py) 安装。
`structural_seed_path` 按实例数核对种子字节和哈希。种子只提供容器结构，器件、电极与资格由使用方的合同定义。

现行构建器在运行的私有目录内生成最小中性 PA，每槽使用不同的本地
`iob_seed_placeholder_NN.pa0`。引用同一文件名的实例会共享 PA 对象，因而不可把不同槽
指向同一文件名。构建器替换所有连续槽，验证派生 IOB 指向预期运行 PA，不保留占位实例。

只有上层目录的 `iob_seed_placeholder_01.pa0` 随安装包发布，供已有单槽执行入口使用；
不重复打包其他槽位的旧大型副本。历史执行快照及其已冻结输入不变。
