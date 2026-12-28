#!/usr/bin/env python3
"""Explicit Perfetto window or exported-XLSX classification, without the UI."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from decimal import Decimal, InvalidOperation

from gdn_comparison import summarize_gdn
from kernel_categories import CATEGORIES, KernelClassifier, active_categories, add_classification_args
from prof_analyze_perfetto import run_perfetto_query

RAW_COLUMNS = ('name', 'record_count', 'total_duration_us', 'avg_duration_us',
               'kernel_relative_pct', 'window_absolute_pct')
DEFAULT_CATEGORIES = ('kernel', 'gpu_memcpy', 'gpu_memset')


def window_coverage(events, start_ns, end_ns, carry_in=()):
    """Wall-time coverage, not a sum across overlapping device streams.

    Includes WAIT/SET and clips every interval to the exact window. Carry-in
    events affect coverage only; the original start-in-window SQL stays intact.
    """
    def merged_duration(rows):
        intervals = sorted((max(start_ns,e['ts']),min(end_ns,e['ts']+e['dur']))
                           for e in rows if e['dur'] > 0 and
                           e['ts'] < end_ns and e['ts']+e['dur'] > start_ns)
        total = 0
        last = start_ns
        for begin,end in intervals:
            if end > last:
                total += end-max(begin,last)
                last = end
        return total
    if end_ns <= start_ns or any(e['dur'] < 0 for e in [*events,*carry_in]):
        raise ValueError('coverage needs a positive window and completed device intervals')
    selected = merged_duration(events)
    covered = merged_duration([*events,*carry_in])
    raw_sum = sum(e['dur'] for e in events)
    return dict(window_total_us=(end_ns-start_ns)/1000,
                selected_duration_sum_us=raw_sum/1000,
                selected_covered_us=selected/1000,
                device_covered_us=covered/1000,
                overlap_or_outside_deduction_us=(raw_sum-selected)/1000,
                carry_in_event_count=len(carry_in),
                carry_in_extra_coverage_us=(covered-selected)/1000,
                net_boundary_adjustment_us=(covered-raw_sum)/1000,
                bubble_us=(end_ns-start_ns-covered)/1000,
                bubble_pct=(end_ns-start_ns-covered)/(end_ns-start_ns)*100,
                includes_wait_set=True,
                definition='union of selected device intervals clipped to window, including carry-in; not GPU utilization')


def us_to_ns(text):
    """Parse decimal microseconds without passing epoch or offsets through float."""
    try:
        value = Decimal(str(text)) * 1000
        if not value.is_finite() or value < 0 or value != value.to_integral_value():
            raise ValueError('time must be nonnegative, finite and precise to whole ns')
        return int(value)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError(f'invalid microseconds: {text}') from exc


def resolve_trace(path):
    path = Path(path).expanduser().resolve()
    if path.is_dir():
        matches = sorted(p for p in path.iterdir() if p.is_file() and
                         p.name.lower().endswith(('.json', '.json.gz', '.pftrace', '.perfetto-trace')))
        if len(matches) != 1:
            raise ValueError(f'{path}: found {len(matches)} traces; specify one file (do not merge ranks)')
        path = matches[0]
    if not path.is_file():
        raise ValueError(f'trace does not exist: {path}')
    return path


def window_queries(start_ns, end_ns, categories=DEFAULT_CATEGORIES, track_ids=(), device_id=None):
    if not 0 <= start_ns < end_ns:
        raise ValueError('require 0 <= start < end')
    if not categories or any('runtime' in c.lower() or c.lower() in
            ('cpu','cpu_op','user_annotation','python_function') for c in categories):
        raise ValueError('only explicit device event categories are allowed, not CPU/runtime categories')
    literals = ', '.join("'" + str(c).replace("'", "''") + "'" for c in categories)
    tracks = ' AND track_id IN (' + ','.join(str(int(t)) for t in track_ids) + ')' if track_ids else ''
    device = (" AND CAST(COALESCE(extract_arg(arg_set_id,'args.device'),extract_arg(arg_set_id,'args.device_id')) AS TEXT) = '"
              +str(int(device_id))+"'") if device_id is not None else ''
    cte = f'''WITH time_window AS (
  SELECT {start_ns} AS start_offset_ns, {end_ns} AS end_offset_ns
)
'''
    where = f'''FROM slice, trace_bounds, time_window tw
WHERE category IN ({literals})
  AND ts >= trace_bounds.start_ts + tw.start_offset_ns
  AND ts < trace_bounds.start_ts + tw.end_offset_ns{tracks}{device}'''
    grouped = cte + '''SELECT name, COUNT(*) AS record_count,
  SUM(dur) / 1000.0 AS total_duration_us,
  SUM(dur) / COUNT(*) / 1000.0 AS avg_duration_us,
  ROUND(SUM(dur) * 100.0 / SUM(SUM(dur)) OVER (), 2) AS kernel_relative_pct,
  ROUND(SUM(dur) * 100.0 / (tw.end_offset_ns - tw.start_offset_ns), 2) AS window_absolute_pct
''' + where + '\nGROUP BY name\nORDER BY total_duration_us DESC;\n'
    events = cte + 'SELECT name, ts, dur, category, track_id\n' + where + '\nORDER BY ts;\n'
    return grouped, events


def analyze_window(tp, start_us, end_us, categories=DEFAULT_CATEGORIES, track_ids=(), device_id=None):
    start, end = us_to_ns(start_us), us_to_ns(end_us)
    sql, events_sql = window_queries(start, end, categories, track_ids, device_id)
    bounds = run_perfetto_query(tp, 'SELECT start_ts, end_ts FROM trace_bounds')[0]
    if end > bounds['end_ts'] - bounds['start_ts']:
        raise ValueError('requested window extends beyond trace_bounds; check relative time and units')
    rows = run_perfetto_query(tp, sql)
    events = run_perfetto_query(tp, events_sql)
    if not rows:
        raise ValueError('no device events in this window; check time origin, category and track selection')
    if any(e['dur'] < 0 for e in events):
        raise ValueError('selected events contain unfinished/negative durations; inspect the trace')
    carry_sql = events_sql.replace(
        'AND ts >= trace_bounds.start_ts + tw.start_offset_ns',
        'AND ts < trace_bounds.start_ts + tw.start_offset_ns AND ts + dur > trace_bounds.start_ts + tw.start_offset_ns')
    carry_in = run_perfetto_query(tp,carry_sql)
    coverage = window_coverage(events,bounds['start_ts']+start,bounds['start_ts']+end,carry_in)
    metadata = dict(time_origin='trace_bounds.start_ts', start_us=str(start_us), end_us=str(end_us),
                    start_offset_ns=start, end_offset_ns=end, window_duration_us=(end-start)/1000,
                    trace_start_ts_ns=str(bounds['start_ts']), trace_end_ts_ns=str(bounds['end_ts']),
                    absolute_start_ts_ns=str(bounds['start_ts']+start),
                    absolute_end_ts_ns=str(bounds['start_ts']+end),
                    selection='start-inclusive/end-exclusive; full duration, no clipping',
                    device_categories=list(categories), track_ids=sorted({e['track_id'] for e in events}),
                    device_id=device_id,
                    selected_event_count=len(events),
                    events_crossing_end=sum(e['ts']+e['dur'] > bounds['start_ts']+end for e in events),
                    selected_total_duration_us=sum(e['dur'] for e in events)/1000)
    metadata['window_coverage'] = coverage
    return rows, metadata, sql


def read_xlsx(path, sheet_name=None):
    import openpyxl  # Reading only; artifact-tool preserves and authors the output.
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = [wb[sheet_name]] if sheet_name else wb.worksheets
        candidates = []
        for sheet in sheets:
            headers = list(next(sheet.iter_rows(values_only=True), ()))
            if 'name' in headers and 'total_duration_us' in headers and 'record_count' in headers:
                candidates.append((sheet, headers))
        if len(candidates) != 1:
            raise ValueError('specify --sheet: require exactly one sheet with name/record_count/total_duration_us headers in row 1')
        sheet, headers = candidates[0]
        rows = []
        source_columns, source_row_count = len(headers), 1
        for source_row, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
            if (sheet.title == 'Kernel明细' and values and
                    values[0] == '分类分项（逐次调用来源，分类汇总引用本表；上方保留原SQL聚合）' and
                    all(value is None for value in values[1:])):
                break
            source_columns = max(source_columns,len(values))
            source_row_count = source_row
            if all(v is None for v in values):
                continue
            data = dict(zip(headers, values))
            if not isinstance(data.get('name'), str) or not data['name']:
                raise ValueError(f'missing kernel name at row {source_row}')
            row = {key:data.get(key) for key in RAW_COLUMNS}
            row['source_row'] = source_row
            rows.append(row)
        return rows, dict(source_sheet=sheet.title, source_columns=source_columns,
                          source_row_count=source_row_count, source_sheet_names=wb.sheetnames, headers=headers)
    finally:
        wb.close()


def classify_rows(rows, classifier, context_evidence=None):
    """Preserve raw SQL values; category-relative % excludes runtime markers."""
    if not rows:
        raise ValueError('no kernel rows')
    summary = {c:dict(category=c, kernel_kinds=0, record_count=0, total_duration_us=0.0,
                      window_absolute_pct=0.0) for c in CATEGORIES}
    excluded = dict(category='非计算/排除', kernel_kinds=0, record_count=0,
                    total_duration_us=0.0, window_absolute_pct=0.0)
    result = []
    all_have_window = all(r.get('window_absolute_pct') is not None for r in rows)
    for raw in rows:
        dur, count = raw['total_duration_us'], raw['record_count']
        if (not isinstance(dur, (int,float)) or not math.isfinite(dur) or dur < 0 or
                not isinstance(count, (int,float)) or not math.isfinite(count) or count <= 0 or int(count) != count):
            raise ValueError(f"invalid duration/count for {raw['name']}")
        detail = (context_evidence or {}).get(raw['name']) or classifier.classify_detail(raw['name'])
        label = detail['category'] or ('非计算/'+raw['name'] if raw['name'] in ('WAIT','SET') else '非计算/排除')
        row = dict(raw, category=label, classification=detail)
        result.append(row)
        allocations = detail.get('allocations')
        contributions = [row]
        if allocations:
            ids = [event_id for part in allocations for event_id in part['event_ids']]
            if (sum(part['record_count'] for part in allocations) != count or
                    len(ids) != count or len(set(ids)) != len(ids) or
                    any(part['record_count'] <= 0 or len(part['event_ids']) != part['record_count'] or part['duration_ns'] < 0
                        for part in allocations) or
                    not math.isclose(sum(part['duration_ns'] for part in allocations)/1000,dur,abs_tol=1e-6)):
                raise ValueError(f"Invalid per-invocation allocations for {raw['name']}")
            contributions = []
            for part in allocations:
                part_duration = part['duration_ns']/1000
                part_detail = part['classification']
                contributions.append(dict(name=raw['name'],record_count=part['record_count'],
                    total_duration_us=part_duration,avg_duration_us=part_duration/part['record_count'],
                    kernel_relative_pct=None,window_absolute_pct=part.get('window_absolute_pct'),
                    category=part_detail['category'],classification=part_detail,event_ids=part['event_ids']))
            row['category_parts'] = contributions
        if all_have_window:
            value = raw['window_absolute_pct']
            if not isinstance(value, (int,float)) or not math.isfinite(value) or value < 0:
                raise ValueError('invalid window_absolute_pct')
        counted_categories = set()
        for contribution in contributions:
            part_detail = contribution['classification']
            category = part_detail['category']
            bucket = summary[category] if category else excluded
            if category not in counted_categories:
                bucket['kernel_kinds'] += 1
                counted_categories.add(category)
            bucket['record_count'] += int(contribution['record_count'])
            bucket['total_duration_us'] += contribution['total_duration_us']
            if all_have_window:
                bucket['window_absolute_pct'] += value*contribution['total_duration_us']/dur if dur else value/len(contributions)
    busy = sum(s['total_duration_us'] for s in summary.values())
    for s in summary.values():
        s['kernel_relative_pct'] = s['total_duration_us'] / busy * 100 if busy else None
        if not all_have_window:
            s['window_absolute_pct'] = None
    excluded['kernel_relative_pct'] = None
    if not all_have_window:
        excluded['window_absolute_pct'] = None
    total = sum(r['total_duration_us'] for r in result)
    for row in result:
        for part in row.get('category_parts',[]):
            part['kernel_relative_pct'] = part['total_duration_us']/total*100 if total else 0
    assert math.isclose(total, busy + excluded['total_duration_us'], abs_tol=1e-8)
    moe = any(row['classification']['semantic_type'].startswith('moe_') or row['classification'].get('context_evidence') for row in result)
    if moe and classifier.schema_version >= 2 and not summary['group gemm']['record_count']:
        for row in result:
            if row['category']!='gemm':continue
            detail=row['classification']
            detail['name_rule_confidence']=detail['confidence'];detail['confidence']='unknown'
            detail['category_candidates']=['gemm','group gemm']
            detail['ambiguity_reasons']=detail['ambiguity_reasons']+[
                'MoE helpers are present but no expert GEMM role is confirmed from these aggregated names; use the trace CPU expert API links before moving generic GEMM.']
    selected_categories = active_categories({category for category,s in summary.items() if s['record_count']},moe=moe)
    return result, [summary[category] for category in selected_categories], excluded, busy


def exporter_runtime(args):
    base = Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node'
    node = args.node or str(base/('bin/node.exe' if os.name=='nt' else 'bin/node'))
    modules = args.node_modules or str(base/'node_modules')
    if not Path(node).is_file():
        node = shutil.which('node')
    if not node or not Path(modules).is_dir():
        hint = '' if args.mode == 'compare' else ', or use --no-xlsx for JSON/CSV'
        raise ValueError('XLSX needs artifact-tool: supply --node and --node-modules' + hint)
    return node, modules


def compare_reports(args):
    output = args.output.expanduser().resolve()
    if output.suffix.lower() != '.xlsx':
        raise ValueError('comparison output must be an .xlsx file')
    paths = [p.expanduser().resolve() for p in (args.left, args.right)]
    if paths[0] == paths[1]:
        raise ValueError('comparison needs two distinct classification JSON files')
    if output.exists() and not args.overwrite:
        raise ValueError('comparison exists: choose another output or use --overwrite')
    node, modules = exporter_runtime(args)
    layout = json.loads((Path(__file__).resolve().parent.parent/'assets/report-layout.json').read_text(encoding='utf8'))
    reports = []
    for file in paths:
        report = json.loads(file.read_text(encoding='utf-8-sig'))
        if not isinstance(report, dict) or 'reports' in report or not isinstance(report.get('summary'), list):
            raise ValueError(f'expected one classified window in {file}')
        if report.get('source') and output == Path(report['source']).expanduser().resolve():
            raise ValueError('comparison output must differ from both source files')
        if not report.get('gdn_comparison') and report.get('kernels'):
            report['gdn_comparison'] = summarize_gdn(report['kernels'], report.get('metadata', {}),
                                                      layout['gdn_comparison_groups'])
        reports.append(dict(report=report, path=str(file)))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.prof-compare-', dir=output.parent) as work:
        request = Path(work)/'comparison.json'
        staged = Path(work)/output.name
        request.write_text(json.dumps(dict(reports=reports, names=[args.left_name, args.right_name],
            title=args.title, workload_verified=args.workload_verified, workload_note=args.workload_note),
            ensure_ascii=False), encoding='utf8')
        subprocess.run([node, str(Path(__file__).with_name('export_prof_comparison.mjs')),
                        str(request), str(staged), modules], check=True)
        if args.overwrite:
            staged.replace(output)
        else:
            os.link(staged, output)
    print('Comparison:', output)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    window = modes.add_parser('window', help='Perfetto UI-relative microsecond window, no manual export')
    window.add_argument('--trace', required=True, type=Path)
    window.add_argument('--start-us', required=True)
    window.add_argument('--end-us', required=True)
    window.add_argument('--stage', required=True, choices=('prefill','decode','all'))
    window.add_argument('--device-category', action='append', default=[])
    window.add_argument('--track-id', action='append', type=int, default=[])
    window.add_argument('--device-id', type=int)
    window.add_argument('--trace-processor', help='Optional native trace_processor_shell path')
    step = modes.add_parser('step', help='Nth annotation first associated device event to the next; includes WAIT/SET')
    step.add_argument('--trace',required=True,type=Path)
    step.add_argument('--stage',choices=('prefill','decode'),default='decode')
    step.add_argument('--step',type=int,default=None,help='One-based index, default 2; needs a following annotation')
    step.add_argument('--annotation-regex',help='Regex selecting a custom user_annotation sequence')
    step.add_argument('--annotation-id',type=int)
    step.add_argument('--next-annotation-id',type=int)
    step.add_argument('--host-track-id',type=int)
    step.add_argument('--device-id',type=int)
    step.add_argument('--track-id',action='append',type=int,default=[])
    step.add_argument('--device-category',action='append',default=[])
    step.add_argument('--trace-processor')
    table = modes.add_parser('xlsx', help='Classify an exported XLSX, preserving original columns and file')
    table.add_argument('--xlsx', required=True, type=Path)
    table.add_argument('--sheet')
    compare = modes.add_parser('compare', help='Compare two classified hardware windows in Excel')
    compare.add_argument('--left', required=True, type=Path, help='First classification JSON')
    compare.add_argument('--right', required=True, type=Path, help='Reference classification JSON')
    compare.add_argument('--left-name', default='左侧')
    compare.add_argument('--right-name', default='右侧')
    compare.add_argument('--title', default='跨硬件算子性能对比')
    compare.add_argument('--workload-verified', action='store_true',
                         help='Enable observed performance ratios after checking model, stage and actual workload')
    compare.add_argument('--workload-note', help='Record verified workload and hardware configuration')
    compare.add_argument('--output', required=True, type=Path)
    compare.add_argument('--node')
    compare.add_argument('--node-modules')
    compare.add_argument('--overwrite', action='store_true', help='Replace only the comparison workbook')
    for sub in (window,step,table):
        sub.add_argument('--output-dir', required=True, type=Path)
        sub.add_argument('--label', default='prof-report', help='Output filename prefix (letters, digits, dot, dash, underscore)')
        sub.add_argument('--no-xlsx', action='store_true')
        sub.add_argument('--capture-meta',type=Path,help='Optional explicit capture identity JSON')
        sub.add_argument('--scan', action='store_true',
                         help='After export, write a read-only classification review to <label>.findings.json')
        sub.add_argument('--node')
        sub.add_argument('--node-modules')
        sub.add_argument('--overwrite', action='store_true', help='Replace prior report outputs; never the source XLSX')
        add_classification_args(sub)
    args = parser.parse_args(argv)
    try:
        if args.mode == 'compare':
            return compare_reports(args)
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',args.label):
            raise ValueError('unsafe --label')
        runtime = None if args.no_xlsx else exporter_runtime(args)
        out = args.output_dir.expanduser().resolve()
        findings = out/(args.label+'.findings.json')
        if args.scan and findings.exists():
            raise ValueError('findings exist: choose another label or run scan_report.py separately')
        outputs = [out/(args.label+suffix) for suffix in ('.json','.csv','.txt','.xlsx','.sql')]
        if not args.overwrite and any(p.exists() for p in outputs):
            raise ValueError('report exists: choose another label/output directory or --overwrite')
        classifier = KernelClassifier(args.kernel_rules,platform=args.platform)
        sql = None
        context_evidence = None
        if args.mode in ('window','step'):
            source = resolve_trace(args.trace)
            identity_stat = source.stat() if args.scan else None
            from perfetto.trace_processor import TraceProcessor, TraceProcessorConfig
            tp = TraceProcessor(trace=str(source), config=TraceProcessorConfig(
                bin_path=args.trace_processor,load_timeout=60))
            try:
                categories=tuple(dict.fromkeys(DEFAULT_CATEGORIES+tuple(args.device_category)))
                if args.mode=='step':
                    from device_step_window import DeviceStepIndex,select_step_pair
                    if args.step is not None and args.annotation_id is not None:
                        raise ValueError('use --step or explicit annotation IDs, not both')
                    index=DeviceStepIndex.from_processor(tp,categories,args.device_id,args.track_id)
                    current,following=select_step_pair(index.annotations,args.stage,args.step if args.step is not None else 2,
                        args.annotation_regex,args.host_track_id,args.annotation_id,args.next_annotation_id)
                    evidence=index.window(current,following)
                    start_us,end_us=evidence['start_us'],evidence['end_us']
                else:
                    start_us,end_us=args.start_us,args.end_us
                raw, metadata, sql = analyze_window(tp,start_us,end_us,categories,args.track_id,args.device_id)
                if args.mode=='step':metadata['device_step']=evidence
                from moe_context import MoeContextIndex
                device_index=index if args.mode=='step' else None
                context_index=MoeContextIndex(tp,classifier,device_index,categories=categories,device_id=args.device_id,track_ids=args.track_id)
                # Constrain residual promotions to the audited production symbol.
                context_evidence=context_index.window(raw,classifier,metadata, linear_symbols={
                    'void slave_gemm_m8n256k128_fp16<1536u, false, false>(GemmM8N256K128Args)'
                })
                if context_evidence:metadata['moe_context']={'matched_cpu_op_scopes_in_trace':context_index.scope_count,
                    'resolution_version':context_index.resolution_version,
                    'reviewed_symbol_count':len(context_evidence),'basis':'same-trace verified expert API launches'}
                from gdn_context import gdn_context
                gdn_evidence = gdn_context(tp, raw, classifier, metadata, context_index.index,
                    categories=categories, device_id=args.device_id, track_ids=args.track_id)
                context_evidence.update(gdn_evidence)
                if classifier.platform == 'nv':
                    from cuda_sources import cuda_sources
                    context_evidence.update(cuda_sources(tp, raw, classifier, metadata,
                        context_index.index, context_evidence, context_index.expert_launches,
                        categories=categories, device_id=args.device_id, track_ids=args.track_id))
            finally:
                tp.close()
            metadata['stage'] = args.stage
        else:
            source = args.xlsx.expanduser().resolve()
            if outputs[3] == source:
                raise ValueError('output must differ from source XLSX')
            raw, metadata = read_xlsx(source,args.sheet)
        kernels, summary, excluded, busy = classify_rows(raw,classifier,context_evidence)
        if args.mode in ('window','step'):
            # Use full precision durations/window for category percentages, not rounded raw % sums.
            for item in summary+[excluded]:
                item['window_absolute_pct']=item['total_duration_us']/metadata['window_duration_us']*100
        scan_identity=None
        if args.capture_meta:
            from profile_metadata import capture
            metadata=capture(metadata,source,args.capture_meta)
        if args.scan and args.mode in ('window','step'):
            from profile_metadata import explicit_rank,merge,trace_identity
            current=source.stat()
            if (current.st_size,current.st_mtime_ns)!=(identity_stat.st_size,identity_stat.st_mtime_ns):
                raise ValueError('trace changed during analysis')
            if args.capture_meta:
                scan_identity=merge(dict(rank=metadata.get('rank')),dict(rank=explicit_rank(source)))
            else:
                scan_identity=trace_identity(source)
        report = dict(mode=args.mode, source=str(source), metadata=metadata,
            label=args.label if args.label!='prof-report' else
                (f"{args.stage}-step{args.step if args.step is not None else 2}-device" if args.mode=='step' and args.annotation_id is None
                 else f"{getattr(args,'stage','selected')}-window"),
            classification_rules=classifier.get_rule_provenance(), kernels=kernels,
            summary=summary, excluded=excluded, busy_total_duration_us=busy,
            raw_total_duration_us=sum(r['total_duration_us'] for r in kernels),
            notes=['Raw first six columns preserve the supplied SQL selection and denominator, including WAIT/SET.',
                   'Category relative percentage excludes runtime markers; expert group GEMM is separate when observed. Full duration is used even across window end.',
                   'Summed durations may overlap across streams/devices; window percentage is not utilization or bubble.',
                   'Classification uses name rules and available same-trace operator links; evidence, confidence and ambiguity are preserved.'])
        layout_path=Path(__file__).resolve().parent.parent/'assets/report-layout.json'
        layout_bytes=layout_path.read_bytes()
        layout = json.loads(layout_bytes)
        report['report_layout']={'version':layout['version'],
                                 'sha256':hashlib.sha256(layout_bytes).hexdigest()}
        gdn_comparison = summarize_gdn(kernels, metadata, layout['gdn_comparison_groups'])
        if gdn_comparison:
            report['gdn_comparison'] = gdn_comparison
        out.mkdir(parents=True,exist_ok=True)
        report_path=out/(args.label+'.json')
        report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        with (out/(args.label+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=RAW_COLUMNS+('category','rule_id','confidence','ambiguity','category_parts'))
            writer.writeheader()
            for r in kernels:
                writer.writerow({**{k:r.get(k) for k in RAW_COLUMNS},'category':r['category'],
                    'rule_id':r['classification']['rule_id'],'confidence':r['classification']['confidence'],
                    'ambiguity':'; '.join(r['classification']['ambiguity_reasons']),
                    'category_parts':json.dumps(r.get('category_parts',[]),ensure_ascii=False)})
        text=[f"{args.label}: {len(kernels)} kernel names, {sum(r['record_count'] for r in kernels)} calls",
              f"Window: {metadata.get('window_duration_us','unavailable')} us; stage={metadata.get('stage','supplied table')}",
              f"Device kernel sum excluding runtime markers: {busy/1000:.6f} ms"]
        for s in summary:
            pct=s['kernel_relative_pct']
            text.append(f"{s['category']}: {s['total_duration_us']/1000:.6f} ms, {pct if pct is not None else 'n.a.'}%")
        text.extend([f"Excluded: {excluded['total_duration_us']/1000:.6f} ms",*report['notes']])
        (out/(args.label+'.txt')).write_text('\n'.join(text)+'\n',encoding='utf8')
        if sql:
            (out/(args.label+'.sql')).write_text(sql,encoding='utf8')
        if runtime:
            node, modules=runtime
            command=[node,str(Path(__file__).with_name('export_prof_report.mjs')),str(report_path),
                     str(outputs[3]),modules]
            subprocess.run(command,check=True)
            if not outputs[3].is_file():
                raise ValueError('XLSX exporter returned without saving the requested workbook')
        print('\n'.join(text[:3]))
        print('Report:', outputs[3] if runtime else report_path)
        if args.scan:
            from scan_report import run
            return run([report_path], findings,identity=scan_identity)
        return 0
    except (ValueError,ImportError,OSError,subprocess.CalledProcessError) as exc:
        parser.exit(2,f'ERROR: {exc}\n')


if __name__=='__main__':
    raise SystemExit(main())
