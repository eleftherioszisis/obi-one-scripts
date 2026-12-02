# obi-one-scripts

Scripts and tools to launch [obi-one](https://github.com/openbraininstitute/obi-one) tasks in the staging cloud, and to test obi-one branches on the cloud workers. Agents: read [AGENTS.md](AGENTS.md) (Claude Code also has the `run-obi-task` skill).

## Layout

| Path | Contents |
|------|----------|
| `obi_one_scripts/` | The Python package; all the code below is in it |
| `obi_one_scripts/scripts/` | Shared code: `utils` (`RemoteTaskManager`, HTTP clients), `obi_launch` (generate through the UI endpoint, launch and follow jobs, download results), `platform_token`, `paths` |
| `obi_one_scripts/tasks/<task>/` | Task launch scripts, `run_*.py`: `circuit_extraction`, `circuit_simplification`, `circuit_simulation`, `emodel`, `ion_channel_modeling`, `single_neuron_simulation`, `morphology`, `em_synapse_mapping`, `extracellular_recording` |
| `obi_one_scripts/campaigns/` | `run_campaigns_via_ui.py` (generate campaigns through the UI endpoint and launch them), `relaunch_failed_simulations.py`, NEST specs and result checks |
| `obi_one_scripts/tools/` | `cloud_dashboard.py`, a local web page to start and watch task scripts |
| `bin/` | Command-line tools: `doctor.py` (preflight), `tunnel.sh`, `serve_branch.sh`, `make_branch_pin.sh`, `cleanup_branch_pins.sh`, `serve_obi_one_branch.py` |
| `data/` | Input files used by some scripts (e.g. `data/input_spikes/` for `run_circuit_simulation_plasticity_cloud.py`) |
| `legacy/` | Files no script uses any more (see [legacy/README.md](legacy/README.md)) |
| `out/` | Outputs of every script (git-ignored) |

## Setup

### 1. This repository

Requires [uv](https://docs.astral.sh/uv/). Clone the repository, then:
```
make install
```
This creates `.venv` with the locked dependencies (`uv.lock`), including obi-one from PyPI. Scripts then run with `uv run --locked <script>.py`. `make install-emodel` also installs obi-one's `emodel` extra, which only `run_emodel_optimization.py` needs. `make help` lists the other targets (`compile-deps`, `upgrade-deps`, `check-deps`, `doctor`, `lint`, `format`).

### 2. obi-one (only to run a local obi-one service)

Scripts launch tasks through an obi-one service. To run one locally (the released code, or an obi-one branch to test), clone obi-one next to this repository (`../obi-one`). It needs:
```
brew install uv open-mpi boost cmake
```

Check which Python 3.12 is present in the system and pin it for obi-one:
```
$ python3.12 --version
Python 3.12.13
$ uv python pin 3.12.13
Pinned `.python-version` to `3.12.13`
```

Install obi-one with the service optional dependencies (in `../obi-one`):
```
make install-service
```

Note 1: installation may fail on an outdated `brain-indexer`; run `make upgrade-deps` before `make install`.
Note 2: `make install` alone doesn't install python-multipart, which the service needs.

### 3. AWS access for the launch-system tunnel

In `~/.aws/config`:
```
[profile BastionUserAccess-staging]
sso_session = obi
sso_account_id = 992382665735
sso_role_name = BastionUserAccess
region = us-east-1
output = json

[profile BastionUserAccess-prod]
sso_session = obi
sso_account_id = 671250183987
sso_role_name = BastionUserAccess
region = us-east-1
output = json

[sso-session obi]
sso_start_url = https://openbraininstitute.awsapps.com/start/
sso_region = us-east-1
sso_registration_scopes = sso:account:access
```

Install the Session Manager plugin ([installation](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html), [troubleshooting](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-troubleshooting.html)).

## Launching a task

Run the commands from this repository.

1. **Check what is missing:**
   ```
   make doctor
   ```
2. **Tunnel** to the staging launch-system on `https://127.0.0.1:4444`, in the background with a keepalive (it runs `aws sso login` when the SSO session expired):
   ```
   bin/tunnel.sh start      # also: bin/tunnel.sh status, bin/tunnel.sh stop
   ```
3. **Service.** For released obi-one code, run it in `../obi-one`; it serves `http://127.0.0.1:8100`:
   ```
   make run-local
   ```
   To test an obi-one branch instead, see [Testing an obi-one branch](#testing-an-obi-one-branch).
4. **Platform token.** Copy it from a staging UI login, and either export it or put it in a file:
   ```
   export ACCESS_TOKEN='<token>'
   # or
   umask 077; printf '%s' '<token>' > /tmp/obi_access_token
   export ACCESS_TOKEN_FILE=/tmp/obi_access_token
   ```
   It lasts about an hour. An `obi_auth` token does not work here: launch-system rejects it with `token_not_found`. `make doctor` shows which token is set and how long it has left.
5. **Run a script:**
   ```
   uv run --locked obi_one_scripts/tasks/circuit_extraction/run_circuit_extraction_cloud.py
   ```

Scripts use the staging test virtual lab and project (`LAB_ID_STAGING_TEST`, `PROJECT_ID_STAGING_TEST` from obi-one) and write to `out/<task>/`. Task types and their launch definitions are in obi-one's [`app/mappings.py`](https://github.com/openbraininstitute/obi-one/blob/main/app/mappings.py).

### With unreleased obi-one code

Scripts use the obi-one release locked in `uv.lock`. To build configs with code that is not released yet (e.g. a new ScanConfig of an obi-one branch), put that checkout first on the path:
```
PYTHONPATH=../obi-one uv run --locked obi_one_scripts/campaigns/run_campaigns_via_ui.py ...
```
`make doctor` shows which obi-one the scripts import.

## Testing an obi-one branch

The cloud worker installs obi-one from the task's `launch_scripts/.../dependencies/*.txt`, which pins the last release. To run branch code on the worker:

```
bin/make_branch_pin.sh <feature-commit-sha>     # pushes tmp/e2e-<sha>; prints PIN_COMMIT=<sha>
bin/serve_branch.sh start <PIN_COMMIT>          # serves ../obi-one on :8101; jobs run the pin commit
uv run --locked obi_one_scripts/tasks/circuit_simulation/run_circuit_simulation_nest_branch.py
bin/serve_branch.sh stop
bin/cleanup_branch_pins.sh                      # list the pin branches; --yes <branch> deletes one
```

Check out the feature branch in `../obi-one` first, or point `OBI_ONE_DIR` at a checkout of it (with `OBI_ONE_PYTHON` set to an interpreter that has obi-one's service dependencies). The service runs from that checkout with its own venv. The pin commit only edits the dependency files, and is never pushed to the feature branch. If the scripts need the branch's code too, add `PYTHONPATH=../obi-one` as above.

## Simulation campaigns through the UI endpoint

`obi_one_scripts/campaigns/run_campaigns_via_ui.py` posts each campaign of a spec module to the service's `/generated/<config>-generate-grid` endpoint, as the UI does, launches every generated simulation, and downloads the configs and results to `out/campaigns/<tag>/`:

```
uv run --locked obi_one_scripts/campaigns/run_campaigns_via_ui.py --specs nest_campaigns \
  --circuit-id <uuid> --staged-circuit <circuit_config.json> --tag <name>
uv run --locked obi_one_scripts/campaigns/relaunch_failed_simulations.py out/campaigns/<name>
uv run --locked obi_one_scripts/campaigns/analyze_nest_campaign_results.py out/campaigns/<name> <circuit_config.json>
```

## Dependencies

`pyproject.toml` declares the dependencies and `uv.lock` pins them. After changing `pyproject.toml`, run `make compile-deps` and commit both files; `make upgrade-deps` moves every pin to its latest version, and `make check-deps` checks the lock is up to date.

## Troubleshooting

A launch that fails with `500 Failed to submit task job` carries launch-system's reason in the service log (`/tmp/obi-one-scripts/service-<port>.log` for `bin/serve_branch.sh`), after `Job submission failed!`. See the table in [AGENTS.md](AGENTS.md#diagnosing-failures) for the common causes.
