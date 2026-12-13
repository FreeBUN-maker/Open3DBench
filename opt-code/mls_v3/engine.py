"""Resumable beam search using immutable submissions and baseline protections."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import json
import os
from pathlib import Path
import shutil
import time
import uuid

from legacy import (V2, assess, assess_official, identity, samples, save, score,
                    select_beam, sha256, snapshot, state_key, submission_hashes,
                    tns_noise, validate_result, write_operations)
from oracle import Oracle
from proposals import Proposer, queue_candidates, site_refinements
from runtime import execute, locked
from timing import export_timing, exporter_id


class Engine:
    def __init__(self, root, work, case, arm, config, budget, provenance, baseline, seeds=(), jobs=None):
        self.root,self.work,self.case,self.arm = Path(root),Path(work),case,arm
        self.cfg,self.budget,self.provenance = config,budget,provenance
        self.work.mkdir(parents=True,exist_ok=True)
        self.path=self.work/"search.json"
        self.jobs=Path(jobs) if jobs else self.work.parents[2]/"jobs"
        self.oracle=Oracle(root,case,dict(provenance,threads=32),self.jobs,
                           max(1800,4*max(r["runtime_seconds"] for r in baseline["official_runs"] if not r.get("cache_hit"))
                               if any(not r.get("cache_hit") for r in baseline["official_runs"]) else baseline.get('initial_official_timeout_seconds',7200)))
        if self.path.exists():
            self.record=json.loads(self.path.read_text())
            if self.record["config"]!=config or self.record["budget"]!=budget:
                raise ValueError("Search configuration changed on resume")
        else:
            states={baseline["id"]:copy.deepcopy(baseline)}
            for seed in seeds:
                imported=copy.deepcopy(seed)
                imported['prior_arm_final_repeats']=imported.pop('final_repeats',0)
                imported.pop('final_rejected',None)
                states.setdefault(seed["id"],imported)
            self.record=dict(schema_version=1,algorithm="mls_v3",case=case,arm=arm,
                budget=budget,config=config,provenance=provenance,baseline=baseline["id"],
                states=states,batches=[],new_candidates=[],status="pending",created_unix=time.time())
            self.checkpoint()
        self.baseline=self.record["states"][self.record["baseline"]]
        for state in self.record["states"].values():
            if state_key(state['operations'])!=state['id']:
                raise ValueError('Checkpoint operation identity differs')
            if state.get('artifacts') and submission_hashes(state['output'])!=state['artifacts']:
                raise ValueError('Checkpoint submission hashes differ')
            for result in state.get("official_runs",[]):
                validate_result(result,self.oracle.environment,submission_hashes(state["output"]))
                if result['metrics']['hbt_excess_count'] or result['metrics']['hbt_count']>result['metrics']['hbt_free_limit']:
                    raise ValueError('Checkpoint exceeds official HBT capacity')
        self.record.setdefault('code_epochs',[])
        if not self.record['code_epochs'] or self.record['code_epochs'][-1]['id']!=provenance.get('source_id'):
            self.record['code_epochs'].append(dict(id=provenance.get('source_id'),time=time.time(),
                     pending_candidates=[s['id'] for s in self.record['states'].values() if not s.get('official_runs')]))
            for state in self.record['states'].values():
                if state.get('status')=='failed' and not state.get('grt_metrics'):
                    state.setdefault('previous_grt_attempts',[]).extend(state.pop('grt_attempts',[]))
                    if state.get('error'):
                        state.setdefault('previous_errors',[]).append(state.pop('error'))
                    state['status']='pending'
                    for batch in self.record['batches']:
                        if state['id'] in batch['states']:batch['status']='pending'

    def checkpoint(self):
        save(self.path,self.record)

    def noise(self):
        return max((tns_noise(samples(s)) for s in self.record["states"].values() if samples(s)),default=0)

    def grt(self,state):
        if state.get("grt_metrics"):
            if submission_hashes(state["output"])!=state["artifacts"]:
                raise ValueError("Stored GRT submission changed")
            return
        attempts=state.setdefault("grt_attempts",[])
        for _ in range(max(0,3-len(attempts))):
            attempt=len(attempts)
            epoch=identity(self.provenance.get('source_id'))[:5]
            label=f"v3-{identity(str(self.work))[:8]}-{self.case}-{state['id'][:10]}-{epoch}-a{attempt}-{uuid.uuid4().hex[:4]}"
            state["label"]=label
            directory=self.work/"states"/state["id"]
            directory.mkdir(parents=True,exist_ok=True)
            plan=directory/"operations.tcl"
            write_operations(state["operations"],plan)
            cfg=directory/"config.json";save(cfg,self.cfg["base"])
            container="mlsv3-grt-"+identity(label)[:12]
            output=self.root/"output"/self.case/label
            state.update(output=str(output),status="grt_running")
            self.checkpoint()
            env=dict(os.environ,OPEN3DBENCH_ROOT=str(self.root),CASE_NAME=self.case,
                OPEN3DBENCH_CONTEST_IMAGE=self.provenance["image_id"],ALLOW_UNVERIFIED_IMAGE="1",
                MLSV2_THREADS="8",MLSV2_CONTAINER_NAME=container)
            baseline_time=self.baseline.get("grt_runtime_seconds",1800)
            log=directory/f"grt-{label}.log"
            try:
                with locked(self.root/".contest/mls_v2.lock"):
                    seconds=execute(["bash",str(V2/"run_pass.sh"),label,str(plan),str(cfg)],
                                    log,self.jobs/(container+".json"),
                                    max(900,4*baseline_time),env,container)
                state.update(grt_metrics=snapshot(output,self.cfg["base"]),artifacts=submission_hashes(output),
                             grt_runtime_seconds=seconds,status="grt_completed")
                attempts.append(dict(status="completed",runtime_seconds=seconds,log=str(log)))
                self.checkpoint()
                return
            except (RuntimeError,TimeoutError,BlockingIOError) as error:
                attempts.append(dict(status="failed",error=str(error),time=time.time(),log=str(log)))
                self.checkpoint()
                if len(attempts)<3:time.sleep(2)
        raise RuntimeError(f"GRT failed after three attempts: {state['id']}")

    def evaluate(self,state,force=False):
        for attempt in range(3):
            try:
                result=self.oracle.evaluate(state["output"],state.get("label","v3-history-"+state["id"]),force=force)
                # Called concurrently: state ownership is per-task; checkpoint
                # only in the coordinator after futures return.
                state.setdefault("official_runs",[]).append(result)
                state["status"]="evaluated"
                return result
            except (RuntimeError,TimeoutError,OSError) as error:
                state.setdefault("official_failures",[]).append(dict(error=str(error),time=time.time()))
                if attempt==2:raise
                time.sleep(2)

    def ranking(self,state,required_nets=()):
        suffix='-'+identity(sorted(required_nets))[:10] if required_nets else ''
        path=self.work/"rankings"/(state["id"]+suffix+".json")
        drt=None
        if self.cfg["profile"]!="coverage":
            feedback=state.get('drt_feedback')
            if (not feedback or feedback.get('exporter_id')!=exporter_id() or
                    not Path(feedback['path']).exists() or sha256(feedback['path'])!=feedback['sha256']):
                feedback=export_timing(self.root,state["official_runs"][-1],
                    self.work/"feedback"/state["id"],self.jobs,self.oracle.timeout)
                state["drt_feedback"]=feedback
                self.checkpoint()
            drt=state["drt_feedback"]["path"]
        fingerprint=identity(dict(config=self.cfg,artifacts=state["artifacts"],
                                  code=self.provenance.get('source_id'),
                                  required_nets=sorted(required_nets),
                                  drt_sha256=sha256(drt) if drt else None))
        if path.exists():
            result=json.loads(path.read_text())
            if result.get("fingerprint")==fingerprint:return result
        started=time.time()
        proposer=Proposer(state["output"],self.cfg,drt)
        result=proposer.run(required_nets)
        result.update(fingerprint=fingerprint,runtime_seconds=time.time()-started,pitch=proposer.d.pitch)
        save(path,result)
        return result

    def make_batch(self):
        states=self.record["states"]
        beam=select_beam(states.values(),self.baseline,self.cfg["beam_width"],self.noise())
        # Baseline remains an exploration parent even after an elite is found.
        parents=beam if self.baseline in beam else beam+[self.baseline]
        parent_counts=Counter(s.get("parent") for s in states.values() if s.get("parent"))
        pools=[]
        root_ranking=None
        for parent in parents:
            ranking=self.ranking(parent)
            proposals=list(ranking["candidates"])
            if parent["operations"] and self.cfg["profile"]!="coverage":
                proposals.extend(site_refinements(parent["operations"],ranking["pitch"]))
                used={p["net"] for p in parent["operations"]}
                root_ranking=self.ranking(self.baseline,used)
                proposals.extend(dict(p,replace_net=p["net"],edit="partition")
                                 for p in root_ranking["candidates"] if p["net"] in used)
            used={p['net'] for p in parent['operations']}
            proposals=[p for p in proposals if p.get('replace_net') or
                       (p['net'] not in used and len(parent['operations'])<self.cfg['base']['max_nets'])]
            # Filter compound-site conflicts against the pristine lattice.
            # Removing the replaced operation frees only that operation's HBTs.
            if not hasattr(self,'_pristine_sites'):
                from legacy import v1
                self._pristine_sites=v1.SiteMap(v1.read_design(Path(self.baseline['output'])/'mls_design.tsv'))
            def legal(p):
                a,b=map(tuple,p['sites'])
                if self._pristine_sites.conflict(a,b) or not all(self._pristine_sites.legal(x) for x in (a,b)):return False
                occupied=[tuple(x) for op in parent['operations'] if op['net']!=p.get('replace_net') for x in op['sites']]
                return not any(self._pristine_sites.conflict(x,y) for x in (a,b) for y in occupied)
            proposals=[p for p in proposals if legal(p)]
            children=[s for s in states.values() if s.get("parent")==parent["id"]]
            tried={s["proposal"]["id"] for s in children}
            net_counts=Counter(s["proposal"]["net"] for s in children)
            partitions=Counter(s["proposal"]["partition"] for s in children)
            queue=queue_candidates(proposals,tried,net_counts,partitions,6)
            for proposal in queue:
                operations=list(parent["operations"])
                replace=proposal.get("replace_net")
                if replace:
                    operations=[proposal if p["net"]==replace else p for p in operations]
                else:
                    if len(operations)>=self.cfg["base"]["max_nets"]:continue
                    if any(p["net"]==proposal["net"] for p in operations):continue
                    operations.append(proposal)
                key=state_key(operations)
                if key in states:continue
                pools.append(dict(id=key,parent=parent["id"],operations=operations,proposal=proposal,
                                  status="pending",official_runs=[],kind="candidate"))
        selected=[];net_count=Counter();seen=set();local_parents=Counter()
        for source in ("timing","timing","timing","geometry","geometry","explore"):
            choices=[s for s in pools if s["id"] not in seen and net_count[s["proposal"]["net"]]<2]
            specific=[s for s in choices if s["proposal"].get("queue_source")==source]
            choices=specific or choices
            if not choices:continue
            child=min(choices,key=lambda s:(local_parents[s["parent"]],parent_counts[s["parent"]],
                      net_count[s["proposal"]["net"]],-s["proposal"].get("utility",0),s["id"]))
            selected.append(child);seen.add(child["id"])
            net_count[child["proposal"]["net"]]+=1;local_parents[child["parent"]]+=1
        return selected[:self.budget-len(self.record["new_candidates"])]

    def finish_batch(self,batch):
        states=self.record["states"]
        for sid in batch["states"]:
            state=states[sid]
            if state.get("status")=="failed":continue
            if not state.get("grt_metrics"):
                try:self.grt(state)
                except (RuntimeError,TimeoutError) as error:
                    state.update(status="failed",error=str(error));self.checkpoint()
        if all(states[s].get('status')=='failed' for s in batch['states']):
            raise RuntimeError('All candidates failed GRT; investigate before consuming another batch')
        pending=[states[s] for s in batch["states"] if states[s].get("grt_metrics") and not states[s].get("official_runs")]
        errors=[]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures={pool.submit(self.evaluate,s):s for s in pending}
            for future in as_completed(futures):
                state=futures[future]
                try:future.result()
                except ValueError as error:
                    state.update(status="failed",error=str(error))
                except Exception as error:
                    state.update(status="waiting_retry",error=str(error));errors.append(str(error))
                self.checkpoint()
        if errors:raise RuntimeError("Official infrastructure failure: "+"; ".join(errors))
        for sid in batch["states"]:
            state=states[sid]
            if not samples(state):continue
            state["baseline_assessment"]=assess_official(samples(self.baseline),samples(state),self.noise())
            parent=states[state["parent"]]
            state["parent_delta"]={n:samples(state)[0][n]-samples(parent)[0][n]
                                   for n in ("tns_ns","wns_ns","drc","drt_wirelength_um")}
            state["grt_assessment"]=assess(parent["grt_metrics"],state["grt_metrics"],self.cfg["base"])
            delta=state["baseline_assessment"]["measured"]["tns_ns"]
            if not state.get("boundary_checked") and 0<delta<=max(self.cfg["boundary_ns"],2*self.noise()):
                self.evaluate(state,force=True);state["boundary_checked"]=True
                state['baseline_assessment']=assess_official(samples(self.baseline),samples(state),self.noise())
                self.checkpoint()
        batch.update(status="completed",finished_unix=time.time())
        self.checkpoint()

    def run(self):
        if self.record["status"]=="completed":return self.record
        self.record["status"]="running";self.checkpoint()
        for batch in self.record["batches"]:
            if batch["status"]!="completed":self.finish_batch(batch)
        while len(self.record["new_candidates"])<self.budget:
            if self.record.get('maintenance_root'):
                from study import space
                space(self.root,Path(self.record['maintenance_root']))
            selected=self.make_batch()
            if not selected:
                self.record["stop_reason"]="candidate_space_exhausted";break
            batch=dict(index=len(self.record["batches"]),states=[s["id"] for s in selected],
                       status="pending",started_unix=time.time())
            for state in selected:
                self.record["states"][state["id"]]=state
                self.record["new_candidates"].append(state["id"])
            self.record["batches"].append(batch);self.checkpoint()
            self.finish_batch(batch)
        else:self.record["stop_reason"]="candidate_budget"
        allowed=sorted((s for s in self.record["states"].values() if samples(s) and
                       (s is self.baseline or assess_official(samples(self.baseline),samples(s),self.noise())["accepted"])),key=score)
        for state in allowed:
            if state is not self.baseline:
                for _ in range(self.cfg["final_repeats"]-state.get("final_repeats",0)):
                    try:self.evaluate(state,force=True)
                    except ValueError as error:
                        state.update(final_rejected=True,final_error=str(error));self.checkpoint();break
                    state["final_repeats"]=state.get("final_repeats",0)+1
                    self.checkpoint()
                if state.get('final_rejected') or not assess_official(samples(self.baseline),samples(state),self.noise())["accepted"]:
                    state["final_rejected"]=True;continue
            self.record["winner"]=state["id"];break
        self.publish(self.record["states"][self.record["winner"]])
        self.record.update(status="completed",finished_unix=time.time(),noise_ns=self.noise())
        self.checkpoint()
        return self.record

    def publish(self,state):
        final=self.root/"output"/self.case/("v3-"+identity(str(self.work))[:8]+"-"+self.arm)
        if final.exists():
            if submission_hashes(final)!=state["artifacts"]:raise ValueError("Published v3 artifacts changed")
        else:
            temporary=final.with_name(final.name+".publishing")
            temporary.mkdir(parents=True,exist_ok=True)
            for name in ("5_1_grt.odb","route.guide","mls_net_map.json","mls_hbts.tsv","mls_timing.tsv","mls_commits.tsv"):
                src=Path(state["output"])/name
                if src.exists():shutil.copy2(src,temporary/name)
            if submission_hashes(temporary)!=state["artifacts"]:raise ValueError("Publication hash mismatch")
            for run in state["official_runs"]:
                validate_result(run,self.oracle.environment,state["artifacts"])
            write_operations(state["operations"],temporary/"mls_plan.tcl")
            save(temporary/"mls_plan.json",dict(algorithm="mls_v3",search=str(self.path),winner=state,
                                             baseline_official=samples(self.baseline)))
            temporary.rename(final)
        self.record["published"]=str(final)
