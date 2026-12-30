"""Exercise the three checkers with bounded local input and a loopback HTTP fixture."""
import copy
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import TestCase, mock

SKILLS=Path(__file__).resolve().parents[1]/'plugins/gpu-infer-kit/skills'


def load(name,relative):
    spec=importlib.util.spec_from_file_location(name,SKILLS/relative)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


memory=load('memory_phases','ai-infra/scripts/memory_phases.py')
ops=load('validate_operator','kernel-dev/scripts/validate_operator.py')
smoke=load('smoke_test','tecovllm-workflow/assets/smoke_test.py')


class MemoryTests(TestCase):
    def run_case(self,*samples):
        return memory.inspect(dict(schema='memory-phases/1',runs=[dict(id='t',samples=list(samples))]))['runs'][0]

    def sample(self,**kw):
        return dict(dict(rank='r0',phase='load',unit='MiB'),**kw)

    def test_first_failure_keeps_its_own_time_and_rank(self):
        result=self.run_case(self.sample(free=2050),self.sample(phase='execute',rank='r1',oom=True,request=100),
                             self.sample(phase='execute',rank='r1',free=10,request=78,oom=True))
        self.assertIsNone(result['first_oom']['same_sample_free_bytes'])
        self.assertEqual(result['first_oom']['rank'],'r1')
        self.assertEqual(result['recorded_oom'],2)
        self.assertEqual(result['first_oom']['requested_bytes'],100*1024**2)

    def test_mixed_units_and_reserved_not_added(self):
        r=self.run_case(self.sample(unit='MB',free=1000),self.sample(unit='GiB',free=1),
                        self.sample(reserved=600,allocated=400))
        cell=r['cells'][0]
        self.assertEqual(cell['min_free_bytes'],10**9)
        self.assertEqual(cell['max_reserved_bytes'],600*1024**2)
        self.assertNotIn('max_peak_bytes',cell)

    def test_unknown_and_nonnumeric_evidence(self):
        for bad in [dict(free=-1),dict(free=True),dict(peak=float('nan')),dict(free=10,unit='maybe'),
                    dict(reserved=10,allocated=11),dict(free=13,capacity=12),dict(request=0),dict()]:
            with self.assertRaises(ValueError):self.run_case(self.sample(**bad))

    def test_compare_only_matching_phase_and_rank(self):
        sample=lambda **kw:dict(rank='r0',unit='KiB',workload='fixed',**kw)
        a=dict(id='a',samples=[sample(free=3,phase='cold')])
        b=dict(id='b',samples=[sample(free=2,phase='cold'),sample(free=1,phase='hot')])
        r=memory.inspect(dict(schema='memory-phases/1',runs=[a,b]))
        self.assertEqual(r['runs'][1]['cells'][0]['min_free_delta_bytes'],-1024)
        self.assertNotIn('min_free_delta_bytes',r['runs'][1]['cells'][1])

    def test_unrelated_or_unidentified_requests_have_no_delta(self):
        for fields in ({},dict(workload='different')):
            a=dict(id='a',samples=[self.sample(workload='one',free=77)])
            b=dict(id='b',samples=[self.sample(free=42,**fields)])
            r=memory.inspect(dict(schema='memory-phases/1',runs=[a,b]))
            self.assertNotIn('min_free_delta_bytes',r['runs'][1]['cells'][0])


def operator():
    inp='b'*64
    def run(k,v):
        return dict(samples=[v,v,v],checks=dict(correctness=True,success=True),
            config=dict(scope='kernel',runtime='build',device='cpu',precision='fp32',
                        warmup=10,implementation=k,timing='event',workload='small',checksum=inp))
    ref=dict(shape=[2],values=[4,6],dtype='float32')
    return dict(schema='operator-evidence/1',tensor=dict(expected=ref,actual=copy.deepcopy(ref)),
        tolerance=dict(atol=0,rtol=0),trace=dict(calls=2,sample_sha256=inp,error_bound=1e-6,
            max_errors=dict(baseline=1e-7,candidate=0),baseline=dict(expected=['a','b'],observed=['a','b','a','b']),
            candidate=dict(expected=['c'],observed=['c','c'])),
        comparison=dict(factor='implementation',unit='ms',metric='time',direction='lower',
                        baseline=run('one',6),candidate=run('two',4)))


class OperatorTests(TestCase):
    def test_reuse_timing_and_numerics(self):
        d=operator()
        a=ops.verify(d)
        self.assertEqual(a['status'],'checked')
        self.assertEqual(a['kernel']['ratio'],1.5)
        self.assertEqual(a['end_to_end'],'unmeasured')
        self.assertEqual(a['dispatch']['baseline']['per_call'],2)

    def test_wrong_dispatch_or_fallback_blocks_timing(self):
        for seq in ([],['c'],['c','fallback']):
            d=operator()
            d['trace']['candidate']['observed']=seq
            r=ops.verify(d)
            self.assertIn('candidate_dispatch',r['blockers'])
            self.assertNotIn('kernel',r)

    def test_wrong_inputs_or_multiple_factors(self):
        for key in ('runtime','checksum','device','precision'):
            d=operator()
            d['comparison']['candidate']['config'][key]='changed'
            self.assertNotIn('kernel',ops.verify(d))

    def test_small_reference_and_full_error_guard(self):
        d=operator()
        d['tensor']['actual']['values'][1]=0
        d['trace']['max_errors']['candidate']=0.1
        r=ops.verify(d)
        self.assertEqual(r['reference']['first_failure'],[1])
        self.assertIn('candidate_error_bound',r['blockers'])
        self.assertNotIn('kernel',r)

    def test_end_to_end_regression_remains_visible(self):
        d=operator()
        e=d['end_to_end']=copy.deepcopy(d['comparison'])
        for key in ('baseline','candidate'):e[key]['config']['scope']='end_to_end'
        e['candidate']['samples']=[7,8,9]
        r=ops.verify(d)
        self.assertIn('end_to_end_regression',r['blockers'])
        self.assertLess(r['end_to_end']['ratio'],1)
        self.assertEqual(r['status'],'blocked')


def suite():
    return dict(schema='smoke-suite/1',ready=True,alive=True,cases=[dict(id='a',
        expect=dict(equals='one',finish='length'),observed=dict(http=200,content='one',finish='length'))])


class ServiceTests(TestCase):
    def test_http_success_does_not_mask_bad_answer(self):
        d=suite()
        d['cases'][0]['observed']['content']='!'*24
        with mock.patch.object(smoke,'request',side_effect=AssertionError):
            r=smoke.run(d)
        self.assertEqual(r['status'],'failed')
        self.assertIn('semantic_mismatch',r['checks'][0]['failed'])
        self.assertIn('review_repetition',r['checks'][0]['review'])

    def test_legitimate_repeats_and_expected_termination(self):
        d=suite()
        c=d['cases'][0]
        c['observed']['content']=c['expect']['equals']='z'*24
        self.assertEqual(smoke.run(d)['status'],'passed')
        c['expect']={}
        self.assertEqual(smoke.run(d)['status'],'review')

    def test_unavailable_field_or_lost_service(self):
        d=suite()
        d['cases'][0]['logprobs']=True
        self.assertEqual(smoke.run(d)['status'],'review')
        d['cases'][0]['observed']['logprobs_ok']=False
        self.assertEqual(smoke.run(d)['status'],'failed')
        d=suite()
        d['alive']=False
        self.assertEqual(smoke.run(d)['status'],'failed')

    def test_malformed_or_remote_media_not_accepted(self):
        d=suite()
        d['cases']*=2
        with self.assertRaises(ValueError):smoke.run(d)
        d=dict(schema='smoke-suite/1',cases=[dict(id='a',prompt='x',max_tokens=1,
                  image_data='https://invalid.example',expect={})])
        with self.assertRaises(ValueError):smoke.run(d,'http://localhost','demo')

    def test_actual_http_and_sanitized_results(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def send(self,status,d):
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(d).encode())
            def do_GET(self):
                self.send(200,dict(data=[dict(id='fixture')]))
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers['content-length'])))
                if req.get('logprobs'):
                    self.send(500,dict(error='private message'))
                else:
                    self.send(200,dict(choices=[dict(message=dict(content='private answer'),finish_reason='stop')]))
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        runner=threading.Thread(target=server.serve_forever,daemon=True)
        runner.start()
        try:
            suite=dict(schema='smoke-suite/1',cases=[
                dict(id='plain',prompt='private input',max_tokens=3,expect=dict(equals='private answer')),
                dict(id='optional',prompt='private input',max_tokens=3,expect={},logprobs=True)])
            r=smoke.run(suite,'http://127.0.0.1:'+str(server.server_port),'fixture',jobs=2)
            self.assertEqual(r['checks'][0]['status'],'passed')
            self.assertEqual(r['checks'][1]['http'],500)
            self.assertTrue(r['ready'] and r['alive'])
            self.assertNotIn('private',json.dumps(r))
        finally:
            server.shutdown()
            server.server_close()
            runner.join(3)
