"""Suggest bounded, public technical search terms for a short AI infrastructure symptom."""
import argparse
import json
import re
import sys
import unicodedata

# This vocabulary belongs to the engineering domain. It never controls the search backend.
TOPICS = (
    ("distributed", "train-debug",
     r"(?:多卡|多机|训练|通信|rank|collective|all.?reduce|nccl|rccl|tccl).{0,18}(?:卡住|卡死|卡在|超时|不动|无响应|hang|stall|timeout|timed out|不同步)",
     ["集合通信序号", "集合通信", "进程组"], "先核对启动轮次、组成员和首个未完成的操作。"),
    ("training", "train-debug",
     r"(?:loss|梯度|grad(?:ient)?|训练).{0,18}(?:nan|inf\b|溢出|爆|飙|震荡|发散|不收敛|spike|overflow|漂移)|断点续训|梯度累积|gradscaler",
     ["梯度累积与溢出", "混合精度", "训练中断"], "区分有限值突增、首次非有限值和更新被跳过。"),
    ("memory", "ai-infra",
     r"(?a:\boom\b)|out of memory|爆显存|显存.{0,10}(?:不足|不够|爆|满|超|增长|涨|泄漏|预算)|内存溢出|kv.?cache.{0,12}(?:容量|占用|不足)",
     ["模型显存预算", "KV Cache", "显存"], "先区分加载、捕获、业务请求和训练更新的峰值。"),
    ("latency", "ai-infra",
     r"(?a:\b(?:ttft|tpot|itl)\b)|首(?:个)?\s*(?:字|包|词|token)|first.?token|(?:解码|预填充|吐字|decode|prefill|吞吐|推理).{0,14}(?:慢|下降|回退|延迟|退化|卡顿|变差|slow|latency)",
     ["TTFT 与 TPOT", "分块预填充", "推理性能"], "区分首 token 与后续间隔，保留并发和有效输出长度。"),
    ("quantization", "ai-infra",
     r"(?:量化|低精度|int[48]|fp8|w[48]a[0-9]+|quantiz).{0,16}(?:精度|异常|下降|误差|漂移|不一致|偏差|错|分歧|accuracy|mismatch)",
     ["量化首个分歧", "反量化", "精度异常"], "先核实是否量化，再对同一前缀比较参考和后端。"),
    ("operator", "kernel-dev",
     r"(?:算子|融合|内核|kernel|归一化|norm).{0,18}(?:回退|没走|不生效|融合|步幅|布局|不连续|分派|fallback|stride|dispatch|未命中)",
     ["融合算子验收", "自定义算子接入", "算子性能优化"], "区分包装层分派、数据布局和原生内核。"),
    ("request", "ai-infra",
     r"(?:返回|请求|接口|响应|推理|服务|启动|logprobs).{0,18}(?:空|丢失|缺失|失败|异常|没有|报错|none|null|missing|error)",
     ["跨层故障分诊", "踩坑记录", "模型注册"], "核对最后正常边界和第一个异常字段。"),
)


def plan(text):
    text = unicodedata.normalize("NFKC", text).casefold().strip()
    if not text or len(text) > 256:
        raise ValueError("use a short, sanitized symptom (1 to 256 characters)")
    suggestions = []
    for topic, skill, pattern, terms, question in TOPICS:
        if topic == "operator" and re.search(r"(?:linux|系统|操作系统|os)\s*内核|kernel panic", text):
            continue
        if re.search(pattern, text):
            suggestions.append(dict(topic=topic, skill=skill, terms=terms, check=question))
    return {"candidates": suggestions}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, epilog="Pass a sanitized symptom on stdin.")
    parser.parse_args()
    # Windows pipes may otherwise decode UTF-8 with the machine's ANSI code page.
    sys.stdin.reconfigure(encoding="utf-8-sig", errors="strict")
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        symptom = sys.stdin.read(258)
        if len(symptom) == 258:
            raise ValueError("symptom too long")
        print(json.dumps(plan(symptom), ensure_ascii=False))
    except UnicodeDecodeError:
        parser.error("expected UTF-8 input")
    except ValueError as exc:
        parser.error(str(exc))
