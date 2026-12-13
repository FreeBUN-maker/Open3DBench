import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from legacy import assess_official, save, select_beam, state_key, samples, identity, ROOT, settings
from runtime import alive, execute, process_identity
from proposals import LayerModel, criticality, partition_key, queue_candidates, site_refinements
from monitor import session_activity, health, resume_session, tick
from engine import Engine


def metric(tns=-100,wns=-2,drc=20,wl=1000):
    return dict(tns_ns=tns,wns_ns=wns,drc=drc,drt_wirelength_um=wl)


def state(sid,nets,m):
    return dict(id=sid,operations=[dict(net=n,sites=[[0,0],[10,10]],sink_pins=[['i','A']]) for n in nets],
                official_runs=[dict(metrics=m)],status='evaluated')


def proposal(n,i=0,part=None):
    p=dict(operation='insert',net=n,sites=[[i,0],[i+1,1]],sink_pins=[['i','A']],utility=-i-1,
           criticality=10-i,geometry_priority=20-i,id=n+str(i),partition=part or n)
    return p


class SearchTests(unittest.TestCase):
    def test_historical012_baseline_not_parent_guard(self):
        b=metric(-8828.74,-4.00944,4257,1378685.12)
        parent=metric(-8580.84,-3.60134,4105,1377590.42)
        trial=metric(-8527.27,-3.39729,4175,1376744.82)
        self.assertTrue(assess_official([b],[trial])['accepted'])
        self.assertIn('official_drc_guard',assess_official([parent],[trial])['reasons'])
        self.assertFalse(assess_official([b],[dict(trial,drc=4258)])['accepted'])

    def test_worst_candidate_against_best_baseline_and_noise(self):
        b=[metric(-100,-2,20,1000),metric(-99,-1.9,19,999)]
        self.assertFalse(assess_official(b,[metric(-98.5,-1.8,18,998)])['accepted'])
        self.assertFalse(assess_official(b,[metric(-95,-1.95,18,998)])['accepted'])
        self.assertTrue(assess_official(b,[metric(-95,-1.8,18,998)])['accepted'])

    def test_beam_retains_parent_regression_and_diverse_nets(self):
        base=state('base',[],metric());best=state('best',['a'],metric(-80))
        duplicate=state('duplicate',['a'],metric(-81));other=state('other',['b'],metric(-82))
        regress=state('regress',['a','c'],metric(-90))
        chosen=select_beam([base,best,duplicate,other,regress],base,3)
        self.assertEqual([s['id'] for s in chosen],['best','other','regress'])

    def test_ordered_state_identity(self):
        a,b=proposal('a'),proposal('b')
        self.assertNotEqual(state_key([a,b]),state_key([b,a]))
        self.assertNotEqual(state_key([a]),state_key([dict(a,sites=[[99,0],[1,1]])]))

    def test_queue_has_six_distinct_initial_nets_negative_predictions(self):
        ps=[proposal(str(n),i) for n in range(32) for i in range(3)]
        batch=queue_candidates(ps,set(),{}, {},6)
        self.assertEqual(len(batch),6);self.assertEqual(len({p['net'] for p in batch}),6)
        self.assertEqual([p['queue_source'] for p in batch],['timing']*3+['geometry']*2+['explore'])
        self.assertTrue(all(p['utility']<0 for p in batch))

    def test_queue_prioritizes_new_net_and_partition(self):
        from collections import Counter
        ps=[proposal('a',0,'x'),proposal('a',1,'y'),proposal('b',2)]
        q=queue_candidates(ps,set(),Counter(a=5),Counter(x=3),2)
        self.assertEqual(q[0]['net'],'b');self.assertEqual(q[1]['partition'],'y')

    def test_site_search_one_new_hbt_at_a_time(self):
        p=proposal('x');original=copy.deepcopy(p);moves=list(site_refinements([p],10))
        self.assertEqual(len(moves),8);self.assertEqual(p,original)
        for m in moves:
            self.assertEqual(m['replace_net'],'x')
            self.assertEqual(sum(x!=y for x,y in zip(p['sites'],m['sites'])),1)

    def test_criticality_counts_endpoint_once_across_paths(self):
        from types import SimpleNamespace
        t=SimpleNamespace(endpoints={'e':-2},paths={i:dict(endpoint='e',branches=[('n','d','s',.1)]) for i in range(3)})
        n,s=criticality(t);self.assertAlmostEqual(n['n'],2.2);self.assertAlmostEqual(s['n','s'],2.2)

    def test_layer_distribution_uses_actual_11_12_and_fallback(self):
        from types import SimpleNamespace
        p=SimpleNamespace(layers={'metal11':dict(level=11,r=1,c=2),'metal12':dict(level=12,r=3,c=4)},
                d=SimpleNamespace(dbu=1),segments={'n':[((0,0,'metal11'),(10,0,'metal11'))]*12+
                  [((0,0,'metal12'),(0,10,'metal12'))]*12})
        model=LayerModel(p)
        self.assertEqual(model.rc(1,'H',1000),(1,2));self.assertEqual(model.rc(1,'V',1000),(3,4))

    def test_completed_search_does_not_redo_tasks(self):
        e=Engine.__new__(Engine);e.record=dict(status='completed',winner='x')
        self.assertIs(e.run(),e.record)

    def test_official_runs_even_when_grt_guard_rejects(self):
        base=state('b',[],metric());child=state('c',['a'],metric(-80));child['official_runs']=[]
        base['grt_metrics']={};child.update(grt_metrics={'tns_ns':-200},parent='b')
        e=Engine.__new__(Engine);e.cfg={'base':{},'boundary_ns':1};e.record={'states':{'b':base,'c':child}};e.baseline=base
        e.checkpoint=lambda:None;e.noise=lambda:0
        def evaluate(s,force=False):s['official_runs'].append({'metrics':metric(-80)})
        e.evaluate=evaluate
        with patch('engine.assess',return_value={'accepted':False}):e.finish_batch(dict(states=['c']))
        self.assertTrue(child['baseline_assessment']['accepted']);self.assertFalse(child['grt_assessment']['accepted'])


class MonitorTests(unittest.TestCase):
    def test_pid_identity_reuse(self):
        current=process_identity(os.getpid());self.assertTrue(alive(current));self.assertFalse(alive(dict(current,start_ticks=current['start_ticks']+1)))

    def test_session_busy_turn_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp);(home/'sessions').mkdir();path=home/'sessions/rollout-thread.jsonl'
            def event(k):return json.dumps(dict(type='event_msg',timestamp='now',payload=dict(type=k,turn_id='a')))+'\n'
            path.write_text(event('task_started'));self.assertTrue(session_activity('thread',home)['busy'])
            with path.open('a') as f:f.write(event('task_complete'))
            self.assertFalse(session_activity('thread',home)['busy'])
            self.assertTrue(session_activity('missing',home)['busy'])

    def test_owned_process_execution_failure_and_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);execute([sys.executable,'-c','print(1)'],p/'log',p/'job.json',10)
            self.assertEqual(json.loads((p/'job.json').read_text())['status'],'completed')
            with self.assertRaises(RuntimeError):execute([sys.executable,'-c','raise SystemExit(7)'],p/'log',p/'job.json',10)
            self.assertEqual(json.loads((p/'job.json').read_text())['status'],'failed')

    def test_cpu_active_quiet_log_is_not_stall_and_disk_wait(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);now=time.time();ident=process_identity(os.getpid())
            save(p/'study.json',dict(status='running',stage='x'));save(p/'heartbeat.json',dict(ident,heartbeat_unix=now))
            (p/'log').write_text('')
            save(p/'jobs/a.json',dict(ident,log=str(p/'log'),heartbeat_unix=now,status='running',started_unix=now-500,timeout_seconds=1000))
            result=health(p,now,disk_free=100*1024**3);self.assertFalse(result['problems'])
            result=health(p,now,disk_free=1);self.assertIn('disk_low',result['problems'])

    def test_process_exit_and_stale_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);now=time.time();save(p/'study.json',dict(status='running',stage='x'))
            save(p/'heartbeat.json',dict(pid=-1,start_ticks=1,heartbeat_unix=now))
            self.assertIn('worker_exited',health(p,now,100*1024**3)['problems'])
            save(p/'heartbeat.json',dict(process_identity(os.getpid()),heartbeat_unix=now-500))
            self.assertIn('worker_heartbeat_stale',health(p,now,100*1024**3)['problems'])

    def test_busy_session_does_not_spawn_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);save(p/'study.json',dict(session_id='x',label='x'))
            with patch('monitor.session_activity',return_value={'busy':True}),patch('monitor.subprocess.Popen') as process:
                self.assertEqual(resume_session(p,'test','status')['status'],'session_busy');process.assert_not_called()

    def test_resume_process_confirms_session_and_exits_with_explicit_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);save(p/'study.json',dict(session_id='target',label='x',root=tmp))
            cli=p/'codex'
            cli.write_text('#!'+sys.executable+'\n'+'''import json,sys
from pathlib import Path
args=sys.argv[1:]
assert args[:6]==['-c','approval_policy="never"','exec','--sandbox','danger-full-access','resume']
assert sys.stdin.read()=='check once and exit'
Path(args[args.index('--output-last-message')+1]).write_text('diagnosis complete')
print(json.dumps({'type':'thread.started','thread_id':args[-2]}))
''')
            cli.chmod(0o755)
            with patch('monitor.session_activity',return_value={'busy':False}),patch('monitor.shutil.which',return_value=str(cli)):
                result=resume_session(p,'check once and exit','status')
            self.assertEqual(result['status'],'completed');self.assertFalse(alive(result))
            self.assertEqual(result['response'],'diagnosis complete')

    def test_writer_conflict_queues_once_and_requires_agent_ack(self):
        from monitor import queued_resume
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);save(p/'study.json',dict(session_id='target',label='run',root=tmp))
            cli=p/'codex'
            cli.write_text('#!'+sys.executable+'\n'+'''import sys
if sys.argv[1]=='queue':
 print('Queued message test for thread target.')
else:
 print('thread target already has an active writer',flush=True)
 raise SystemExit(1)
''')
            cli.chmod(0o755)
            with patch('monitor.session_activity',return_value={'busy':False}),patch('monitor.shutil.which',return_value=str(cli)):
                result=resume_session(p,'check once','preflight')
                self.assertEqual(result['status'],'queued')
                with patch('monitor.subprocess.Popen') as process:
                    self.assertEqual(resume_session(p,'check again','preflight')['nonce'],result['nonce'])
                    process.assert_not_called()
            self.assertIsNotNone(queued_resume(p))
            self.assertFalse((p/'preflight.json').exists())
            save(result['ack_path'],dict(session_id='target',nonce=result['nonce'],response='MLS_V3_PREFLIGHT_OK run'))
            self.assertIsNone(queued_resume(p))
            self.assertTrue(json.loads((p/'preflight.json').read_text())['passed'])
            self.assertEqual(json.loads((p/'resume_active.json').read_text())['status'],'completed')

    def test_queue_ack_for_wrong_session_does_not_confirm_delivery(self):
        from monitor import queued_resume
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);save(p/'resume_queued.json',dict(status='queued',session_id='target',nonce='one',ack_path=str(p/'ack.json')))
            save(p/'ack.json',dict(session_id='other',nonce='one',response='ok'))
            self.assertEqual(queued_resume(p)['status'],'queued')
            save(p/'ack.json',dict(session_id='target',nonce='wrong',response='ok'))
            self.assertEqual(queued_resume(p)['status'],'queued')

    def test_prepared_study_launches_when_session_preflight_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);save(p/'study.json',dict(status='prepared'))
            save(p/'preflight.json',dict(passed=False))
            with patch('study.launch',return_value={'status':'launched','pid':123}) as launch,patch('monitor.preflight') as preflight:
                self.assertEqual(tick(p)['status'],'worker_launched')
            launch.assert_called_once_with(p);preflight.assert_not_called()

    def test_failed_session_check_leaves_healthy_worker_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);save(p/'study.json',dict(status='running'))
            h=dict(problems=[],worker_alive=True,stage='bp_fe/coverage')
            with patch('monitor.health',return_value=h),patch('monitor.preflight',return_value=False),patch('study.launch') as launch:
                self.assertEqual(tick(p)['status'],'preflight_pending')
            launch.assert_not_called()

    def test_session_rebinding_preserves_failed_preflight_and_targets_new_session(self):
        from monitor import bind_session
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);save(p/'study.json',dict(session_id='old',status='prepared'))
            save(p/'preflight.json',dict(passed=False,error='old sandbox failed'))
            with patch('monitor.session_activity',return_value={'known':True}):bind_session(p,'current')
            self.assertEqual(json.loads((p/'study.json').read_text())['session_id'],'current')
            self.assertEqual(len(list((p/'session-resumes').glob('preflight-before-rebind-*.json'))),1)
            self.assertFalse(json.loads((p/'preflight.json').read_text())['passed'])

    def test_duplicate_monitor_lock(self):
        from runtime import locked
        with tempfile.TemporaryDirectory() as tmp:
            with locked(Path(tmp)/'monitor.lock'):
                self.assertEqual(tick(tmp)['status'],'monitor_already_running')

    def test_terminate_only_owned_container(self):
        from runtime import terminate
        with patch('runtime.subprocess.run') as run:
            terminate(dict(pid=-1,container='not-owned'));run.assert_not_called()
            terminate(dict(pid=-1,container='mlsv3-owned'));self.assertEqual(run.call_args.args[0],['docker','rm','-f','mlsv3-owned'])



class RecoveryTests(unittest.TestCase):
    def test_source_epoch_retries_same_candidates_and_preserves_old_logs(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);work=root/'warm';base=state(state_key([]),[],metric())
            base['official_runs']=[];base['grt_runtime_seconds']=1
            child=state('child',['net'],metric());child['id']=state_key(child['operations'])
            child.update(status='failed',error='GRT failed after three attempts',official_runs=[],
                         grt_attempts=[dict(status='failed',error='build metadata mismatch') for _ in range(3)])
            config=dict(base={});ids=[child['id']]
            save(work/'search.json',dict(config=config,budget=40,baseline=base['id'],
                 states={base['id']:base,child['id']:child},batches=[dict(status='pending',states=ids)],
                 new_candidates=ids,code_epochs=[dict(id='before-repair')],status='running'))
            old=work/'states'/child['id']/'grt-0.log';old.parent.mkdir(parents=True)
            old.write_text('original deterministic build mismatch')
            with patch('engine.Oracle',return_value=SimpleNamespace(environment={})),patch('engine.validate_result'):
                engine=Engine(root,work,'case','warm',config,40,dict(source_id='after-repair',image_id='fixed'),base)
            candidate=engine.record['states'][child['id']]
            self.assertEqual(engine.record['new_candidates'],ids)
            self.assertEqual(candidate['status'],'pending');self.assertNotIn('error',candidate)
            self.assertEqual(len(candidate['previous_grt_attempts']),3)
            def execute(command,log,*args):Path(log).write_text('successful retry');return 1
            with patch('engine.execute',side_effect=execute),patch('engine.write_operations'),patch('engine.snapshot',return_value={'tns_ns':-90}),patch('engine.submission_hashes',return_value={'odb':'hash'}):
                engine.grt(candidate)
            self.assertEqual(candidate['status'],'grt_completed')
            self.assertEqual(engine.record['new_candidates'],ids)
            self.assertEqual(old.read_text(),'original deterministic build mismatch')
            self.assertNotEqual(candidate['grt_attempts'][0]['log'],str(old))

    def test_worker_resume_preserves_completed_checkpoint_and_clears_active_error(self):
        from study import worker
        from legacy import sha256
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);work=root/'study';binary=root/'.contest/openroad-build/bin/openroad'
            binary.parent.mkdir(parents=True);binary.write_bytes(b'fixed binary')
            completed=work/'completed.json';save(completed,dict(status='completed'))
            before=completed.read_bytes();manifest=sha256(completed)
            config=dict(base={});provenance=dict(image_id='fixed',input_sha256={},public_openroad_sha256=sha256(binary))
            save(work/'frozen_config.json',dict(config=config,sha256=identity(config)))
            save(work/'study.json',dict(root=str(root),stage='bp_fe/cold',status='waiting_repair',error='old error',
                 provenance={'bp_fe':provenance},configs={'full':config},code_epochs=[dict(id='current')],
                 experiment_matrix=[dict(case='bp_fe',arm='cold',budget=12)],
                 stages={'bp_fe/cold':dict(status='completed',search=str(completed),search_sha256=manifest)}))
            with patch('study.environment',return_value=provenance),patch('study.sources',return_value={'id':'current'}),patch('study.diagnosis',return_value=dict(sources={},states=[])),patch('study.Engine') as engine,patch('reporting.report'):
                worker(work)
            engine.assert_not_called()
            self.assertEqual(completed.read_bytes(),before)
            result=json.loads((work/'study.json').read_text())
            self.assertEqual(result['status'],'completed');self.assertNotIn('error',result)
            self.assertEqual(result['stages']['bp_fe/cold']['search_sha256'],manifest)

    def test_validated_worker_launch_does_not_depend_on_model_preflight(self):
        from study import launch
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);save(p/'validation.json',dict(passed=True))
            save(p/'preflight.json',dict(passed=False))
            with patch('study.subprocess.Popen',return_value=SimpleNamespace(pid=-1)) as process:
                self.assertEqual(launch(p)['status'],'launched')
            process.assert_called_once()
            save(p/'validation.json',dict(passed=False))
            with self.assertRaises(RuntimeError):launch(p)

    def test_auth_or_resume_failure_retries_then_waits(self):
        from monitor import checked_resume
        with tempfile.TemporaryDirectory() as tmp:
            save(Path(tmp)/'study.json',dict(session_id='test'))
            with patch('monitor.resume_session',return_value={'status':'failed','error':'authentication unavailable'}) as resume, patch('monitor.session_activity',return_value={'busy':False}),patch('monitor.time.sleep'):
                result=checked_resume(tmp,'p','status')
            self.assertEqual(resume.call_count,3);self.assertEqual(result['status'],'failed')
            self.assertEqual(json.loads((Path(tmp)/'monitor_wait.json').read_text())['status'],'waiting_session_service')

    def test_timeout_detected_even_with_fresh_supervisor_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);now=time.time();ident=process_identity(os.getpid());(p/'log').write_text('')
            save(p/'study.json',dict(status='running',stage='x'));save(p/'heartbeat.json',dict(ident,heartbeat_unix=now))
            save(p/'jobs/a.json',dict(ident,log=str(p/'log'),heartbeat_unix=now,status='running',started_unix=now-500,timeout_seconds=100))
            self.assertIn('job_over_timeout:a.json',health(p,now,100*1024**3)['problems'])

    def test_stale_job_with_owned_container_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);now=time.time();ident=process_identity(os.getpid());(p/'log').write_text('')
            save(p/'study.json',dict(status='running',stage='x'));save(p/'heartbeat.json',dict(ident,heartbeat_unix=now))
            save(p/'jobs/a.json',dict(pid=-1,start_ticks=0,container='mlsv3-orphan',log=str(p/'log'),heartbeat_unix=now-2000,status='running',started_unix=now-2000,timeout_seconds=5000))
            from types import SimpleNamespace
            with patch('monitor.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout='true 1')):
                self.assertIn('job_exited:a.json',health(p,now,100*1024**3)['problems'])

    def test_partial_batch_reuses_finished_grt_and_official_results(self):
        base=state('b',[],metric());a=state('a',['a'],metric(-80));a.update(grt_metrics={'x':1},parent='b')
        b=state('c',['c'],metric(-90));b.update(grt_metrics={'x':1},parent='b',official_runs=[])
        base['grt_metrics']={}
        e=Engine.__new__(Engine);e.cfg={'base':{},'boundary_ns':1};e.record={'states':{'b':base,'a':a,'c':b}};e.baseline=base
        e.checkpoint=lambda:None;e.noise=lambda:0;e.grt=lambda s:self.fail('GRT was already completed')
        called=[]
        def evaluate(s,force=False):called.append(s['id']);s['official_runs'].append({'metrics':metric(-90)})
        e.evaluate=evaluate
        with patch('engine.assess',return_value={'accepted':False}):e.finish_batch(dict(states=['a','c']))
        self.assertEqual(called,['c'])

    def test_final_invalid_measurement_rolls_back_to_baseline(self):
        base=state('b',[],metric());win=state('w',['a'],metric(-80))
        e=Engine.__new__(Engine);e.baseline=base;e.budget=0;e.cfg={'final_repeats':2};e.noise=lambda:0
        e.record=dict(status='running',states={'b':base,'w':win},batches=[],new_candidates=[])
        e.checkpoint=lambda:None;e.publish=lambda s:None
        def bad(s,force=False):raise ValueError('illegal independent result')
        e.evaluate=bad;e.run();self.assertEqual(e.record['winner'],'b');self.assertTrue(win['final_rejected'])

class OracleTests(unittest.TestCase):
    def test_cache_rejects_changed_artifact_report_and_environment(self):
        from oracle import Oracle
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);submission=root/'submission';submission.mkdir()
            for n in ('5_1_grt.odb','route.guide'):(submission/n).write_text('fixed')
            provenance=dict(image_id='sha256:fixed',input_sha256={'input':'hash'},threads=32)
            def fake(command,log,job,timeout,env,container):
                p=Path(command[-1]);p.mkdir(parents=True)
                save(p/'metrics.json',dict(metric(),case='case',legal=True,legality_error_count=0,hbt_count=2,hbt_free_limit=10,hbt_excess_count=0,evaluator_runtime_seconds=1))
                save(p/'legality.json',dict(legal=True,errors=[]))
                (p/'route_connectivity.rpt').write_text('phase\tafter_extraction\nchecked_nets\t10\nfailed_nets\t0\n')
                return 1
            with patch('oracle.execute',side_effect=fake) as execute:
                oracle=Oracle(root,'case',provenance,root/'jobs',100)
                first=oracle.evaluate(submission,'test');self.assertTrue(oracle.evaluate(submission,'test')['cache_hit'])
                self.assertEqual(execute.call_count,1)
                oracle.evaluate(submission,'test',force=True);self.assertEqual(execute.call_count,2)
                (submission/'route.guide').write_text('changed')
                entry=oracle.evaluate(submission,'test');self.assertEqual(execute.call_count,3)
                (Path(entry['report'])/'route_connectivity.rpt').write_text('damaged')
                oracle.evaluate(submission,'test');self.assertEqual(execute.call_count,4)
                changed=Oracle(root,'case',dict(provenance,input_sha256={'input':'changed'}),root/'jobs',100)
                changed.evaluate(submission,'test');self.assertEqual(execute.call_count,5)
                self.assertNotEqual(first['cache_key'],entry['cache_key'])

if __name__=='__main__':unittest.main()
