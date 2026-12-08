"""Fixed official evaluation; only the subprocess bookkeeping differs from v2."""
import json
import os
from pathlib import Path
import time
import uuid

from legacy import (OfficialEvaluator, REPORT_FILES, V2, identity, read_metrics,
                    save, sha256, submission_hashes, validate_result)
from runtime import execute


class Oracle(OfficialEvaluator):
    def __init__(self, root, case, provenance, jobs, timeout):
        super().__init__(root, case, provenance, timeout)
        self.jobs = Path(jobs)

    def evaluate(self, submission, label, remaining=None, force=False):
        started = time.time()
        submission = Path(submission).resolve()
        artifacts = submission_hashes(submission)
        key = identity(dict(environment=self.environment, artifacts=artifacts))
        cached = self.cache/(key+".json")
        if cached.exists() and not force:
            try:
                result = json.loads(cached.read_text())
                validate_result(result, self.environment, artifacts)
                if result['metrics']['hbt_excess_count'] or result['metrics']['hbt_count']>result['metrics']['hbt_free_limit']:
                    raise ValueError('Official HBT capacity exceeded')
                return dict(result, cache_hit=True, runtime_seconds=time.time()-started)
            except (ValueError, KeyError, OSError, TypeError):
                pass
        uid = uuid.uuid4().hex[:12]
        name = "mlsv3-eval-"+uid
        report = self.root/"reports"/self.case/(label+"-eval-"+uid)
        log = report.with_suffix(".log")
        env = dict(os.environ, OPEN3DBENCH_ROOT=str(self.root), CASE_NAME=self.case,
                   OPEN3DBENCH_CONTEST_IMAGE=self.environment["image_id"],
                   MLSV2_THREADS=str(self.environment["threads"]), MLSV2_CONTAINER_NAME=name,
                   ALLOW_UNVERIFIED_IMAGE="1")
        try:
            runtime = execute(["bash", str(V2/"run_evaluate.sh"), str(submission), str(report)],
                              log, self.jobs/(name+".json"), self.timeout, env, name)
            metrics = read_metrics(report)
            if metrics['hbt_excess_count'] or metrics['hbt_count']>metrics['hbt_free_limit']:
                raise ValueError('Official HBT capacity exceeded')
            if metrics["case"] != self.case or submission_hashes(submission) != artifacts:
                raise ValueError("Case or submission changed during official evaluation")
        except Exception as error:
            save(log.with_suffix(".failed.json"), dict(error=str(error), report=str(report),
                 artifacts=artifacts, runtime_seconds=time.time()-started))
            raise
        result = dict(cache_key=key, environment=self.environment, environment_id=self.environment_id,
                      artifacts=artifacts, report=str(report), log=str(log), metrics=metrics,
                      report_sha256={n:sha256(report/n) for n in sorted(REPORT_FILES)},
                      cache_hit=False, runtime_seconds=runtime, container=name)
        save(cached, result)
        return result
