---
name: run-obi-task
description: Launch obi-one tasks in the staging cloud from this repo, or test an obi-one branch on the cloud workers (simplification, circuit simulations such as NEST/neurodamus/Brian2, campaigns generated through the UI endpoint). Use when asked to run, launch, relaunch or cloud-test a task, a config, a simulation campaign or an obi-one PR.
---

# Run an obi-one task in the staging cloud

Full reference: `AGENTS.md` (layout, tokens, services, pitfalls). Follow these steps in order, from the repository root. Task scripts are in `tasks/<task>/`, campaign tools in `campaigns/`, launch tools in `bin/`.

## 1. Install and preflight

```bash
make install
make doctor
```

`make doctor` lists what is missing, one line per check with the next command to run. Fix each FAIL as below, then run it again until it prints "Ready to launch.".

## 2. Platform token

```bash
make login
```

It gets a platform token through `obi_auth` (auth-manager mode) and prints its source and minutes left, never the token. Later commands get and refresh tokens the same way; you don't need to ask the user for one.

- If it needs a login, a browser flow runs on this machine; it completes by itself when the browser has a staging session. Without a browser, run `OBI_AUTH_MODE=daf make login` in the background and give the user the printed URL and code.
- **Cluster jobs only** (they need an offline token that only a staging UI login stores): ask the user to write the UI token to a file in their own terminal, never in the chat or with `!`: `read -rs T && umask 077 && printf '%s' "$T" > /tmp/obi_access_token && unset T`. Then pass `ACCESS_TOKEN_FILE=/tmp/obi_access_token`; it lasts about an hour.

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
  4. Run the scripts with `OBI_ONE_URL=http://127.0.0.1:8101` (so a stopped branch service fails rather than falling back to a release service), and with `PYTHONPATH=<absolute path of the feature checkout>` when they build configs with the branch's code (always for campaigns and their analysis). The first launch logs `obi-one service … (branch service …: jobs run commit:…)`: check it.
- **Local released jobs:** `make run-local` in an obi-one checkout (`http://127.0.0.1:8100`); set `OBI_ONE_URL=http://127.0.0.1:8100` for the scripts.
- **Deployed staging:** scripts with `obi_one_deployment="staging"` need no local service; check it with `OBI_ONE_URL=https://staging.cell-a.openbraininstitute.org/api/obi-one make doctor`.

## 5. Launch

- **A task script:** `uv run tasks/<task>/run_<task>.py`.
- **An existing config:** `uv run bin/launch.py <task_type> <config_id> [--expect <task_type>]`.
- **Simulation campaigns as the UI generates them** (add `--list` first to see how many simulations each campaign launches): write or reuse a spec module in `campaigns/` (`nest_campaigns.py` is the example). The staging NEST circuits `a4c9abd2-ecb0-4695-bae0-03721bb2b24a` (1 neuron) and `9f13514f-13ff-4b96-8851-c8ebfd37a94f` (8 neurons) work with it. Then:

  ```bash
  uv run campaigns/run_campaigns_via_ui.py \
    --specs nest_campaigns --circuit-id <uuid> --stage --tag <name>
  ```

Long runs: start them in the background with their output in a log file, note the pid (`echo $!`), and wait on that pid (`while kill -0 <pid>; do sleep 15; done`), or on the log's final `ok=` / `Summary:` lines. Do not wait with `pgrep -f <script name>`: the waiting command's own command line matches, so the wait never ends. A small NEST simulation takes about 2 minutes, 16 of them about 8.

## 6. When something fails

- **Exit codes:** the campaign scripts, `bin/launch.py` and `bin/job.py` exit non-zero on failure. `summary.json` lists each simulation's job id and error.
- **Launch `500 Failed to submit task job`:** the error includes launch-system's reply from the service log. `token_not_found` means no token is stored for the session: unset ACCESS_TOKEN / ACCESS_TOKEN_FILE so `obi_auth` provides one, or for a cluster job use a UI token (step 2).
- **`Gave up following job` (tunnel or service dropped):** the job may still be running. Restore the tunnel or service, then run `relaunch_failed_simulations.py out/campaigns/<tag>` (campaigns) or `uv run bin/job.py follow <job id>`. Never launch it again by hand.
- **Job `error`:** `uv run bin/job.py logs <job id> --stderr --tail 80`. An entitycore `502 Bad Gateway` is transient: relaunch it.
- **`404` from a `/generated/...` endpoint:** the service lacks that config, usually because the checkout is on another branch. `make doctor` shows what is served.

Do not call the cluster broken until the service log and the job log say so.

## 7. Verify

Download the results and compare them with the config (reports, neurons, frames, windows, units). For NEST campaigns, `uv run campaigns/analyze_nest_campaign_results.py out/campaigns/<tag>` also reruns each config locally and against an independent reference (same `PYTHONPATH` as the cloud code), and exits 1 on issues.

## 8. Clean up

```bash
bin/serve_branch.sh stop
bin/tunnel.sh stop               # unless the user wants it kept
bin/cleanup_branch_pins.sh --yes <branch>...   # the pin branch(es) of this test (BRANCH= from make_branch_pin.sh)
rm -f /tmp/obi_access_token      # if one was used
```

Delete the pin branches you created or reused for this test once you are done testing, unless the user asked to keep them; never delete pins you didn't create or reuse (`bin/cleanup_branch_pins.sh` alone lists them, with their author). Stop processes only through these commands; never `pkill -f` a script name (it matches your own shell).
