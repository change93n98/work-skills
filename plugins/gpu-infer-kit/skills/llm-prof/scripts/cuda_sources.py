"""Limit semantic promotions to verified CUDA symbol + host-scope pairs."""
from direct_sources import direct_sources
from device_step_window import DeviceStepIndex

REVIEWED = {
    'void cutlass::Kernel2<cutlass_80_tensorop_f16_s16816gemm_f16_128x256_64x3_tn_align2>(cutlass_80_tensorop_f16_s16816gemm_f16_128x256_64x3_tn_align2::Params)':
        (['aten::addmm','aten::linear'], 'gemm', 'linear_addmm', 'fallback.unknown'),
    'void at::native::tensor_kernel_scan_innermost_dim<float, std::plus<float> >(float*, float const*, unsigned int, unsigned int, unsigned int, float, std::plus<float>)':
        (['aten::cumsum'], None, 'cumsum', 'fallback.unknown'),
    'void at::native::(anonymous namespace)::cunn_SoftMaxForward<4, float, float, float, at::native::(anonymous namespace)::SoftMaxForwardEpilogue>(float*, float const*, int)':
        (['aten::_softmax','aten::softmax'], None, 'softmax', 'common.elementwise.framework'),
}


def cuda_sources(tp, raw, classifier, metadata, index, existing, blocked, **scope):
    if classifier.platform != 'nv':
        return {}
    rows = {r['name']:r for r in raw if r['name'] in REVIEWED and r['name'] not in existing}
    if not rows:
        return {}
    if index is None:
        index = DeviceStepIndex.from_processor(tp, **scope)
    start, end = int(metadata['absolute_start_ts_ns']), int(metadata['absolute_end_ts_ns'])
    events = [e for e in index.events if e['name'] in rows and e['track_id'] in metadata['track_ids']
              and start <= e['ts'] < end and e['category']=='kernel']
    evidence = direct_sources(tp, index, events, {'cudaLaunchKernel','cuLaunchKernel'}, blocked)
    result = {}
    for name, row in rows.items():
        ops, category, semantic, expected = REVIEWED[name]
        base = classifier.classify_detail(name)
        if base['rule_id'] != expected:
            continue
        selected = [e for e in events if e['name']==name]
        if (not selected or len(selected) != row['record_count'] or
                abs(sum(e['dur'] for e in selected)/1000-row['total_duration_us']) > 1e-6):
            continue
        proof = [evidence.get(e['id']) for e in selected]
        # A single unresolved call vetoes whole-symbol promotion.
        if not all(hit and hit['ops']==ops for hit in proof):
            continue
        category = category or base['category']
        result[name] = dict(base, category=category, category_candidates=[category],
            rule_id='nv.cpu.'+semantic, rule_platform='trace', confidence='high',
            semantic_type=semantic, ambiguity_reasons=[], matched_pattern=None,
            reason='nv:direct-cpu-scope', evidence=['Direct CPU source: '+' / '.join(ops)],
            native_sources=[dict(event=e['id'],**hit) for e,hit in zip(selected,proof)])
    return result
