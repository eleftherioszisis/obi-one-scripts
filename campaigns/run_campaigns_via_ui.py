"""Generate simulation campaigns through the service's UI endpoint, launch them and fetch results.

A spec module (e.g. ``nest_campaigns``) defines ``build(circuit_id, staged_circuit) -> dict[str,
obi_launch.CampaignSpec]``. For each campaign this script:

1. posts the ScanConfig as JSON to its ``/generated/<name>-generate-grid`` endpoint, as the UI
   does (a spec with ``expect_refusal`` must be refused with 400/422, and stops there);
2. downloads every generated Simulation's assets (SONATA config, node sets, spike files);
3. launches each Simulation through the service as ``spec.task_type``, checking that it resolves
   to ``spec.expected_task_type``, and downloads the results.

Everything is recorded in ``<out>/<tag>/summary.json``, which is rewritten after every
submission and every finished job, so an interrupted run loses nothing. A rerun regenerates the
named campaigns (new entities); to retry or resume launches, use
``campaigns/relaunch_failed_simulations.py <out>/<tag>`` instead, which follows
jobs that are still running rather than launching them twice.

Exits 1 unless every campaign is ok (the summary's final ``ok=`` lines say which are not).

Usage::

    uv run campaigns/run_campaigns_via_ui.py --specs nest_campaigns \
        --circuit-id <uuid> --stage --tag 1n [--campaigns a b] [--generate-only]
    uv run campaigns/run_campaigns_via_ui.py --specs nest_campaigns --circuit-id <uuid> --stage --list
"""

import argparse
import importlib
import json
import logging
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

from entitysdk import models
from entitysdk.staging.circuit import stage_circuit
from obi_one.core.scan_generation import GridScanGenerationTask

from scripts.logs import setup_logging
from scripts import obi_launch
from scripts.paths import OUT_DIR

L = logging.getLogger("campaigns")

OUT_ROOT = OUT_DIR / "campaigns"


class Summary:
    """``summary.json``, saved atomically and from any thread."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict = json.loads(path.read_text()) if path.exists() else {}
        self._lock = threading.Lock()

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.data, indent=2, default=str))
            tmp.replace(self.path)


def _download(db_client, sim_row: dict) -> None:
    job = sim_row["job"]
    job["execution"] = obi_launch.download_result(
        db_client, UUID(job["activity_id"]), Path(sim_row["dir"]) / "results"
    )
    job.pop("error", None)
    job.pop("resumable", None)


def _record_failure(sim_row: dict, error: Exception) -> None:
    job = sim_row.setdefault("job", {})
    job["error"] = f"{type(error).__name__}: {error}"
    job["resumable"] = isinstance(error, obi_launch.JobFollowError)


def launch_simulation(db_client, sim_row: dict, spec_row: dict, save) -> None:
    """Launch one Simulation, recording the job as soon as it is submitted and when it ends."""
    sim_dir = Path(sim_row["dir"])

    def submitted(submission: dict) -> None:
        sim_row["job"] = {**submission, "status": "submitted"}
        save()

    try:
        job = obi_launch.launch_and_wait(
            spec_row["task_type"],
            sim_row["id"],
            sim_dir / "job.log",
            expected_task_type=spec_row["expected_task_type"],
            on_submitted=submitted,
        )
        sim_row["job"] = job
        _download(db_client, sim_row)
    except Exception as error:  # noqa: BLE001 - one simulation must not end the others
        _record_failure(sim_row, error)
    save()


def resume_simulation(db_client, sim_row: dict, spec_row: dict, save) -> str:
    """Finish what a previous run left: follow, download, or relaunch. Returns what was done."""
    job = sim_row.get("job") or {}
    if not job.get("job_id"):
        launch_simulation(db_client, sim_row, spec_row, save)
        return "launched"
    if "error" not in job and job.get("status") == "done":
        if not (Path(sim_row["dir"]) / "results").exists():
            try:
                _download(db_client, sim_row)
            except Exception as error:  # noqa: BLE001
                _record_failure(sim_row, error)
            save()
            return "downloaded"
        return "nothing to do"
    try:
        state = obi_launch.job_status(job["job_id"])["status"]
    except Exception as error:  # noqa: BLE001
        _record_failure(sim_row, error)
        sim_row["job"]["resumable"] = True
        save()
        return f"could not get the status of job {job['job_id']}"
    if state in obi_launch.ACTIVE_JOB_STATES or state == "done":
        try:
            obi_launch.follow(job["job_id"], Path(sim_row["dir"]) / "job.log",
                              activity_id=job.get("activity_id"))
            sim_row["job"]["status"] = "done"
            _download(db_client, sim_row)
        except Exception as error:  # noqa: BLE001
            _record_failure(sim_row, error)
        save()
        return f"followed job {job['job_id']} ({state})"
    launch_simulation(db_client, sim_row, spec_row, save)
    return f"relaunched (job {job['job_id']} ended {state!r})"


def run_parallel(function, rows: list[tuple[dict, dict]], workers: int) -> list:
    """Run function(sim_row, campaign_row) for every pair, *workers* at a time."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda pair: function(*pair), rows))


def campaign_ok(row: dict) -> bool:
    if row["expect_refusal"]:
        return row["generate_status"] in {400, 422}
    if not 200 <= row["generate_status"] < 300:
        return False
    if row.get("generate_only"):
        return True
    return all(
        "error" not in s.get("job", {"error": "never launched"}) and s["job"].get("status") == "done"
        for s in row["simulations"]
    )


def report(summary: Summary, names: list[str]) -> bool:
    """Set and log each campaign's ``ok``; True when all are ok."""
    for name in names:
        summary.data[name]["ok"] = campaign_ok(summary.data[name])
    summary.save()
    for name in names:
        row = summary.data[name]
        L.info("%-32s ok=%s generate=%s", name, row["ok"], row["generate_status"])
        for sim in row.get("simulations", []):
            if "error" in sim.get("job", {}):
                L.info("    %s: %s", sim.get("name"), sim["job"]["error"][:200])
    L.info("Summary: %s", summary.path)
    return all(summary.data[name]["ok"] for name in names)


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


def simulation_count(spec) -> int:
    """How many simulations generating *spec* registers (its scan's coordinates; 0 if refused)."""
    if spec.expect_refusal:
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        task = GridScanGenerationTask(form=spec.config, output_root=tmp, coordinate_directory_option="ZERO_INDEX")
        return len(task.coordinate_parameters())


def list_campaigns(specs: dict, names: list[str]) -> None:
    total = 0
    print(f"{'campaign':34} {'simulations':>11}  description")
    for name in names:
        count = simulation_count(specs[name])
        total += count
        kind = " (must be refused)" if specs[name].expect_refusal else ""
        print(f"{name:34} {count:>11}  {specs[name].description}{kind}")
    print(f"{'total':34} {total:>11}")


def staged_circuit_for(db_client, circuit_id: str, root: Path) -> Path:
    """Stage the circuit into ``<root>/circuit`` (reused when already there)."""
    config = root / "circuit" / "circuit_config.json"
    if config.exists():
        L.info("Using the circuit staged in %s", config.parent)
        return config
    circuit = db_client.get_entity(entity_id=circuit_id, entity_type=models.Circuit)
    L.info("Staging circuit %s (%s) into %s", circuit_id, circuit.name, config.parent)
    return Path(stage_circuit(db_client, model=circuit, output_dir=config.parent))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--specs", required=True, help="Spec module: a module of campaigns (e.g. nest_campaigns) or a dotted module path.")
    parser.add_argument("--circuit-id", required=True)
    staging = parser.add_mutually_exclusive_group()
    staging.add_argument("--staged-circuit", type=Path, help="A local staged circuit_config.json of the circuit.")
    staging.add_argument("--stage", action="store_true", help="Stage the circuit into <out>/<tag>/circuit/ (reused when there) and pass it to the specs.")
    parser.add_argument("--tag", help="Output subdirectory, e.g. the circuit (required unless --list).")
    parser.add_argument("--out", type=Path, default=OUT_ROOT)
    parser.add_argument("--campaigns", nargs="*", help="Campaign names (default: all).")
    parser.add_argument("--generate-only", action="store_true")
    parser.add_argument("--list", action="store_true", help="Print each campaign and how many simulations it would launch, then exit (registers nothing).")
    parser.add_argument("--workers", type=int, default=8, help="Parallel launches.")
    args = parser.parse_args()
    if not args.tag:
        if not args.list:
            parser.error("--tag is required (unless --list)")
        args.tag = f"list-{args.circuit_id[:8]}"

    setup_logging(fmt="%(asctime)s %(name)s %(message)s")
    root = (args.out / args.tag).resolve()
    root.mkdir(parents=True, exist_ok=True)

    db_client = obi_launch.get_db_client()
    staged = staged_circuit_for(db_client, args.circuit_id, root) if args.stage else args.staged_circuit
    # A bare name is a module of this package (e.g. nest_campaigns); a dotted one is used as is.
    module = args.specs if "." in args.specs else f"campaigns.{args.specs}"
    specs = importlib.import_module(module).build(args.circuit_id, staged)
    names = args.campaigns or list(specs)
    unknown = sorted(set(names) - set(specs))
    if unknown:
        parser.error(f"unknown campaigns {unknown}; known: {sorted(specs)}")
    if args.list:
        list_campaigns(specs, names)
        return

    summary = Summary(root / "summary.json")
    for name in names:
        summary.data[name] = generate_campaign(db_client, name, specs[name], root / name)
        summary.data[name]["generate_only"] = args.generate_only
        summary.save()

    if not args.generate_only:
        pairs = [(s, summary.data[n]) for n in names for s in summary.data[n]["simulations"]]
        L.info("Launching %d simulations", len(pairs))
        run_parallel(
            lambda sim, row: launch_simulation(db_client, sim, row, summary.save), pairs, args.workers
        )

    sys.exit(0 if report(summary, names) else 1)


if __name__ == "__main__":
    main()
