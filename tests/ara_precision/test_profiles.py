"""Protocol and workload integrity checks; no timing claims without RTL."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
from run_cartpole_ara_rvv import read_profiles
from compare_ara_precision import compare
from run_closed_loop import sha, write_json


class ProfileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out=ROOT/'build/ara-precision-check';out.mkdir(parents=True,exist_ok=True)
        cls.exe=out/'bridge-check'
        subprocess.run(['g++','-std=c++20','-Wall','-Wextra','-Werror','-DRSHARC_CVA6_PROFILE_GROUP=1',
                        '-Itests/ara_precision/stubs','-Isrc/ara','-Isrc/cartpole','-Isrc/common',
                        'tests/ara_precision/bridge_check.cpp','-o',str(cls.exe)],cwd=ROOT,check=True)

    def test_roundtrip_min_and_detail(self):
        for number,mode in [(1,'min'),(2,'detail')]:
            r=subprocess.run([self.exe,str(number)],capture_output=True,text=True,check=True)
            p=read_profiles(r.stderr,mode)[0]
            self.assertEqual(p['cycles'],10000)
            self.assertEqual(len(p['regions']),0 if mode=='min' else 10)
            self.assertEqual(p['instret'],None if mode=='min' else 5000)
            with self.assertRaises(ValueError):read_profiles(r.stderr,'detail' if mode=='min' else 'min')
            if mode=='detail':
                q=copy.deepcopy(p);q['regions']['colblock_update']['calls']=2
                with self.assertRaises(ValueError):read_profiles('RSHARC_ARA_PROFILE_V1 '+json.dumps(q),'detail')
                q=copy.deepcopy(p);q['regions']['colblock_accum']['cycles']=1000
                with self.assertRaises(ValueError):read_profiles('RSHARC_ARA_PROFILE_V1 '+json.dumps(q),'detail')

    def test_bridge_rejects_mismatched_packet(self):
        for number in [1,2]:
            r=subprocess.run([self.exe,str(number),'corrupt'],capture_output=True,text=True,check=True)
            self.assertIn('MPC_CHANNEL_ERROR',r.stderr)
            self.assertNotIn('RSHARC_ARA_PROFILE_V1',r.stderr)

    def test_comparison_checks_workload_and_hashes(self):
        # Synthetic captures exercise the same file validation as real results.
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary)
            for number,mode in [(1,'min'),(2,'detail')]:
                folder=base/mode;folder.mkdir()
                r=subprocess.run([self.exe,str(number)],capture_output=True,text=True,check=True)
                profile=read_profiles(r.stderr,mode)[0]
                profiles=[];rows=[]
                for k in range(2):
                    p=copy.deepcopy(profile);p['k']=k
                    p['cycles']=10000 if mode=='min' else 12000
                    profiles.append(p)
                    rows.append(dict(k=k,t_start=k*0.1,t_end=(k+1)*0.1,
                        x_start=[0.0]*4,x_end=[0.0]*4,u_controller=[0.0],
                        u_applied_start=[0.0],w_start=[0.0],solver_status=3,
                        is_feasible=True,cost_available=True,cost=1.0,
                        heap_peak=0,heap_capacity=1024,cycles=p['cycles'],instret=p['instret'] or 0))
                (folder/'console.log').write_text(''.join('RSHARC_ARA_PROFILE_V1 '+json.dumps(p)+'\n' for p in profiles))
                write_json(folder/'counters.json',dict(schema=5,steps=profiles))
                write_json(folder/'capture.json',dict(schema=1,controller='cartpole',complete=True,steps=rows))
                (folder/'cartpole.elf').write_bytes(b'test fixture')
                (folder/'build-manifest.txt').write_text('test fixture\n')
                write_json(folder/'run.json',dict(status='PASS',profile=mode,steps=2,
                    variant='unroll',rvv=True,memory64=1,capture_sha256=sha(folder/'capture.json'),
                    layout=dict(elf_sha256=sha(folder/'cartpole.elf')),
                    build_manifest_sha256=sha(folder/'build-manifest.txt'),
                    runner_sha256='same',python_environment={},reference_sha256='same',
                    control_calendar='fixed',sample_period_s=0.1))
            report=compare(base/'min',base/'detail',625000000)
            self.assertAlmostEqual(report['perturbation_percent_total'],20.0)
            capture=base/'detail/capture.json'
            data=json.loads(capture.read_text());data['steps'][0]['cost']=2.0
            write_json(capture,data)
            with self.assertRaisesRegex(ValueError,'Capture hash mismatch'):
                compare(base/'min',base/'detail',625000000)
            run=base/'detail/run.json';data=json.loads(run.read_text())
            data['capture_sha256']=sha(capture);write_json(run,data)
            with self.assertRaisesRegex(ValueError,'Different mathematical workload'):
                compare(base/'min',base/'detail',625000000)


if __name__=='__main__':unittest.main()
