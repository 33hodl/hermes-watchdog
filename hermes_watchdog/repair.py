"""The repair cycle: observe -> match -> act (bounded) -> verify -> record.

One cycle never invents work. It only touches incidents Hermes already recorded as
open, runs at most one playbook per incident, and stops inside a hard budget so a
watchdog can never itself become the runaway job.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from typing import Any, Dict, List, Optional

from . import ledger, playbooks, sources

log = logging.getLogger(__name__)

AUTO_CLOSE_AFTER_SECONDS = 86400

MAX_JOBS_PER_CYCLE = 5          # hard cap on incidents touched in one cycle
MAX_CYCLE_SECONDS = 120.0       # whole-cycle wall clock budget


def _cron_api(action: str, job_id: str, synchronous: bool = False) -> Dict[str, Any]:
    """Hermes's own cron tool — same path the CLI's ``hermes cron run`` uses.

    ``synchronous`` forces the run to finish inside this call. Hermes 1.0 prefers
    background dispatch for *every* manual run and no longer reads the legacy
    ``gateway.session_context._SESSION_ASYNC_DELIVERY`` contextvar, so that trick is
    kept only as a fallback: the primary path calls core's own inline executor
    (``_execute_job_now``) directly — the same function ``cronjob`` itself uses when
    the background pool is unavailable. Verification is only worth anything if the
    job actually ran.
    """
    from tools.cronjob_tools import cronjob
    token = None
    try:
        if synchronous:
            # Primary: core's inline executor (claim + run + record on this thread).
            try:
                from cron import jobs as cron_jobs
                from tools.cronjob_tools import _execute_job_now

                job = cron_jobs.get_job(job_id)
                if job:
                    res = _execute_job_now(job)
                    return {
                        "success": bool(res.get("success")),
                        "error": res.get("error"),
                        "job": {
                            "job_id": job_id,
                            "executed": bool(res.get("claimed")),
                            "execution_success": bool(res.get("success")),
                        },
                    }
            except Exception as exc:  # noqa: BLE001 - fall through to the tool path
                log.debug("watchdog: inline rerun unavailable (%s); using tool path", exc)
            # Fallback for older cores: the stateless-channel contextvar.
            try:
                from gateway.session_context import _SESSION_ASYNC_DELIVERY

                token = _SESSION_ASYNC_DELIVERY.set(False)
            except Exception:  # noqa: BLE001 - absent on newer cores
                token = None
        return json.loads(cronjob(action=action, job_id=job_id))
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        if token is not None:
            try:
                _SESSION_ASYNC_DELIVERY.reset(token)
            except Exception:  # noqa: BLE001 - never let a reset break a repair
                pass


def _run_step(step: Dict[str, Any], job_id: str) -> Dict[str, Any]:
    """Execute one playbook step. Never raises; returns a step record."""
    verb = step.get("verb")
    if verb == "rerun_job":
        result = _cron_api("run", job_id, synchronous=True)
        job = result.get("job") or {}
        if job.get("executed"):
            verdict = "succeeded" if job.get("execution_success") else "failed"
            return {"verb": verb, "ok": True, "detail": f"reran the job: {verdict}"}
        return {
            "verb": verb,
            "ok": bool(result.get("success", True)),
            "detail": str(result.get("error") or result.get("message") or "rerun requested")[:300],
        }
    if verb == "pause_job":
        result = _cron_api("pause", job_id)
        return {
            "verb": verb,
            "ok": bool(result.get("success", True)),
            "detail": str(result.get("error") or "paused")[:300],
        }
    if verb == "check":
        argv: List[str] = list(step.get("argv") or [])
        timeout = float(step.get("timeout") or 30)
        try:
            # Minimal child environment: a check needs PATH/HOME/LANG, not every
            # provider key Hermes holds. A step may name extra variables explicitly.
            env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
            for key, value in (step.get("env") or {}).items():
                if isinstance(key, str) and isinstance(value, str):
                    env[key] = value
            proc = subprocess.run(  # noqa: S603 - argv list, no shell, user-authored file
                argv, capture_output=True, text=True, timeout=timeout, check=False, env=env,
            )
            tail = (proc.stdout or proc.stderr or "").strip().splitlines()
            return {
                "verb": verb,
                "ok": proc.returncode == 0,
                "detail": f"exit {proc.returncode}" + (f": {tail[-1][:200]}" if tail else ""),
            }
        except FileNotFoundError:
            return {"verb": verb, "ok": False, "detail": f"command not found: {argv[0] if argv else ''}"}
        except subprocess.TimeoutExpired:
            return {"verb": verb, "ok": False, "detail": f"check timed out after {timeout:.0f}s"}
        except Exception as exc:  # noqa: BLE001
            return {"verb": verb, "ok": False, "detail": f"{type(exc).__name__}: {exc}"}
    if verb == "escalate":
        return {"verb": verb, "ok": True, "detail": "escalated to operator"}
    return {"verb": str(verb), "ok": False, "detail": "unknown verb"}


def _verified(job_id: str, incident_id: str, started_at: float) -> bool:
    """Did the failure actually stop? Core's own record is the only authority.

    Primary signal: the incident left the open states (core resolves it when the job
    recovers). Secondary: the job's latest execution finished successfully after this
    attempt started. Nothing else counts as a repair.
    """
    try:
        for inc in sources._incidents():  # noqa: SLF001 - read-only view
            if (inc.get("id") or inc.get("incident_id")) != incident_id:
                continue
            if str(inc.get("state")) in {"resolved", "closed"}:
                # A resolution that predates this attempt proves nothing: the job may
                # have recovered on its own before the watchdog touched it.
                stamp = _ts(inc.get("resolved_at") or inc.get("last_seen_at"))
                if stamp >= started_at - 1:
                    return True
            break
    except Exception as exc:  # noqa: BLE001
        log.debug("watchdog: verify via incidents failed: %s", exc)
    try:
        latest = sources._latest_execution(job_id)  # noqa: SLF001
        if latest and str(latest.get("status")) in {"success", "completed", "ok"}:
            finished = latest.get("finished_at") or latest.get("started_at") or ""
            if _ts(finished) >= started_at - 1:
                return True
    except Exception as exc:  # noqa: BLE001
        log.debug("watchdog: verify via executions failed: %s", exc)
    return False


def _evidence(job_id: str, incident_id: str, started_at: float) -> str:
    """The proof, in words a person can read: what Hermes's record says happened.

    `_verified` answers yes/no; the pane and the ledger need the sentence. Same two
    authorities, same order, so the sentence can never disagree with the verdict.
    """
    try:
        for inc in sources._incidents():  # noqa: SLF001 - read-only view
            if (inc.get("id") or inc.get("incident_id")) != incident_id:
                continue
            if str(inc.get("state")) in {"resolved", "closed"}:
                stamp = _ts(inc.get("resolved_at") or inc.get("last_seen_at")) or time.time()
                if stamp >= started_at - 1:
                    return f"core marked it resolved at {_clock(stamp)}"
            break
    except Exception as exc:  # noqa: BLE001
        log.debug("watchdog: evidence via incidents failed: %s", exc)
    try:
        latest = sources._latest_execution(job_id)  # noqa: SLF001
        if latest and str(latest.get("status")) in {"success", "completed", "ok"}:
            finished = latest.get("finished_at") or latest.get("started_at") or ""
            stamp = _ts(finished)
            if stamp >= started_at - 1:
                return f"the next run succeeded at {_clock(stamp)}"
    except Exception as exc:  # noqa: BLE001
        log.debug("watchdog: evidence via executions failed: %s", exc)
    return ""


def _clock(ts: float) -> str:
    """Local wall-clock HH:MM — the time the person watching would have seen."""
    try:
        return time.strftime("%H:%M", time.localtime(float(ts)))
    except Exception:  # noqa: BLE001
        return ""


def _ts(value: Any) -> float:
    """Best-effort ISO-8601 -> epoch; 0.0 when unparseable."""
    if not value:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    try:
        from datetime import datetime, timezone
        text = str(value).replace("Z", "+00:00")
        return datetime.fromisoformat(text).astimezone(timezone.utc).timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def _record_cycle(data_dir: Optional[Path], report: Dict[str, Any]) -> None:
    """Stamp the cycle so the page can say when it last looked."""
    if not data_dir:
        return
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "last_cycle.json").write_text(
            json.dumps({
                "checked_at": time.time(),
                "dry_run": bool(report.get("dry_run")),
                "repaired": len(report.get("repaired") or []),
                "need_you": len(report.get("escalated") or []) + len(report.get("skipped") or []),
            }),
            encoding="utf-8",
        )
    except Exception as exc:  # noqa: BLE001 - a missing stamp must not fail a repair
        log.debug("watchdog: could not record cycle time: %s", exc)


def last_cycle(data_dir: Optional[Path]) -> Optional[Dict[str, Any]]:
    """When this plugin last ran a cycle, or None."""
    if not data_dir:
        return None
    try:
        return json.loads((data_dir / "last_cycle.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def cycle(
    job_id: Optional[str] = None,
    dry_run: bool = False,
    data_dir=None,
    max_incidents: int = MAX_JOBS_PER_CYCLE,
) -> Dict[str, Any]:
    """Run one repair cycle. Returns a report the tools, pane and digest all share."""
    started = time.time()
    # Nothing to re-open: core treats "Done" as terminal for that error signature
    # (see sources.ack), so a repeat of the SAME text stays silent and only a
    # different error raises a new incident. The page says exactly that.
    snap = sources.snapshot(job_id=job_id)
    books = playbooks.all_playbooks(data_dir)
    names = {j["job_id"]: j["name"] for j in snap["jobs"]}
    report: Dict[str, Any] = {
        "dry_run": dry_run,
        "health": snap["health"],
        "counts": snap["counts"],
        "upstream": snap["upstream"],
        "repaired": [],
        "failed": [],
        "escalated": [],
        "skipped": [],
        "stale": [],
        "attempts": [],
    }

    incidents = snap["incidents"][: max(1, min(int(max_incidents), 50))]
    for inc in incidents:
        if time.time() - started > MAX_CYCLE_SECONDS:
            report["skipped"].append({"incident_id": inc["incident_id"], "reason": "cycle budget spent"})
            continue
        job = inc["job_id"]
        name = names.get(job, job)
        if inc.get("state") == "alerted" and not dry_run:
            # A hand-off that nobody acted on for a day, with no newer failure, is
            # noise: close it in Hermes so the fleet counter tells the truth.
            last = ledger.last_attempt(inc["incident_id"])
            if last and last.get("outcome") == "escalated" and \
                    time.time() - float(last.get("started_at") or 0) >= AUTO_CLOSE_AFTER_SECONDS:
                closed, reason = sources.ack(inc["incident_id"])
                report["stale"].append({
                    "incident_id": inc["incident_id"],
                    "job_id": job,
                    "job_name": name,
                    "closed": closed,
                    "reason": "handed over a day ago with nothing new" + (
                        "" if closed else f" — could not close: {reason}"),
                })
                continue
            # Already handed to the operator: escalating again just stacks identical
            # ledger rows and nags on every click. Say so once instead.
            report["skipped"].append({
                "incident_id": inc["incident_id"],
                "job_id": job,
                "job_name": name,
                "handed_over": True,
                "reason": "already handed to you — Ack it when handled",
            })
            continue
        if sources.job_exists(job) is False:
            # Nothing to repair and nothing will ever recover it: the job is gone.
            closed, reason = sources.ack(inc["incident_id"])
            report["stale"].append({
                "incident_id": inc["incident_id"],
                "job_id": job,
                "job_name": name,
                "closed": closed,
                "reason": "job no longer exists" + ("" if closed else f" — could not close: {reason}"),
            })
            continue
        book = playbooks.match_playbook(inc, books, job_name=name)
        if book is None:
            handed = sources.mark_alerted(inc["incident_id"])
            report["escalated"].append(
                {"incident_id": inc["incident_id"], "job_name": name, "handed_over": handed,
                 "job_id": job, "reason": "no playbook matched"},
            )
            continue
        used = ledger.attempts_today(inc["incident_id"])
        if used >= book["max_attempts_per_day"]:
            # Out of attempts for today: core must say "needs you", not stay quiet
            # while the pane still shows an open incident.
            handed = sources.mark_alerted(inc["incident_id"])
            report["skipped"].append({
                "incident_id": inc["incident_id"],
                "job_name": name,
                "job_id": job,
                "handed_over": handed,
                "reason": f"daily limit reached ({used}/{book['max_attempts_per_day']} today)",
            })
            continue
        if dry_run:
            report["attempts"].append({
                "incident_id": inc["incident_id"],
                "job_name": name,
                "playbook": book["id"],
                "steps": [s["verb"] for s in book["steps"]],
                "outcome": "planned",
            })
            continue

        repair_id = ledger.start_attempt(
            inc["incident_id"], job, name, book["id"], book.get("source", ""),
        )
        step_records: List[Dict[str, Any]] = []
        escalated = False
        for step in book["steps"]:
            if time.time() - started > MAX_CYCLE_SECONDS:
                step_records.append({"verb": step["verb"], "ok": False, "detail": "cycle budget spent"})
                break
            rec = _run_step(step, job)
            step_records.append(rec)
            if step["verb"] == "escalate":
                escalated = True
                break
            if not rec["ok"]:
                break

        if escalated:
            handed = sources.mark_alerted(inc["incident_id"])
            outcome = "escalated"
            detail = ("handed to the operator (core incident marked alerted)" if handed
                      else "handed to the operator (core did not accept the state change)")
        elif step_records and all(r["ok"] for r in step_records):
            ok = _verified(job, inc["incident_id"], started)
            if ok:
                proof = _evidence(job, inc["incident_id"], started)
                outcome = "repaired"
                detail = (proof + " — Hermes's own run record") if proof else \
                    "verified by Hermes's own incident/execution record"
            else:
                outcome, detail = "failed", "steps ran but the failure is still open"
        else:
            outcome, detail = "failed", "a step failed"
        ledger.finish_attempt(repair_id, outcome, detail)

        entry = {
            "incident_id": inc["incident_id"],
            "job_id": job,
            "job_name": name,
            "playbook": book["id"],
            "steps": step_records,
            "outcome": outcome,
            "detail": detail,
        }
        report["attempts"].append(entry)
        report["repaired" if outcome == "repaired" else
               ("escalated" if outcome == "escalated" else "failed")].append(entry)

    report["duration_s"] = round(time.time() - started, 2)
    _record_cycle(data_dir, report)
    return report
