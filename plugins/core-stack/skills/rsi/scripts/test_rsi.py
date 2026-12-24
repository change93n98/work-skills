import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from rsi import prepare, fingerprint, finish, check_files, write, read, render


class ReviewTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.doc = self.root/'build.md'
        write(self.doc, '---\nversion: "v2"\n---\nJob 17 omitted a required output.')
        self.record = dict(id='X', subject='Job 17', check='absent', evidence=[{'log':'job.txt:20'}])
        self.data = dict(schema='skill-findings/0.1', skill='build', complete=True, findings=[self.record])
        self.packet = prepare(self.data, {'X':['Job 17','Job 17']}, [self.root])
        self.decision = dict(status='supported', basis='log and artifact list agree',
                             limit='v2', next='inspect job', references=[['Job 17',0]])
        self.review = dict(packet=fingerprint(self.packet), decisions={'X': self.decision}, proposals=[])

    def test_generic_workflow_and_idempotency(self):
        hits = self.packet['cases']['X']['matches']['Job 17']
        self.assertEqual([hit['line'] for hit in hits],[4])
        self.assertEqual(self.packet['documents'][str(self.doc.resolve())]['version'],'v2')
        result = finish(self.packet,self.review)
        self.assertEqual(result['counts'], {'supported':1})
        self.assertIn('NO_CHANGE', render(self.packet,result))
        for _ in range(2):
            write(self.root/'out.json', result)
        self.assertEqual(read(self.root/'out.json'), result)
        with self.assertRaises(ValueError):
            write(self.doc,'replacement')

    def test_duplicate_ids_and_incomplete_batch(self):
        for data in (dict(self.data,findings=[self.record]*2),dict(self.data,complete=False),
                     dict(self.data,errors=['missing file']),dict(self.data,stats={'issues':9})):
            with self.assertRaises(ValueError):
                prepare(data,{})

    def test_invalid_citation_and_missing_decisions(self):
        for d in ({}, {'X':dict(self.decision,references=[])},
                  {'X':dict(self.decision,references=[['Job 17',1]])}):
            with self.assertRaises(ValueError):
                finish(self.packet,dict(self.review,decisions=d))

    def test_unknown_terms_require_explicit_disposition(self):
        packet=prepare(self.data, {'X':['not indexed']}, [self.root])
        unresolved=dict(self.decision, status='needs_evidence', references=[])
        result=finish(packet,dict(self.review,packet=fingerprint(packet),decisions={'X':unresolved}))
        self.assertEqual(result['counts'],{'needs_evidence':1})

    def test_proposals_are_bounded_and_linked(self):
        p=dict(ids=['X'],impact='high',evidence='job',target='build.py',action='guard',
               reason='repeatable',test='check artifact')
        finish(self.packet,dict(self.review,proposals=[p]))
        for proposals in ([p]*4,[dict(p,ids=['Z'])]):
            with self.assertRaises(ValueError):
                finish(self.packet,dict(self.review,proposals=proposals))

    def test_frozen_evidence(self):
        check_files(self.packet)
        self.doc.write_text('v3',encoding='utf8')
        with self.assertRaises(ValueError):
            check_files(self.packet)
        with self.assertRaises(ValueError):
            finish(dict(self.packet,skill='other'), self.review)

    def test_no_external_dependency(self):
        packet=prepare(dict(self.data,findings=[]),{})
        result=finish(packet,dict(packet=fingerprint(packet),decisions={},proposals=[]))
        self.assertEqual(result['counts'],{})


if __name__=='__main__':
    unittest.main()
