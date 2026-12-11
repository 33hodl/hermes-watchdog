"""Regression cover for the synchronous rerun path on Hermes 1.0.

Hermes 1.0 dispatches *every* manual ``cronjob run`` to the background
(``_try_dispatch_background_run``) and never reads the old
``gateway.session_context._SESSION_ASYNC_DELIVERY`` contextvar. A repair that
only set that contextvar therefore asked for an async rerun and could not
verify it inside the cycle: the incident stayed open and the cycle reported
``failed`` although the job would have run.

So the repair asks core's own inline executor (``_execute_job_now``) first —
the same function ``cronjob`` uses when the background pool is unavailable —
and keeps the contextvar as a fallback for older cores.
"""

from __future__ import annotations

import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hermes_watchdog import repair  # noqa: E402


def _fake_modules(*, execute=None, cronjob=None, job=True):
    """A minimal stand-in for the two core modules ``_cron_api`` reaches into."""
    calls = {"cronjob": 0}

    def default_cronjob(**kwargs):
        calls["cronjob"] += 1
        return json.dumps({"success": True, "job": {"executed": False}})

    cron_jobs = SimpleNamespace(get_job=lambda job_id: {"id": job_id} if job else None)
    cj_mod = SimpleNamespace(cronjob=cronjob or default_cronjob)
    if execute is not None:
        cj_mod._execute_job_now = execute
    tools_mod = SimpleNamespace(cronjob_tools=cj_mod)
    modules = {
        "cron": SimpleNamespace(jobs=cron_jobs),
        "cron.jobs": cron_jobs,
        "tools": tools_mod,
        "tools.cronjob_tools": cj_mod,
    }
    return modules, calls


class InlineRerunTests(unittest.TestCase):
    def test_synchronous_rerun_uses_the_inline_executor(self):
        seen = {}

        def execute(job):
            seen["job"] = job
            return {"claimed": True, "success": True}

        modules, calls = _fake_modules(execute=execute)
        with patch.dict(sys.modules, modules):
            out = repair._cron_api("run", "job-1", synchronous=True)

        self.assertEqual(seen["job"]["id"], "job-1")
        self.assertTrue(out["job"]["executed"])
        self.assertTrue(out["job"]["execution_success"])
        self.assertEqual(calls["cronjob"], 0, "the async tool path must not be used")

    def test_a_failed_rerun_stays_failed(self):
        def execute(job):
            return {"claimed": True, "success": False, "error": "still broken"}

        modules, _ = _fake_modules(execute=execute)
        with patch.dict(sys.modules, modules):
            out = repair._cron_api("run", "job-1", synchronous=True)

        self.assertTrue(out["job"]["executed"])
        self.assertFalse(out["job"]["execution_success"])

    def test_a_missing_inline_executor_falls_back_to_the_tool_path(self):
        def execute(job):
            raise AttributeError("_execute_job_now is gone")

        modules, calls = _fake_modules(execute=execute)
        with patch.dict(sys.modules, modules):
            out = repair._cron_api("run", "job-1", synchronous=True)

        self.assertEqual(calls["cronjob"], 1, "older cores must still get a rerun")
        self.assertFalse(out["job"]["executed"])

    def test_a_non_synchronous_call_never_touches_the_inline_executor(self):
        def execute(job):  # pragma: no cover - must not run
            raise AssertionError("pause must not run the job")

        modules, calls = _fake_modules(execute=execute)
        with patch.dict(sys.modules, modules):
            repair._cron_api("pause", "job-1")

        self.assertEqual(calls["cronjob"], 1)


if __name__ == "__main__":
    unittest.main()
