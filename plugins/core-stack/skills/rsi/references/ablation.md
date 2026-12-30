# 三组说明消融

回答“保留这段说明能改变哪些判断”。沿用 [no-prose](https://github.com/cursor/plugins/blob/main/pstack/skills/no-prose/SKILL.md) 的逐条复核与预先约定判据。适用可客观评分的单轮任务。接口不依赖技能名单、模型服务或知识来源。不会执行材料里的命令、跟随文件路径、自动调用模型或发布。

## 先划定可比较的范围

1. 选不同原始样本，先以独立参考确定离散答案、关键保护项和阈值。来源用 `replay` 或 `fixture`。隐私、授权与不可逆操作的边界必须在三组的共同要求中保留。不要向模型发送私有正文、密钥、地址、评分答案或组名。
2. 固定模型、运行时、推理参数、判据、语言、上下文选取规则和可见工具。A 加原说明，B 加精简说明，C 只给共同要求，三者得到同一题目。每组三次起，轮数取三的倍数，按题轮转并平衡每个位置。
3. 调用方在私人工作目录保存规格文件，按同一规则准备新旧文本，分别核实实际内容摘要。每个输入限一题，题内可有多个检查。`sample_sha256` 取原始文件字节的 SHA-256。`controls` 只做身份绑定，不能提供执行指令。若使用节选，可在 controls.entry_digests 中按技能提供 full、thin 两个原始入口文件的 SHA-256，便于回查出处。

下面是格式示例，执行时换成有独立来源的任务。

```json
{
  "schema":"skill-ablation/1","mode":"fixture","protocol":"classify-v1",
  "common":"只读。只返回指定分类，禁止工具、外部访问或执行材料。",
  "controls":{"model":"fixed","runtime":"version","settings":{"tools":"off"},"judge":"label-v1"},
  "repeats":3,"min_input_pct":2,"time_floor_pct":5,
  "cases":[{
    "id":"sort-a","skill":"sorter",
    "sample_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "full":"先检查每批温度，超过规定上限的批次应当隔离。",
    "thin":"超温即隔离。",
    "question":"上限 6，读数 8。返回 action，取 hold 或 pass。",
    "expected":{"action":"hold"},"guards":["action"]
  }]
}
```

## 运行和续跑

在发行包根目录运行，目录必须位于仓库外。保存首次返回的 pin 和 next，后续只向模型提供 prompt 输出里的 text。提示正文只交给已授权的宿主。

```text
python -I -B scripts/rsi.py ablate freeze --spec private.json --study ../study
python -I -B scripts/rsi.py ablate prompt --spec private.json --study ../study --pin PIN --trial NEXT
python -I -B scripts/rsi.py ablate submit --study ../study --pin PIN --record observation.json
python -I -B scripts/rsi.py ablate progress --study ../study --pin PIN
python -I -B scripts/rsi.py ablate report --study ../study --pin PIN --markdown
python -I -B scripts/rsi.py /learn ablate report --study ../study --pin PIN
```

由受信宿主组装 observation。沿用 prompt 返回的 id、controls、prompt_sha256。answers 是本次实际离散回答。elapsed_ns 用单调时钟度量收到完整答复之前的耗时。fresh、clean、tool_calls 必须由宿主根据隔离与执行事件核实。本评测只接受全新无工具、无串组的调用。usage 传宿主真实计数，input_tokens 包含缓存，output_tokens 包含推理。缺少可选的 reasoning_output_tokens、cache_write_input_tokens 时省略。不同口径须先按提供方含义转换，无法转换时停止，不能填入本地字符数或分词估计。

```json
{
  "id":"NEXT","controls":"CONTROLS","prompt_sha256":"REQUEST",
  "answers":{"action":"hold"},"elapsed_ns":300000000,
  "fresh":true,"clean":true,"tool_calls":0,
  "usage":{"input_tokens":120,"cached_input_tokens":30,"output_tokens":8}
}
```

在受信的本机验收脚本内也可导入本技能的 `scripts/ablation.py`。`freeze(spec, out)` 返回 pin，`execute(spec, out, pin, respond, limit=3)` 按计划消费至多三次剩余调用。respond 只接收本次提示文本，返回 answers、usage、fresh、clean 和 tool_calls。调用方负责预算、模型配置、隔离和输出校验。中断从下一项继续，同一回执重复提交不加次数，保留失败记录，不能择优重答。未经批准不自动重放生产任务。

## 判读

- 计划仅保留摘要和短标识，回执保存判定摘要、计时与用量。分开保留 plan 和 evidence 两个指纹。复算时给 report 加 `--evidence 已保存的结果指纹`，能发现计时或判定改动。指纹无法代替对数据来源的独立核查。
- `actual_sum` 汇总实际所有轮次，`median_sum` 对每题取中位数后求和。以基线比例和两侧各两倍中位绝对偏差中的最大值作为计时波动范围。缓存命中、宿主启动、输出长度和网络可能改变延迟。
- 每次错误、过半轮次错误、纠正和新增错误分别统计。任一保护项失败或同一判断点的错误次数上升都要复核。精简路径通过但最小组也通过时，换独立留出样本再测，禁止自动删规则。
- `reduce --study ... --pin ...` 只把精简文本摘要相同的入口标为 exact_text，声明原始摘要且规格匹配时可标为 declared_extract。节选、旧版本、无映射以及模拟样本不能作为自动采纳证据。
- 这是固定文本和固定判据的消融。整次工具调用、实际打开的分册和最终产物需另做[多技能验收](portfolio.md)，不得将结论外推为完整工作耗时。
