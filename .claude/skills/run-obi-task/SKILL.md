---
name: run-obi-task
description: Launch obi-one tasks in the staging cloud from this repo, or test an obi-one branch on the cloud workers (simplification, circuit simulations such as NEST/neurodamus/Brian2, campaigns generated through the UI endpoint). Use when asked to run, launch, relaunch or cloud-test a task, a config, a simulation campaign or an obi-one PR.
---

# Run an obi-one task in the staging cloud

Full reference: `AGENTS.md` (layout, tokens, scripts, pitfalls). Follow these steps in order; run every command from the obi-one-scripts root. Task scripts are in `obi_one_scripts/tasks/<task>/`, the campaign tools in `obi_one_scripts/campaigns/`, the launch tools in `bin/`.

## 1. Preflight

```bash
python3 bin/doctor.py
```

It lists what is missing. If it reports a FAIL for `obi_one_scripts` (not installed, or installed from another checkout), run `uv pip install --python ../obi-one/.venv/bin/python -e .` from the repo root (needed again after `make install` in obi-one). Fix each FAIL as below, then run it again with the token until it prints "Ready to launch.".

## 2. Platform token

obi-one and launch-system calls need the token of a staging UI login. An `obi_auth` token is rejected (`token_not_found`). Ask the user to write it to a file, since your shell calls do not share environment variables:

> Please run: `! umask 077; printf '%s' '<token from the staging UI>' > /tmp/obi_access_token`

Then pass `ACCESS_TOKEN_FILE=/tmp/obi_access_token` to every launch command. The token lasts about an hour: launch right after receiving it, and if `bin/doctor.py` shows under 15 minutes left for a long run, ask for a fresh one (the file can be replaced while a run is polling). Never print the token.

## 3. Tunnel

```bash
bin/tunnel.sh start
```

If it reports an expired AWS SSO session, ask the user to run `! aws sso login --profile BastionUserAccess-staging`, then retry.

## 4. Service

- **Released obi-one:** `cd ../obi-one && make run-local` (port 8100; set `OBI_ONE_URL=http://127.0.0.1:8100`).
- **A branch or PR:** have the feature branch checked out in `OBI_ONE_DIR` (default `../obi-one`) and pushed, then:

  ```bash
  bin/make_branch_pin.sh <feature-sha>          # prints PIN_COMMIT=<sha>
  bin/serve_branch.sh start <PIN_COMMIT>        # http://127.0.0.1:8101
  ```

  Serve the pin commit, never the feature commit: only the pin makes workers install the branch code. For a checkout without `.venv`, set `OBI_ONE_PYTHON=<other checkout>/.venv/bin/python`.

## 5. Launch

- A single task: the matching script in `obi_one_scripts/tasks/<task>/`, e.g. `ACCESS_TOKEN_FILE=/tmp/obi_access_token ../obi-one/.venv/bin/python obi_one_scripts/tasks/circuit_simulation/run_circuit_simulation_nest_branch.py`.
- Simulation campaigns as the UI generates them: write or reuse a spec module in `obi_one_scripts/campaigns/` (`obi_one_scripts/campaigns/nest_campaigns.py` is the example), then

  ```bash
  ACCESS_TOKEN_FILE=/tmp/obi_access_token ../obi-one/.venv/bin/python obi_one_scripts/campaigns/run_campaigns_via_ui.py \
    --specs nest_campaigns --circuit-id <uuid> --staged-circuit <circuit_config.json> --tag <name>
  ```

Long runs: start them in the background with their output in a log file, note the pid (`echo $!`), and wait on that pid (`while kill -0 <pid>; do sleep 15; done`) or on the log's final `ok=` / `Summary:` lines. Do not wait with `pgrep -f <script name>`: the waiting command's own command line matches, so the wait never ends.

## 6. When something fails

- Launch `500 Failed to submit task job`: read launch-system's reply (`obi_launch` prints it; otherwise the line after `Job submission failed!` in `/tmp/obi-one-scripts/service-<port>.log`). `token_not_found` means the wrong or a stale token: go back to step 2.
- Job `error`: read its stderr in the saved job log. An entitycore `502 Bad Gateway` is transient: `obi_one_scripts/campaigns/relaunch_failed_simulations.py out/campaigns/<tag>` (it does not regenerate).
- Tunnel refused: `bin/tunnel.sh start`.

Do not call the cluster broken until the service log and the job log say so.

## 7. Verify

Download the results and compare them with the config (reports, neurons, frames, windows, units). For NEST, `obi_one_scripts/campaigns/analyze_nest_campaign_results.py out/campaigns/<tag> <circuit_config.json>` also reruns each config locally and against an independent reference.

## 8. Clean up

```bash
bin/serve_branch.sh stop
bin/tunnel.sh stop                 # unless the user wants it kept
bin/cleanup_branch_pins.sh       # list pin branches; delete with --yes <branch> only if the user agrees
rm -f /tmp/obi_access_token
```

Stop only through these commands; never `pkill -f` a script name (it matches your own shell).
