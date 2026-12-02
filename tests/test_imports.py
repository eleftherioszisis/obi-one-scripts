"""Every script can be imported from its own folder, as ``uv run <script>.py`` runs it.

This catches broken imports and paths after moves or renames. Scripts do their work under
``if __name__ == "__main__"``, so importing them launches nothing.
"""

import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SKIP = {
    "bin/serve_obi_one_branch.py": "runs under the obi-one checkout's venv (uvicorn, app)",
    "legacy/run_circuit_extraction_local.py": "kept for reference; it never ran",
}
NEEDS = {"tasks/emodel/run_emodel_optimization.py": "bluepyemodel"}  # make install-emodel


def scripts():
    listed = subprocess.run(
        ["git", "ls-files", "scripts/*.py", "tasks/*.py", "campaigns/*.py", "tools/*.py", "bin/*.py", "legacy/*.py"],
        cwd=REPO, capture_output=True, text=True, check=True,
    ).stdout.split()
    return [path for path in listed if not path.endswith("__init__.py")]


@pytest.mark.parametrize("path", scripts())
def test_imports(path, monkeypatch):
    if path in SKIP:
        pytest.skip(SKIP[path])
    if path in NEEDS:
        pytest.importorskip(NEEDS[path])
    script = REPO / path
    monkeypatch.syspath_prepend(str(script.parent))
    monkeypatch.setattr("sys.argv", [str(script)])
    name = "imported_" + path.replace("/", "_").removesuffix(".py")
    spec = importlib.util.spec_from_file_location(name, script)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
