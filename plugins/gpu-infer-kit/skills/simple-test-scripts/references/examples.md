# 原生调用示例

## 正反例

用户要求：“用指定 teco-modeltest 仓库测 1K、4K，BS 为 1、32，输出 1024。”

优先采用：

```bash
cd /path/to/teco-modeltest/lm_infer/unit
for INPUT in 1024 4096; do
  for BS in 1 32; do
    python vllm_requests.py \
      --server_ip_port "$SERVER" \
      --model_name "$MODEL_NAME" \
      --tokenizer_path /path/to/model \
      --model_type llm --batch "$BS" --request_nums "$BS" \
      --seqlen "$INPUT,1024" \
      --output_dir "out/in${INPUT}_bs${BS}"
  done
done
```

避免采用：新增 `modeltest_case.py` 动态载入源文件、改流式读取和统计公式，再由 shell 调用它，附带缓存重置、token 校验和状态管理。即使它复用了仓库代码，也超出了“直接运行原生测试脚本”的要求。
