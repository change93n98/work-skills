import io
import json
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scan_report import scan, main
from review_findings import save_result
from unittest.mock import patch
from prof import main as prof_main


def row(name, us, confidence='high', category='gemm', choices=None):
    return dict(name=name, record_count=1, total_duration_us=us,
                classification=dict(confidence=confidence, category=category, rule_id='r',
                                    category_candidates=choices or [], ambiguity_reasons=[]))


def report(*rows, busy=100, version='1'):
    return dict(kernels=rows, busy_total_duration_us=busy,
                classification_rules=dict(version=version, sha256='a'*64, platform='teco'))


class ScanTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.sample = report(row('rare', 1, 'low'), row('ok', 99), row('SET', 200, 'unknown', None))

    def write(self, name, data):
        path = self.base / name
        path.write_text(json.dumps(data), encoding='utf8')
        return path

    def test_boundary_and_exclusion(self):
        path = self.write('a', self.sample)
        item = scan([path])['findings'][0]
        self.assertEqual((item['subject'], item['priority']), ('rare', 1))
        self.assertEqual(scan([path], 1.01)['findings'], [])

    def test_only_uncertain_parts_and_no_parent_double_count(self):
        r = row('mixed', 99, 'unknown')
        r.update(record_count=2, category_parts=[row('mixed', 0.7, 'low'), row('mixed', 98.3)])
        path = self.write('parts', report(r, row('mixed', 0.4, 'low'), row('ok', 0.6)))
        finding, = scan([path])['findings']
        self.assertAlmostEqual(finding['priority'], 1.1)
        self.assertEqual(len(finding['evidence'][0]['parts']), 2)

    def test_multiple_categories_but_not_subtype_note(self):
        good = row('a', 45)
        good['classification']['ambiguity_reasons'] = ['subtype unknown']
        data = report(good, row('b', 55, choices=['gemm', 'group gemm']))
        issue, = scan([self.write('m', data)])['findings']
        self.assertEqual((issue['subject'], issue['check']), ('b', 'category_ambiguity'))

    def test_stable_queue_merges_copies_and_keeps_windows_separate(self):
        paths = [self.write('a', self.sample), self.write('b', self.sample),
                 self.write('c', dict(self.sample, rank=2)),
                 self.write('d', report(*self.sample['kernels'], version='2'))]
        result = scan(paths + paths)
        self.assertEqual(result, scan(reversed(paths)))
        self.assertEqual(result['stats']['duplicates'], 1)
        self.assertEqual(sorted(len(f['evidence']) for f in result['findings']), [1, 2])
        self.assertTrue(all(f['priority'] == 1 for f in result['findings']))

    def test_top_three_not_a_truncation(self):
        data = report(*(row(str(i), i, 'unknown') for i in (10, 20, 30, 40)))
        result = scan([self.write('a', data)])
        self.assertEqual(len(result['findings']), 4)
        self.assertEqual([i['priority'] for i in result['findings'] if i['id'] in result['recommended']],
                         [40, 30, 20])

    def test_invalid_data_is_quarantined(self):
        split = row('a', 100)
        split.update(record_count=2, category_parts=[dict(row('a', 50), event_ids=[4]) for _ in range(2)])
        bad = [report(split), report(row('a', 100), busy=0), report(row('a', 77)),
               dict(self.sample, metadata={'stage': float('nan')}),
               dict(self.sample, summary=[dict(category='gemm', record_count=2, total_duration_us=4)]),
               report(dict(row('a', 100), category='memcpy/memset')),
               report(row('a', -1), row('b', 101)), report(row('a', 100, 'maybe'))]
        result = scan([self.write(str(i), data) for i, data in enumerate([self.sample] + bad)])
        self.assertFalse(result['complete'])
        self.assertEqual((len(result['errors']), len(result['findings'])), (len(bad), 1))
        save_result(result, self.base / 'out.json')

    def test_manifest_cli_partial_exit_and_idempotent_no_overwrite(self):
        src = self.write('a', self.sample)
        original = src.read_bytes()
        out = self.base / 'findings.json'
        manifest = self.base / 'list.txt'
        manifest.write_text('a\nmissing\n', encoding='utf8')
        args = ['--manifest', str(manifest), '--output', str(out)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(args), 2)
            self.assertEqual(main(args), 2)
        self.assertEqual(json.loads(out.read_text(encoding='utf8'))['stats']['scored'], 1)
        with self.assertRaises(ValueError):
            save_result({}, src)
        self.assertEqual(src.read_bytes(), original)

    def test_scan_opt_in_preserves_normal_export_and_old_findings(self):
        args = ['xlsx', '--xlsx', str(self.base/'in.xlsx'), '--output-dir', str(self.base),
                '--label', 'trial', '--platform', 'teco', '--no-xlsx']
        records = [dict(name='synthetic_test_kernel', record_count=1, total_duration_us=25)]
        path = self.base/'trial.findings.json'
        with patch('prof.read_xlsx', return_value=(records, {})), redirect_stdout(io.StringIO()):
            self.assertEqual(prof_main(args), 0)
            self.assertFalse(path.exists())
            before = (self.base/'trial.json').read_bytes()
            self.assertEqual(prof_main(args + ['--overwrite', '--scan']), 0)
            self.assertEqual(before, (self.base/'trial.json').read_bytes())
            self.assertEqual(json.loads(path.read_text(encoding='utf8'))['stats']['issues'], 1)
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                prof_main(args + ['--overwrite', '--scan'])


if __name__ == '__main__':
    unittest.main()
