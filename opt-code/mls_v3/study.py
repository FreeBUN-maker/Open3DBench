#!/usr/bin/env python3
"""Durable MLS v3 experiment controller: launch / status / resume / report."""
import argparse
import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import traceback
import platform

from legacy import (ROOT, V2, assess_official, identity, samples, save, score,
                    settings, sha256, snapshot, state_key, submission_hashes,
                    validate_result)
from experiment import environment
from engine import Engine
from runtime import Heartbeat, alive, locked, process_identity

IMAGE='sha256:8a864301a76c7af524872704eec3e2b418d07149d59ce7400f9b56475676a28f'
INPUT='open3dbench_8cases_post_hbt_input_20260724'
CASES=('bp_fe','bp_be','swerv_wrapper','ariane133','ariane136','bp','bp_multi','bp_quad')


def read(path):
    return json.loads(Path(path).read_text())


def sources(root):
    directories=('mls_v1','mls_v2','mls_v3','baseline','scripts')
    hashes={str(p.relative_to(root)):sha256(p) for d in directories for p in sorted((root/'opt-code'/d).rglob('*'))
            if p.is_file() and '__pycache__' not in p.parts and p.suffix in ('.py','.sh','.tcl','.cpp','.h','.json')}
    return dict(id=identity(hashes),hashes=hashes,
                git_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip())


def create(root,work,session):
    if (work/'study.json').exists():return read(work/'study.json')
    os.environ.update(OPEN3DBENCH_CONTEST_IMAGE=IMAGE,OPEN3DBENCH_INPUT_NAME=INPUT,ALLOW_UNVERIFIED_IMAGE='1')
    provenance={c:environment(root,c,8) for c in CASES}
    for c,p in provenance.items():
        if p['image_id']!=IMAGE:raise ValueError('Frozen image differs')
        p.update(public_openroad_sha256=sha256(root/'.contest/openroad-build/bin/openroad'))
    scales={}
    for c in CASES:
        path=root/'input'/INPUT/'cases'/c/'grt_input/4_1_cts.def'
        with path.open() as src:
            for line in src:
                m=re.match(r'COMPONENTS\s+(\d+)',line)
                if m:scales[c]=int(m[1]);break
        scales.setdefault(c,path.stat().st_size)
    order=sorted((c for c in CASES if c!='bp_fe'),key=lambda c:(scales[c],c))
    config=settings()
    record=dict(schema_version=1,label=work.name,root=str(root),work=str(work),session_id=session,
                codex_home=os.environ.get('CODEX_HOME',str(Path.home()/'.codex')),
                status='prepared',created_unix=time.time(),stage='preflight',provenance=provenance,
                configs=dict(coverage=settings('coverage'),full=config),code_epochs=[dict(sources(root),time=time.time())],
                baseline_scale=scales,case_order=['bp_fe']+order,stages={},failures=[],
                dependencies=dict(python=sys.version,python_executable=sys.executable,host=platform.node(),
                     codex_version=subprocess.check_output([str(Path.home()/'.local/bin/codex'),'--version'],text=True).strip()),
                experiment_matrix=[dict(case='bp_fe',arm='coverage',budget=12),
                     dict(case='bp_fe',arm='cold',budget=12),dict(case='bp_fe',arm='warm',budget=40)] +
                     [dict(case=c,arm='transfer',budget=12) for c in order])
    save(work/'study.json',record)
    save(work/'frozen_config.json',dict(config=config,sha256=identity(config),frozen_before_transfer=True))
    return record


def import_state(root,trial,provenance,origin,official=None,corrected=None):
    """Generic historical import, with evaluator/input/artifact verification."""
    output=Path(trial['output'])
    runs=copy.deepcopy(official if official is not None else trial.get('official_runs',[]))
    artifacts=submission_hashes(output)
    if trial.get('artifacts') and artifacts!=trial['artifacts']:
        raise ValueError('Historical submission hash differs: '+origin)
    env=dict(image_id=provenance['image_id'],case='bp_fe',input_sha256=provenance['input_sha256'],threads=32,protocol='contest-evaluate-v1')
    for run in runs:validate_result(run,env,artifacts)
    operations=copy.deepcopy(trial['operations'])
    if len(operations)>4 or any(p['operation']!='insert' for p in operations):
        raise ValueError('Unsupported historical operation set')
    return dict(id=state_key(operations),operations=operations,output=str(output),artifacts=artifacts,
                grt_metrics=corrected or snapshot(output,settings()['base']),
                grt_runtime_seconds=trial.get('runtime_seconds',1800),official_runs=runs,
                label=trial.get('label','v3-history'),status='evaluated',kind='history',
                origin=origin,import_sha256=identity(dict(operations=operations,artifacts=artifacts,environment=env)))


def diagnosis(root,work,record):
    path=work/'history.json'
    if path.exists():return read(path)
    current_path=root/'output/bp_fe/mls_v2_official_20261202/mls_plan.json'
    old_path=root/'output/bp_fe/mls_v2_20260914/mls_plan.json'
    audit_path=root/'.contest/mls_v2/experiments/mls_v2_audit32_20261202/experiment.json'
    current,old,audit=map(read,(current_path,old_path,audit_path))
    p=record['provenance']['bp_fe']
    states=[import_state(root,current['trials'][i],p,f'v2-search-{i:03d}') for i in (4,12)]
    archived=old['trials'][1]
    corrected=dict(archived['metrics'],**audit['replay']['1']['metrics'],timing_model='GRT_SPEF_flat_passive_HBT_3ohm_0.6ff_v3',
                   annotation=audit['replay']['1']['annotation'])
    states.append(import_state(root,archived,p,'v2-archive-001',audit['official']['1'],corrected))
    baseline=import_state(root,current['trials'][0],p,'v2-baseline')
    controls=dict(baseline=samples(baseline),v2=samples(states[0]),
                  v1_smoke=[r['metrics'] for r in audit['official'].get('v1_smoke',[])])
    trial012=states[1]
    history=dict(status='diagnosed',sources={str(p):sha256(p) for p in (current_path,old_path,audit_path)},
        states=states,controls=controls,findings=dict(eligible=3530,old_truncated=24,old_productive=2,
            old_distance_rejected=22,old_endpoint_coverage=0.1873,
            trial012_baseline=assess_official(samples(baseline),samples(trial012)),
            trial012_parent=assess_official(samples(states[0]),samples(trial012))),
        new_policy='official TNS first; WNS/DRC/length protected against original baseline')
    save(path,history)
    return history


def compact_owned(root,work):
    """Discard only reproducible files belonging to jobs listed in this run."""
    removed=0
    for job_path in (work/'jobs').glob('*.json'):
        job=read(job_path)
        if job.get('status')!='completed':continue
        container=job.get('container','')
        if container.startswith('mlsv3-grt-'):
            command=job.get('command',[])
            if len(command)>2 and Path(command[1]).name=='run_pass.sh':
                label=command[2]
                for path in (root/'.contest/flow-work/results').glob('*/*/'+label):
                    output=root/'output'/path.parent.name/label
                    if (output/'mls_timing.tsv').exists() and (output/'5_1_grt.odb').exists():
                        if (path/'4_cts.sdc').exists():shutil.copy2(path/'4_cts.sdc',output/'4_cts.sdc')
                        removed+=sum(p.stat().st_size for p in path.rglob('*') if p.is_file())
                        shutil.rmtree(path)
            continue
        if not container.startswith('mlsv3-eval-'):continue
        private=root/'.contest/official-private'/container
        # Keep final extracted timing inputs and all text diagnostics/reports.
        for p in private.glob('evaluator-work/*/results/*/*/*/*'):
            if p.is_file() and p.suffix in ('.odb','.spef','.def','.v','.guide') and p.name not in ('6_final.odb','6_final.spef'):
                removed+=p.stat().st_size;p.unlink()
        for directory in private.glob('evaluator-submissions/*'):
            if directory.is_dir():
                removed+=sum(p.stat().st_size for p in directory.rglob('*') if p.is_file())
                shutil.rmtree(directory)
    return removed


def space(root,work,minimum=30):
    if shutil.disk_usage(root).free<minimum*1024**3:
        compact_owned(root,work)
    if shutil.disk_usage(root).free<minimum*1024**3:
        raise OSError('resource_wait: less than 30 GiB free after owned intermediate cleanup')


def worker(work):
    work=Path(work).resolve();record=read(work/'study.json');root=Path(record['root'])
    with locked(work/'worker.lock'),Heartbeat(work/'heartbeat.json',run=work.name,stage=record['stage']) as heartbeat:
        try:
            os.environ.update(OPEN3DBENCH_CONTEST_IMAGE=IMAGE,OPEN3DBENCH_INPUT_NAME=INPUT,ALLOW_UNVERIFIED_IMAGE='1')
            frozen=read(work/'frozen_config.json')
            if record['configs']['full']!=frozen['config'] or identity(frozen['config'])!=frozen['sha256']:
                raise ValueError('Frozen full configuration changed')
            # Input/environment changes are never silently accepted on recovery.
            for case,p in record['provenance'].items():
                now=environment(root,case,8)
                if any(now[k]!=p[k] for k in ('image_id','input_sha256')) or sha256(root/'.contest/openroad-build/bin/openroad')!=p['public_openroad_sha256']:
                    raise ValueError('Frozen experiment environment changed: '+case)
            code=sources(root)
            if record['code_epochs'][-1]['id']!=code['id']:
                record['code_epochs'].append(dict(code,time=time.time(),reason='checkpoint resume after source change',
                    affected_unfinished=[m for m in record['experiment_matrix'] if not record['stages'].get(m['case']+'/'+m['arm'])]))
            record.update(status='running',worker=process_identity(os.getpid()))
            record.pop('error',None)
            for stage in record['stages'].values():
                if sha256(stage['search'])!=stage['search_sha256']:
                    raise ValueError('Completed stage checkpoint hash changed: '+stage['search'])
            save(work/'study.json',record)
            history=diagnosis(root,work,record)
            for path,h in history['sources'].items():
                if sha256(path)!=h:raise ValueError('Historical source manifest changed: '+path)
            history_env=dict(image_id=IMAGE,case='bp_fe',input_sha256=record['provenance']['bp_fe']['input_sha256'],threads=32,protocol='contest-evaluate-v1')
            for state in history['states']:
                if state_key(state['operations'])!=state['id']:raise ValueError('Historical operation identity changed')
                for sample in state['official_runs']:validate_result(sample,history_env,submission_hashes(state['output']))
            baselines={}
            for item in record['experiment_matrix']:
                case,arm=item['case'],item['arm'];provenance=dict(record['provenance'][case],source_id=code['id'])
                cfg=record['configs']['coverage' if arm=='coverage' else 'full']
                stage=case+'/'+arm
                if record['stages'].get(stage,{}).get('status')=='completed':continue
                record['stage']=stage;heartbeat.fields['stage']=stage;save(work/'study.json',record)
                print(f'MLSv3 stage {stage} ({item["budget"]} new candidates)',flush=True)
                space(root,work)
                bw=work/'cases'/case/'baseline'
                scale=max(1,record['baseline_scale'][case]/record['baseline_scale']['bp_fe'])
                baseline=dict(id=state_key([]),operations=[],official_runs=[],kind='baseline',status='pending',
                    grt_runtime_seconds=1800*scale,initial_official_timeout_seconds=max(7200,1800*scale**1.3))
                control=Engine(root,bw,case,'baseline',record['configs']['full'],0,provenance,baseline,jobs=work/'jobs')
                baseline=control.baseline
                control.grt(baseline)
                # Recalibrate timeout immediately after the first real sample.
                for repeat in range(len(baseline['official_runs']),2):
                    control.evaluate(baseline,force=repeat>0);control.checkpoint()
                    if not baseline['official_runs'][-1].get('cache_hit'):
                        control.oracle.timeout=max(1800,4*baseline['official_runs'][-1]['runtime_seconds'])
                baseline['status']='evaluated';control.checkpoint();baselines[case]=baseline
                if case=='bp_fe' and not history.get('reconfirmed'):
                    record['stage']='bp_fe/history-reconfirmation';heartbeat.fields['stage']=record['stage'];save(work/'study.json',record)
                    for state in history['states']:
                        if not state.get('v3_reconfirmed'):
                            control.evaluate(state,force=True);state['v3_reconfirmed']=True
                            state['baseline_assessment']=assess_official(samples(baseline),samples(state))
                            save(work/'history.json',history)
                    history['reconfirmed']=True;save(work/'history.json',history)
                    record['stage']=stage;heartbeat.fields['stage']=stage;save(work/'study.json',record)
                seeds=[]
                if arm=='warm':
                    cold=read(work/'cases/bp_fe/cold/search.json')
                    pool=history['states']+[cold['states'][cold['winner']]]
                    unique={s['id']:s for s in pool if assess_official(samples(baseline),samples(s))['accepted']}
                    seeds=sorted(unique.values(),key=score)[:3]
                engine=Engine(root,work/'cases'/case/arm,case,arm,cfg,item['budget'],provenance,baseline,seeds,jobs=work/'jobs')
                engine.record['maintenance_root']=str(work)
                engine.run()
                record['stages'][stage]=dict(status='completed',search=str(engine.path),
                        search_sha256=sha256(engine.path),published=engine.record['published'],finished_unix=time.time())
                save(work/'study.json',record)
                compact_owned(root,work)
                from reporting import report
                report(work)
            record.update(status='completed',finished_unix=time.time(),stage='completed')
            save(work/'study.json',record)
            from reporting import report
            report(work)
        except BaseException as error:
            text=str(error)
            record.update(status='waiting_resource' if 'resource_wait' in text else 'waiting_repair',error=text)
            record['failures'].append(dict(time=time.time(),stage=record['stage'],error=text,traceback=traceback.format_exc(),code_id=sources(root)['id']))
            save(work/'study.json',record)
            traceback.print_exc()
            raise


def launch(work):
    work=Path(work).resolve()
    if not read(work/'validation.json').get('passed'):
        raise RuntimeError('Implementation validation must pass before launch')
    heartbeat=read(work/'heartbeat.json') if (work/'heartbeat.json').exists() else {}
    if alive(heartbeat):return dict(status='already_running',pid=heartbeat['pid'])
    with (work/'worker.log').open('a') as log:
        process=subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),'resume','--work',str(work),'--foreground'],
                  cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)
    return dict(status='launched',**(process_identity(process.pid) or {'pid':process.pid}))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('prepare','launch','status','resume','report'))
    parser.add_argument('--work',type=Path,default=ROOT/'.contest/mls_v3/experiments/mls_v3_20261203')
    parser.add_argument('--session',default=os.environ.get('CODEX_THREAD_ID'))
    parser.add_argument('--foreground',action='store_true')
    args=parser.parse_args();work=args.work.resolve()
    if args.action=='prepare':print(json.dumps(create(ROOT,work,args.session),ensure_ascii=False,indent=2));return
    if args.action in ('launch','resume'):
        if not (work/'study.json').exists():create(ROOT,work,args.session)
        if not (work/'validation.json').exists() or not read(work/'validation.json').get('passed'):
            raise RuntimeError('Implementation integration validation has not passed')
        if args.foreground:worker(work)
        else:print(json.dumps(launch(work)))
    elif args.action=='status':
        r=read(work/'study.json');h=read(work/'heartbeat.json') if (work/'heartbeat.json').exists() else {}
        print(json.dumps(dict(label=r['label'],status=r['status'],stage=r['stage'],completed=list(r['stages']),worker_alive=alive(h),heartbeat=h,error=r.get('error')),ensure_ascii=False,indent=2))
    else:
        from reporting import report
        print(report(work))


if __name__=='__main__':main()
