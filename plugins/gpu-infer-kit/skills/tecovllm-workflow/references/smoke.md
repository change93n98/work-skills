# 服务最小请求与语义验收

优先离线核查历史现象。只在任务允许向实际目标发送请求时使用在线模式。脚本在本技能的 assets 目录内，命令以技能目录为起点。输出仅保留短用例编号、状态码和分类，避免在编号中放入业务标识。

## 历史观察

```json
{"schema":"smoke-suite/1","ready":true,"alive":true,"cases":[
  {"id":"plain","expect":{"equals":"yes","finish":"stop"},"observed":{"http":200,"content":"yes","finish":"stop"}},
  {"id":"prob","logprobs":true,"expect":{"contains":["yes"]},"observed":{"http":500}}
]}
```

执行 `python -I -B assets/smoke_test.py replay.json`。无法确认就绪或存活时填 null。仅有执行成功的证明时可以提供 request_ok，不补造 HTTP 状态、文本和词元数。仅在原输出中验证过概率字段时提供 logprobs_ok。没有语义标准的样例保留 review。已知失败、缺证和通过分别记录。

## 获准的在线测试

```json
{"schema":"smoke-suite/1","cases":[
  {"id":"basic","prompt":"Return exactly OK","max_tokens":8,"expect":{"equals":"OK"}},
  {"id":"prob","prompt":"Return exactly OK","max_tokens":8,"logprobs":true,"expect":{"equals":"OK"}}
]}
```

```text
python -I -B assets/smoke_test.py suite.json --base-url http://127.0.0.1:8000 --model example --jobs 2 --execute
```

- 目标、模型与执行授权必须在命令行显式给出。需要凭据时用 `--key-env` 提供受信任的环境变量名，只连已授权目标。不要把密钥放在用例中。支持 HTTP(S) 的根地址或 /v1，不跟随重定向。
- 按任务选择普通文本、图文、并发和可选字段。图文用例在 prompt 旁附加 image_data，限获准的 PNG 或 JPEG 数据 URI。不能读取地址或本机路径。并发上限 4，默认 1。测试前后检查模型列表。请求通过只说明实际走过的路径，推测解码或硬件分派还需日志或设备证据。
- equals 比较去除首尾空白的文本，contains 检查所有短语。按契约选择，可另外填 finish 和 tokens。生成允许重复时，明确 allow_repetition。重复只触发复核，预期内容明确不符才判语义失败。按模型约定决定是否验证 logprobs。
- 退出码 0 表示全部选定检查通过，1 表示失败或需复核，2 表示配置无效。失败后先定位首次异常，保留现场再决定重测，不自动重启或修改服务。
