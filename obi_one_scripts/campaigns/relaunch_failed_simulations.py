"""Relaunch the simulations of a run_campaigns_via_ui.py summary that failed or never launched.

Generation is not redone: the Simulation entities registered by the first run are launched again
(with the task types recorded for their campaign), and the summary is updated in place. Results
of successful simulations that are missing locally are downloaded again.

Usage::

    uv run --locked obi_one_scripts/campaigns/relaunch_failed_simulations.py out/campaigns/<tag> [--campaigns a b] [--workers 8]
"""

import argparse
import json
import logging
from pathlib import Path
from uuid import UUID

from obi_one_scripts.scripts import obi_launch
from obi_one_scripts.campaigns.run_campaigns_via_ui import campaign_ok, launch_all

L = logging.getLogger("relaunch")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path, help="Directory holding summary.json.")
    parser.add_argument("--campaigns", nargs="*", help="Only these campaigns (default: all).")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    summary_path = args.root.resolve() / "summary.json"
    summary = json.loads(summary_path.read_text())
    names = args.campaigns or list(summary)
    db_client = obi_launch.get_db_client()

    pairs = []
    for name in names:
        row = summary[name]
        row["generate_only"] = False
        for sim in row.get("simulations", []):
            job = sim.get("job")
            if job is None or "error" in job:
                pairs.append((sim, row))
            elif not (Path(sim["dir"]) / "results").exists():
                L.info("Re-downloading the results of %s", sim["dir"])
                obi_launch.download_result(
                    db_client, UUID(job["activity_id"]), Path(sim["dir"]) / "results"
                )
    L.info("Relaunching %d simulations", len(pairs))
    launch_all(db_client, pairs, args.workers)

    for name in names:
        summary[name]["ok"] = campaign_ok(summary[name])
    summary_path.write_text(json.dumps(summary, indent=2, default=str))
    for name in names:
        L.info("%-32s ok=%s", name, summary[name]["ok"])


if __name__ == "__main__":
    main()
