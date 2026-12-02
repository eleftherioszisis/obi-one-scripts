---
name: run-obi-task
description: Launch obi-one tasks in the staging cloud from this repo, or test an obi-one branch on the cloud workers (simplification, circuit simulations such as NEST/neurodamus/Brian2, campaigns generated through the UI endpoint). Use when asked to run, launch, relaunch or cloud-test a task, a config, a simulation campaign or an obi-one PR.
---

# Run an obi-one task in the staging cloud

Full reference: `AGENTS.md` (layout, tokens, services, pitfalls). Follow these steps in order, from the repository root. Task scripts are in `obi_one_scripts/tasks/<task>/`, campaign tools in `obi_one_scripts/campaigns/`, launch tools in `bin/`.

## 1. Install and preflight

```bash
make install
make doctor
```

`make doctor` lists what is missing, one line per check with the next command to run. Fix each FAIL as below, then run it again with the token until it prints "Ready to launch.".

## 2. Platform token

obi-one and launch-system calls need the token of a staging UI login; an `obi_auth` token is rejected (`token_not_found`). Ask the user to write it to a file in their own terminal, so it never enters the conversation:

> Please run this in your terminal, then paste the token from a staging UI login and press Enter: `read -rs T && umask 077 && printf '%s' "$T" > /tmp/obi_access_token && unset T`

Do not ask for it in the chat or through a `!` command. Pass `ACCESS_TOKEN_FILE=/tmp/obi_access_token` to every command. The token lasts about an hour: launch soon after receiving it. If a run logs `waiting for a valid platform token`, ask the user for a new one in the same file; the run carries on by itself.

## 3. Tunnel

```bash
bin/tunnel.sh start
```

If it reports an expired AWS SSO session, ask the user to run `aws sso login --profile BastionUserAccess-staging` (needs a browser), then retry.

## 4. Service

Pick the service the task needs (AGENTS.md, Services):

- **A branch or PR:**
  1. Get the full sha of the pushed feature commit: `git -C <feature checkout> rev-parse HEAD`.
  2. **Ask the user before pushing** to the shared obi-one repository, then run `bin/make_branch_pin.sh <feature-sha>`, which prints `PIN_COMMIT=<sha>`.
  3. With the feature commit checked out in `OBI_ONE_DIR` (default `../obi-one`), run `bin/serve_branch.sh start <PIN_COMMIT>`. It serves `http://127.0.0.1:8101` and warns if the checkout is not at the feature commit.
  4. If the scripts must build configs with the branch's code, prefix them with `PYTHONPATH=<absolute path of the feature checkout>`.
- **Local released jobs:** `make run-local` in an obi-one checkout (`http://127.0.0.1:8100`); set `OBI_ONE_URL=http://127.0.0.1:8100` for the scripts.
- **Deployed staging:** scripts with `obi_one_deployment="staging"` need no local service; check it with `OBI_ONE_URL=https://staging.cell-a.openbraininstitute.org/api/obi-one make doctor`.

## 5. Launch

- **A task script:** `ACCESS_TOKEN_FILE=/tmp/obi_access_token uv run obi_one_scripts/tasks/<task>/run_<task>.py`.
- **An existing config:** `ACCESS_TOKEN_FILE=/tmp/obi_access_token uv run bin/launch.py <task_type> <config_id> [--expect <task_type>]`.
- **Simulation campaigns as the UI generates them:** write or reuse a spec module in `obi_one_scripts/campaigns/` (`nest_campaigns.py` is the example). The staging NEST circuits `a4c9abd2-ecb0-4695-bae0-03721bb2b24a` (1 neuron) and `9f13514f-13ff-4b96-8851-c8ebfd37a94f` (8 neurons) work with it. Then:

  ```bash
  ACCESS_TOKEN_FILE=/tmp/obi_access_token uv run obi_one_scripts/campaigns/run_campaigns_via_ui.py \
    --specs nest_campaigns --circuit-id <uuid> --stage --tag <name>
  ```

Long runs: start them in the background with their output in a log file, note the pid (`echo $!`), and wait on that pid (`while kill -0 <pid>; do sleep 15; done`), or on the log's final `ok=` / `Summary:` lines. Do not wait with `pgrep -f <script name>`: the waiting command's own command line matches, so the wait never ends. A small NEST simulation takes about 2 minutes, 16 of them about 8.

## 6. When something fails

- **Exit codes:** the campaign scripts, `bin/launch.py` and `bin/job.py` exit non-zero on failure. `summary.json` lists each simulation's job id and error.
- **Launch `500 Failed to submit task job`:** the error includes launch-system's reply from the service log. `token_not_found` means the wrong or a stale token: go back to step 2.
- **`Gave up following job` (tunnel or service dropped):** the job may still be running. Restore the tunnel or service, then run `relaunch_failed_simulations.py out/campaigns/<tag>` (campaigns) or `uv run bin/job.py follow <job id>`. Never launch it again by hand.
- **Job `error`:** `uv run bin/job.py logs <job id> --stderr --tail 80`. An entitycore `502 Bad Gateway` is transient: relaunch it.
- **`404` from a `/generated/...` endpoint:** the service lacks that config, usually because the checkout is on another branch. `make doctor` shows what is served.

Do not call the cluster broken until the service log and the job log say so.

## 7. Verify

Download the results and compare them with the config (reports, neurons, frames, windows, units). For NEST campaigns, `uv run obi_one_scripts/campaigns/analyze_nest_campaign_results.py out/campaigns/<tag>` also reruns each config locally and against an independent reference (same `PYTHONPATH` as the cloud code), and exits 1 on issues.

## 8. Clean up

```bash
bin/serve_branch.sh stop
bin/tunnel.sh stop               # unless the user wants it kept
bin/cleanup_branch_pins.sh       # list pin branches; delete only with the user's agreement: --yes <branch>...
rm -f /tmp/obi_access_token
```

Stop processes only through these commands; never `pkill -f` a script name (it matches your own shell).
