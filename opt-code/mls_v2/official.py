"""Fixed official DRT/RCX/STA oracle and conservative acceptance policy."""
import json
import math
import os
from pathlib import Path
import re
import time
import uuid

from artifacts import identity, run_container, save, sha256

QUALITY = ("tns_ns", "wns_ns", "drc", "drt_wirelength_um")
REPORT_FILES = {"metrics.json", "legality.json", "route_connectivity.rpt"}


def validate_result(entry, environment, artifacts):
    report = Path(entry["report"])
    if (entry["environment"] != environment or entry["artifacts"] != artifacts
            or set(entry["report_sha256"]) != REPORT_FILES
            or any(sha256(report/n) != h for n, h in entry["report_sha256"].items())):
        raise ValueError("Official result environment, artifacts or report hashes differ")
    metrics = read_metrics(report)
    if metrics.get("case") != environment["case"] or metrics != entry["metrics"]:
        raise ValueError("Official result metrics differ from the recorded sample")
    return metrics


def submission_hashes(directory):
    directory = Path(directory)
    result = {name: sha256(directory / name) for name in ("5_1_grt.odb", "route.guide")}
    mapping = directory / "mls_net_map.json"
    result["mls_net_map.json"] = sha256(mapping) if mapping.exists() else None
    return result


def read_metrics(report):
    """An existing metrics.json alone is not proof of a successful evaluation."""
    report = Path(report)
    metrics = json.loads((report / "metrics.json").read_text())
    legality = json.loads((report / "legality.json").read_text())
    if (metrics.get("legal") is not True or metrics.get("legality_error_count") != 0
            or legality.get("legal") is not True or legality.get("errors") != []):
        raise ValueError("Official evaluation did not confirm legality")
    connectivity = {}
    for line in (report / "route_connectivity.rpt").read_text().splitlines():
        fields = line.split("\t")
        if len(fields) == 2:
            connectivity[fields[0]] = fields[1]
    if (connectivity.get("phase") != "after_extraction" or connectivity.get("failed_nets") != "0"
            or int(connectivity.get("checked_nets", "0")) <= 0):
        raise ValueError("Official evaluation did not confirm extracted connectivity")
    for name in (*QUALITY, "hbt_count", "hbt_excess_count", "evaluator_runtime_seconds"):
        value = metrics[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"Invalid official metric {name}")
    for name in ("drc", "hbt_count", "hbt_excess_count"):
        if metrics[name] < 0 or int(metrics[name]) != metrics[name]:
            raise ValueError(f"Invalid official count {name}")
    if metrics["drt_wirelength_um"] < 0 or metrics["evaluator_runtime_seconds"] < 0:
        raise ValueError("Negative official length or runtime")
    return metrics


def conservative(samples):
    if not samples:
        raise ValueError("No official samples")
    return {name: (min if name in ("tns_ns", "wns_ns") else max)(m[name] for m in samples)
            for name in QUALITY}


def tns_noise(samples):
    return max(m["tns_ns"] for m in samples) - min(m["tns_ns"] for m in samples)


def assess_official(current, trial, noise_ns=0.0):
    """No WNS/DRC/WL trade; TNS improvement must exceed observed repeat range."""
    before = {name: (max if name in ("tns_ns", "wns_ns") else min)(m[name] for m in current)
              for name in QUALITY}
    after = conservative(trial)
    noise = max(noise_ns, tns_noise(current), tns_noise(trial))
    delta = {name: after[name] - before[name] for name in QUALITY}
    reasons = []
    if delta["tns_ns"] <= noise + 1e-9:
        reasons.append("official_tns_not_above_noise")
    if delta["wns_ns"] < -1e-9:
        reasons.append("official_wns_guard")
    if delta["drc"] > 0:
        reasons.append("official_drc_guard")
    if delta["drt_wirelength_um"] > 1e-9:
        reasons.append("official_wirelength_guard")
    return dict(accepted=not reasons, reasons=reasons, measured=delta,
                current=before, trial=after, tns_noise_ns=noise)


def choose_official(current, trials, noise_ns=0.0):
    allowed = []
    for index, samples in trials:
        assessment = assess_official(current, samples, noise_ns)
        if assessment["accepted"]:
            m = assessment["trial"]
            allowed.append((m["tns_ns"], m["wns_ns"], -m["drc"], -m["drt_wirelength_um"], -index, index))
    return max(allowed)[-1] if allowed else None


class OfficialEvaluator:
    def __init__(self, root, case, provenance, timeout=1800):
        self.root, self.case = Path(root).resolve(), case
        self.timeout = timeout
        self.environment = dict(image_id=provenance["image_id"], case=case,
                                input_sha256=provenance["input_sha256"],
                                threads=provenance["threads"], protocol="contest-evaluate-v1")
        self.environment_id = identity(self.environment)
        self.cache = self.root / ".contest/mls_v2/official_cache"

    def evaluate(self, submission, label, remaining, force=False):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}", label):
            raise ValueError("Invalid evaluation label")
        started = time.monotonic()
        submission = Path(submission).resolve()
        hashes = submission_hashes(submission)
        key = identity(dict(environment=self.environment, artifacts=hashes))
        cached = self.cache / (key + ".json")
        if not force and cached.exists():
            try:
                entry = json.loads(cached.read_text())
                metrics = validate_result(entry, self.environment, hashes)
                return dict(entry, metrics=metrics, cache_hit=True,
                            runtime_seconds=time.monotonic() - started)
            except (ValueError, KeyError, OSError, TypeError):
                pass
        run_id = uuid.uuid4().hex[:12]
        report = self.root / "reports" / self.case / (label + "-eval-" + run_id)
        log = report.with_suffix(".log")
        log.parent.mkdir(parents=True, exist_ok=True)
        container_name = "mlsv2-eval-" + run_id
        env = dict(os.environ, OPEN3DBENCH_ROOT=str(self.root), CASE_NAME=self.case,
                   OPEN3DBENCH_CONTEST_IMAGE=self.environment["image_id"],
                   MLSV2_THREADS=str(self.environment["threads"]), MLSV2_CONTAINER_NAME=container_name)
        command = ["bash", str(Path(__file__).with_name("run_evaluate.sh")), str(submission), str(report)]
        try:
            run_container(command, log, container_name, min(self.timeout, remaining), env)
            metrics = read_metrics(report)
            if metrics.get("case") != self.case:
                raise ValueError("Official report case mismatch")
            if submission_hashes(submission) != hashes:
                raise ValueError("Submission changed during evaluation")
        except Exception as error:
            save(log.with_suffix(".failed.json"), dict(error=str(error), log=str(log), report=str(report),
                 environment=self.environment, artifacts=hashes, runtime_seconds=time.monotonic()-started))
            raise
        result = dict(cache_key=key, environment=self.environment, environment_id=self.environment_id,
                      artifacts=hashes, report=str(report), log=str(log), metrics=metrics,
                      report_sha256={n: sha256(report / n) for n in sorted(REPORT_FILES)},
                      cache_hit=False, runtime_seconds=time.monotonic() - started)
        save(cached, result)
        return result
