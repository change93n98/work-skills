# 任务结果与证据 · skill-result/0.3

所有通过本仓库的自动适配器或 `rsi.py end`、`run` 完成的技能都使用同一结果对象。专业任务继续使用各自原生输出。由 Agent 明确选择本次样本、产物或发现报告。只把执行情况与最小证据放进本机账本，业务原文留在原处。

## 日常使用

已启用的客户端对实际使用登记一次。已有 auto 编号直接复用。下例从已安装的运行时根目录执行，Windows 使用 python，WSL 可替换成 python3。

```bash
python -I -B scripts/rsi_auto.py start --client codex plugins/core-stack/skills/handoff/SKILL.md
python -I -B scripts/rsi_auto.py finish passed <auto-id> --artifact <本机产物>
python -I -B scripts/rsi.py result --task <auto-id>
python -I -B scripts/rsi.py result --skill handoff
```

AGY 入口传 `--client agy`。外部工具可用 `--client agent`。来源只允许注册目录中的技能。代理按已安装的规则调用适配器。单独打开文件、绕过适配器执行外部命令均不会自动产生回执。仅用于测试时把 `--state <隔离目录>` 放在子命令前，传 `--mode fixture`。历史重放用 `--mode replay`。真实使用默认 live。

- 只知道完成、失败、受阻时选 passed、failed、blocked。可附 --retries、--corrections。无证据只产生 receipt_only，不能证明问题解决。
- 有结果时用 --artifact 明确指定本地普通文件。用 --sample 绑定独立输入。样本相同、重复导出、同一任务重试都不能额外增加独立样本数。没有样本时保留未知。
- 有可复核异常时用 --findings 指定 [skill-findings/0.1](contract.md)。生产者必须匹配且扫描完整。报告声明 sample_sha256 时必须一并传原样本。不得依据报告内路径获取其他材料。只做知识查证时仍按 [知识复盘](../../kb-search/references/review.md) 执行 collect，已显式交给该任务的观察在收尾时可复用。知识查询的批准范围独立于技能检查。
- 没有扫描器但确有具体异常可用 --issue 传不含业务信息的短英文分类，如 missing-output。仅以摘要入账。多生产者需要逐一绑定，有证据时禁止一份文件交给多个任务。
- 生成的 result 包含 schema、task、skill、revision、build、check、status、mode、coverage、sample_sha256、artifact_sha256、report_sha256、observations。revision 是技能内容摘要，build 是已安装包的整体摘要。缺值保持 null。耗时、退出码、重试等实测值保留在同一 completion 中，可用 show 查看。旧回执按 legacy 投影，读取不补写历史数据。

## 复核

执行通过也可能存在未决观察。队列按技能、构建、修订、执行来源、检查与问题身份分组，保护同一证据的重复导出，不自动推断结论。账本不保存报告正文，需通过本次实际文件复核。无证据或实际材料未核实的判断留在待审。

```bash
python -B scripts/rsi.py queue --skill <技能名> --out <新目录>
python -B scripts/rsi.py learn task <auto-id> --findings <auto-id>=<已绑定报告> --out <新目录>
python -B scripts/rsi.py resolve --task <auto-id> --key <观察key> --decision verified --proof <独立复核材料>
```

Learn 明确指定任务或会话，只读关联回执和原报告。resolve 只记本次指定的一条复核决定，须提供独立材料；verified 表示已核验处置，dismissed 表示有依据的排除。摘要不同无法替代人工检查。原回执不变，其他样本仍需判断。复核没有发布权限。
