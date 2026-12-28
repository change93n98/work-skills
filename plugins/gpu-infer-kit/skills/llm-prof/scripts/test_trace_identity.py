"""No personal traces. Validate only top-level, explicitly supplied metadata."""
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from profile_metadata import explicit_rank,trace_identity
from scan_report import run
from test_scan_report import report,row


class TraceIdentity(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.raw=self.root/'rank7.json.gz'

    def test_recorded_rank_and_raw_digest(self):
        self.raw.write_bytes(gzip.compress(b'{"distributedInfo":{"rank":0},"traceEvents":[]}'))
        facts=trace_identity(self.raw)
        self.assertEqual(facts['rank'],0)
        self.assertEqual(facts['source_sha256'],hashlib.sha256(self.raw.read_bytes()).hexdigest())

    def test_no_filename_guess_or_nested_metadata(self):
        for data in (b'{"traceEvents":[{"rank":1}]}',
                     b'{"rank":3,"traceEvents":[]}',
                     b'{"distributedInfo":{"rank":false},"traceEvents":[]}',
                     b'{"distributedInfo":{"rank":1,"rank":2},"traceEvents":[]}',
                     b'{"distributedInfo":{"rank":1},"distributedInfo":{},"traceEvents":[]}',
                     b'{"distributedInfo":{"rank":1},"broken"',
                     b'not a json file'):
            self.raw.write_bytes(data)
            self.assertIsNone(explicit_rank(self.raw))
            self.assertNotIn('rank',trace_identity(self.raw))
        self.raw.write_bytes(b'{"distributedInfo":{"rank":5},"traceEvents":[]}')
        self.assertIsNone(explicit_rank(self.raw,limit=12))

    def test_identity_only_in_scan_not_input(self):
        raw=report(row('k',100))
        doc=self.root/'doc.json'
        doc.write_text(json.dumps(raw))
        old=doc.read_bytes()
        result=self.root/'scan.json'
        self.assertEqual(run([doc],result,identity={'rank':2,'source_sha256':'a'*64}),0)
        self.assertEqual(doc.read_bytes(),old)
        fields=next(iter(json.loads(result.read_text(encoding='utf8'))['inputs'].values()))
        self.assertEqual((fields['rank'],fields['source_sha256']),(2,'a'*64))
        self.assertIsNone(fields['graph_mode'])
        raw['rank']=1
        doc.write_text(json.dumps(raw))
        with self.assertRaises(ValueError):
            run([doc],self.root/'ignored.json',identity={'rank':2})
        self.assertFalse((self.root/'ignored.json').exists())


if __name__=='__main__':
    unittest.main()
