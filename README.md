# obi-one-scripts

Scripts and tools to launch [obi-one](https://github.com/openbraininstitute/obi-one) tasks in the staging cloud, and to test obi-one branches on the cloud workers. Agents: read [AGENTS.md](AGENTS.md) (Claude Code also has the `run-obi-task` skill).

## Layout

| Path | Contents |
|------|----------|
| `scripts/` | Shared code: `utils` (`RemoteTaskManager`, HTTP clients), `obi_launch` (generate through the UI endpoint, launch and follow jobs, download results), `platform_token`, `paths` |
| `tasks/<task>/` | Task launch scripts, `run_*.py`: `circuit_extraction`, `circuit_simplification`, `circuit_simulation`, `emodel`, `ion_channel_modeling`, `single_neuron_simulation`, `morphology`, `em_synapse_mapping`, `extracellular_recording` |
| `campaigns/` | `run_campaigns_via_ui.py` (generate campaigns through the UI endpoint and launch them), `relaunch_failed_simulations.py`, NEST specs and result checks |
| `tools/` | `cloud_dashboard.py`, a local web page to start and watch task scripts |
| `bin/` | Command-line tools: `doctor.py` (preflight), `launch.py` and `job.py` (launch a config, inspect or follow a job), `tunnel.sh`, `serve_branch.sh`, `make_branch_pin.sh`, `cleanup_branch_pins.sh`, `serve_obi_one_branch.py` |
| `data/` | Input files used by some scripts |
| `legacy/` | Files no script uses any more (see [legacy/README.md](legacy/README.md)) |
| `out/` | Outputs of every script (git-ignored) |

## Setup

### 1. This repository

Requires [uv](https://docs.astral.sh/uv/). Clone the repository, then:
```
make install
```
This creates `.venv` with the dependencies pinned in `uv.lock`, including obi-one from PyPI. Scripts then run with `uv run <script>.py`. `make install-emodel` also installs obi-one's `emodel` extra, which only `run_emodel_optimization.py` needs. `make help` lists the other targets (`compile-deps`, `upgrade-deps`, `login`, `doctor`, `lint`, `test`, `format`, `clean`).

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
3. **Service.** Scripts launch through an obi-one service, chosen by `OBI_ONE_URL`:

   | Service | URL | Jobs run |
   |---|---|---|
   | `bin/serve_branch.sh start <PIN_COMMIT>` | `http://127.0.0.1:8101` | an obi-one branch (see [Testing an obi-one branch](#testing-an-obi-one-branch)) |
   | `make run-local` in an obi-one checkout | `http://127.0.0.1:8100` | the last release tag (the service itself runs the checkout's code) |
   | deployed staging, nothing to start | `https://staging.cell-a.openbraininstitute.org/api/obi-one` | its release |

   Without `OBI_ONE_URL`, scripts use the branch service if it runs, else the local service, and log which one and what its jobs run at the first launch. Scripts whose `RemoteTaskManager` has `obi_one_deployment="staging"` use the deployed one. `make doctor` checks the same service.
4. **Platform token.** Nothing to do for single-node jobs (all the task scripts here): the scripts get one through `obi_auth`, which exchanges your Keycloak login at auth-manager and refreshes it as it expires. `make login` gets one up front (a browser login the first time, which completes by itself when the browser has a staging session; `OBI_AUTH_MODE=daf` for a device-code URL instead). Cluster jobs need the token of a staging UI login, in a file only you can read (it lasts about an hour):
   ```
   read -rs T && umask 077 && printf '%s' "$T" > /tmp/obi_access_token && unset T
   export ACCESS_TOKEN_FILE=/tmp/obi_access_token     # or: export ACCESS_TOKEN='<token>'
   ```
   `make doctor` shows where the token comes from and how long it has left.
5. **Run a script:**
   ```
   uv run tasks/circuit_extraction/run_circuit_extraction_cloud.py
   ```
   To launch a config that already exists, or look at a job:
   ```
   uv run bin/launch.py <task_type> <config_id> [--expect <resolved task_type>]
   uv run bin/job.py status|logs|follow <job_id>
   ```

Scripts use the staging test virtual lab and project (`LAB_ID_STAGING_TEST`, `PROJECT_ID_STAGING_TEST` from obi-one) and write to `out/<task>/`; a script's previous outputs are kept in `out/<task>/<dir>.previous`. Task types and their launch definitions are in obi-one's [`app/mappings.py`](https://github.com/openbraininstitute/obi-one/blob/main/app/mappings.py). `run_circuit_simulation_plasticity_cloud.py` needs VPM/POm spike files (`vpm_spikes.h5`, `pom_spikes.h5`) in `data/input_spikes/`, which are not in the repository.

### With unreleased obi-one code

Scripts use the obi-one release locked in `uv.lock`. To build configs with code that is not released yet (e.g. a new ScanConfig of an obi-one branch), put the checkout of that branch first on the path:
```
PYTHONPATH=/abs/path/to/obi-one uv run campaigns/run_campaigns_via_ui.py ...
```
`make doctor` shows which obi-one the scripts import, and its branch. A checkout on another branch would replace the release with that branch's code.

## Testing an obi-one branch

The cloud worker installs obi-one from the task's `launch_scripts/.../dependencies/*.txt`, which pins the last release. To run branch code on the worker:

```
git -C ../obi-one rev-parse HEAD                # the full sha of the pushed feature commit
bin/make_branch_pin.sh <feature-commit-sha>     # pushes tmp/e2e-<sha> to obi-one; prints PIN_COMMIT=<sha>
bin/serve_branch.sh start <PIN_COMMIT>          # serves ../obi-one on :8101; jobs run the pin commit
OBI_ONE_URL=http://127.0.0.1:8101 uv run tasks/circuit_simulation/run_circuit_simulation_nest_branch.py
bin/serve_branch.sh stop
bin/cleanup_branch_pins.sh --yes <BRANCH>       # done testing: delete the pin (no arguments: list them all)
```

The pin branch lives in the shared obi-one repository: create it deliberately, and delete it once you are done testing. Check out the feature commit in `../obi-one` first, or point `OBI_ONE_DIR` at a checkout of it (with `OBI_ONE_PYTHON` set to an interpreter that has obi-one's service dependencies); `serve_branch.sh` warns when the checkout is not at the commit the pin was made from. The pin commit only edits the dependency files, and is never pushed to the feature branch. If the scripts need the branch's code too, add `PYTHONPATH` as above.

## Simulation campaigns through the UI endpoint

`campaigns/run_campaigns_via_ui.py` posts each campaign of a spec module to the service's `/generated/<config>-generate-grid` endpoint, as the UI does, launches every generated simulation, and downloads the configs and results to `out/campaigns/<tag>/`:

```
uv run campaigns/run_campaigns_via_ui.py --specs nest_campaigns --circuit-id <uuid> --stage --list   # what it would launch
uv run campaigns/run_campaigns_via_ui.py --specs nest_campaigns \
  --circuit-id <uuid> --stage --tag <name>
uv run campaigns/relaunch_failed_simulations.py out/campaigns/<name>
uv run campaigns/analyze_nest_campaign_results.py out/campaigns/<name>
```

- `--stage` downloads the circuit into `out/campaigns/<name>/circuit/` (or pass `--staged-circuit <circuit_config.json>`). Staging has two NEST circuits that `nest_campaigns` works with: `a4c9abd2-ecb0-4695-bae0-03721bb2b24a` (1 neuron) and `9f13514f-13ff-4b96-8851-c8ebfd37a94f` (8 neurons). `run_circuit_simplification_nest.py` (with `CIRCUIT_ID=<NEURON circuit>`) makes new ones.
- `summary.json` is updated after every submission and finished job. The scripts exit 1 unless every campaign is ok.
- To finish an interrupted or partly failed run, use `relaunch_failed_simulations.py`: it follows jobs that are still running instead of launching them twice.

## Tests and CI

`make test` runs the tests in `tests/` (about 2 s, offline: services, tokens and jobs are faked). They cover the parts that are easy to break and expensive to get wrong in the cloud: following and resuming jobs without launching them twice, waiting through an expired token, the token sources, the service choice, log redaction, `utils`, and an import of every script from its own folder. CI (`.github/workflows/ci.yml`) runs on every pull request and push to `main`: `uv sync --locked` (fails if `uv.lock` is out of date), `make lint`, a compile check and `make test`. When changing `scripts/` or `campaigns/`, add or update a test there.

## Dependencies

`pyproject.toml` declares the dependencies and `uv.lock` pins them. After changing `pyproject.toml`, run `make compile-deps` (or just `uv run`, which updates the lock) and commit both files; `make upgrade-deps` moves every pin to its latest version.

## Troubleshooting

A launch that fails with `500 Failed to submit task job` carries launch-system's reason in the service log, after `Job submission failed!`; the scripts include it in their error for a service started by `bin/serve_branch.sh` (`/tmp/obi-one-scripts/service-<port>.log`), and for `make run-local` it is in that terminal. See the table in [AGENTS.md](AGENTS.md#diagnosing-failures) for the common causes.
