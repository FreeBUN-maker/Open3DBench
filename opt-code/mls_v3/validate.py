#!/usr/bin/env python3
"""Real OpenROAD integration checks using immutable archived timing inputs."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import time

from legacy import ROOT, save, sha256, settings, state_key, v1, write_operations
from study import IMAGE, INPUT, read
from runtime import execute
from proposals import queue_candidates


def docker(script,variables,target):
    mount='/workspace/Open3DBench'
    command=['docker','run','--rm','--name','mlsv3-validation-'+target.name,'--network','none',
       '--user',f'{os.getuid()}:{os.getgid()}','-v',f'{ROOT}:{mount}']
    for k,v in variables.items():command+=['-e',k+'='+v]
    command+=['--entrypoint','/opt/contest/evaluator/bin/openroad_eval.real',IMAGE,'-threads','8','-exit',mount+'/'+str(script.relative_to(ROOT))]
    execute(command,target.with_suffix('.log'),target.with_suffix('.job.json'),600,container='mlsv3-validation-'+target.name)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--work',type=Path,default=ROOT/'.contest/mls_v3/experiments/mls_v3_20261203');args=p.parse_args()
    work=args.work.resolve();scratch=work/'validation';scratch.mkdir(exist_ok=True)
    current=read(ROOT/'output/bp_fe/mls_v2_official_20261202/mls_plan.json');base=Path(current['trials'][0]['output'])
    source=ROOT/'.contest/flow-work/results/nangate45_3D/bp_fe'/base.name
    mount='/workspace/Open3DBench'
    def inside(p):return mount+'/'+str(Path(p).resolve().relative_to(ROOT))
    variables=dict(MLSV2_REPLAY_ROOT=mount,MLSV2_REPLAY_SOURCE=inside(base),MLSV2_REPLAY_RESULTS=inside(scratch/'flat'),
       MLSV2_REPLAY_SDC=inside(source/'4_cts.sdc'),OPEN3DBENCH_INPUT_NAME=INPUT,
       MLSV2_PATH_COUNT='2000',MLSV2_ENDPOINT_PATH_COUNT='3',MLSV2_PATH_POINT_BUDGET='200000',MLSV2_SLACK_MARGIN_NS='.1')
    docker(ROOT/'opt-code/mls_v2/tests/flat_spef_smoke.tcl',variables,scratch/'flat')
    assert 'MLSV2_FLAT_SPEF_SMOKE_PASS' in (scratch/'flat.log').read_text()
    preview=read(ROOT/'.contest/mls_v3/full-preview.json');netlist=v1.read_design(base/'mls_design.tsv');nets={n.name:n for n in netlist.nets}
    high=[p for p in preview['candidates'] if p['high_fanout']]
    assert high
    for p in high:
        n=nets[p['net']];pins={(x.inst,x.port) for x in n.pins};sinks=list(map(tuple,p['sink_pins']));driver=n.pins[n.driver]
        assert 0<len(sinks)<=32 and len(sinks)==len(set(sinks)) and set(sinks)<pins
        assert (driver.inst,driver.port) not in sinks
        assert (pins-set(sinks))|set(sinks)==pins
    plan=scratch/'highfan.tcl';write_operations([high[0]],plan)
    variables=dict(MLSV1_TEST_ODB=inside(source/'4_cts.odb'),MLSV1_TEST_PLAN=inside(plan),MLSV1_TEST_SCRATCH=inside(scratch/'transaction'))
    docker(ROOT/'opt-code/mls_v1/tests/transaction.tcl',variables,scratch/'transaction')
    assert 'MLSV1_TRANSACTION_TEST_PASS' in (scratch/'transaction.log').read_text()
    result=dict(passed=True,time=time.time(),image_id=IMAGE,checks=['flat_special_names','separator_collision_and_exception_restore',
         'HBT_transaction_rollback_and_connectivity','highfan_driver_and_sink_partition','full_endpoint_tns_sum','productive_net_replenishment','queue_allocation'],coverage={})
    for name in ('coverage','full'):
        r=read(ROOT/f'.contest/mls_v3/{name}-preview.json')
        assert r['productive_nets']>=32
        batch=queue_candidates(r['candidates'],set(),Counter(),Counter(),6)
        assert len({p['net'] for p in batch})==6
        result['coverage'][name]=dict(productive_nets=r['productive_nets'],proposals=len(r['candidates']),
           scanned_nets=r['scanned_nets'],endpoint_coverage=r['coverage'],preview_sha256=sha256(ROOT/f'.contest/mls_v3/{name}-preview.json'))
    full=result['coverage']['full']['endpoint_coverage'];assert full['violated_endpoint_fraction']==1.0
    result['sta_replay']=read(ROOT/'.contest/mls_v3/smoke-drt/complete.json')
    save(work/'integration.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
