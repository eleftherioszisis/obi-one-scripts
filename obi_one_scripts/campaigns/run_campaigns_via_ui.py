"""Generate simulation campaigns through the service's UI endpoint, launch them and fetch results.

A spec module (e.g. ``nest_campaigns``) defines ``build(circuit_id, staged_circuit) -> dict[str,
obi_launch.CampaignSpec]``. For each campaign this script:

1. posts the ScanConfig as JSON to its ``/generated/<name>-generate-grid`` endpoint, as the UI
   does (a spec with ``expect_refusal`` must be refused with 400/422, and stops there);
2. downloads every generated Simulation's assets (SONATA config, node sets, spike files);
3. launches each Simulation through the service as ``spec.task_type``, checking that it resolves
   to ``spec.expected_task_type``, and downloads the results.

Everything is recorded in ``<out>/<tag>/summary.json``; a rerun only redoes the named campaigns.
Failed or skipped launches can be retried with ``campaigns/relaunch_failed_simulations.py <out>/<tag>``.

Usage::

    uv run --locked obi_one_scripts/campaigns/run_campaigns_via_ui.py --specs nest_campaigns --circuit-id <uuid> \
        --staged-circuit out/.../circuit_config.json --tag 1n [--campaigns a b] [--generate-only]
"""

import argparse
import importlib
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

from entitysdk import models

from obi_one_scripts.scripts.paths import OUT_DIR
from obi_one_scripts.scripts import obi_launch

L = logging.getLogger("campaigns")

OUT_ROOT = OUT_DIR / "campaigns"


def launch_simulation(db_client, sim_row: dict, spec_row: dict) -> dict:
    sim_dir = Path(sim_row["dir"])
    try:
        job = obi_launch.launch_and_wait(
            spec_row["task_type"],
            sim_row["id"],
            sim_dir / "job.log",
            expected_task_type=spec_row["expected_task_type"],
        )
    except RuntimeError as error:
        return {"error": str(error)}
    job["execution"] = obi_launch.download_result(
        db_client, UUID(job["activity_id"]), sim_dir / "results"
    )
    return job


def launch_all(db_client, rows: list[tuple[dict, dict]], workers: int) -> None:
    """Launch (sim_row, campaign_row) pairs in parallel, storing each job in its sim_row."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = list(pool.map(lambda pair: launch_simulation(db_client, *pair), rows))
    for (sim_row, _), job in zip(rows, jobs, strict=True):
        sim_row["job"] = job


def campaign_ok(row: dict) -> bool:
    if row["expect_refusal"]:
        return row["generate_status"] in {400, 422}
    if not 200 <= row["generate_status"] < 300:
        return False
    if row.get("generate_only"):
        return True
    return all("job" in s and "error" not in s["job"] for s in row["simulations"])


def generate_campaign(db_client, name: str, spec, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    (out / "payload.json").write_text(json.dumps(spec.config.model_dump(mode="json"), indent=2))
    started = time.monotonic()
    response = obi_launch.generate_via_ui(spec.config)
    try:
        body = response.json()
    except ValueError:
        body = response.text
    row = {
        "name": name,
        "description": spec.description,
        "expect_refusal": spec.expect_refusal,
        "task_type": str(spec.task_type),
        "expected_task_type": str(spec.expected_task_type or spec.task_type),
        "generate_status": response.status_code,
        "generate_seconds": round(time.monotonic() - started, 1),
        "generate_body": body,
        "simulations": [],
    }
    L.info("%s: generate %s %s", name, response.status_code, str(body)[:300])
    if spec.expect_refusal or response.is_error:
        return row

    campaign = db_client.get_entity(entity_id=body, entity_type=models.SimulationCampaign)
    row["campaign"] = obi_launch.entity_row(campaign)
    row["campaign"]["scan_parameters"] = campaign.scan_parameters
    for simulation in sorted(campaign.simulations or [], key=lambda s: s.name):
        simulation = db_client.get_entity(entity_id=simulation.id, entity_type=models.Simulation)
        sim_dir = out / simulation.name.replace(" ", "_")
        obi_launch.download_assets(db_client, simulation, models.Simulation, sim_dir / "config")
        sim_row = obi_launch.entity_row(simulation)
        sim_row["scan_parameters"] = simulation.scan_parameters
        sim_row["dir"] = str(sim_dir)
        row["simulations"].append(sim_row)
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--specs", required=True, help="Spec module: a module of obi_one_scripts.campaigns (e.g. nest_campaigns) or a dotted module path.")
    parser.add_argument("--circuit-id", required=True)
    parser.add_argument("--staged-circuit", type=Path, help="Local staged circuit_config.json.")
    parser.add_argument("--tag", required=True, help="Output subdirectory, e.g. the circuit.")
    parser.add_argument("--out", type=Path, default=OUT_ROOT)
    parser.add_argument("--campaigns", nargs="*", help="Campaign names (default: all).")
    parser.add_argument("--generate-only", action="store_true")
    parser.add_argument("--workers", type=int, default=8, help="Parallel launches.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    root = (args.out / args.tag).resolve()
    root.mkdir(parents=True, exist_ok=True)

    db_client = obi_launch.get_db_client()
    # A bare name is a module of this package (e.g. nest_campaigns); a dotted one is used as is.
    module = args.specs if "." in args.specs else f"obi_one_scripts.campaigns.{args.specs}"
    specs = importlib.import_module(module).build(args.circuit_id, args.staged_circuit)
    names = args.campaigns or list(specs)
    unknown = sorted(set(names) - set(specs))
    if unknown:
        parser.error(f"unknown campaigns {unknown}; known: {sorted(specs)}")

    summary_path = root / "summary.json"
    summary = json.loads(summary_path.read_text()) if summary_path.exists() else {}
    for name in names:
        summary[name] = generate_campaign(db_client, name, specs[name], root / name)
        summary[name]["generate_only"] = args.generate_only
        summary_path.write_text(json.dumps(summary, indent=2, default=str))

    if not args.generate_only:
        pairs = [(s, summary[n]) for n in names for s in summary[n]["simulations"]]
        L.info("Launching %d simulations", len(pairs))
        launch_all(db_client, pairs, args.workers)

    for name in names:
        summary[name]["ok"] = campaign_ok(summary[name])
    summary_path.write_text(json.dumps(summary, indent=2, default=str))
    for name in names:
        row = summary[name]
        L.info("%-32s ok=%s generate=%s", name, row["ok"], row["generate_status"])
    L.info("Summary: %s", summary_path)


if __name__ == "__main__":
    main()
