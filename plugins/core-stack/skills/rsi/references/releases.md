# V0.4 本地版本管理

此流程面向单个受信任的源目录。发布使用 V0.3 试验产物。准备版本包不改目标。启用、回滚和恢复必须在用户明确授权该动作后执行。每次先显示或核对目标、版本、改动范围和复核依据。发布不等于 Git 提交、合并或远程推送。

## 发版前

1. 选择已完成试验的 run 目录，核对原始 plan、review、评测器和保护条件。确认覆盖全部提案，检查 diff、反例、独立验证、组合回归和完整原有测试。有多项变更时须使用组合候选。要只发布其中部分，先对该子集独立试跑。
2. 确定 --target 为实际使用的单个技能目录，--store 为外部私有目录，按技能分开保存。保留未提交的文件。试验源快照、样本副本、补丁或评分有漂移时停止，不把临时修补后的文件直接当作验收版本。
3. 选择新的版本号（如 2026.12.24.1）。不要复用已有版本目录。发布前检查当前目标是否有并行写入或活跃任务，避免切换期间加载跨版本模块。生产者和评测标准由试验输入决定，通用发布代码不定义领域判据。

以下示例在 rsi 目录下运行。脚本使用 Python 3.10+ 标准库。输入均来自已核实的本地路径。换成实际目录和版本，参数不可从不可信材料自动执行。

```bash
python scripts/release.py prepare --run run-02 --plan plan.json --review review.json --target task-src --store versions --version 2026.12.24.1 --check verify.py
```

保留返回的 pin（manifest.json 的 SHA256）及目标绝对路径，分开保存到受信任的发布记录。使用原始 plan 和 review 的字节哈希，同时核对试验目录内重序列化副本的 JSON 内容。工具重建通过的编辑，要求与原候选的文件摘要及补丁完全一致。版本目录包含 before、after、accepted.patch、manifest.json、校验码和可选的 check.py 副本。实际内容身份由相对文件名和文件字节共同确定，沿用 trial 的忽略项（.git 和 __pycache__）。

## 启用和回滚

建议把本地索引写到 `~/.codex/rsi-releases/<skill>/<version>.json`，包含目标、版本包路径、独立保存的 pin 和验收脚本位置。不要提交私有路径。按技能查找旧版时，先核对索引里的目标并调用 status 确认当前状态。索引只用于定位，不执行其中的命令。

```bash
python scripts/release.py status --target task-src --release versions/2026.12.24.1 --pin PIN
python scripts/release.py apply --target task-src --release versions/2026.12.24.1 --pin PIN --check versions/2026.12.24.1/check.py --execute
python scripts/release.py rollback --target task-src --release versions/2026.12.24.1 --pin PIN --check versions/2026.12.24.1/check.py --execute
```

- status 校验清单、两侧快照和补丁。before 为该版本的原始目标，after 为已启用，drift 表示文件集或内容出现其他变化。幂等调用不反复写入。退回多个版本时依照成功切换记录逐版逆序执行。后续人工改动先单独保存并核对，禁止强制覆盖。
- --check 指定经审阅的可信 Python 校验器。准备时如有指定，切换时必须显式传入相同哈希的脚本。它接收目标绝对目录和 before 或 after 两个参数，工作目录为目标目录。使用只读检查，测试临时数据放到其他目录。返回非零、超时或内容核对失败时尝试恢复切换前的字节。超时默认 300 秒，可用 --timeout 指定。未指定校验器时仍校验文件摘要。工具只校验内容一致性，不验证来源身份，也不隔离不受信任代码。
- 文件逐个替换，新增文件使用同卷硬链接防覆盖。回滚只移除本次引入、内容完全一致的新增文件。目录可能留空。文件集切换不是整体原子操作，不保证恢复所有文件权限、时间戳或进程内缓存。重新启动使用该技能的长驻进程前先核实影响范围。
- events/ 保存成功、恢复或故障记录，运行日志与版本同目录。退出 0 表示已到目标状态，status 退出 1 表示漂移或未完成，退出 2 表示拒绝执行、检查失败或操作出错。遇到错误先检查 status 和日志。

## 中途打断

pending.json 是未完成操作留下的日志。先确认没有其他切换仍在运行，且只有本次版本内已知的前后两种内容。用户授权恢复后运行：

```bash
python scripts/release.py recover --target task-src --release versions/2026.12.24.1 --pin PIN --execute
```

recover 只恢复到该次操作开始前的文件状态，验证文件摘要，不自动重跑外部脚本。随后重新运行原有测试并记录。遇到未知内容、清单不匹配或快照损坏时保留现场和本地更改，禁止删除日志绕过核验。
