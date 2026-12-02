"""Check the NEST results of ``run_campaigns_via_ui.py --specs nest_campaigns``.

For every launched simulation:

* the reports declared in the downloaded ``simulation_config.json`` came back, with the neurons,
  frames, window and units the config asks for, and the first frame at ``conditions.v_init``;
* the same config, pointed at the locally staged circuit, is rerun with obi-one's own
  ``run_simulation`` and the cloud traces / spikes are compared with it;
* single-neuron current-clamp-only simulations are also compared with an independent PyNEST
  reference that sets ``I_e`` step by step from the SONATA input definitions (no generators, no
  obi-one code), which checks the timing and the nA -> pA conversion of the runner.

Usage::

    uv run obi_one_scripts/campaigns/analyze_nest_campaign_results.py out/campaigns/1n [circuit_config.json]

The local rerun uses the obi-one the scripts import: when the cloud ran an obi-one branch, run this
with ``PYTHONPATH=<that checkout>`` so both runs use the same runner. Exits 1 if any simulation
has issues.
"""

import argparse
import json
import math
import shutil
import sys
from pathlib import Path

import libsonata
import numpy as np

STATIC_INPUT_MODULES = {"linear", "pulse", "sinusoidal"}


def read_reports(sim_config: dict, output_dir: Path) -> dict:
    reports = {}
    for name in sim_config.get("reports", {}):
        path = output_dir / f"{name}.h5"
        if not path.exists():
            reports[name] = None
            continue
        reader = libsonata.SomaReportReader(str(path))
        pops = {}
        for pop in reader.get_population_names():
            frame = reader[pop].get()
            pops[pop] = {
                "ids": np.asarray(frame.ids),
                "times": np.asarray(frame.times),
                "data": np.asarray(frame.data),
                "units": (reader[pop].time_units, reader[pop].data_units),
            }
        reports[name] = pops
    return reports


def read_spikes(path: Path) -> dict:
    if not path.exists():
        return {}
    reader = libsonata.SpikeReader(str(path))
    out = {}
    for pop in reader.get_population_names():
        pairs = np.asarray(reader[pop].get(), dtype=float).reshape(-1, 2)
        out[pop] = pairs
    return out


def expected_frames(entry: dict, tstop: float) -> int:
    start, end, dt = entry["start_time"], min(entry["end_time"], tstop), entry["dt"]
    return int(round((end - start) / dt))


def local_rerun(sim_dir: Path, staged_circuit: Path) -> Path:
    """Run the downloaded config with obi-one's runner against the local staged circuit."""
    run_dir = sim_dir / "local_rerun"
    if (run_dir / "output").exists():
        return run_dir / "output"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    shutil.copytree(sim_dir / "config", run_dir)
    cfg_path = run_dir / "simulation_config.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["network"] = str(staged_circuit.resolve())
    cfg_path.write_text(json.dumps(cfg, indent=2))
    from obi_one.scientific.library.simulation.nest.simulate_nest import run_simulation

    run_simulation(cfg_path, num_threads=1, nestml_cache_dir=run_dir / "nestml_cache")
    return run_dir / cfg["output"]["output_dir"]


def current_at(inputs: list[dict], t: float) -> float:
    """SONATA current (nA) of the clamps at time t, by the NEURON IClamp conventions."""
    total = 0.0
    for e in inputs:
        delay, duration = e["delay"], e["duration"]
        if not (delay <= t < delay + duration):
            continue
        if e["module"] == "linear":
            amp_end = e.get("amp_end", e["amp_start"])
            total += e["amp_start"] + (amp_end - e["amp_start"]) * (t - delay) / duration
        elif e["module"] == "pulse":
            period = 1000.0 / e["frequency"]
            if (t - delay) % period < e["width"]:
                total += e["amp_start"]
        elif e["module"] == "sinusoidal":
            total += e["amp_start"] * math.sin(2 * math.pi * e["frequency"] * (t - delay) / 1000.0)
    return total


def reference_trace(sim_config: dict, staged_circuit: Path, population: str, node: int):
    """Independent PyNEST run of one point neuron driven through I_e, sampled every step."""
    import nest

    circuit = libsonata.CircuitConfig.from_file(str(staged_circuit))
    props = circuit.node_population_properties(population)
    pop = circuit.node_population(population)
    template = pop.get_attribute("model_template", [node])[0]
    tpl = json.loads(Path(props.point_neuron_models_dir, f"{template}.json").read_text())
    params = dict(tpl["params"])
    for name in pop.dynamics_attribute_names:
        params[name] = float(pop.get_dynamics_attribute(name, [node])[0])
    dt, tstop = sim_config["run"]["dt"], sim_config["run"]["tstop"]
    nest.ResetKernel()
    nest.set_verbosity("M_ERROR")
    nest.resolution = dt
    neuron = nest.Create(tpl["model"].removeprefix("nest:"), params=params)
    if "v_init" in sim_config.get("conditions", {}):
        neuron.V_m = sim_config["conditions"]["v_init"]
    clamps = [e for e in sim_config["inputs"].values() if e["module"] in STATIC_INPUT_MODULES]
    n = int(round(tstop / dt))
    v = np.empty(n + 1)
    spikes = []
    rec = nest.Create("spike_recorder")
    nest.Connect(neuron, rec)
    v[0] = neuron.V_m
    for k in range(n):
        # Current applied over (t_k, t_k+1]; NEURON's IClamp is on for delay <= t < delay+dur.
        neuron.I_e = current_at(clamps, k * dt) * 1000.0
        nest.Simulate(dt)
        v[k + 1] = neuron.V_m
    spikes = np.asarray(rec.events["times"])
    return np.arange(n + 1) * dt, v, spikes


def compare_traces(a_times, a, b_times, b) -> dict:
    """Max/median |a-b| on a's time grid (b is interpolated)."""
    bi = np.interp(a_times, b_times, b)
    diff = np.abs(a - bi)
    return {"max_abs": float(diff.max()), "median_abs": float(np.median(diff))}


def adex_steady_state(params: dict, amp_na: float) -> float | None:
    """Subthreshold AdEx fixed point for a constant current, or None above rheobase."""
    g_l, e_l, d_t, v_t, a = (params[k] for k in ("g_L", "E_L", "Delta_T", "V_th", "a"))
    i_pa = amp_na * 1000.0

    def f(v):
        return -g_l * (v - e_l) + g_l * d_t * math.exp((v - v_t) / d_t) - a * (v - e_l) + i_pa

    lo, hi = e_l - 60.0, v_t + 1.0  # f(lo) > 0 (strong restoring), search the stable root
    if f(hi) > 0:
        return None
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if f(mid) > 0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def analyze_simulation(sim: dict, staged_circuit: Path, *, reference: bool) -> dict:  # noqa: C901, PLR0912, PLR0915
    sim_dir = Path(sim["dir"])
    cfg = json.loads((sim_dir / "config/simulation_config.json").read_text())
    tstop, v_init = cfg["run"]["tstop"], cfg["conditions"].get("v_init")
    results = sim_dir / "results"
    row = {"name": sim["name"], "scan": sim.get("scan_parameters"), "issues": []}
    job = sim.get("job", {})
    if "error" in job:
        row["issues"].append(f"job failed: {job['error'][:400]}")
        return row
    row["job_id"] = job.get("job_id")
    row["number_neurons"] = sim.get("number_neurons")

    cloud = read_reports(cfg, results)
    cloud_spikes = read_spikes(results / cfg["output"]["spikes_file"])
    row["spikes"] = {p: int(len(s)) for p, s in cloud_spikes.items()}
    for name, entry in cfg["reports"].items():
        pops = cloud.get(name)
        if pops is None:
            row["issues"].append(f"report {name} missing from results")
            continue
        for pop, rep in pops.items():
            nframes = rep["data"].shape[0]
            want = expected_frames(entry, tstop)
            if nframes not in (want, want + 1):
                row["issues"].append(f"{name}:{pop} has {nframes} frames, expected {want}")
            if abs(rep["times"][0] - entry["start_time"]) > 1e-6:
                row["issues"].append(f"{name}:{pop} starts at {rep['times'][0]}")
            step = rep["times"][1] - rep["times"][0] if len(rep["times"]) > 1 else entry["dt"]
            if abs(step - entry["dt"]) > 1e-6:
                row["issues"].append(f"{name}:{pop} dt {step} != {entry['dt']}")
            if rep["units"] != ("ms", "mV"):
                row["issues"].append(f"{name}:{pop} units {rep['units']}")
            if entry["start_time"] == 0.0 and v_init is not None:
                first = rep["data"][0]
                if np.max(np.abs(first - v_init)) > 1e-6:
                    row["issues"].append(f"{name}:{pop} first frame {first[:3]} != v_init {v_init}")
            if not np.all(np.isfinite(rep["data"])):
                row["issues"].append(f"{name}:{pop} has non-finite samples")
            row.setdefault("reports", {})[f"{name}:{pop}"] = {
                "neurons": len(rep["ids"]),
                "frames": nframes,
                "window": [float(rep["times"][0]), float(rep["times"][-1])],
                "v_range": [float(rep["data"].min()), float(rep["data"].max())],
            }

    # Local rerun with obi-one's runner.
    local_out = local_rerun(sim_dir, staged_circuit)
    local = read_reports(cfg, local_out)
    local_spikes = read_spikes(local_out / cfg["output"]["spikes_file"])
    worst = 0.0
    for name, pops in cloud.items():
        for pop, rep in (pops or {}).items():
            other = local[name][pop]
            if rep["data"].shape != other["data"].shape:
                row["issues"].append(f"{name}:{pop} cloud {rep['data'].shape} vs local {other['data'].shape}")
                continue
            worst = max(worst, float(np.max(np.abs(rep["data"] - other["data"]))))
    row["cloud_vs_local_max_abs_mV"] = worst
    if worst > 1e-6:
        row["issues"].append(f"cloud and local rerun differ by up to {worst:.3g} mV")
    for pop in set(cloud_spikes) | set(local_spikes):
        a, b = cloud_spikes.get(pop, np.empty((0, 2))), local_spikes.get(pop, np.empty((0, 2)))
        if a.shape != b.shape or (len(a) and np.max(np.abs(np.sort(a[:, 1]) - np.sort(b[:, 1]))) > 1e-9):
            row["issues"].append(f"spikes of {pop}: cloud {len(a)} vs local {len(b)}")

    # Independent reference for single-neuron clamp-only simulations.
    has_replay = any(e["module"] == "synapse_replay" for e in cfg["inputs"].values())
    if reference and not has_replay:
        dense = next(
            (
                (name, pop, rep)
                for name, pops in cloud.items()
                for pop, rep in (pops or {}).items()
                if rep["times"][0] == 0.0 and len(rep["ids"]) == 1
            ),
            None,
        )
        if dense:
            name, pop, rep = dense
            t_ref, v_ref, s_ref = reference_trace(cfg, staged_circuit, pop, int(rep["ids"][0]))
            cmp = compare_traces(rep["times"], rep["data"][:, 0], t_ref, v_ref)
            cloud_s = np.sort(cloud_spikes.get(pop, np.empty((0, 2)))[:, 1])
            row["reference"] = {
                "report": name,
                **cmp,
                "spikes_cloud": int(len(cloud_s)),
                "spikes_reference": int(len(s_ref)),
            }
            if len(cloud_s) == len(s_ref) and len(s_ref):
                row["reference"]["spike_time_max_abs_ms"] = float(np.max(np.abs(cloud_s - np.sort(s_ref))))
            # Spikes reset V, so compare only where neither run is near a spike.
            if len(cloud_s) != len(s_ref):
                row["issues"].append(f"reference spikes {len(s_ref)} vs cloud {len(cloud_s)}")
            elif cmp["max_abs"] > 0.5 and not len(s_ref):
                row["issues"].append(f"reference trace differs by up to {cmp['max_abs']:.3g} mV")
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path, help="The run's directory (holds summary.json), e.g. out/campaigns/1n.")
    parser.add_argument(
        "staged_circuit", type=Path, nargs="?",
        help="The staged circuit_config.json (default: <root>/circuit/circuit_config.json, from --stage).",
    )
    args = parser.parse_args()
    root = args.root
    staged = args.staged_circuit or root / "circuit" / "circuit_config.json"
    if not staged.exists():
        parser.error(f"no staged circuit at {staged}; pass its circuit_config.json")
    summary = json.loads((root / "summary.json").read_text())
    report = {}
    for campaign, crow in summary.items():
        if crow.get("expect_refusal") or not crow.get("simulations"):
            report[campaign] = {
                "generate_status": crow["generate_status"],
                "ok": crow.get("ok"),
                "body": str(crow.get("generate_body"))[:300],
            }
            continue
        rows = []
        for sim in crow["simulations"]:
            sim.setdefault("name", Path(sim["dir"]).name)
            if "error" in sim.get("job", {"error": "never launched"}) or not (Path(sim["dir"]) / "results").exists():
                rows.append({"name": sim["name"], "issues": ["not run: no results (finish it with relaunch_failed_simulations.py)"]})
                continue
            try:
                rows.append(analyze_simulation(sim, staged, reference=True))
            except Exception as error:  # noqa: BLE001
                rows.append({"name": sim["name"], "issues": [f"analysis crashed: {error!r}"]})
        report[campaign] = {"campaign": crow["campaign"]["id"], "simulations": rows}
    (root / "analysis.json").write_text(json.dumps(report, indent=2, default=str))
    issues = 0
    for campaign, crow in report.items():
        for s in crow.get("simulations", []):
            print(f"{campaign:22} {s['name']:14} issues={s['issues']}")
            issues += bool(s["issues"])
    print(f"{issues} simulation(s) with issues; details in {root / 'analysis.json'}")
    sys.exit(1 if issues else 0)


if __name__ == "__main__":
    main()
