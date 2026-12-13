#!/usr/bin/env python3
"""Audit existing official results and build the report tables; never run EDA jobs."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "opt-code/mls_v3"))
from legacy import (assess_official, conservative, identity, samples, sha256, state_key,
                    submission_hashes, validate_result)


def read(path):
    return json.loads(path.read_text())


def relative(path):
    return str(Path(path).resolve().relative_to(ROOT))


def audit(work, destination):
    study = read(work / "study.json")
    history = read(work / "history.json")
    evidence = destination / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    source_hashes = {relative(work / "study.json"): sha256(work / "study.json")}
    checks, rows, stages, environments = {}, [], [], {}
    all_samples = set()

    def check_run(run, artifacts):
        # Checks legality, extracted physical connectivity, environment, and
        # the recorded SHA-256 of all three mandatory official report files.
        case = run["environment"]["case"]
        provenance = study["provenance"][case]
        expected = dict(case=case, image_id=provenance["image_id"],
                        input_sha256=provenance["input_sha256"], threads=32,
                        protocol="contest-evaluate-v1")
        validate_result(run, expected, artifacts)
        environment_id = identity(expected)
        environments[environment_id] = expected
        key = relative(run["report"])
        all_samples.add(key)
        if key not in checks:
            checks[key] = dict(environment_id=environment_id, artifacts=artifacts,
                               metrics=run["metrics"], report_sha256=run["report_sha256"],
                               cache_hit=run.get("cache_hit", False))
        return key

    def retain_run(run, artifacts):
        key = check_run(run, artifacts)
        target = evidence / Path(run["report"]).name
        target.mkdir(exist_ok=True)
        for name in sorted(run["report_sha256"]):
            shutil.copyfile(Path(run["report"]) / name, target / name)
        checks[key]["snapshot"] = str(target.relative_to(destination))
        return key

    def retain_state(state):
        assert state_key(state["operations"]) == state["id"]
        assert submission_hashes(state["output"]) == state["artifacts"]
        reports = [retain_run(run, state["artifacts"]) for run in state["official_runs"]]
        assert len(reports) == len(set(reports)), "Repeated cache entries are not independent measurements"
        return reports

    for item in study["experiment_matrix"]:
        case, arm = item["case"], item["arm"]
        path = work / "cases" / case / arm / "search.json"
        if not path.exists():
            stages.append(dict(case=case, arm=arm, budget=item["budget"],
                               evaluated_candidates=0, status="not_started"))
            continue
        record = read(path)
        source_hashes[relative(path)] = sha256(path)
        completed = study["stages"].get(case + "/" + arm)
        if completed:
            assert sha256(path) == completed["search_sha256"]
        baseline = record["states"][record["baseline"]]
        if not any(row["case"] == case and row["arm"] == "baseline" for row in rows):
            rows.append(dict(case=case, arm="baseline", **conservative(samples(baseline)),
                             hbt_count=baseline["official_runs"][0]["metrics"]["hbt_count"],
                             repeats=len(samples(baseline)), new_candidates=0,
                             reports=retain_state(baseline)))
        candidates = []
        for sid in record["new_candidates"]:
            state = record["states"][sid]
            runs = [check_run(r, state["artifacts"]) for r in state.get("official_runs", [])]
            candidates.append(dict(id=sid, reports=runs, status=state["status"],
                                   assessment=state.get("baseline_assessment")))
        details = dict(case=case, arm=arm, budget=item["budget"], status=record["status"],
                       evaluated_candidates=sum(bool(c["reports"]) for c in candidates),
                       candidates=candidates)
        rankings = []
        for ranking_path in sorted((path.parent / "rankings").glob("*.json")):
            ranking = read(ranking_path)
            source_hashes[relative(ranking_path)] = sha256(ranking_path)
            rankings.append(dict(source=relative(ranking_path),
                                 productive_nets=ranking["productive_nets"],
                                 candidates=len(ranking["candidates"]),
                                 coverage=ranking["coverage"]))
        details["rankings"] = rankings
        if record.get("winner"):
            winner = record["states"][record["winner"]]
            assert record["status"] == "completed" and completed
            assessment = assess_official(samples(baseline), samples(winner))
            assert not winner["operations"] or assessment["accepted"]
            assert submission_hashes(record["published"]) == winner["artifacts"]
            row = dict(case=case, arm=arm, **conservative(samples(winner)),
                       hbt_count=winner["official_runs"][0]["metrics"]["hbt_count"],
                       repeats=len(samples(winner)), new_candidates=len(record["new_candidates"]),
                       winner=winner["id"],
                       operations=[{k: op[k] for k in ("operation", "net", "sink_pins", "sites",
                                   "fanout", "migrated_sinks", "model", "proxy_unavailable") if k in op}
                                   for op in winner["operations"]],
                       reports=retain_state(winner), assessment=assessment)
            rows.append(row)
            details["wall_seconds"] = record["finished_unix"] - record["created_unix"]
            details["grt_seconds"] = sum(record["states"][sid].get("grt_runtime_seconds", 0)
                                         for sid in record["new_candidates"])
        else:
            # Preserve the unfinished transfer experiment as a negative result.
            for sid in record["new_candidates"]:
                state = record["states"][sid]
                for run in state.get("official_runs", []):
                    retain_run(run, state["artifacts"])
        stages.append(details)

    controls = {name: conservative(values) for name, values in history["controls"].items() if values}
    historical_states = []
    for state in history["states"]:
        historical_states.append(dict(id=state["id"], reports=retain_state(state)))
    assert any(conservative(samples(s)) == controls["v2"] for s in history["states"]), \
        "Historical v2 table row has no matching verified official state"
    source_hashes[relative(work / "history.json")] = sha256(work / "history.json")
    source_hashes[relative(work / "frozen_config.json")] = sha256(work / "frozen_config.json")
    result = dict(as_of=datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
                  git_head=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                  study_status=study["status"], study_stage=study["stage"], study_error=study.get("error"),
                  completed_stages=len(study["stages"]), planned_stages=len(study["experiment_matrix"]),
                  source_sha256=source_hashes, frozen_config=read(work / "frozen_config.json"),
                  rows=rows, stages=stages, historical_controls=controls,
                  historical_states=historical_states,
                  verified_unique_official_reports=len(all_samples), official_reports=checks,
                  environments=environments,
                  note="Existing official measurements only; this script launches no routing or evaluation.")
    (destination / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")

    # The source table uses the same audited values as the portable JSON.
    lookup = {(r["case"], r["arm"]): r for r in rows}
    base = lookup["bp_fe", "baseline"]
    lines = [r"\begin{tabular}{lrrrrrrrr}", r"\toprule",
             r"Configuration & New candidates & TNS (ns) & $\Delta$TNS (ns) & WNS (ns) & DRC & DRT WL ($\mu$m) & HBTs & Repeats\\",
             r"\midrule"]
    labels = [("Baseline", base, "0", "2"),
              ("MLS v2 (historical)", controls["v2"], "--", "--")]
    for arm, label in [("coverage", "v3 coverage control"), ("cold", "v3 full, cold start"),
                       ("warm", "v3 full, warm start")]:
        row = lookup["bp_fe", arm]
        labels.append((label, row, str(row["new_candidates"]), str(row["repeats"])))
    for label, row, budget, repeats in labels:
        gain = row["tns_ns"] - base["tns_ns"]
        hbt = str(row["hbt_count"]) if "hbt_count" in row else "--"
        lines.append(f"{label} & {budget} & {row['tns_ns']:.2f} & {gain:+.2f} & "
                     f"{row['wns_ns']:.5f} & {row['drc']} & "
                     f"{row['drt_wirelength_um']:.2f} & {hbt} & {repeats} " + r"\\")
    lines.extend([r"\bottomrule", r"\end{tabular}"])
    (destination / "results_table.tex").write_text("\n".join(lines) + "\n")
    print(json.dumps(dict(verified_reports=len(all_samples), completed_stages=len(study["stages"]),
                          study_status=study["status"], rows=len(rows)), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path,
                        default=ROOT / ".contest/mls_v3/experiments/mls_v3_20261203")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    audit(args.work.resolve(), args.output.resolve())
