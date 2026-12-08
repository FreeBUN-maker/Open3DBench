"""Supplementary DRT STA feedback, never a replacement for official metrics."""
import json
import os
from pathlib import Path
import uuid
import re

from legacy import ROOT, Timing, identity, save, sha256
from runtime import execute


def exporter_id():
    return identity({p.name:sha256(p) for p in (Path(__file__),Path(__file__).with_name('timing_feedback.tcl'))})


def export_timing(root, run, destination, jobs, timeout=7200):
    root, destination = Path(root), Path(destination)
    marker = destination/"complete.json"
    env_id = identity(dict(environment=run["environment"], artifacts=run["artifacts"],
                          exporter_sha256=exporter_id()))
    old=json.loads(marker.read_text()) if marker.exists() else None
    name = run.get("container")
    if not name:
        # v2 reports encode the private-workspace owner in the 12-character id.
        uid = Path(run["report"]).name.rsplit("-eval-", 1)[-1]
        name = "mlsv2-eval-"+uid
    private = root/".contest/official-private"/name
    paths = list(private.glob("evaluator-work/*/results/*/*/*/6_final.spef"))
    if len(paths) != 1:
        raise FileNotFoundError(f"Expected one retained official DRT SPEF in {private}, got {len(paths)}")
    spef = paths[0]
    source = spef.parent
    sdc = next((source/n for n in ("6_1_fill.sdc", "5_route.sdc", "4_cts.sdc") if (source/n).exists()), None)
    if sdc is None:
        raise FileNotFoundError("No retained DRT SDC")
    source_hashes={n:sha256(source/n) for n in ('6_final.odb','6_final.spef',sdc.name)}
    if (old and old['environment_id']==env_id and old.get('source_sha256')==source_hashes
            and (destination/'mls_timing.tsv').exists() and sha256(destination/'mls_timing.tsv')==old['sha256']):
        return old
    mounted = "/workspace/Open3DBench"
    def inside(path):
        return mounted+"/"+str(Path(path).resolve().relative_to(root))
    destination.mkdir(parents=True, exist_ok=True)
    input_name=os.environ.get("OPEN3DBENCH_INPUT_NAME", "open3dbench_8cases_post_hbt_input_20260724")
    inputs=root/'input'/input_name
    config=(inputs/'cases'/run['environment']['case']/'flow_design/config.mk').read_text().replace('\\\n',' ')
    assignment=re.findall(r'^\s*(?:export\s+)?ADDITIONAL_LIBS\s*[:?]?=\s*([^\n]+)',config,re.M)
    if not assignment:
        raise ValueError('No official ADDITIONAL_LIBS assignment for DRT replay')
    libraries=re.findall(r'\$\(PLATFORM_DIR\)/(\S+\.lib)',assignment[-1].split('#')[0])
    if not libraries:raise ValueError('Cannot resolve official liberty order')
    container = "mlsv3-sta-"+uuid.uuid4().hex[:12]
    variables = dict(MLSV3_ROOT=mounted, MLSV3_DRT_ODB=inside(source/"6_final.odb"),
                     MLSV3_DRT_SPEF=inside(spef), MLSV3_DRT_SDC=inside(sdc),
                     MLSV3_TIMING_OUTPUT=inside(destination),
                     MLSV3_LIB_FILES=' '.join(inside(inputs/'platforms/nangate45_3D'/lib) for lib in libraries),
                     OPEN3DBENCH_INPUT_NAME=input_name)
    command = ["docker", "run", "--rm", "--network", "none", "--name", container,
               "--user", f"{os.getuid()}:{os.getgid()}", "-v", f"{root}:{mounted}"]
    for k,v in variables.items():
        command += ["-e", k+"="+v]
    command += ["--entrypoint", "/opt/contest/evaluator/bin/openroad_eval.real", run["environment"]["image_id"],
                "-threads", "8", "-exit", mounted+"/opt-code/mls_v3/timing_feedback.tcl"]
    duration = execute(command, destination/"replay.log", Path(jobs)/(container+".json"), timeout, container=container)
    timing = Timing(destination/"mls_timing.tsv")
    # Metrics from the evaluator can be rounded; allow its decimal precision,
    # plus float32 STA quantization on the very large negative-TNS cases.
    tolerance = max(0.03, abs(run["metrics"]["tns_ns"])*2e-7)
    if abs(timing.metrics["tns_ns"]-run["metrics"]["tns_ns"]) > tolerance:
        raise ValueError(f"DRT STA replay differs from official TNS: {timing.metrics['tns_ns']} vs {run['metrics']['tns_ns']}")
    if abs(timing.metrics["wns_ns"]-run["metrics"]["wns_ns"]) > max(0.0001, abs(run["metrics"]["wns_ns"])*2e-7):
        raise ValueError("DRT STA replay differs from official WNS")
    coverage = timing.coverage()
    if coverage["sampled_violated_endpoints"] != coverage["violated_endpoints"]:
        raise ValueError("DRT path export omitted violated endpoints")
    result = dict(environment_id=env_id, sha256=sha256(destination/"mls_timing.tsv"),
                  exporter_id=exporter_id(),
                  path=str(destination/"mls_timing.tsv"), coverage=coverage,
                  metrics=timing.metrics, runtime_seconds=duration,
                  source_sha256=source_hashes)
    save(marker, result)
    return result
