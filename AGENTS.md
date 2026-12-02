# Agent guide: launching OBI tasks from this repo

How coding agents (Claude Code, Cursor, Codex, …) run obi-one tasks in the staging cloud the way a human does: a local **obi-one** service, a **launch-system tunnel**, and a `run_*.py` script. Claude Code also has the step-by-step skill [`.claude/skills/run-obi-task/SKILL.md`](.claude/skills/run-obi-task/SKILL.md).

Read this before creating, editing or running task launch scripts.

## Repository layout

| Path | Role |
|------|------|
| `bin/doctor.py` | Preflight (`make doctor`): the scripts' venv and which obi-one it imports, the obi-one checkout a local service serves, service and the commit its jobs run, tunnel, AWS session, tokens. Run it first. |
| `bin/tunnel.sh` | `start` / `status` / `stop` the staging launch-system tunnel on `https://127.0.0.1:4444` (background, with keepalive) |
| `bin/serve_branch.sh` | `start <launch-sha> [port]` / `status` / `stop` a local obi-one service whose jobs run a given commit (runs `bin/serve_obi_one_branch.py`) |
| `bin/make_branch_pin.sh` | Push the throwaway commit that makes workers install an obi-one feature commit |
| `bin/cleanup_branch_pins.sh` | List / delete those throwaway branches |
| `obi_one_scripts/scripts/` | Shared code: `platform_token` (reads and checks the platform token), `obi_launch` (generate through the UI endpoint, estimate / launch / follow a job, download results), `utils` (`RemoteTaskManager`, HTTP clients for obi-one / launch-system / entitycore), `paths` (`OUT_DIR`, `DATA_DIR`) |
| `obi_one_scripts/tasks/<task>/run_*.py` | Task-specific scripts, one folder per task: build a config, submit it, poll it |
| `obi_one_scripts/campaigns/run_campaigns_via_ui.py` | Generic driver: generate campaigns through the UI endpoint, launch every simulation, download everything |
| `obi_one_scripts/campaigns/relaunch_failed_simulations.py` | Relaunch the failed or skipped simulations of a driver run |
| `obi_one_scripts/campaigns/nest_campaigns.py`, `obi_one_scripts/campaigns/analyze_nest_campaign_results.py` | NEST campaign specs for the driver, and their result checks (local rerun + independent reference) |
| `obi_one_scripts/tools/cloud_dashboard.py` | Local web page to start and watch some task scripts |
| `data/`, `legacy/` | Script inputs; files no script uses any more |
| `../obi-one/` | Sibling obi-one checkout (`OBI_ONE_DIR`), with its `.venv` (`OBI_ONE_PYTHON`) |
| `out/<task>/` | Outputs of every script, wherever it lives (git-ignored) |

Long-running processes write pid files and logs to `$OBI_SCRIPTS_STATE` (default `/tmp/obi-one-scripts`): `tunnel.log`, `service-<port>.log`, `service-<port>.ref`.

## Tokens

There are two tokens; mixing them up is the most common failure.

- **Platform token**, for every obi-one and launch-system call (estimate, launch, job status). Copy it from a staging UI login. launch-system looks up a token stored for that login session, so any other token is rejected with `404 token_not_found`, which obi-one reports only as `500 Failed to submit task job`. It lasts about an hour, so start long batches promptly. Provide it as `ACCESS_TOKEN`, or as a file named by `ACCESS_TOKEN_FILE`. An agent should use the file, because its shell calls do not share environment variables: ask the user to run `! umask 077; printf '%s' '<token>' > /tmp/obi_access_token` and pass `ACCESS_TOKEN_FILE=/tmp/obi_access_token`. The file is re-read on every call, so it can be replaced while a run is polling. `platform_token.access_token()` refuses an `obi_auth` token, a malformed one and an expired one with a message saying what to do.
- **`obi_auth` token**, for entitycore (`entitysdk.Client`), via `obi_auth.get_token(environment="staging")` with `TokenFromFunction`. It refreshes itself. Never use it for obi-one or launch-system calls.

Never commit, print or summarize a token. Delete the token file when done.

## Standard workflow

Agents have no terminals: the tunnel and the service run as background processes started by the scripts, which survive the shell that started them. Stop them with the same scripts (they stop only pids from their own pid files). Do not use `pkill -f <script name>`: it also matches the shell running the command. For the same reason, wait for a background run on its pid (`while kill -0 <pid>; do sleep 15; done`) or its log, not with `pgrep -f <script name>`.

Once per clone, install the locked dependencies (obi-one from PyPI included) into the repo's `.venv`; every script then runs with `uv run --locked`:

```bash
make install          # make install-emodel adds obi-one's emodel extra, for run_emodel_optimization.py
```

Then, from the repo root:

```bash
cd /path/to/obi-one-scripts
make doctor                         # what is missing?
bin/tunnel.sh start                         # launch-system on https://127.0.0.1:4444
bin/serve_branch.sh start <launch-sha>    # obi-one on http://127.0.0.1:8101 (see "Testing an obi-one branch")
ACCESS_TOKEN_FILE=/tmp/obi_access_token make doctor   # expect "Ready to launch."
ACCESS_TOKEN_FILE=/tmp/obi_access_token uv run --locked obi_one_scripts/tasks/<task>/run_<task>.py
```

To run a released obi-one instead of a branch, `cd ../obi-one && make run-local` serves on `:8100`; point scripts at it with `OBI_ONE_URL=http://127.0.0.1:8100` (`RemoteTaskManager` with `obi_one_deployment="local"` already does).

If `bin/tunnel.sh start` says the AWS SSO session expired, ask the user to run `! aws sso login --profile BastionUserAccess-staging`; it needs a browser.

## Testing an obi-one branch in the cloud

The worker clones obi-one at the `ref` the service submits (`tag:<release>` by default) and installs the task's `dependencies/*.txt`, whose obi-one line pins the last release wheel. To run branch code on the worker:

1. `bin/make_branch_pin.sh <feature-sha>` — pushes `tmp/e2e-<short-sha>`: the feature commit plus one commit that points the obi-one line of every `dependencies/*.txt` (or only the files named after the sha) at `git+…@<feature-sha>`. It works in a temporary worktree, never touches the feature branch, reuses an existing pin of the same commit, and prints `PIN_COMMIT=<sha>`.
2. `bin/serve_branch.sh start <PIN_COMMIT>` — serves `$OBI_ONE_DIR` (check out the feature branch there, or point `OBI_ONE_DIR` at a worktree of it) so that jobs are submitted with `ref=commit:<PIN_COMMIT>`. It prints the obi-one line of every dependency file of that commit, and warns if none installs from git.
3. Run a `obi_one_scripts/tasks/*/run_*_branch.py` script or `obi_one_scripts/campaigns/run_campaigns_via_ui.py`; they use `OBI_ONE_URL` (default `http://127.0.0.1:8101`).
4. When done: `bin/serve_branch.sh stop`, `bin/tunnel.sh stop`, and `bin/cleanup_branch_pins.sh` (list) / `bin/cleanup_branch_pins.sh --yes <branch>` (delete; only `tmp/e2e-*` branches whose tip is a pin commit are ever deleted).

A worktree has no `.venv`. To serve one, reuse another checkout's interpreter with `OBI_ONE_PYTHON=../obi-one/.venv/bin/python`; the code comes from `OBI_ONE_DIR` (`PYTHONPATH`). The service runs in the obi-one checkout's venv; the scripts run in this repo's `.venv` with the obi-one release of `uv.lock`. When a script needs the branch's code too (e.g. a ScanConfig that is not released yet), run it as `PYTHONPATH=$OBI_ONE_DIR uv run --locked <script>.py`; `make doctor` shows which obi-one the scripts import. `bin/doctor.py` warns when the installed versions differ from that checkout's `uv.lock`.

## Generate through the UI endpoint

Test what the UI does: post the ScanConfig as JSON to its `/generated/<name>-generate-grid` endpoint (`obi_launch.generate_via_ui`), then launch each generated Simulation as the generic `circuit_simulation`. Generating locally with `GridScanGenerationTask` skips the service's behavior: for example the service stages only a circuit's nodes, so a config that reads edge files works locally and fails in the UI.

`obi_one_scripts/campaigns/run_campaigns_via_ui.py` does all of it for a spec module that defines `build(circuit_id, staged_circuit) -> dict[str, obi_one_scripts.scripts.obi_launch.CampaignSpec]` (see `obi_one_scripts/campaigns/nest_campaigns.py`; `--specs` takes a module of `obi_one_scripts.campaigns` by name, or any dotted module path): generation (or the expected 400/422 refusal), download of every Simulation's assets, parallel launches with the task-type dispatch checked, result downloads, and a `summary.json`.

```bash
ACCESS_TOKEN_FILE=/tmp/obi_access_token uv run --locked obi_one_scripts/campaigns/run_campaigns_via_ui.py \
  --specs nest_campaigns --circuit-id <uuid> --staged-circuit out/.../circuit_config.json --tag 1n
ACCESS_TOKEN_FILE=/tmp/obi_access_token uv run --locked obi_one_scripts/campaigns/relaunch_failed_simulations.py out/campaigns/1n
```

`--generate-only` stops after generation; `relaunch_failed_simulations.py` relaunches the failed or skipped simulations of a run without generating again.

## Script pattern

Single-task cloud scripts follow this shape:

```python
import logging
import obi_one as obi
from entitysdk import models
from obi_one import LAB_ID_STAGING_TEST, PROJECT_ID_STAGING_TEST
from obi_one.types import TaskType

from obi_one_scripts.scripts.paths import OUT_DIR
from obi_one_scripts.scripts.utils import RemoteTaskManager

OUTPUT_DIR = OUT_DIR / "<task_name>/cloud"

# Always use the staging test lab/project from obi-one unless the user overrides.
DOMAINS = {"cell_a": {"virtual_lab_id": LAB_ID_STAGING_TEST, "project_id": PROJECT_ID_STAGING_TEST}}


def create_config(manager):
    scan_config = obi.SomeScanConfig(...)
    grid_scan = obi.GridScanGenerationTask(
        form=scan_config, coordinate_directory_option="ZERO_INDEX", output_root=manager.output_dir
    )
    grid_scan.execute(db_client=manager.db_client)
    return grid_scan.single_configs[0].single_entity


if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    manager = RemoteTaskManager(
        output_dir=OUTPUT_DIR,
        task_type=TaskType.some_task,
        subdomain="cell_a",
        obi_one_deployment="local",          # local obi-one on :8100
        launch_system_deployment="staging",  # tunnel on :4444
        db_deployment="staging",
        domains=DOMAINS,
    )
    config = create_config(manager)
    manager.run_task(config_id=config.id, activity_type=models.TaskActivity, check_mode="obi-one")
```

`RemoteTaskManager` reads the platform token through `obi_one_scripts.scripts.platform_token.access_token()`. Build paths from `OUT_DIR` / `DATA_DIR`, not from `__file__`, so outputs land in the repo-level `out/` whichever folder the script is in. To relaunch an existing config, skip `create_config` and pass its UUID to `run_task`.

### Adding a new task script

1. Find the obi-one example notebook or scan config under `obi-one/examples/obi_one/scientific/tasks/<task>/`.
2. Mirror its `ScanConfig` + `GridScanGenerationTask` setup in `create_config()` (or, for simulation campaigns, write a spec module in `obi_one_scripts/campaigns/` for `run_campaigns_via_ui.py`).
3. Look up `TaskType.<name>` in `obi-one/obi_one/types.py` and the task registration in `obi-one/app/mappings.py`.
4. Put it in `obi_one_scripts/tasks/<task>/` as `run_<task_snake_case>.py`, write outputs under `OUT_DIR`, use `CircuitFromID` (or another `*FromID`) so staging happens on the worker.

## Verifying results

A job ending `done` is not a check. Download the result (`obi_launch.download_result`) and compare it with what the config asks for (reports, neurons, frames, windows, units). For simulators that run locally, rerun the downloaded config against the locally staged circuit and compare: `obi_one_scripts/campaigns/analyze_nest_campaign_results.py` does both for NEST, plus an independent PyNEST reference for current-clamp-only runs.

## Diagnosing failures

| Symptom | Likely cause | What to do |
|---------|--------------|------------|
| `500 Failed to submit task job` on launch | launch-system refused the job; obi-one hides why | Read the reply in the service log: the line after `Job submission failed!` in `$OBI_SCRIPTS_STATE/service-<port>.log` (`obi_launch` prints it with the error) |
| … whose reply is `404 token_not_found` | Not a platform token (e.g. `obi_auth`), or its login session is gone | Get a fresh token from a staging UI login (see Tokens) |
| `401` on `/declared/task/...` | Platform token missing, expired or truncated | Same; `bin/doctor.py` shows the minutes left |
| `Connection refused` to `127.0.0.1:4444` | Tunnel down (SSM closes idle sessions after ~20 min) | `bin/tunnel.sh start` (it keeps the tunnel alive from then on) |
| Job `error` with `502 Bad Gateway` from entitycore in its stderr | Transient staging error, often at job start | `obi_one_scripts/campaigns/relaunch_failed_simulations.py`; nothing to debug |
| `500` from a `/generated/...` endpoint | The service failed generating the config (e.g. reading files it did not stage) | The traceback is in the service log; reproduce with the same payload (`payload.json`) |
| `ModuleNotFoundError` for a dependency or `obi_one_scripts` | The repo's `.venv` is missing or out of date, or the script was run with another interpreter | `make install`, and run scripts with `uv run --locked` |
| `MarkupError` while polling | `rich.print` chokes on `[...]` in stderr | Use `obi_launch.wait_for_job` / plain printing |
| Job `error` after staging the circuit | Worker-side failure (e.g. MOD compile) | Read the job's stderr (saved by `obi_launch.launch_and_wait` to the job log) |

Before blaming the cluster, read the service log and the job log.

## Agent checklist

- [ ] `make doctor` reports "Ready to launch." (with `ACCESS_TOKEN_FILE` set)
- [ ] Branch tests: the service runs the pin commit (`bin/serve_branch.sh status`), not the feature commit
- [ ] Configs generated through the UI endpoint when testing what the UI does
- [ ] Final job status checked, results downloaded and compared with the config
- [ ] Full stderr shown for every failed job
- [ ] Cleanup: service and tunnel stopped, pin branches listed for the user to delete, token file removed
- [ ] No secrets written to git or printed

## What not to do

- Do not commit `ACCESS_TOKEN`, token files, `.env` secrets or AWS credentials.
- Do not use an `obi_auth` token for obi-one or launch-system calls.
- Do not push the dependency pin to a feature branch; it lives only on `tmp/e2e-*` branches.
- Do not force-push or amend commits unless the user asks.
- Do not kill processes by name; use the `stop` commands.
- Do not delete pin branches the user may still need without asking.
