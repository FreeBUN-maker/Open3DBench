"""Reuse the frozen v2 interfaces without changing its files or configuration."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
V2 = ROOT / "opt-code/mls_v2"
sys.path.insert(0, str(V2))
from artifacts import identity, save, sha256
from common import v1, write_operations
from config import load_config, utility
from feedback import Resources, Timing, read_rc, read_segments
from official import (OfficialEvaluator, REPORT_FILES, assess_official, conservative,
                      read_metrics, submission_hashes, tns_noise, validate_result)
from planner import Planner, routed_cuts, signature
from run import assess, snapshot
from spef import read_spef


def settings(profile="full"):
    return dict(profile=profile, target_nets=32, beam_width=1 if profile == "coverage" else 3,
                batch_size=6, branch_sinks=32, min_free_gb=30,
                baseline_repeats=2, final_repeats=2, boundary_ns=1.0,
                base=load_config(overrides=dict(planner_seconds=1800, max_total_expansions=4000000,
                     max_expansions_per_path=10000, max_feedback_mb=32768,
                     sites_per_region=4, candidate_pairs_per_branch=8,
                     enable_route_tree_cuts=profile != "coverage")))


def state_key(operations):
    # Replay this same order too: OpenDB insertion order can influence routing.
    return identity([dict(net=p["net"], sink_pins=sorted(p["sink_pins"]), sites=p["sites"])
                     for p in operations])[:20]


def samples(state):
    return [r["metrics"] for r in state.get("official_runs", [])]


def score(state):
    m = conservative(samples(state))
    return (-m["tns_ns"], -m["wns_ns"], m["drc"], m["drt_wirelength_um"], state["id"])


def select_beam(states, baseline, width=3, noise=0):
    allowed = sorted((s for s in states if s.get("official_runs") and
                      assess_official(samples(baseline), samples(s), noise)["accepted"]), key=score)
    chosen, sets = [], set()
    for s in allowed:
        nets = tuple(sorted(p["net"] for p in s["operations"]))
        if nets not in sets:
            chosen.append(s)
            sets.add(nets)
        if len(chosen) == width:
            break
    for s in allowed:
        if len(chosen) >= width:
            break
        if s not in chosen:
            chosen.append(s)
    return chosen or [baseline]
