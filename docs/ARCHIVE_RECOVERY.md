# 自动化数据压缩与恢复

更新：2026-12-01，Asia/Shanghai。

## 保存结构

一轮测试只生成一份正式压缩文件，不对各组重复打包：

    D:/ASC-Web-Console/runs/某轮/某轮.tar.zst
    D:/ASC-Web-Console/runs/某轮/.archive-integrity.json
    D:/ASC-Web-Console/runs/某轮/.archive-status.json

外层目录只归类压缩包及小型校验记录，不是另一份RAW。包内只有一个本轮目录，本轮下面直接是第001组等，再下是code阈值源数据，没有重复套一层同名测试。包根另有完整性清单。

空组、跳过组、说明、原始CSV/JSON/截图、分析和retry_attempts均保留；截图原本缺失则不会补造。analysis下每个独立分析文件夹各一包；_历史保全仅放被删除历史及独有旧元数据。相同RAW不会因为旧重复副本再打一份正式任务包。源数据与压缩包同时保留是备份。

## 压缩与校验

- TAR + Zstandard等级9，最多4工作线程，启用帧校验；不重采样、舍入、插值或改变CSV数值。
- 压缩时逐文件SHA-256，完整解码后再比对全部文件名、大小、内容SHA和全部目录（含空目录）。
- 拒绝重复/别名/大小写冲突、链接、危险Windows名称、路径穿越及额外任务根。
- 源快照含大小、mtime、创建/句柄变更时间、文件编号和设备编号；压缩前后必须一致。不可读子目录明确失败，不会只压可读部分后报成功。
- .partial仅是临时文件。完整校验后才原子发布.tar.zst；失败保留源文件及原有正式包，错误不算最新备份完成。
- 即使源看似未变，跳过重压前仍核对正式压缩文件SHA，避免同大小损坏包被误判有效。
- verified是某一快照。正在采集时较早的verified包不代表含有之后新增数据。

## 恢复命令

替换为实际包及一个新的空目标目录：

    py -3.14 D:/ASC-Web-Console/run_archive.py restore --archive 'D:/ASC-Web-Console/runs/某轮/某轮.tar.zst' --destination 'E:/ASC恢复/某轮检查'

Python3.12也可调用，会交给Python3.14编解码辅助程序。无需原源目录、示波器或桥在线。恢复目标不存在或为空，拒绝覆盖已有测量和经过链接/目录联接的路径。

先恢复到唯一临时目录：完整解码并逐文件校验→核对精确文件/空目录集合→从磁盘逐文件回读SHA→恢复原文件mtime并flush/fsync→全部通过后重命名发布。失败保留带.restore-failed.json的临时目录，目标不报恢复成功。恢复目标下是一个本轮目录加根完整性清单。

仅完整解码校验而不写恢复副本：

    py -3.14 D:/ASC-Web-Console/run_archive.py verify --archive 'D:/ASC-Web-Console/runs/某轮/某轮.tar.zst'

## 完全恢复的范围

恢复归档快照中普通文件的每个字节、文件名、相对层级、空目录及文件mtime。不会生成原来缺失的截图/未采波形。NTFS ACL、拥有者、创建时间、文件编号、备用流和硬链接关系不是测量文件备份对象；链接/目录联接会拒绝。

run.json、batch.json、sidecar原字节保留，可离线重分析。换盘新根下若要接入网页续测，需要显式登记根配置与索引；恢复不偷偷改写历史绝对路径或操作仪器。历史E根索引/路径对照另入历史元数据包。

## 本次离线处理

进度和逐包恢复证明见项目根目录下的 `reports/20261201_archive_completion/plan.json` 及同目录下的 `restore_proofs/`。只有state=complete且restoreVerified=true才算完成。完整实际解压核验后仅清理本任务的恢复测试副本，不删原始数据。

大于1GB的本轮归档采用 `tools/archive_roundtrip.py` 逐文件落盘恢复测试：每个文件完整写入D盘临时位置、flush/fsync并回读比对SHA，验证后释放这一份测试文件；全部目录（含空组）及路径集合仍完整核对。这与同时保留137GB恢复副本的空间用量不同，全部文件字节均经过实际磁盘恢复核验。证明明确写`bounded-per-file-roundtrip`和`notFullTreeRetained=true`。需要留下完整副本时仍用上面的restore命令。小任务则执行整棵目录恢复和回读。

明确排除运行中外VRH48组：20261130_140220_616800_T06_batch（2026-11-30 14:02:20）。此次不处理它的源目录、旧压缩快照或进程。
