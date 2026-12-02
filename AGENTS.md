# Agent guide: launching OBI tasks from this repo

How coding agents (Claude Code, Cursor, Codex, …) run obi-one tasks in the staging cloud and test obi-one branches on the cloud workers. Claude Code also has the step-by-step skill [`.claude/skills/run-obi-task/SKILL.md`](.claude/skills/run-obi-task/SKILL.md). Run every command from the repository root.

## Repository layout

| Path | Role |
|------|------|
| `scripts/` | Shared code: `obi_launch` (generate through the UI endpoint; submit, follow and resume jobs; download results), `utils` (`RemoteTaskManager`, HTTP clients), `platform_token`, `paths` (`OUT_DIR`, `DATA_DIR`) |
| `tasks/<task>/run_*.py` | Task scripts, one folder per task: build a config, submit it, follow it |
| `campaigns/` | `run_campaigns_via_ui.py` (generate campaigns through the UI endpoint, launch every simulation, download everything), `relaunch_failed_simulations.py` (finish an interrupted run), `nest_campaigns.py` (NEST specs), `analyze_nest_campaign_results.py` (result checks) |
| `tools/cloud_dashboard.py` | Local web page to start and watch some task scripts |
| `bin/doctor.py` | Preflight (`make doctor`): the scripts' venv and which obi-one it imports, the obi-one checkout and service, tunnel, AWS session, tokens |
| `bin/launch.py`, `bin/job.py` | Launch an existing config and follow it; show a job's status or logs, or follow it |
| `bin/tunnel.sh` | `start` / `status` / `stop` the staging launch-system tunnel on `https://127.0.0.1:4444` (background, with keepalive) |
| `bin/serve_branch.sh` | `start <launch-sha> [port]` / `status` / `stop` a local obi-one service whose jobs run a given commit |
| `bin/make_branch_pin.sh`, `bin/cleanup_branch_pins.sh` | Push / list / delete the throwaway commit that makes workers install an obi-one feature commit |
| `data/`, `out/`, `legacy/` | Script inputs; outputs of every script (git-ignored); files no script uses |

Long-running processes write pid files and logs to `$OBI_SCRIPTS_STATE` (default `/tmp/obi-one-scripts`): `tunnel.log`, `service-<port>.log`, `service-<port>.ref`.

## Setup

```bash
make install          # .venv with the dependencies of uv.lock (obi-one from PyPI included)
make install-emodel   # only for tasks/emodel/run_emodel_optimization.py
```

Run scripts with `uv run <script>.py`. The scripts import the obi-one release pinned in `uv.lock`. To make them import an obi-one checkout instead (code that is not released yet), prefix the command with `PYTHONPATH=<absolute path of that checkout>`. Use the checkout of the feature branch you are testing: a checkout on another branch silently replaces the release with that branch's code. `make doctor` shows which obi-one the scripts import, and from which branch. There is no `OBI_ONE_DIR` variable in your shell unless you set it; write the path out.

## Tokens

There are two tokens; mixing them up is the most common failure.

- **Platform token**, for every obi-one and launch-system call (estimate, launch, job status). When a job is submitted, launch-system asks auth-manager for a token stored for the caller's login session: single-node jobs need a stored refresh token, cluster jobs a stored offline token. A token without one is rejected with `404 token_not_found`, which obi-one reports only as `500 Failed to submit task job`.
- **`obi_auth` token**, for entitycore (`entitysdk.Client`), via `obi_auth.get_token(environment="staging")`. It refreshes itself. On its own it is not a platform token: `platform_token.access_token()` refuses it.

**You normally don't need to ask the user for a token.** With neither `ACCESS_TOKEN` nor `ACCESS_TOKEN_FILE` set, `platform_token.access_token()` gets one from `obi_auth` in auth-manager mode (`get_token(token_provider="auth_manager")`). That exchanges a Keycloak login at auth-manager for a persistent token id (auth-manager stores the session's refresh token) and mints access tokens from it, refreshing them as they expire; launch-system accepts them for single-node jobs. Run `make login` once at the start: it prints the token's source and minutes left, never the token.

- The first time, and when the stored session ends, `obi_auth` needs a Keycloak login: a browser flow on this machine, which completes by itself when the browser has a staging session. On a machine without a browser, run `OBI_AUTH_MODE=daf make login` in the background and give the user the URL and code it prints.
- **Cluster jobs** (e.g. neurodamus on a cluster) need an offline token, which only a staging UI login stores. For those, ask the user to write the UI token to a file **in their own terminal**, not in the chat and not with a `!` command (both put the token into the conversation):

  > Please run this in your terminal, then paste the token from a staging UI login and press Enter: `read -rs T && umask 077 && printf '%s' "$T" > /tmp/obi_access_token && unset T`

  Then pass `ACCESS_TOKEN_FILE=/tmp/obi_access_token` (your shell calls don't share environment variables). It lasts about an hour. The file is read again on every request: when it expires during a run, `obi_launch` keeps waiting (it logs `waiting for a valid platform token`) and carries on once the user writes a new token to the same file.

Never print, commit or summarize a token; delete a token file when done.

## Services

Scripts launch tasks through an obi-one service, chosen by `OBI_ONE_URL`:

| Service | URL | Jobs run | Start it |
|---|---|---|---|
| Branch service | `http://127.0.0.1:8101` | the pin commit (branch code) | `bin/serve_branch.sh start <PIN_COMMIT>` |
| Local service | `http://127.0.0.1:8100` | the last release tag; the service itself runs the checkout's code | `make run-local` in an obi-one checkout |
| Deployed staging | `https://staging.cell-a.openbraininstitute.org/api/obi-one` | its release | nothing to start |

Every script picks the service the same way (`obi_launch.service_url()`): `OBI_ONE_URL` if set, else the branch service if it answers, else the local service. It logs the choice at the first launch, e.g. `obi-one service http://127.0.0.1:8101 (branch service of …: jobs run commit:4f081fdab1dd)`. When testing a branch, check that line, or set `OBI_ONE_URL=http://127.0.0.1:8101` so a stopped branch service fails instead of falling back to a local service that runs the release. `RemoteTaskManager` scripts with `obi_one_deployment="staging"` use deployed staging and need no local service. `make doctor` checks the same service; for a deployed-staging script run `OBI_ONE_URL=https://staging.cell-a.openbraininstitute.org/api/obi-one make doctor`.

## Standard workflow

Agents have no terminals: the tunnel and the service run in the background, started by the scripts, and survive the shell that started them. Stop them with the same scripts, which stop only pids from their own pid files. Never `pkill -f <script name>`: it also matches the shell running the command. For the same reason, wait for a background run on its pid (`while kill -0 <pid>; do sleep 15; done`) or on its log, not with `pgrep -f <script name>`.

```bash
make doctor                                   # what is missing?
bin/tunnel.sh start                           # launch-system on https://127.0.0.1:4444 (up to 60 s)
# a service: see Services, e.g. bin/serve_branch.sh start <PIN_COMMIT> (up to 180 s)
make login                                    # platform token through obi_auth (see Tokens)
make doctor                                   # expect "Ready to launch."
uv run tasks/<task>/run_<task>.py
```

If `bin/tunnel.sh start` says the AWS SSO session expired, ask the user to run `aws sso login --profile BastionUserAccess-staging` (it needs a browser), then retry.

To launch a config that already exists (e.g. one a previous run registered), or to look at a job:

```bash
uv run bin/launch.py circuit_simulation <simulation id> --expect circuit_simulation_nest_machine
uv run bin/job.py status <job id>     # exit 0 done, 2 still running, 1 failed
uv run bin/job.py logs <job id> --stderr --tail 80
uv run bin/job.py follow <job id>
```

## Testing an obi-one branch in the cloud

The worker clones obi-one at the `ref` the service submits (`tag:<release>` by default) and installs the task's `dependencies/*.txt`, whose obi-one line pins the last release wheel. To run branch code on the worker:

1. Get the full 40-character sha of the pushed feature commit: `git -C <feature checkout> rev-parse HEAD` (it must be on origin).
2. **Ask the user before this step**: it pushes a branch to the shared `openbraininstitute/obi-one` repository. `bin/make_branch_pin.sh <feature-sha>` pushes `tmp/e2e-<short-sha>`: the feature commit plus one commit that points the obi-one line of every `dependencies/*.txt` (or only the files named after the sha) at `git+…@<feature-sha>`. It works in a temporary worktree, never touches the feature branch, reuses an existing pin of the same commit, and prints `PIN_COMMIT=<sha>`.
3. `bin/serve_branch.sh start <PIN_COMMIT>` serves the checkout in `OBI_ONE_DIR` (default `../obi-one`), with jobs submitted as `ref=commit:<PIN_COMMIT>`. That checkout must be at the feature commit: `serve_branch.sh` and `make doctor` warn when it is not, since the service would then serve other code than the workers run. A checkout without `.venv` (e.g. a worktree) can use another one's interpreter: `OBI_ONE_PYTHON=/abs/path/to/obi-one/.venv/bin/python`.
4. Run the scripts against the branch service, with the branch's code where they build configs:

   ```bash
   B=/abs/path/to/feature/checkout
   # campaigns build ScanConfigs: they need the branch code
   OBI_ONE_URL=http://127.0.0.1:8101 PYTHONPATH=$B uv run campaigns/run_campaigns_via_ui.py --specs nest_campaigns --circuit-id <uuid> --stage --tag t1
   PYTHONPATH=$B uv run campaigns/analyze_nest_campaign_results.py out/campaigns/t1
   # a task script whose config exists in the release needs only the service
   OBI_ONE_URL=http://127.0.0.1:8101 uv run tasks/circuit_simplification/run_circuit_simplification_nest.py
   ```

   Add `PYTHONPATH=$B` to a task script too when its ScanConfig (or a block it uses) is new in the branch.
5. **When done testing, clean up**: `bin/serve_branch.sh stop`, `bin/tunnel.sh stop`, and delete the pin branches you created or reused for this test: `bin/cleanup_branch_pins.sh --yes <branch>...` (the `BRANCH=` that `make_branch_pin.sh` printed). Pins are throwaway: leave none behind on the shared repository, unless the user asked to keep one (e.g. to test the same commit again). Do not delete pin branches you did not create or reuse in this task; `bin/cleanup_branch_pins.sh` (no arguments) lists them, with their author, if you need to tell them apart. The script refuses `--yes` without names, only ever deletes `tmp/e2e-*` branches whose tip is a pin commit, and also removes the local copy of each.

## Simulation campaigns through the UI endpoint

To test what the UI does, post the ScanConfig as JSON to its `/generated/<name>-generate-grid` endpoint (`obi_launch.generate_via_ui`) and launch each generated Simulation as the generic `circuit_simulation`. Generating locally with `GridScanGenerationTask` skips the service's behavior: for example the service stages only a circuit's nodes, so a config that reads edge files works locally and fails in the UI.

`campaigns/run_campaigns_via_ui.py` does all of it for a spec module that defines `build(circuit_id, staged_circuit) -> dict[str, scripts.obi_launch.CampaignSpec]` (`--specs` takes a module of `campaigns` by name, e.g. `nest_campaigns`, or a dotted module path):

```bash
uv run campaigns/run_campaigns_via_ui.py --specs nest_campaigns --circuit-id <uuid> --stage --list   # campaigns and their simulation counts
uv run campaigns/run_campaigns_via_ui.py \
  --specs nest_campaigns --circuit-id <uuid> --stage --tag 1n [--campaigns step_sweep grid] [--generate-only]
uv run campaigns/relaunch_failed_simulations.py out/campaigns/1n
uv run campaigns/analyze_nest_campaign_results.py out/campaigns/1n
```

- **The circuit.** `--stage` downloads it into `out/campaigns/<tag>/circuit/` (reused on later runs); `--staged-circuit <circuit_config.json>` uses one you already have. `nest_campaigns` needs a NEST circuit (a `nest_point` population; `target_simulator=NEST`) with virtual projection populations. Two exist on staging, in the staging test project: `a4c9abd2-ecb0-4695-bae0-03721bb2b24a` (1 point neuron, VPM/POm/external projections) and `9f13514f-13ff-4b96-8851-c8ebfd37a94f` (8 point neurons with recurrent synapses). To make another, simplify a NEURON circuit with a NEST algorithm through a service: `OBI_ONE_URL=<service> CIRCUIT_ID=<neuron circuit> uv run tasks/circuit_simplification/run_circuit_simplification_nest.py`; the new circuit is under `simplified_circuits` in `out/circuit_simplification_nest/cloud/post_launch_summary.json`.
- **How many jobs.** `--list` prints every campaign with the number of simulations it would launch (refusal campaigns launch none) and the total, without registering anything; pick campaigns with `--campaigns` to stay within a budget.
- **Progress and results.** `out/campaigns/<tag>/summary.json` is rewritten after every submission and every finished job. Each campaign ends with an `ok=True|False` line, failures are listed under it, and the last line is `Summary: <path>`. The script exits 1 unless every campaign is ok; a refusal campaign is ok when the endpoint answered 400/422.
- **Interrupted or failed runs.** Run `relaunch_failed_simulations.py <out>/<tag>`, never the driver again: the driver regenerates (new entities), while the relaunch helper follows jobs that are still running or finished, downloads missing results, and launches only what never ran or ended in error.
- **Checks.** `analyze_nest_campaign_results.py` compares the downloaded reports with what each config asks for, reruns each config locally and compares, and checks current-clamp-only runs against an independent PyNEST reference. It exits 1 if any simulation has issues. The local rerun uses the obi-one the scripts import: when the cloud ran branch code, prefix it with the same `PYTHONPATH`.

Typical durations: generating a campaign 5-15 s; a small NEST simulation 1.5-2 min from launch to `done` (most of it queueing); 16 simulations at 8 in parallel about 8 minutes; a circuit simplification 1-2 min.

## Script pattern

Single-task scripts follow this shape:

```python
import logging

import obi_one as obi
from entitysdk import models
from obi_one.types import TaskType

from scripts.paths import OUT_DIR
from scripts.utils import RemoteTaskManager

OUTPUT_DIR = OUT_DIR / "<task_name>/cloud"


def create_config(manager):
    scan_config = obi.SomeScanConfig(...)
    grid_scan = obi.GridScanGenerationTask(
        form=scan_config, coordinate_directory_option="ZERO_INDEX", output_root=manager.output_dir
    )
    grid_scan.execute(db_client=manager.db_client)
    return grid_scan.single_configs[0].single_entity


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    manager = RemoteTaskManager(
        output_dir=OUTPUT_DIR,
        task_type=TaskType.some_task,
        subdomain="cell_a",                  # the staging test lab/project (obi_one.LAB_ID_STAGING_TEST)
        obi_one_deployment="local",          # OBI_ONE_URL; "staging" for the deployed service
        launch_system_deployment="staging",  # tunnel on :4444
        db_deployment="staging",
    )
    config = create_config(manager)
    manager.run_task(config_id=config.id)    # follows the job quietly; job.log in OUTPUT_DIR; raises unless done
```

- `RemoteTaskManager` reads the platform token on every request. `run_task` follows the job with `obi_launch` (quiet polling, tolerant of transient failures), writes `job.log` to the output dir, prints its tail, and raises unless the job ends `done`.
- Creating a `RemoteTaskManager` moves the previous run's outputs to `<output_dir>.previous` (one run back) rather than deleting them; the NEST branch scripts do the same.
- Build paths from `OUT_DIR` / `DATA_DIR`, not from `__file__`, so outputs land in the repo-level `out/`.
- To relaunch an existing config, use `bin/launch.py` rather than a script.

### Adding a new task script

1. Find the obi-one example notebook or scan config under `obi-one/examples/obi_one/scientific/tasks/<task>/`.
2. Mirror its `ScanConfig` + `GridScanGenerationTask` setup in `create_config()` (or, for simulation campaigns, write a spec module in `campaigns/` for `run_campaigns_via_ui.py`).
3. Look up `TaskType.<name>` in `obi-one/obi_one/types.py` and the task registration in `obi-one/app/mappings.py`.
4. Put it in `tasks/<task>/` as `run_<task_snake_case>.py`, write outputs under `OUT_DIR`, and use `CircuitFromID` (or another `*FromID`) so staging happens on the worker.

## Verifying results

A job ending `done` is not a check. Download the result (`obi_launch.download_result`) and compare it with what the config asks for (reports, neurons, frames, windows, units). For simulators that run locally, rerun the downloaded config against the locally staged circuit and compare; `analyze_nest_campaign_results.py` does that for NEST.

## Diagnosing failures

| Symptom | Likely cause | What to do |
|---------|--------------|------------|
| `500 Failed to submit task job` on launch | launch-system refused the job; obi-one hides why | The error includes launch-system's reply from the service log (`$OBI_SCRIPTS_STATE/service-<port>.log`, after `Job submission failed!`); for `make run-local` it is in that terminal's output |
| … whose reply is `404 token_not_found` | No token stored for the session: a plain Keycloak token, or a cluster job without a UI token | Unset ACCESS_TOKEN / ACCESS_TOKEN_FILE so obi_auth provides one; for cluster jobs, a staging UI token (see Tokens) |
| `401` on `/declared/task/...` | Platform token missing, expired or truncated | `make login`; `make doctor` shows the token's source and minutes left |
| `waiting for a valid platform token` while following | A token from ACCESS_TOKEN_FILE expired, or obi_auth needs a login | A new token in the same file, or `make login`; following resumes by itself |
| `Gave up following job …` / `JobFollowError` | Status requests kept failing (tunnel, service); the job may still run | `bin/tunnel.sh start` or restart the service, then `relaunch_failed_simulations.py` (campaigns) or `bin/job.py follow <job id>` |
| `Connection refused` to `127.0.0.1:4444` | Tunnel down (SSM closes idle sessions after ~20 min) | `bin/tunnel.sh start` (it keeps the tunnel alive from then on) |
| `404` from `/generated/<config>-generate-grid` | The service doesn't have that config (checkout on another branch, or an older release) | Serve the feature checkout; `make doctor` shows what the service serves |
| `500` from a `/generated/...` endpoint | The service failed generating the config | The traceback is in the service log; reproduce with the same payload (`payload.json`) |
| Job `error` with `502 Bad Gateway` from entitycore in its stderr | Transient staging error, often at job start | `relaunch_failed_simulations.py` or `bin/launch.py`; nothing to debug |
| Job `error` after staging the circuit | Worker-side failure (e.g. MOD compile) | `bin/job.py logs <job id> --stderr` |
| `ModuleNotFoundError` for a dependency or `scripts` | `.venv` missing or out of date, or another interpreter | `make install`, and run scripts with `uv run` |

Read the service log and the job log before calling the cluster broken.

## Agent checklist

- [ ] `make login` and `make doctor` report OK / "Ready to launch." (with the service the scripts will use)
- [ ] Branch tests: the user agreed to the pin push; the service runs the pin commit (`bin/serve_branch.sh status`) from the feature checkout
- [ ] Configs generated through the UI endpoint when testing what the UI does
- [ ] Final status checked (exit codes, `ok=` lines), results downloaded and compared with the config
- [ ] Full stderr shown for every failed job
- [ ] Cleanup: service and tunnel stopped, the pin branches of this test deleted (unless the user asked to keep them), token file removed
- [ ] No secrets in git, in logs you print, or in the conversation
- [ ] Changes to the repo itself: `make lint` and `make test` pass

## Tests and CI

`make test` runs the tests in `tests/` (about 2 s, offline: services, tokens and jobs are faked). They cover the parts that are easy to break and expensive to get wrong in the cloud: following and resuming jobs without launching them twice, waiting through an expired token, the token sources, the service choice, log redaction, `utils`, and an import of every script from its own folder. CI (`.github/workflows/ci.yml`) runs on every pull request and push to `main`: `uv sync --locked` (fails if `uv.lock` is out of date), `make lint`, a compile check and `make test`. When changing `scripts/` or `campaigns/`, add or update a test there.

## Logs and secrets

Scripts configure logging with `scripts.logs.setup_logging()`: INFO level, the HTTP clients (`httpx`, `httpx2`, `httpcore`) at WARNING, and every line passed through `scripts.logs.redact`, which replaces presigned-URL credentials (`X-Amz-Security-Token`, `Signature`, …) and bearer tokens with `<redacted>`. Saved and printed job logs are redacted too. Use `setup_logging()` in new scripts instead of `logging.basicConfig`; DEBUG logging of the HTTP clients would print presigned S3 URLs.

## What not to do

- Do not ask for a token in the chat or through a `!` command (use `make login`, or the user's own terminal); do not commit or print it.
- Do not pass a plain `obi_auth` Keycloak token as ACCESS_TOKEN; leave it unset and let `platform_token` use auth-manager.
- Do not push a pin branch without the user's agreement, nor push the dependency pin to a feature branch.
- Do not leave the pin branches of a finished test on the shared repository, nor delete pin branches you did not create or reuse.
- Do not rerun the campaign driver to retry launches; use the relaunch helper.
- Do not force-push or amend commits unless the user asks.
- Do not kill processes by name; use the `stop` commands.
