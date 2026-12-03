import json
from collections import Counter
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artifacts import run_container, save
from official import OfficialEvaluator, assess_official, choose_official, read_metrics
from run import Runner, select_candidates, snapshot
from config import load_config
from experiment import comparisons
from test_mls_v2 import FakeOfficial, metrics


def official(**changes):
    return dict(dict(case="case", legal=True, legality_error_count=0, tns_ns=-10,
                     wns_ns=-1, drc=5, drt_wirelength_um=100, hbt_count=2,
                     hbt_excess_count=0, evaluator_runtime_seconds=1), **changes)


def report(directory, **changes):
    directory.mkdir(parents=True)
    save(directory/"metrics.json", official(**changes))
    save(directory/"legality.json", dict(legal=True, errors=[]))
    (directory/"route_connectivity.rpt").write_text("phase\tafter_extraction\nchecked_nets\t100\nfailed_nets\t0\nnet\treason\n")


class OfficialTests(unittest.TestCase):
    def test_partial_archive_statistics_skip_pending_samples(self):
        archive = dict(trials=[dict(index=0, metrics=metrics()),
                               dict(index=1, metrics=metrics(tns_ns=-8), operations=[dict(net='n')])],
                       rounds=[dict(accepted_state=0, trials=[1])])
        record = dict(official={'0': [dict(metrics=official())], '1': [], '6': []}, replay={})
        comparisons(record, archive)
        self.assertEqual(record['observed_tns_noise_ns'], 0)
        self.assertNotIn('official', record['comparisons'][0])
        record['official']['1'].append(dict(metrics=official(tns_ns=-8)))
        comparisons(record, archive)
        self.assertEqual(record['comparisons'][0]['official']['tns_ns'], 2)
        self.assertEqual(record['comparisons'][0]['parent'], 0)

    def test_strict_guards_noise_and_ties(self):
        base = [official(tns_ns=-10), official(tns_ns=-9)]
        self.assertFalse(assess_official(base, [official(tns_ns=-8)])['accepted'])
        self.assertTrue(assess_official(base, [official(tns_ns=-7)])['accepted'])
        for extra in (dict(wns_ns=-1.01), dict(drc=6), dict(drt_wirelength_um=101)):
            self.assertFalse(assess_official(base, [official(tns_ns=-7, **extra)])['accepted'])
        self.assertFalse(assess_official(base, [official(tns_ns=-7), official(tns_ns=-11)])['accepted'])
        self.assertEqual(choose_official(base, [(3, [official(tns_ns=-7)]), (2, [official(tns_ns=-7)])]), 2)

    def test_reports_require_legality_connectivity_finite_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"r"
            report(path)
            self.assertEqual(read_metrics(path)['tns_ns'], -10)
            (path/"route_connectivity.rpt").write_text("phase\tafter_extraction\nchecked_nets\t100\nfailed_nets\t1\n")
            with self.assertRaises(ValueError):
                read_metrics(path)
            (path/"route_connectivity.rpt").unlink()
            with self.assertRaises(OSError):
                read_metrics(path)

    def test_cache_requires_artifacts_environment_and_intact_reports_and_force_repeats(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"submission"
            source.mkdir()
            for name in ("5_1_grt.odb", "route.guide"):
                (source/name).write_text("data")
            provenance = dict(image_id="sha256:fixed", input_sha256={"i": "h"}, threads=8)
            def execute(command, log, name, timeout, env):
                self.assertEqual(env['OPEN3DBENCH_CONTEST_IMAGE'], "sha256:fixed")
                report(Path(command[-1]))
            with patch("official.run_container", side_effect=execute) as run:
                evaluator = OfficialEvaluator(root, "case", provenance)
                first = evaluator.evaluate(source, "test", 100)
                self.assertTrue(evaluator.evaluate(source, "test", 100)['cache_hit'])
                self.assertEqual(run.call_count, 1)
                evaluator.evaluate(source, "test", 100, force=True)
                self.assertEqual(run.call_count, 2)
                (source/"mls_net_map.json").write_text("{}")
                entry = evaluator.evaluate(source, "test", 100)
                self.assertEqual(run.call_count, 3)
                (Path(entry['report'])/"legality.json").write_text("{}")
                evaluator.evaluate(source, "test", 100)
                self.assertEqual(run.call_count, 4)
                changed = OfficialEvaluator(root, "case", dict(provenance, threads=4))
                changed.evaluate(source, "test", 100)
                self.assertEqual(run.call_count, 5)
                self.assertNotEqual(first['cache_key'], entry['cache_key'])
                cached = changed.cache/(changed.evaluate(source, 'test', 100)['cache_key']+'.json')
                damaged = json.loads(cached.read_text())
                damaged['report_sha256'] = {}
                save(cached, damaged)
                changed.evaluate(source, 'test', 100)
                self.assertEqual(run.call_count, 6)

    def test_timeout_removes_container_and_waits_for_client(self):
        with tempfile.TemporaryDirectory() as tmp, patch("artifacts.subprocess.Popen") as popen, patch("artifacts.subprocess.run") as cleanup, patch("artifacts.os.killpg") as kill:
            process = popen.return_value
            process.wait.side_effect = [subprocess.TimeoutExpired("docker", 1), 0]
            process.poll.return_value = None
            with self.assertRaises(subprocess.TimeoutExpired):
                run_container(["docker"], Path(tmp)/"log", "owned-container", 1)
            self.assertEqual(cleanup.call_args.args[0], ["docker", "rm", "-f", "owned-container"])
            kill.assert_called_once()

    def test_diversity_and_least_tested_net_before_utility(self):
        ps = [dict(id=n+str(i), net=n, utility=u, operation="insert")
              for n, i, u in [("a", 1, 100), ("a", 2, 99), ("b", 1, 1), ("c", 1, 2), ("d", 1, 0)]]
        queue = select_candidates(ps, set(), Counter(), 3, [])
        self.assertEqual([p['net'] for p in queue], ['a', 'c', 'b'])
        queue = select_candidates(ps, set(), Counter(a=1, b=1, c=1), 3, [])
        self.assertEqual([p['net'] for p in queue], ['d', 'a', 'c'])

    def test_old_timing_snapshot_cannot_enter_new_search(self):
        from test_mls_v2 import timing_file
        with tempfile.TemporaryDirectory() as tmp:
            timing_file(Path(tmp)/"mls_timing.tsv", {'e': -1}, [])
            with self.assertRaisesRegex(ValueError, 'Stale timing model'):
                snapshot(tmp, load_config())


class LoopTests(unittest.TestCase):
    def exercise(self, tmp, official_values, final_fail=False, candidate_fail=False, baseline_fail=False):
        class FakeRunner(Runner):
            def provenance(self):
                self.report['provenance'] = {}

            def trial(self, operations, role):
                i = len(self.report['trials'])
                out = self.work/f'state{i}'
                out.mkdir()
                for name in ('5_1_grt.odb', 'route.guide', 'mls_net_map.json'):
                    (out/name).write_text(str(i))
                (out/'fake_metrics.json').write_text(json.dumps(metrics(tns_ns=official_values[i])))
                item = dict(index=i, output=str(out), operations=operations, status='validated',
                            metrics=metrics(tns_ns=-10-i, slew_violations=i))
                self.report['trials'].append(item)
                return item

        class Oracle(FakeOfficial):
            def evaluate(self, submission, label, remaining, force=False):
                if baseline_fail or (candidate_fail and Path(submission).name == 'state1'):
                    raise RuntimeError('official legality/connectivity/timeout failure')
                if final_fail and force and Path(submission).name != 'state0':
                    raise RuntimeError('independent verification failed')
                return super().evaluate(submission, label, remaining, force)

        candidates = [dict(id=f'p{i}', net=f'n{i}', utility=1, predicted={}, operation='insert',
                           sites=[[0, 0], [64, 0]], sink_pins=[['s', 'A']]) for i in range(1, 4)]
        with patch('run.OfficialEvaluator', Oracle), patch('run.Planner') as planner, patch('run.compare_feedback', return_value={}):
            planner.return_value.run.return_value = dict(candidates=candidates, hbt_limit_proxy=100)
            runner = FakeRunner(tmp, 'case', 'result', load_config(overrides={'max_rounds': 1, 'max_trials': 3, 'official_boundary_ns': 0.0}))
            runner.run()
        return runner

    def test_grt_rejections_still_receive_official_evaluation_same_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = self.exercise(tmp, [-10, -8, -7, -9])
            trials = runner.report['trials']
            self.assertTrue(all(t['official_runs'] for t in trials))
            self.assertTrue(all(t['parent_trial'] == 0 for t in trials[1:]))
            self.assertTrue(all(not t['grt_assessment']['accepted'] for t in trials[1:]))
            self.assertEqual(runner.report['final_trial'], 2)
            self.assertEqual((Path(tmp)/'output/case/result/mls_net_map.json').read_text(), '2')

    def test_final_verification_failure_rolls_back_to_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = self.exercise(tmp, [-10, -8, -7, -9], final_fail=True)
            self.assertEqual(runner.report['final_trial'], 0)
            self.assertEqual(runner.report['trials'][2]['status'], 'reverted')
            self.assertEqual((Path(tmp)/'output/case/result/5_1_grt.odb').read_text(), '0')

    def test_failed_candidate_keeps_parent_and_evaluates_remaining_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = self.exercise(tmp, [-10, -8, -7, -9], candidate_fail=True)
            self.assertEqual(runner.report['trials'][1]['status'], 'failed')
            self.assertEqual(runner.report['final_trial'], 2)
            self.assertEqual(runner.report['trials'][2]['parent_trial'], 0)

    def test_failed_baseline_never_publishes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, 'Baseline official evaluation failed'):
                self.exercise(tmp, [-10, -8, -7, -9], baseline_fail=True)
            self.assertFalse((Path(tmp)/'output/case/result').exists())


if __name__ == '__main__':
    unittest.main()
