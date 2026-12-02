"""Finish the simulations of a run_campaigns_via_ui.py run that did not complete.

Nothing is generated again. For every simulation of the summary that is not done:

* never submitted -> launched;
* submitted, and its job is still running or finished (e.g. following stopped when the tunnel or
  the token went away) -> followed again and its results downloaded, never launched twice;
* its job ended in error -> launched again;
* done but results missing locally -> results downloaded.

The summary is updated after every step. Exits 1 unless every campaign is ok.

Usage::

    uv run obi_one_scripts/campaigns/relaunch_failed_simulations.py out/campaigns/<tag> [--campaigns a b] [--workers 8]
"""

import argparse
import logging
import sys
from pathlib import Path

from obi_one_scripts.campaigns.run_campaigns_via_ui import (
    Summary,
    report,
    resume_simulation,
    run_parallel,
)
from obi_one_scripts.scripts import obi_launch

L = logging.getLogger("relaunch")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path, help="Directory holding summary.json.")
    parser.add_argument("--campaigns", nargs="*", help="Only these campaigns (default: all).")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    summary = Summary(args.root.resolve() / "summary.json")
    names = args.campaigns or list(summary.data)
    db_client = obi_launch.get_db_client()

    pairs = []
    for name in names:
        row = summary.data[name]
        if row["expect_refusal"] or not 200 <= row["generate_status"] < 300:
            continue
        row["generate_only"] = False
        for sim in row.get("simulations", []):
            job = sim.get("job") or {}
            done = "error" not in job and job.get("status") == "done"
            if not done or not (Path(sim["dir"]) / "results").exists():
                pairs.append((sim, row))
    L.info("%d simulations to finish", len(pairs))
    actions = run_parallel(
        lambda sim, row: resume_simulation(db_client, sim, row, summary.save), pairs, args.workers
    )
    for (sim, _), action in zip(pairs, actions, strict=True):
        L.info("%s: %s", sim["dir"], action)
    sys.exit(0 if report(summary, names) else 1)


if __name__ == "__main__":
    main()
