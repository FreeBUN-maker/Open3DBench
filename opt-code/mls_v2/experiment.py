#!/usr/bin/env python3
"""Resumable archived STA replay and fixed official candidate comparison."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import subprocess
import time
from statistics import correlation

from artifacts import run_container, save, sha256
from config import load_config
from feedback import Timing
from official import OfficialEvaluator, assess_official, tns_noise, submission_hashes, validate_result


def environment(root, case, threads):
    input_name = os.environ.get("OPEN3DBENCH_INPUT_NAME", "open3dbench_8cases_post_hbt_input_20260724")
    inputs = root / "input" / input_name
    files = [*(inputs / "cases" / case).rglob("*"), *(inputs / "platforms").rglob("*")]
    image = os.environ.get("OPEN3DBENCH_CONTEST_IMAGE", "gaocr/3dbench-contest:20260914")
    image_id = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", image], text=True).strip()
    return dict(image=image, image_id=image_id, threads=threads, input_name=input_name,
                input_sha256={str(p.relative_to(inputs)): sha256(p) for p in sorted(files) if p.is_file()})


def replay(root, source, target, provenance, cfg):
    target.mkdir(parents=True, exist_ok=True)
    mounted = "/workspace/Open3DBench"
    def inside(path):
        return mounted + "/" + str(Path(path).resolve().relative_to(root))
    sdc = root / ".contest/flow-work/results/nangate45_3D/bp_fe" / source.name / "4_cts.sdc"
    variables = dict(MLSV2_REPLAY_ROOT=mounted, MLSV2_REPLAY_SOURCE=inside(source),
                     MLSV2_REPLAY_RESULTS=inside(target), MLSV2_REPLAY_SDC=inside(sdc),
                     OPEN3DBENCH_INPUT_NAME=provenance["input_name"])
    for key in ("path_count", "endpoint_path_count", "path_point_budget", "slack_margin_ns"):
        variables["MLSV2_" + key.upper()] = str(cfg[key])
    name = "mlsv2-replay-" + target.name + "-" + str(os.getpid())
    command = ["docker", "run", "--rm", "--network", "none", "--name", name,
               "--user", f"{os.getuid()}:{os.getgid()}", "--mount", f"type=bind,src={root},dst={mounted}"]
    for key, value in variables.items():
        command += ["-e", f"{key}={value}"]
    command += ["--entrypoint", mounted + "/.contest/openroad-build/bin/openroad", provenance["image_id"],
                "-threads", str(provenance["threads"]), "-exit", mounted + "/opt-code/mls_v2/replay_timing.tcl"]
    started = time.monotonic()
    run_container(command, target.with_suffix(".log"), name, 600)
    timing = Timing(target / "mls_timing.tsv")
    if timing.version != 3:
        raise ValueError("Replay produced stale timing")
    return dict(metrics=timing.metrics, annotation=timing.annotation, coverage=timing.coverage(),
                timing_model=timing.model, timing_sha256=sha256(target / "mls_timing.tsv"),
                runtime_seconds=time.monotonic()-started, directory=str(target))


def comparisons(record, archived):
    from run import assess
    samples = {int(k): [r["metrics"] for r in v] for k, v in record["official"].items() if k.isdigit() and v}
    noise = max((tns_noise(v) for v in samples.values()), default=0)
    record["observed_tns_noise_ns"] = noise
    rows = []
    for trial in archived["trials"][1:]:
        index = trial["index"]
        parent = next(r["accepted_state"] for r in archived["rounds"] if index in r["trials"])
        row = dict(trial=index, parent=parent, net=trial["operations"][-1]["net"])
        row["original_grt_assessment"] = trial.get("assessment")
        for model in ("original", "corrected", "official"):
            if model == "original":
                a, b = archived["trials"][parent]["metrics"], trial["metrics"]
            elif model == "corrected":
                if str(index) not in record["replay"] or str(parent) not in record["replay"]:
                    continue
                a, b = record["replay"][str(parent)]["metrics"], record["replay"][str(index)]["metrics"]
                before = dict(archived["trials"][parent]["metrics"], **a, timing_model="flat_v3")
                after = dict(trial["metrics"], **b, timing_model="flat_v3")
                row["corrected_grt_assessment"] = assess(before, after, load_config())
            else:
                if index not in samples or parent not in samples:
                    continue
                assessment = assess_official(samples[parent], samples[index], noise)
                row["official_assessment"] = assessment
                a, b = assessment["current"], assessment["trial"]
            row[model] = {k: b[k]-a[k] for k in ("tns_ns", "wns_ns")}
        rows.append(row)
    record["comparisons"] = rows
    def rank(values):
        ordered = sorted(values)
        return [(ordered.index(v) + len(ordered)-1-ordered[::-1].index(v))/2 for v in values]
    statistics = {}
    for parent in sorted({r["parent"] for r in rows}):
        group = [r for r in rows if r["parent"] == parent and "official" in r]
        models = {}
        for model in ("original", "corrected"):
            available = [r for r in group if model in r]
            predicted = [r[model]["tns_ns"] for r in available]
            observed = [r["official"]["tns_ns"] for r in available]
            models[model] = dict(count=len(available),
                direction_agreements=sum((a > noise) == (b > noise) and (a < -noise) == (b < -noise)
                                         for a, b in zip(predicted, observed)),
                spearman_tns=(correlation(rank(predicted), rank(observed))
                              if len(set(predicted)) > 1 and len(set(observed)) > 1 else None))
        statistics[str(parent)] = models
    record["ranking_statistics_by_parent"] = statistics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="mls_v2_audit32_20261202")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--archive", default="mls_v2_20260914")
    parser.add_argument("--stage", choices=("first", "all", "replay"), default="all")
    parser.add_argument("--official-threads", type=int, choices=range(1, 33), default=32)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=1,
                        help="Independent official evaluations; search itself remains serial")
    parser.add_argument("--reuse-replay", type=Path, help="Reuse hash-verified corrected STA from a previous checkpoint")
    args = parser.parse_args()
    root = args.root.resolve()
    work = root / ".contest/mls_v2/experiments" / args.label
    work.mkdir(parents=True, exist_ok=True)
    checkpoint = work / "experiment.json"
    archived = json.loads((root / "output/bp_fe" / args.archive / "mls_plan.json").read_text())
    provenance = environment(root, "bp_fe", int(os.environ.get("MLSV2_THREADS", 8)))
    provenance["official_threads"] = args.official_threads
    record = json.loads(checkpoint.read_text()) if checkpoint.exists() else dict(
        schema_version=1, label=args.label, provenance=provenance, replay={}, official={}, failures=[])
    if record["provenance"] != provenance:
        raise ValueError("Resume environment differs from recorded environment")
    evaluator = OfficialEvaluator(root, "bp_fe", dict(provenance, threads=args.official_threads))
    cfg = load_config()
    if args.reuse_replay and not record["replay"]:
        previous = json.loads(args.reuse_replay.read_text())
        if any(previous["provenance"][k] != provenance[k] for k in ("image_id", "threads", "input_sha256")):
            raise ValueError("Replay environment differs")
        for key, item in previous["replay"].items():
            if sha256(Path(item["directory"])/"mls_timing.tsv") != item["timing_sha256"]:
                raise ValueError("Reused replay has changed")
            if Timing(Path(item["directory"])/"mls_timing.tsv").version != 3:
                raise ValueError("Cannot reuse old timing model")
        record["replay"] = previous["replay"]
        record["replay_origin"] = str(args.reuse_replay.resolve())
    for trial in archived["trials"]:
        key = str(trial["index"])
        source = root / "output/bp_fe" / trial["label"]
        hashes = {n: sha256(source / n) for n in ("5_1_grt.odb", "mls_merged.spef", "mls_collapse.tcl")}
        if key not in record["replay"]:
            print(f"Replay STA {key}", flush=True)
            record["replay"][key] = dict(replay(root, source, work / f"sta-{int(key):03d}", provenance, cfg), artifacts=hashes)
            save(checkpoint, record)
        elif record["replay"][key]["artifacts"] != hashes:
            raise ValueError("Archived replay input changed")
    schedule = [("0", 2), ("6", 2), ("4", 1), ("v1_smoke", 1)]
    if args.stage == "all":
        schedule += [(str(i), 1) for i in range(1, 13) if i not in (4, 6)]
    if args.stage == "replay":
        schedule = []
    sources = {}
    for key, repeats in schedule:
        samples = record["official"].setdefault(key, [])
        source = root / "output/bp_fe" / ("mls_v1_smoke" if key == "v1_smoke" else archived["trials"][int(key)]["label"])
        sources[key] = source
        for existing in samples:
            validate_result(existing, evaluator.environment, submission_hashes(source))
    record.setdefault("execution", []).append(dict(jobs=args.jobs, started_unix=time.time(), stage=args.stage))
    save(checkpoint, record)
    # Complete the six reference measurements before expanding to other trials.
    for group in (schedule[:4], schedule[4:]):
        if not group:
            continue
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for wave in range(max(n for _, n in group)):
                pending = {}
                for key, repeats in group:
                    count = len(record["official"][key])
                    if count < repeats:
                        print(f"Official DRT {key}, repeat {count+1}/{repeats}", flush=True)
                        task = pool.submit(evaluator.evaluate, sources[key], f"{args.label}-{key}-r{count+1}", 1800, force=True)
                        pending[task] = key
                errors = []
                for task in as_completed(pending):
                    key = pending[task]
                    try:
                        result = task.result()
                    except Exception as error:
                        record["failures"].append(dict(trial=key, error=str(error)))
                        errors.append(str(error))
                    else:
                        record["official"][key].append(result)
                        save(checkpoint, record)
                        comparisons(record, archived)
                        print(f"Official {key}: {result['metrics']}", flush=True)
                    save(checkpoint, record)
                if errors:
                    raise RuntimeError("Official evaluations failed: " + "; ".join(errors))
        if group == schedule[:4]:
            record["completed_stage"] = "first" if args.stage != "replay" else "replay"
            save(checkpoint, record)
    comparisons(record, archived)
    record["completed_stage"] = args.stage
    save(checkpoint, record)
    print(f"Completed {args.stage}: {checkpoint}", flush=True)


if __name__ == "__main__":
    main()
