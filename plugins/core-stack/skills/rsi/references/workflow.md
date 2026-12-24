# 仓库级 RSI 任务与反馈

从 work-skills 根目录运行 `python scripts/rsi.py --help`。只依赖 Python 3.10+ 标准库。安装为链接后，也可用本技能的 `scripts/workflow.py` 运行任务命令。移到其他位置时在命令前用 --repo 指定真实仓库路径。下文的 --state 也在子命令之前使用。

## 入口与范围

```bash
python scripts/rsi.py doctor
python scripts/rsi.py doctor --record package-check-001
python scripts/rsi.py status
python scripts/rsi.py status --skill rsi
```

doctor 读取 plugins 下的插件和技能，不执行领域脚本、不触碰 archive，不改变默认启用状态。它检查入口、描述、名称、Markdown 相对链接和 Python 语法。--record 记录每项的包检查，批次 ID 必须唯一。重跑同一批次内容不变时复用记录。新版本用新批次。包检查通过不代表各领域功能全部通过。

默认账本为 `~/.codex/rsi-state/ledger.sqlite3`。自定义状态目录必须在仓库外。每个任务只写技能名、版本内容摘要、非敏感标识、统计值和必要的结构化特征。命令输出照常显示，不写入账本。不得在 ID、类别或范围中填入令牌和人员信息。未拿到的 Token、时长、成本保持未知。账本是私有本地文件，未加密。复核包可能含显式提供的资料，状态、样本、日志和版本包均留在仓库外。

## 跟踪一次检查

以下示例运行 RSI 自己的测试，换成目标技能及可信的本地检查即可。命令按传入的参数执行，退出码跟随被测命令。不执行报告中的命令文本。只在用户要求跟踪或已启用的工作流中使用。

```bash
python scripts/rsi.py run --skill rsi --check local-tests -- python -B -m unittest discover -s plugins/core-stack/skills/rsi/scripts
```

不适合命令执行的活动使用显式登记。任务 ID 由本机唯一标识组成，没给 --task 时自动生成。相同任务重复提交结果必须一致。分组用于区分不同环境、测试范围和原始数据。run 不传 --group 时使用检查名。begin 不传时使用任务 ID。

```bash
python scripts/rsi.py begin --skill handoff --check resume --task job-01 --group project-A
python scripts/rsi.py end --task job-01 --status passed --retries 2 --corrections 1 --proof ../checks.txt
python scripts/rsi.py show --task job-01
python scripts/rsi.py queue --skill handoff --source ../checks.txt --out ../review-01
```

- end 支持 passed、failed、blocked。可选 --elapsed-ms、--tokens、--retries、--corrections 均是实际非负整数。--proof 只留文件摘要。--status passed 仅表示当前检查成功。
- 队列收集失败、阻塞、两次及以上重试和明确纠正，按独立来源数量排序，给出前三项并保留完整记录。后续同组同检查成功可关闭该次开始前已结束的失败或阻塞。重试和纠正还须明确记录为 0。并发中的迟到失败不会被先结束的成功消除。历史记录保留。
- queue 生成 findings.json、packet.json、template.json。按需指定 --knowledge、--source 和 --queries。若已有领域扫描结果，直接用 `review prepare` 复核原始 findings，不必用退出码代替领域证据。无待查事项时停止。
- 根据[复核契约](contract.md)填写 decisions.json，用 `python scripts/rsi.py review finish ../review-01/packet.json ../review-01/decisions.json --out ../review-01` 取得复盘结果。随后使用 `trial` 和 `release` 子命令，参数分别见[试验](trials.md)和[版本](releases.md)。上一步结果不是下一步的授权。
- 根据已核实的真实决定调用 `adoption --task job-01 --decision adopted --proof ../verified.json`，或记录 declined。已采纳再退回时可追加 rolled_back。这个动作只记录事实，不执行发布。不要用评审通过替代真实采纳。

## 让结果进入下一轮选择

1. 先固定[多目标契约](utility.md)的范围、指标、单位、成功标准和分组。config.json 只需要历史文件的 skill、objective、scope、budget、impact_unit、cost_unit、impact_floor、cost_weight、measurement。observed、replay 与 proxy 分开。每个 finding 的 id、check、priority、impact、estimated_cost 和可选 context、size、pinned 都必须在执行前可得。context 支持单层或两段短分类（如 compile/linux）。
2. `begin` 增加 `--findings ../inputs.json --config ../config.json --split dev --group source-1`。对留出材料在登记时就使用 validation。--findings 使用通用 skill-findings/0.1。不要使用输出或事后结果充当输入。版本变化使用新 scope。原始数据换名或重导出仍用同一 group。
3. end 使用 `--outcomes ../outcomes.json`，文件为以问题 ID 为键的对象，例如 `{"a":{"resolved":true,"actual_cost":12}}`。结果延后到达时，先结束任务，再运行 `feedback --task job-01 --outcomes ../outcomes.json --proof ../acceptance.json`。每个 ID 需要已验证的布尔决定和正成本。未解决的失败也要记录成本。缺标签或存在阻塞时不训练，未尝试不能记成失败。
4. `python scripts/rsi.py cycle --config ../config.json --out ../cycle-01` 校验版本和数据边界，组装 dev.json 与 validation.json，学习并冻结 plan.json，再评估独立组并输出 evaluation.json。已有验证结果时不得看过结果再调整同批标准。下一代使用新 scope 管理全新活动，或按 utility 指南在同口径新批次下显式指定 incumbent 并校验代际隔离。
5. 只在真实数据验收和授权都具备时，使用 `review prepare --policy` 显式预览或采用新排序，保留所有条目。cycle 不自动切换、提交、推送或调度后台任务。

## 新技能需要接入什么

放进插件的 skills 子目录并提供合法的 SKILL.md，即可参加包检查、命令跟踪和反馈收集。更强的业务能力来自领域输入和独立评测器。无需导入其他技能的专用代码。用户没有要求持续采集时，只做本次工作所需的检查。
