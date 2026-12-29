"""Per-rank K+V data for ordinary full attention, equal K/V width, no sharing."""
import argparse
import json


def budget(lengths, *, layers, kv_heads, head_dim, element_bytes, block_size):
    sizes = (layers, kv_heads, head_dim, element_bytes, block_size)
    if not all(type(x) is int and x > 0 for x in sizes):
        raise ValueError("use positive per-rank dimensions, element bytes and block size")
    if not lengths or not all(type(x) is int and x >= 0 for x in lengths):
        raise ValueError("supply nonnegative current sequence lengths")
    per_slot = 2 * layers * kv_heads * head_dim * element_bytes
    tokens = sum(lengths)
    blocks = sum((x + block_size - 1) // block_size for x in lengths)
    slots = block_size * blocks
    return {"scope": "per-rank full attention, equal K/V width, no shared blocks",
            "sequences": len(lengths), "tokens": tokens, "bytes_per_slot": per_slot,
            "logical_bytes": tokens * per_slot, "blocks": blocks, "allocated_slots": slots,
            "padding_bytes": (slots - tokens) * per_slot, "block_data_bytes": slots * per_slot,
            "block_data_mib": slots * per_slot / (1 << 20)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lengths", type=int, nargs="+", help="current tokens per resident sequence")
    for param in ("layers", "kv-heads", "head-dim", "element-bytes", "block-size"):
        parser.add_argument("--" + param, type=int, required=True)
    try:
        print(json.dumps(budget(**vars(parser.parse_args())), allow_nan=False))
    except (ValueError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
