#!/usr/bin/env python3
"""Run-owned cron supervision and explicit same-session Codex resumes."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid

from legacy import ROOT, identity, save
from runtime import alive, locked, process_identity, terminate


def read(path,default=None):
    try:return json.loads(Path(path).read_text())
    except FileNotFoundError:return {} if default is None else default


def bind_session(work,session):
    """Bind supervision to the explicitly selected session before launching."""
    work=Path(work);record=read(work/'study.json')
    if record.get('session_id')==session:return
    if not session_activity(session,record.get('codex_home'))['known']:
        raise ValueError('Requested monitor session rollout not found')
    if alive(read(work/'heartbeat.json')):
        raise RuntimeError('Rebind the monitor session before starting the worker')
    record.setdefault('monitor_session_history',[]).append(dict(
        previous=record.get('session_id'),session_id=session,time=time.time()))
    record['session_id']=session
    save(work/'study.json',record)
    if (work/'preflight.json').exists():
        archive=work/'session-resumes';archive.mkdir(exist_ok=True)
        save(archive/('preflight-before-rebind-'+uuid.uuid4().hex[:8]+'.json'),read(work/'preflight.json'))
    save(work/'preflight.json',dict(passed=False,session_id=session,reason='monitor session rebound'))


def session_activity(session,codex_home=None):
    """Use persisted turn lifecycle, not file age, to avoid overlapping turns."""
    home=Path(codex_home or os.environ.get('CODEX_HOME',Path.home()/'.codex'))
    paths=list((home/'sessions').rglob('*'+session+'.jsonl'))
    if not paths:return dict(known=False,busy=True,reason='session rollout not found')
    active={};last=None
    for path in sorted(paths):
        with path.open() as source:
            for line in source:
                try:d=json.loads(line)
                except ValueError:continue
                if d.get('type')!='event_msg':continue
                p=d.get('payload',{});kind=p.get('type');turn=p.get('turn_id')
                if kind=='task_started':active[turn]=d['timestamp']
                elif kind in ('task_complete','turn_aborted'):active.pop(turn,None)
                if kind in ('task_started','task_complete','turn_aborted'):last=d['timestamp']
    return dict(known=True,busy=bool(active),active_turns=active,last_event=last,rollouts=[str(p) for p in paths])


def health(work,now=None,disk_free=None):
    work=Path(work);now=time.time() if now is None else now
    record=read(work/'study.json');heartbeat=read(work/'heartbeat.json');previous=read(work/'health.json')
    problems=[];observations=[];jobs=[]
    free=shutil.disk_usage(work).free if disk_free is None else disk_free
    if free<30*1024**3:problems.append('disk_low')
    if record.get('status')!='completed':
        if not alive(heartbeat):problems.append('worker_exited')
        elif now-heartbeat.get('heartbeat_unix',0)>240:problems.append('worker_heartbeat_stale')
    old={j['path']:j for j in previous.get('jobs',[])}
    for p in (work/'jobs').glob('*.json'):
        job=read(p)
        if job.get('status')!='running':continue
        current=process_identity(job.get('pid',-1))
        row=dict(path=str(p),**job)
        prior=old.get(str(p),{})
        log=Path(job['log']);size=log.stat().st_size if log.exists() else 0
        ticks=current['cpu_ticks'] if current else 0
        row.update(observed_cpu_ticks=ticks,observed_log_bytes=size,
                   unchanged_since=prior.get('unchanged_since',now))
        if ticks!=prior.get('observed_cpu_ticks') or size!=prior.get('observed_log_bytes'):
            row['unchanged_since']=now
        # Client may wait on Docker while OpenROAD uses CPU in the container.
        name=job.get('container')
        if name and name.startswith('mlsv3-'):
            result=subprocess.run(['docker','inspect','--format','{{.State.Running}} {{.State.Pid}}',name],capture_output=True,text=True,timeout=20)
            row['container_state']=result.stdout.strip()
            if result.returncode==0:
                cp=int(result.stdout.split()[-1]);ci=process_identity(cp)
                row['container_cpu_ticks']=ci['cpu_ticks'] if ci else 0
                if row['container_cpu_ticks']!=prior.get('container_cpu_ticks'):row['unchanged_since']=now
            # docker stats covers descendants (OpenROAD is often not PID 1).
            if result.returncode==0 and now-row['unchanged_since']>600:
                stats=subprocess.run(['docker','stats','--no-stream','--format','{{.CPUPerc}}',name],capture_output=True,text=True,timeout=20)
                try:cpu=float(stats.stdout.strip().rstrip('%'))
                except ValueError:cpu=0
                row['container_cpu_percent']=cpu
                if cpu>0.5:row['unchanged_since']=now
        if not alive(job):problems.append('job_exited:'+p.name)
        elif now-job.get('started_unix',now)>job.get('timeout_seconds',7200)+120:
            problems.append('job_over_timeout:'+p.name)
        elif now-row['unchanged_since']>900 and now-job.get('heartbeat_unix',0)>240:
            problems.append('job_stalled:'+p.name)
        elif now-row['unchanged_since']>900:observations.append('quiet_job_with_live_supervisor:'+p.name)
        jobs.append(row)
    if record.get('status') in ('waiting_repair','waiting_resource'):
        problems.append(record['status']+':'+record.get('error',''))
    result=dict(checked_unix=now,status=record.get('status'),stage=record.get('stage'),
                worker_alive=alive(heartbeat),heartbeat_age=now-heartbeat.get('heartbeat_unix',now),
                disk_free_gb=free/1024**3,problems=problems,observations=observations,jobs=jobs)
    save(work/'health.json',result)
    return result


def cron(work,install=True):
    work=Path(work).resolve();record=read(work/'study.json');tag='MLS_V3_'+identity(str(work))[:12]
    existing=subprocess.run(['crontab','-l'],capture_output=True,text=True)
    if existing.returncode not in (0,1):raise RuntimeError('Cannot read crontab: '+existing.stderr)
    lines=[s for s in existing.stdout.splitlines() if tag not in s]
    if install:
        previous=read(work/'cron.json')
        minute=int(datetime.now().minute)
        slots=previous.get('minutes') or sorted({minute,(minute+30)%60})
        command=shlex.join([sys.executable,'-B',str(Path(__file__).resolve()),'tick','--work',str(work)])
        lines.append(f"{','.join(map(str,slots))} * * * * {command} >> {shlex.quote(str(work/'cron.log'))} 2>&1 # {tag}")
        save(work/'cron.json',dict(tag=tag,minutes=slots,installed_unix=time.time(),interval_seconds=1800,
                                  session_id=record['session_id'],command=command))
    result=subprocess.run(['crontab','-'],input='\n'.join(lines)+'\n',text=True,capture_output=True)
    if result.returncode:raise RuntimeError('Cannot update crontab: '+result.stderr)
    if install:
        activity=session_activity(record['session_id'],record.get('codex_home'))
        daemon=subprocess.run(['docker','info','--format','{{.ServerVersion}}'],capture_output=True,text=True,timeout=20)
        installed=subprocess.check_output(['crontab','-l'],text=True)
        checks=dict(cron_installed=tag in installed,session_known=activity['known'],
                    current_turn_busy=activity['busy'],docker_access=daemon.returncode==0,
                    codex_available=bool(shutil.which('codex') or (Path.home()/'.local/bin/codex').exists()),
                    checkpoint_readable=bool(record),implementation_validated=read(work/'validation.json').get('passed',False))
        save(work/'monitor_self_check.json',dict(checks=checks,time=time.time(),passed=all(v for k,v in checks.items() if k!='current_turn_busy')))


def resume_session(work,prompt,kind):
    work=Path(work);record=read(work/'study.json');session=record['session_id']
    queued=queued_resume(work)
    if queued:return queued
    activity=session_activity(session,record.get('codex_home'))
    if activity['busy']:
        save(work/'resume_pending.json',dict(kind=kind,time=time.time(),activity=activity))
        return dict(status='session_busy',activity=activity)
    directory=work/'session-resumes';directory.mkdir(exist_ok=True)
    uid=datetime.now().strftime('%Y%m%d_%H%M%S')+'-'+uuid.uuid4().hex[:6]
    final=directory/(uid+'.final.txt');log=directory/(uid+'.jsonl')
    codex=shutil.which('codex') or str(Path.home()/'.local/bin/codex')
    # Match this workspace's authorized unrestricted execution and never prompt
    # from cron. Saved sessions can otherwise restore an obsolete bwrap sandbox.
    command=[codex,'-c','approval_policy="never"','exec','--sandbox','danger-full-access',
             'resume','--json','--output-last-message',str(final),session,'-']
    metadata=dict(command=command,kind=kind,session_id=session,started_unix=time.time(),log=str(log),status='running')
    save(work/'resume_active.json',metadata)
    env=dict(os.environ)
    for key in ('CODEX_THREAD_ID','CODEX_SESSION_ID'):env.pop(key,None)
    if record.get('codex_home'):env['CODEX_HOME']=record['codex_home']
    with log.open('w') as output:
        proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=output,stderr=subprocess.STDOUT,
                    cwd=record['root'],env=env,start_new_session=True,text=True)
        metadata.update(process_identity(proc.pid) or dict(pid=proc.pid,start_ticks=-1));save(work/'resume_active.json',metadata)
        try:
            proc.communicate(prompt,timeout=2400 if kind=='repair' else 600)
            if proc.returncode:raise RuntimeError(f'codex resume exited {proc.returncode}; see {log}')
            events=[]
            for line in log.open():
                try:events.append(json.loads(line))
                except ValueError:pass
            threads=[e.get('thread_id') for e in events if e.get('type')=='thread.started']
            if not threads or any(t!=session for t in threads):raise ValueError('Resume did not confirm the exact requested session ID')
            if not final.exists() or not final.read_text().strip():raise ValueError('Resume produced no final output')
            metadata.update(status='completed',final=str(final),response=final.read_text(),finished_unix=time.time())
        except BaseException as error:
            if proc.poll() is None:terminate(metadata);proc.wait()
            metadata.update(status='failed',error=str(error),finished_unix=time.time())
            save(work/'resume_active.json',metadata)
            if 'already has an active writer' in log.read_text():
                return queue_resume(work,prompt,kind,env,codex,metadata)
            return metadata
    save(work/'resume_active.json',metadata)
    return metadata


def queued_resume(work):
    """A queue receipt confirms enqueueing; only an agent ack confirms delivery."""
    work=Path(work);pending=read(work/'resume_queued.json')
    if pending.get('status')!='queued':return None
    ack=read(pending['ack_path'])
    if ack.get('session_id')!=pending['session_id'] or ack.get('nonce')!=pending['nonce']:
        return pending
    result=dict(pending,status='completed',response=ack.get('response',''),finished_unix=time.time())
    save(work/'resume_queued.json',result);save(work/'resume_active.json',result)
    if result['kind']=='preflight':
        token='MLS_V3_PREFLIGHT_OK '+read(work/'study.json')['label']
        save(work/'preflight.json',dict(passed=token in result['response'],session_id=result['session_id'],
             time=time.time(),result=result,checks=['same_thread_queue','read_study_status','agent_ack']))
    elif result['kind']=='final':
        token='MLS_V3_FINAL_DELIVERED '+read(work/'study.json')['label']
        if token in result['response']:
            save(work/'final_delivered.json',result);cron(work,False)
    (work/'monitor_wait.json').unlink(missing_ok=True)
    return None


def queue_resume(work,prompt,kind,env,codex,failed):
    """Use the loaded IDE thread's queue when a second writer cannot resume it."""
    work=Path(work);record=read(work/'study.json');nonce=uuid.uuid4().hex
    ack=work/'session-resumes'/('queue-'+nonce+'.ack.json')
    receipt=dict(session_id=record['session_id'],nonce=nonce,response='填写实际诊断结论；自检或最终送达需含指定确认标记')
    message=prompt+f'''
独立 CLI 续接遇到当前 IDE 写入锁，本请求通过 codex queue 投递到原会话。完成上述诊断后，将实际结论作为 response，原子写入确认文件 {ack}，JSON 模板如下：
{json.dumps(receipt,ensure_ascii=False)}
必须先执行实际诊断再写确认；诊断结束后立即结束本次生成，不等待实验，不重新安装监控。'''
    command=[codex,'queue','--thread',record['session_id'],'--message',message]
    queued=subprocess.run(command,cwd=record['root'],env=env,capture_output=True,text=True,timeout=30)
    if queued.returncode:
        result=dict(failed,error=failed['error']+'; queue failed: '+queued.stderr)
        save(work/'resume_active.json',result);return result
    result=dict(status='queued',kind=kind,session_id=record['session_id'],nonce=nonce,
                ack_path=str(ack),queued_unix=time.time(),receipt=queued.stdout.strip(),
                transport='codex_queue',resume_failure=failed)
    save(work/'resume_queued.json',result);save(work/'resume_active.json',result)
    save(work/'monitor_wait.json',dict(status='waiting_session_delivery',result=result,time=time.time()))
    return result


def checked_resume(work,prompt,kind):
    work=Path(work)
    for attempt in range(3):
        result=resume_session(work,prompt,kind)
        if result['status']=='completed':
            (work/'monitor_wait.json').unlink(missing_ok=True)
            (work/'resume_pending.json').unlink(missing_ok=True)
            return result
        if result['status'] in ('session_busy','queued'):return result
        if attempt<2:
            # An interrupted CLI turn can leave a persisted active marker; do
            # not resume over it. A later check reports the unresolved marker.
            record=read(work/'study.json')
            if session_activity(record['session_id'],record.get('codex_home'))['busy']:break
            time.sleep(10*(attempt+1))
    save(Path(work)/'monitor_wait.json',dict(status='waiting_session_service',result=result,time=time.time()))
    return result


def preflight(work):
    work=Path(work);record=read(work/'study.json')
    if read(work/'preflight.json').get('passed'):return True
    token='MLS_V3_PREFLIGHT_OK '+record['label']
    prompt=f'''这是用户授权的 MLS v3 后台监控端到端自检，继续同一个会话。仅执行一次只读状态命令：
python3 -B opt-code/mls_v3/study.py status --work {shlex.quote(str(work))}
核对 run label 为 {record['label']}，本次只是 preflight。不要启动实验，不修改文件，不等待，也不安装新的监控。
若状态可读，最终响应精确输出：{token}
这次生成必须立即结束；实验 worker 独立运行，不依赖本次会话自检。'''
    result=checked_resume(work,prompt,'preflight')
    passed=result['status']=='completed' and token in result.get('response','')
    save(work/'preflight.json',dict(passed=passed,session_id=record['session_id'],time=time.time(),result=result,
                                   checks=['scheduler_trigger','explicit_same_thread','read_study_status','final_output_and_exit']))
    return passed


def tick(work):
    work=Path(work).resolve()
    try:
        with locked(work/'monitor.lock'):
            queued_resume(work)
            active=read(work/'resume_active.json')
            if active.get('status')=='running' and alive(active):return {'status':'resume_already_active'}
            r=read(work/'study.json')
            if r['status']=='prepared':
                from study import launch
                result=launch(work)
                return {'status':'worker_launched', 'worker':result}
            h=health(work)
            if h['problems']:
                # Resource pressure stops dispatch in the worker; only compact
                # this run's known intermediates. Never touch historical runs.
                from study import compact_owned
                if 'disk_low' in h['problems']:compact_owned(ROOT,work)
                for job in h['jobs']:
                    if any(p.endswith(Path(job['path']).name) for p in h['problems'] if p.startswith(('job_over_timeout:','job_stalled:','job_exited:'))):
                        terminate(job)
                # Recover a dead worker that had not recorded an exception.
                # Do not race a child left running after its supervisor died.
                if not h['worker_alive'] and r['status']=='running':
                    for job in h['jobs']:terminate(job)
                    retries=read(work/'auto_retries.json').get('count',0)
                    if retries<2:
                        from study import launch
                        save(work/'auto_retries.json',dict(count=retries+1,time=time.time()))
                        launch(work)
                prompt=f'''这是用户授权的 MLS v3 每 30 分钟监控续接。本轮目录 {work}。
先读取 health.json、study.json、worker.log 和失败任务日志，判断进程/容器/心跳/CPU/磁盘/基准校准的超时，不能仅凭日志不增长判断卡死。
当前问题：{json.dumps(h['problems'],ensure_ascii=False)}。
若正常或会话/资源/认证故障，记录明确状态并结束本次生成；不要等待长实验。若确定性代码错误，修复并运行相关测试，记录代码版本和受影响任务，再用 study.py resume --work {work} 从 checkpoint 恢复。只终止本轮身份验证匹配的进程/容器，不清理历史产物。不要降低目标或跳过失败任务，也不要把失败标成完成。不要安装新 cron。最终简短报告状态后结束。'''
                return checked_resume(work,prompt,'repair')
            if r['status']=='completed':
                from reporting import report
                path=report(work);token='MLS_V3_FINAL_DELIVERED '+r['label']
                prompt=f'''MLS v3 本轮所有阶段已完成。读取 {work}/report.json 和 {path}，核对八例、冷/热启动及最终独立复评。向用户用中文输出实验结论、主要指标、负结果和报告路径。不能将未独立确认结果报为版本提升。不再启动或等待实验。最终结尾输出确认标记 {token}，监控收到该标记后才移除本轮 cron。'''
                result=checked_resume(work,prompt,'final')
                if result['status']=='completed' and token in result.get('response',''):
                    save(work/'final_delivered.json',result);cron(work,False)
                return result
            if not read(work/'preflight.json').get('passed'):
                return {'status':'preflight_passed' if preflight(work) else 'preflight_pending',
                        'worker_alive':h['worker_alive'],'stage':h['stage']}
            prompt=f'''这是用户授权的 MLS v3 定期状态检查。读取 {work}/health.json 和 study.json，必要时只读查看当前搜索 checkpoint。确认正常运行后用一句中文说明当前阶段/进度，并立即结束本次生成。不等待实验，不重启健康进程，不安装新监控。若发现确定性错误，检查日志、修复、测试并从 checkpoint 恢复；不降低实验目标。'''
            return checked_resume(work,prompt,'status')
    except BlockingIOError:return {'status':'monitor_already_running'}


def bootstrap(work):
    """Deferred first check: the current IDE turn must finish before resuming it."""
    work=Path(work).resolve();record=read(work/'study.json')
    with locked(work/'bootstrap.lock'):
        while session_activity(record['session_id'],record.get('codex_home'))['busy']:
            save(work/'bootstrap.json',dict(status='waiting_current_turn_to_finish',checked_unix=time.time(),session_id=record['session_id']))
            time.sleep(10)
        save(work/'bootstrap.json',dict(status='triggering_same_session_diagnosis',time=time.time()))
        result=tick(work);save(work/'bootstrap.json',dict(status='finished',result=result,time=time.time()))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('install','remove','tick','bootstrap','health'))
    p.add_argument('--work',type=Path,default=ROOT/'.contest/mls_v3/experiments/mls_v3_20261203')
    p.add_argument('--session',default=os.environ.get('CODEX_THREAD_ID'),help='Exact session ID to bind on install')
    a=p.parse_args()
    if a.action in ('install','remove'):
        if a.action=='install' and a.session:bind_session(a.work,a.session)
        cron(a.work,a.action=='install')
    elif a.action=='bootstrap':bootstrap(a.work)
    else:print(json.dumps(health(a.work) if a.action=='health' else tick(a.work),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
