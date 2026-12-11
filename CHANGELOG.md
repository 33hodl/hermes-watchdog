# Changelog

Everything here was found by running the plugin on a real Desktop client, not by
reading the code. Each fix is one behaviour that made a click look like a no-op.

## Unreleased

- **A repair is verified again on Hermes 1.0.** Hermes 1.0 dispatches *every* manual
  `cronjob run` to the background and no longer reads
  `gateway.session_context._SESSION_ASYNC_DELIVERY`, so the rerun came back as
  "rerun requested" and the incident stayed open: the cycle reported `failed` although
  the job would have run. `repair._cron_api` and `demo._run_sync` now call core's own
  inline executor `_execute_job_now` first — the function `cronjob` itself uses when the
  background pool is unavailable — and keep the contextvar as a fallback for older
  cores. Covered by `tests/test_repair_inline.py`.

## Unreleased (docs)

- `docs/ui-page.png` shows the 0.10.1 page. No code change.

## 0.10.1

- **The version in the footer is the real version.** It came from a constant inside
  `plugin.js`, which drifted: an install of 0.10.0 still printed `watchdog 0.9.4`. The page
  now prints `version` from `/status`, read out of `plugin.yaml`, and a test fails if the
  JS constant and the manifest disagree. No behaviour change.

## 0.10.0

- **Every row says which button ends it.** A card now carries one line of instruction:
  "Press Ask Hermes to fix it… or Done" for a job that broke, "Press Clear…" for a row that
  is only noise. The person no longer has to infer it.
- **Watchdog's own check no longer counts as something that needs you.** Incidents whose job
  does not exist, or whose failure is Watchdog's own check tripping during a restart, are
  listed under "Nothing of yours is broken here" with a Clear button, and are excluded from
  the headline, the status-bar chip and `counts.needs_you` (`counts.self_checks` counts them).
- **One card per job.** Core mints an incident per error signature, so one job failing twice
  produced two identical-looking cards; cards are now grouped by job and Done closes every
  incident in the group.
- 67 tests.

## 0.9.6

- **The manifest version is correct again.** 0.9.5 shipped `plugin.yaml` at `0.5.6` while its
  tag and catalog entry said 0.9.5, so an install displayed a number lower than the
  version it replaced. No code changed.

## 0.5.6

- **README: the private contextvar is disclosed again.** The 0.5.5 note was written
  into CHANGELOG.md and dropped from README.md, so the README a reader installs from
  never mentioned it. There is now a "Limits and footprint" section that names
  `gateway.session_context._SESSION_ASYNC_DELIVERY` (set by `repair.py` and
  `demo.py` for the synchronous rerun), says it is outside the published plugin API,
  and says a rename fails loudly instead of reporting an unverified fix. It also
  states the demo's on-disk footprint and what it leaves behind if interrupted.
- **README, page and incident steps: Done means quiet for good.** Core has no
  `acked` state, `open_incidents()` never returns a closed row, and
  `set_incident_state` refuses every transition on a closed row — so
  `reopen_recurring()` could never fire. Nothing claimed by a test could happen.
  The dead helper and its call in `repair.cycle()` are gone, and the copy now says
  what core does: that exact error stays silent, and only a *different* error mints
  a new incident. Seven tests cover it, including that no closed row can surface as
  open and that the README keeps both disclosures.

## 0.5.5

- **The demo writes into the profile you are looking at.** `demo.py` read
  `os.environ["HERMES_HOME"]`, which is pinned when Hermes starts; in a process that
  serves several profiles the demo could drop its script into the wrong one. It now
  asks `hermes_constants.get_hermes_home` (context-local override first), falling
  back to the env var only when core does not expose the helper. Two tests cover it.
- **README: the private flag is named as private.** The synchronous rerun path sets
  core's `gateway.session_context._SESSION_ASYNC_DELIVERY`; the README now says that
  name is outside the published plugin API and may change without notice.
- **README: the demo's footprint is spelled out.** The demo writes a no-agent cron
  job and an executable script (mode 0755) under `$HERMES_HOME/scripts`; both are
  removed at the end, and if Hermes stops mid-demo both stay behind and are named so
  the owner can delete them.

## 0.5.4

- **A rerun now actually runs before it is verified.** `builtin-rerun-timeout` queued the
  job for the next scheduler tick and then verified immediately, so the usual honest
  answer was "steps ran but the failure is still open" — the pane reported a failed fix
  for a repair that would have worked. The step now runs the job synchronously (the same
  stateless-channel path `hermes cron run` uses) and reports the verdict it saw.
- **An old resolution is no longer counted as this attempt's repair.** Verification
  accepted any `resolved` incident, including one that recovered before the watchdog
  touched it. It now requires the resolution to be at or after the attempt start.
- **"Show me a fix" — a real demo on a throwaway job.** A fresh install has an empty
  repair list, so the pane proved nothing. The button creates a job, breaks it, repairs
  it with the same cycle the tools use, deletes the job, and tags the ledger row `demo`
  so it is excluded from the health counts.

- **A repaired row now shows its proof.** The pane said "Fixed" and stopped there, so the
  one thing this plugin is about — *what Hermes's own record says happened* — was invisible
  in the UI. The ledger detail is now a sentence with the authority and the time
  (`core marked it resolved at 05:43 — Hermes's own run record`, or
  `the next run succeeded at 09:41 — ...`), and the pane renders it under the outcome.

## 0.5.3

- **The install line, the docs and the catalog pin now name the same commit.** A reviewer
  reading the entry, the README's install command and the release saw three different
  SHAs; the docs commit that corrected the UI table left the pin behind. This release is
  that head, so "what you read" and "what you install" are one commit.

## 0.5.2

- **The dashboard stops 500-ing on a checkout without core.** The ledger imported the
  host's `plugins.plugin_storage` unguarded, so `/status` raised `ModuleNotFoundError`
  on any bare checkout — every CI run, and any reviewer running the route tests. It now
  falls back to a plugin-local ledger file under `plugin-data/`, the same degradation
  `_data_dir()` already had, so the pane shows "no repairs yet" instead of an error.

## 0.6.0

An incident row now answers the four questions a person actually has, instead of
saying a failure happened and inviting them to hide it:

- **What happened** — the job's name, when it failed, and Hermes's own error text
  (or, when Hermes stored none, that the run's output is the only detail).
- **Already tried** — the repairs Watchdog ran on this incident and how each ended.
- **Why it stopped** — job deleted, no repair rule matches, today's attempts used up,
  or the matching repair did not hold. Different reasons, different next steps.
- **What to do** — numbered steps with the literal commands: `hermes cron show`,
  `tail -n 40 <output file>`, `hermes cron run`, `hermes cron pause`, then `Ack`.

`Try the fix again` only appears when the job still exists. The detail opens by
itself on rows that need you, and stays folded otherwise. Wording is generated
server-side (`sources.explain_incident`) and covered by four tests.

## 0.5.1

- **The status-bar chip is a signal now, not a label.** It appears only when at least
  one incident needs a look (`● watchdog 2`), and disappears when everything is fine.
  A permanent "watchdog" with no number told you nothing and cost a status-bar slot;
  the sidebar row remains the always-present door.

## 0.5.0

Review asks from the catalog maintainer, all four closed:

- **A model-authored `check` step can no longer reach the host.** `check` runs an
  argv, so `watchdog_runbooks(action="save")` refuses any playbook containing one —
  it is accepted only from a playbook file the user writes (or a built-in). The
  unattended `on_session_end` path therefore cannot execute model-authored commands.
- **`check` runs with a minimal environment** — `PATH`, `HOME`, `LANG`, plus the
  variables that step names. Provider keys no longer reach the command.
- **Playbook ids are validated** against `^[A-Za-z0-9_-]{1,64}$` (a backslash could
  still escape the folder before).
- **Repo hygiene:** `docs/triage_open_prs.py` and `docs/closed-prs-2026-11-05.md`
  removed — not part of the plugin.

## 0.4.2

- **"Preview only" actually removed.** 0.4.1's edit missed the line (a one-character
  mismatch), so the button survived while the fold-out fix landed — hence a page
  that looked half-updated. Replaced with the one-line explanation under the button.

## 0.4.1

- **"Preview only" removed.** A dry run is the agent's tool (`watchdog_repair` with
  `dry_run`); a second button on the page only asked the operator to choose between
  two things they cannot tell apart.
- **The explainer is a real fold-out.** Its summary sat inside a wrapper, so the
  browser hoisted it and printed a default "Details" label beside it.

## 0.4.0

- **"Checked N ago"** next to the health line, from a stamp the cycle writes — "All
  clear" with no time is unfalsifiable.
- **Repairs are grouped per job** (latest outcome, number of attempts) instead of a
  chronological feed, which is what invited the double-count.
- **"How this works" collapses** behind its own summary: onboarding, not furniture.

## 0.3.x

- 0.3.2: a bare job id is not a name — rows read "A job that no longer exists".
- 0.3.1: removed the duplicated all-clear copy, one line per step, repeated attempts
  collapsed, repairs in plain words (Fixed / Handed to you / Could not fix).
- 0.3.0: numbered how-it-works panel; "Check everything now" / "Preview only".

## 0.3.0

- **A numbered "how this works" panel** on the page: what Watchdog does, why only
  Hermes's own record counts as a repair, and why you only see what it could not
  fix.
- **Plainer controls**: "Check everything now", "Preview only", and an empty state
  that says every scheduled job ran clean.

## 0.2.0

- **A hand-off closes itself after a day.** An incident Watchdog already handed over,
  with no newer failure, is closed in Hermes by the next cycle instead of sitting in
  the counter until someone clicks something.
- **Plain language on the page.** No failure-type jargon, no incident ids in the row:
  the pane says "It was stopped before it finished — the machine slept, or Hermes
  restarted", the header says "1 needs a look", and the buttons are "Fix now" and
  "Hide this".

## 0.1.8

- **An incident already handed over is not escalated again.** Pressing Repair on a
  `needs you` row used to append an identical `escalated` line every time; it now
  reports `already handed to you — Ack it when handled`.
- **The UI tells a stale gateway apart from a refusal.** A `404` on `/ack` now says
  "plugin build is not loaded in the gateway yet — restart the gateway", instead of
  implying the cron store refused.

## 0.1.7

- **An incident whose job was deleted now closes itself.** Core closes an incident
  when its job recovers; a deleted job never recovers, so the incident stayed open
  forever and both Repair and Ack were refused. The cycle detects a missing job
  (paused counts as existing, unreadable job list closes nothing) and closes it
  through core's own ack.

## 0.1.6

- **Ack says why it failed.** `POST /ack` returns core's reason — id not in the
  store, store unavailable, or refused — and the toast shows it. The incident id is
  printed next to the failure-type badge so a report is actionable.

## 0.1.5

- **Ack is on every open incident row**, not only ones that reached `alerted`.
  Closing an incident you have handled should not depend on a state flag.
- `escalated` / `skipped` entries carry `handed_over`, so the toast distinguishes
  "handed to you" from "handed to you, but Hermes refused the record".

## 0.1.4

- **`POST /ack`** closes an incident through core's `ack_incident` — quiet until the
  same error returns.
- Incidents carry their **job name**, and a handed-off row states the next step.

## 0.1.3

- **A budget skip is a hand-off, not silence.** Pressing Repair with the day's
  attempts spent returned no attempts, so the toast said "nothing open, nothing to
  do" while the pane listed an open incident.

## 0.1.2

- **Escalation marks core's incident `alerted`**, and `needs_you` is counted
  separately from `open_incidents`.
- Toasts state what happened: `2 repaired · 1 need you`, `1 to repair, 0 to hand to
  you`, or `nothing open, nothing to do`.

## 0.1.1

- **Sidebar page and nav row** (`/watchdog`). A docked pane only appears in layouts
  that have a right zone, and plugin panes get no ⌘K toggle, so the fleet view was
  unreachable on some layouts.
- The status-bar chip opens the page.

## 0.1.0

- First release: playbook repairs (rerun / pause / check / escalate), verification
  against Hermes's own incident and execution records, a durable attempt ledger with
  a per-incident daily budget, an `on_session_end` hook, three tools, a `/watchdog`
  command, a Desktop pane + chip, and a bundled skill.
