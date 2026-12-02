# Legacy files

Kept for reference; no script in this repository uses them.

| File | What it was |
|------|-------------|
| `K_Tst.mod` | NEURON mechanism of the transient K⁺ current (Korngreen & Sakmann 2000), kept next to `obi_one_scripts/tasks/emodel/run_emodel_optimization.py`, which references the `K_Tst` ion channel model by its entitycore ID rather than this file. |
| `simulation_config.json` | A neurodamus-style SONATA simulation config (run, conditions, mechanisms) used as a reference while writing simulation scripts. |
| `tunnel2.sh` | Variant of the tunnel that forwards the bastion's SSH port (22 → local 2222) instead of launch-system. `bin/tunnel.sh` replaces the launch-system tunnel. |
| `rerun_lod2.py` | One-off relaunch of a mesh LOD generation config. It still runs (`uv run legacy/rerun_lod2.py`). |
| `run_circuit_extraction_local.py` | An unfinished local variant of `obi_one_scripts/tasks/circuit_extraction/run_circuit_extraction_cloud.py`: it uses a `TaskManager` that never existed and never runs its config. Use the cloud script. |
