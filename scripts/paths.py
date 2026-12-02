"""Repository-level directories, so scripts in any subfolder share one ``out/`` and ``data/``."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "out"
DATA_DIR = REPO_ROOT / "data"
