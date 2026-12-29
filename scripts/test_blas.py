"""Exercise the parsers, command construction and report lifecycle without any device."""
import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"plugins/dcu-blas-kit/tools"))
import bench
import blas_common as common

TABLE5 = "HCU Temp AvgPwr VRAM% HCU%\n0 40C 10W 0% 0.0%\n1 39C 20W 0% 0.0%\n6 42C 40W 91% 0.0%"
TABLE7 = "HCU Temp AvgPwr Perf PwrCap VRAM% HCU%\n0 38C 10W manual 800W 0% 0.0%\n7 43C 30W manual 800W 39% 100.0%"
TYPES = " --a_type f16 --b_type f16 --c_type f16 --d_type f16 --compute_type f32"
ROC = "13 ./rocblas-bench -f gemm_ex --transposeA N --transposeB N -m 2 -n 3 -k 4" + TYPES
LT = "hipblaslt-bench --transA N --transB N -m 2 -n 3 -k 4 --bias_vector --batch_count 2" + TYPES
LOG = "[0]:transA,transB,m,n,k,hipblaslt-Gflops,us\n   N,N,2,3,4,10,20\n --kernel name: Example"


class BlasTests(unittest.TestCase):
    def test_legacy_tables_and_reordered_columns(self):
        self.assertEqual(common.idle_devices(TABLE5),[0,1])
        self.assertEqual(common.idle_devices(TABLE7),[0])
        self.assertEqual(common.idle_devices("HCU% | VRAM% | ID\n0% | 0.00% | 8"),[8])
        self.assertEqual(common.idle_devices("HCU VRAM% HCU%\n7 0% 0.5%"),[])

    def test_faulty_table(self):
        for data in ("", "HCU VRAM%\n0 0%", "HCU VRAM% HCU%\n0 0.0% -",
                     TABLE5+"\n1 0 0 0% 0%", TABLE7+"\n2 0 0", TABLE5+"\n"+TABLE7):
            with self.subTest(table=data), self.assertRaises(ValueError):
                common.idle_devices(data)

    def test_selection(self):
        for policy,want in [("all",[3,5,6]),("first",[3])]:
            self.assertEqual(common.select_devices([3,5,6],policy),want)
        self.assertEqual(common.select_devices([3,5,6],"contiguous",2),[5,6])
        self.assertEqual(common.select_devices([3,5,6],"contiguous",3),[])

    def test_argument_semantics(self):
        roc,=common.parse_cases(ROC,"rocblas")
        lt,=common.parse_cases(LT,"hipblaslt")
        self.assertEqual(roc.args[0:2],("-f","gemm_ex"))
        self.assertEqual(lt.values["batch_count"],"2")
        self.assertEqual(lt.values["bias_vector"],"1")
        for key in ("m","n","k","transA","transB",*common.TYPES):
            self.assertEqual(roc.values[key],lt.values[key])
        cases=common.parse_cases(ROC+"\n"+ROC,"rocblas")
        self.assertEqual([c.number for c in cases],[1,2])
        self.assertEqual([phase for c,phase in bench.phases(cases)],
                         ["baseline"]*2+["optimized"]*2+["baseline_kernel"]*2+["optimized_kernel"]*2)
        for value in ("other-bin -m 1",ROC+" ; something",ROC+" -n 5",ROC.replace("transposeA","transA")):
            with self.assertRaises(ValueError):
                common.parse_cases(value,"rocblas")
        self.assertEqual(common.parse_cases("# log\n\n"+LT,"hipblaslt")[0].number,3)
        for name in ("scaleA","activation_type"):
            with self.assertRaises(ValueError):
                common.parse_cases(LT+" --"+name,"hipblaslt")
        with self.assertRaises(ValueError):
            common.parse_cases(ROC.replace("gemm_ex","axpy"),"rocblas")

    def test_backend_and_optional_columns_are_checked(self):
        with self.assertRaises(ValueError):
            common.measurement(LOG,engine="rocblas")
        for key, value in (("scaleA","1"),("scaleB","2"),("bias_vector","1"),("activation_type","relu")):
            text=LOG.replace("k,hip",f"k,{key},hip").replace("4,10,20","4,0,10,20")
            with self.assertRaises(ValueError):
                common.measurement(text,{key:value})

    def test_units_and_shape(self):
        self.assertEqual(common.measurement(LOG),dict(gflops=10,us=20))
        self.assertEqual(common.kernel(LOG),"Example")
        self.assertEqual(common.kernel("Solution::ExactName"),"ExactName")
        for text in (LOG.replace("us\n","ms\n"),LOG.replace("10,20","10,0"),
                     LOG.replace("10,20","NaN,20"),LOG.replace('10,20','10,'),LOG+"\n"+LOG):
            with self.assertRaises(ValueError):
                common.measurement(text)
        a=common.measurement(LOG,include_case=True)
        with self.assertRaises(ValueError):
            common.compare(a,common.measurement(LOG.replace("2,3,4","2,8,4"),include_case=True))
        with self.assertRaises(ValueError):
            common.measurement(LOG,{"m":"1"})

    def test_metric_directions(self):
        self.assertEqual(common.compare({"gflops":10,"us":30},{"gflops":15,"us":15}),
                         dict(gflops_pct=150,us_pct=200))
        for k in ("gflops","us"):
            for bad in (0,False,"N/A",float("inf"),-1):
                data={"gflops":1,"us":1}
                with self.assertRaises(ValueError):
                    common.compare(data,{**data,k:bad})

    def test_isolation(self):
        opt=argparse.Namespace(binary=None,optimized="/optimized",timeout=17,container="worker")
        a,=common.parse_cases(ROC,"rocblas")
        b,=common.parse_cases(LT,"hipblaslt")
        for optimized in (False,True):
            for diagnosis in (False,True):
                args,env=bench.command(a,opt,[3,4],optimized,diagnosis)
                self.assertIsNone(env)
                self.assertEqual("TENSILE_DB=0x8000" in args,diagnosis)
                self.assertEqual("ROCBLAS_TENSILE_LIBPATH=/optimized" in args,optimized)
                self.assertIn("HIP_VISIBLE_DEVICES=3,4",args)
        args,env=bench.command(b,opt,[3],True)
        self.assertEqual(env["HIP_VISIBLE_DEVICES"],"3")
        self.assertTrue(env["LD_LIBRARY_PATH"].startswith("/optimized"))
        self.assertEqual(args.count("--print_kernel_info"),1)

    def test_execute_is_opt_in(self):
        with patch("subprocess.run") as run,patch("subprocess.check_output") as probe:
            with self.assertRaises(ValueError):
                bench.benchmark(argparse.Namespace(execute=False))
            run.assert_not_called()
            probe.assert_not_called()

    def test_offline_run_and_failed_invocation(self):
        for kind in ("rocblas","hipblaslt"):
            with self.subTest(engine=kind), tempfile.TemporaryDirectory() as tmp:
                base=Path(tmp)
                source=base/"input"
                source.write_text(LT)
                opt=argparse.Namespace(binary=None,timeout=30,optimized="/opt/variant",engine=kind,execute=True,
                                       container="tester" if kind=="rocblas" else None,cards="0,1",
                                       input="/data" if kind=="rocblas" else str(source),out=base/"test")
                log=(LOG.replace("hipblaslt-","rocblas-") if kind=="rocblas" else
                     LOG.replace("k,hip","k,batch_count,bias_vector,hip").replace("4,10,20","4,2,1,10,20"))
                with patch("subprocess.check_output",side_effect=lambda cmd,**kw: ROC.encode() if "cat" in cmd else TABLE5), \
                     patch("subprocess.run",return_value=subprocess.CompletedProcess([],0,log.encode())), \
                     patch("time.sleep"):
                    status,rc=bench.benchmark(opt)
                    self.assertEqual((rc,status["usable"],status["issues"]),(0,1,0))
                    with (opt.out/"results.csv").open() as stream:
                        self.assertEqual(list(csv.DictReader(stream))[0]["us_pct"],"100.00%")
                    self.assertEqual(json.loads((opt.out/"findings.json").read_text())["findings"],[])
                opt.out=base/"failed"
                with patch("subprocess.check_output",side_effect=lambda cmd,**kw: ROC.encode() if "cat" in cmd else TABLE5), \
                     patch("subprocess.run",return_value=subprocess.CompletedProcess([],1,LOG.encode())), \
                     patch("time.sleep"),patch("sys.stderr"):
                    status,rc=bench.benchmark(opt)
                    self.assertEqual((rc,status["usable"]),(1,0))
                    self.assertNotIn("mean_us_ratio",status)


if __name__=="__main__":
    unittest.main()
