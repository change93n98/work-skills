import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from profile_metadata import capture,digest_file,missing
from scan_report import inspect
from test_scan_report import report,row


class CaptureTests(unittest.TestCase):
    def test_capture_input(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'rank7.dat'
            p.write_bytes(b'synthetic')
            path=Path(tmp)/'meta.json'
            path.write_text('{"rank":0,"graph_mode":"mixed"}')
            data=capture({},p,path)
            self.assertEqual(data['rank'],0)
            self.assertEqual(data['source_sha256'],digest_file(p))
            self.assertNotIn('library_version',data)
            self.assertIn('library_version',missing(dict(inputs=dict(x=data)))['x'])
            with self.assertRaises(ValueError):capture(dict(rank=2),p,path)
            for obj in (dict(rank=True),dict(source_sha256='0'*64),dict(unknown='x')):
                path.write_text(json.dumps(obj))
                with self.assertRaises(ValueError):capture({},p,path)

    def test_no_conflicting_fields(self):
        a=report(row('a',100))
        a.update(rank=0,metadata=dict(rank=1))
        with self.assertRaises(ValueError):inspect(a,"f",1)
