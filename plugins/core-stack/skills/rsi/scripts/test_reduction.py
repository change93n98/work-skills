"""Safety boundaries, attribution and measurement semantics of the read-only audit."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import reduction as reduce


class ReductionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / 'repo'
        self.plugin = self.root / 'plugins' / 'kit'
        self.plugin.mkdir(parents=True)
        (self.plugin / 'plugin.json').write_text('{"name":"kit","disabled":true}')
        self.one = self.plugin / 'skills' / 'one'
        self.two = self.plugin / 'skills' / 'two'
        self.shared = ('While reading results, validate that row keys are unique.\r\n'
                       'Verify that the declared row count agrees with the actual length.\r\n')
        for p in (self.one, self.two):
            p.mkdir(parents=True)
            (p / 'SKILL.md').write_bytes((
                f'---\r\nname: {p.name}\r\ndescription: sample\r\n---\r\n# Demo\r\n'
                + self.shared + '必须获得授权，才能发布。\r\n').encode())
        (self.one / 'notes.md').write_text('# 实测案例\n' + '对照组数值。' * 32, encoding='utf8')
        (self.one / 'danger.py').write_text("raise RuntimeError('not a tool')", encoding="utf8")
        (self.root / 'archive').mkdir()
        (self.root / 'archive/SKILL.md').write_bytes(b'\xff')
        self.out = self.home / 'report'

    def run_tool(self, *args, rc=0):
        cmd = [sys.executable, '-I', '-B', str(Path(__file__).with_name('reduction.py')),
               '--repo', str(self.root), *map(str, args)]
        result = subprocess.run(cmd, cwd=self.home, capture_output=True)
        self.assertEqual(result.returncode, rc, result.stderr[:350])
        self.assertNotIn(b'Traceback', result.stderr)
        return result

    def plan(self):
        report, _ = reduce.scan(self.root)
        return dict(schema='rsi-reduction-plan/1', snapshot=report['snapshot'], items=[
            dict(id='shared', action='share', spans=[['one/SKILL.md', 6, 7],
                 ['one/SKILL.md', 7, 7], ['two/SKILL.md', 6, 7]], proposal='Compare common checks',
                 keep='Keep caller-specific schema', test='Run fixtures of both schemas')])

    def test_discovery_counts_duplicates_and_guards(self):
        report, _ = reduce.scan(self.root)
        self.assertEqual(set(report['skills']), {'one', 'two'})
        self.assertFalse(report['skills']['one']['default'])
        self.assertIsNone(report['skills']['one']['usage'])
        self.assertEqual(report['totals']['markdown'], 3)
        self.assertEqual(report['totals']['entry_bytes'],
                         sum((p / 'SKILL.md').stat().st_size for p in (self.one, self.two)))
        self.assertEqual(report['totals']['reference_bytes'], (self.one / 'notes.md').stat().st_size)
        self.assertIn(8, report['files']['one/SKILL.md']['guard_lines'])
        self.assertTrue(any(h['action'] == 'knowledge' for h in report['hints']))
        hits = [h for h in report['hints'] if h['action'] == 'share']
        self.assertEqual(len(hits), 1)
        self.assertEqual([(r["first"], r["last"]) for r in hits[0]["evidence"]], [(6, 7), (6, 7)])
        self.assertIn("one/SKILL.md · L8", reduce.render(report))

    def test_protected_text_splits_overlaps_and_monotonic_rule_is_detected(self):
        for p in (self.one, self.two):
            with (p / 'SKILL.md').open('a', encoding='utf8') as f:
                f.write('Each accepted row must have a strictly increasing sequence number.\n'
                        'The output must preserve the complete declared set of keys.\n')
        report, _ = reduce.scan(self.root)
        refs = [r for h in report['hints'] if h['reason'] == 'repeated_lines' for r in h['evidence']]
        self.assertEqual(len(refs), 4)
        self.assertFalse(any(r["first"] <= 8 <= r["last"] for r in refs))
        self.assertTrue(any(h["reason"] == "measurable_rule" and h["evidence"][0]["first"] == 9
                            for h in report["hints"]))

    def test_bytes_and_input_never_executed_or_echoed(self):
        sentinel = self.home / 'marker'
        payload = f"open({str(sentinel)!r}, 'w').close()\n" + "# DO_NOT_ECHO\n" * 50
        p = self.one / 'SKILL.md'
        fence = "~~~python\n" + payload + "~~~\n"
        p.write_bytes(p.read_bytes() + fence.encode())
        old = reduce.inventory(self.root)
        self.run_tool('--out', self.out)
        self.assertEqual(old, reduce.inventory(self.root))
        self.assertFalse(sentinel.exists())
        result = reduce.read(self.out / 'audit.json')
        self.assertEqual(result['totals']['entry_code_bytes'], len(fence.encode()))
        self.assertTrue(any(h['reason'] == 'inline_program' for h in result['hints']))
        for file in self.out.iterdir():
            self.assertNotIn(b'DO_NOT_ECHO', file.read_bytes())

    def test_ambiguous_file_stays_out_of_candidates(self):
        (self.one / 'notes.md').write_text('~~~bash\n' + self.shared + 'demo\n' * 220)
        report, sizes = reduce.scan(self.root)
        self.assertEqual(report['files']['one/notes.md']['issue'], 'unclosed_fence')
        self.assertTrue(all(h['action'] == 'keep' for h in report['hints']
                            if any(e['file'] == 'one/notes.md' for e in h['evidence'])))
        plan = self.plan()
        plan['items'][0]['spans'][0][0] = 'one/notes.md'
        with self.assertRaises(ValueError):
            reduce.assess(report, sizes, plan)

    def test_plan_byte_union_and_handoff(self):
        p = self.home / 'plan.json'
        p.write_text(json.dumps(self.plan()), encoding='utf8')
        self.run_tool('--out', self.out, '--plan', p, '--handoff', 'two')
        report = reduce.read(self.out / 'audit.json')
        self.assertEqual(report['review'][0]['covered_bytes'], 2 * len(self.shared.encode()))
        self.assertEqual(report['review'][0]['status'], 'needs_evidence')
        finding = reduce.read(self.out / 'findings.json')
        self.assertEqual(reduce.validate(finding), {'shared'})
        self.assertEqual(finding['skill'], 'two')

    def test_reject_cross_scope_stale_or_invalid_plan(self):
        report, sizes = reduce.scan(self.root)
        for ref in (['../other/notes.md', 1, 3], ['one/SKILL.md', True, 3],
                    ['one/SKILL.md', 1, 1000], ['one/SKILL.md', 3, 1]):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                plan = self.plan()
                plan['items'][0]['spans'][0] = ref
                reduce.assess(report, sizes, plan)
        for item in ({'action': 'delete'}, {'spans': [['one/notes.md', 1, 1]]},
                     {'keep': ''}, {'test': ''}, {'run': 'unknown'}):
            with self.subTest(item=item), self.assertRaises(ValueError):
                plan = self.plan()
                plan['items'][0].update(item)
                reduce.assess(report, sizes, plan)
        plan = self.plan()
        (self.two / 'new.py').write_text('# revision changes despite identical markdown')
        with self.assertRaises(ValueError):
            reduce.assess(*reduce.scan(self.root), plan)

    def test_no_write_in_repo_no_reuse_no_apply(self):
        self.run_tool('--out', self.root / 'private', rc=2)
        self.assertFalse((self.root / 'private').exists())
        self.run_tool('--out', self.out, '--apply', rc=2)
        self.assertFalse(self.out.exists())
        self.out.mkdir()
        self.run_tool('--out', self.out, rc=2)
        self.assertFalse(list(self.out.iterdir()))

    def test_refuse_linked_skill_input(self):
        try:
            (self.one / 'pointer.md').symlink_to(self.two / 'SKILL.md')
        except OSError:
            self.skipTest('symlink permission not available')
        self.run_tool('--out', self.out, rc=2)
        self.assertFalse(self.out.exists())

    def test_ledger_is_optional_aggregated_and_version_aware(self):
        report, _ = reduce.scan(self.root)
        rev = report['skills']['one']['revision']
        ledger = self.home / 'ledger.sqlite3'
        db = sqlite3.connect(ledger)
        db.execute('create table tasks(skill,receipt,completion)')
        with db:
            for check, end, version in [('package', '{}', rev), ('codex-skill-use', None, rev),
                                        ('codex-skill-use', '{}', 'old'), ('codex-skill-use', '{}', rev)]:
                raw = json.dumps(dict(task='PRIVATE_ID', check=check, revision=version))
                db.execute('insert into tasks values(?,?,?)', ('one', raw, end))
        db.close()
        original = ledger.read_bytes()
        observed, _ = reduce.scan(self.root, ledger)
        self.assertEqual(original, ledger.read_bytes())
        self.assertEqual(report['snapshot'], observed['snapshot'])
        self.assertEqual(observed['skills']['one']['usage'], {'finished': 2, 'matching_revision': 1})
        self.assertNotIn('PRIVATE_ID', json.dumps(observed))


if __name__ == '__main__':
    unittest.main()
