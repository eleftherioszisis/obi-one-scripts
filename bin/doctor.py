"""Check that everything a cloud task launch needs is in place, before launching.

    python3 bin/doctor.py [--url http://127.0.0.1:8101]

Checks the obi-one checkout and its interpreter (and that the installed versions match the
checkout's uv.lock), the service and the commit its jobs will run, the launch-system tunnel, the
AWS session (needed only to restart the tunnel), the platform token (kind and minutes left) and
the obi_auth token used for entitycore. Exits 1 if anything a launch needs is missing.

Uses only the standard library, so any python3 runs it.
"""

import argparse
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Importable without the editable install, so plain python3 runs this file.
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts.platform_token import PlatformTokenError, access_token, claims, minutes_left  # noqa: E402

OBI_ONE_DIR = Path(os.environ.get("OBI_ONE_DIR", REPO.parent / "obi-one")).resolve()
OBI_ONE_PYTHON = Path(os.environ.get("OBI_ONE_PYTHON", OBI_ONE_DIR / ".venv/bin/python"))
STATE_DIR = Path(os.environ.get("OBI_SCRIPTS_STATE", "/tmp/obi-one-scripts"))
TUNNEL_URL = "https://127.0.0.1:4444/api/launch-system/version"
LOCKED_PACKAGES = ("entitysdk", "libsonata", "pydantic", "fastapi")

results: list[tuple[str, str, str]] = []


def report(level: str, check: str, detail: str) -> None:
    results.append((level, check, detail))
    print(f"[{level:4}] {check}: {detail}")


def http_status(url: str) -> tuple[int | None, str]:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(url, timeout=10, context=context) as response:  # noqa: S310
            return response.status, response.read(300).decode(errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, ""
    except (urllib.error.URLError, OSError) as error:
        return None, str(error)


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=False, **kwargs)  # noqa: S603


def check_checkout() -> None:
    if not (OBI_ONE_DIR / "app/application.py").exists():
        report("FAIL", "obi-one checkout", f"{OBI_ONE_DIR} is not an obi-one checkout (set OBI_ONE_DIR)")
        return
    head = run(["git", "-C", str(OBI_ONE_DIR), "log", "-1", "--format=%h %s"]).stdout.strip()
    branch = run(["git", "-C", str(OBI_ONE_DIR), "branch", "--show-current"]).stdout.strip()
    report("OK", "obi-one checkout", f"{OBI_ONE_DIR} on {branch or 'detached'}: {head}")
    if not OBI_ONE_PYTHON.exists():
        report("FAIL", "interpreter", f"{OBI_ONE_PYTHON} missing (set OBI_ONE_PYTHON)")
        return
    probe = run(
        [str(OBI_ONE_PYTHON), "-c",
         "import json, importlib.metadata as m, obi_one; print(json.dumps({'obi_one': obi_one.__file__, "
         f"**{{p: m.version(p) for p in {LOCKED_PACKAGES!r}}}}}))"],
        env={**os.environ, "PYTHONPATH": str(OBI_ONE_DIR)},
        cwd=str(OBI_ONE_DIR),
    )
    if probe.returncode:
        report("FAIL", "interpreter", f"cannot import obi_one: {probe.stderr.strip()[-300:]}")
        return
    installed = json.loads(probe.stdout.strip().splitlines()[-1])
    if not installed["obi_one"].startswith(str(OBI_ONE_DIR)):
        report("WARN", "interpreter", f"obi_one is imported from {installed['obi_one']}, not the checkout")
    lock = (OBI_ONE_DIR / "uv.lock").read_text() if (OBI_ONE_DIR / "uv.lock").exists() else ""
    mismatched = []
    for package in LOCKED_PACKAGES:
        match = re.search(rf'^name = "{package}"\nversion = "([^"]+)"', lock, re.MULTILINE)
        if match and match.group(1) != installed[package]:
            mismatched.append(f"{package} {installed[package]} (lock {match.group(1)})")
    if mismatched:
        report("WARN", "interpreter", "versions differ from uv.lock: " + ", ".join(mismatched))
    else:
        report("OK", "interpreter", f"{OBI_ONE_PYTHON} matches uv.lock for {', '.join(LOCKED_PACKAGES)}")
    # Checked from outside the repo: the venv has a namespace package `scripts` (stray files of
    # other packages) that wins unless this repo is installed as a path entry (compat mode).
    install = f"cd {REPO} && uv pip install --python {OBI_ONE_PYTHON} -e ."
    probe = "import scripts.paths, scripts; print(scripts.__file__)"
    scripts = run([str(OBI_ONE_PYTHON), "-c", probe], cwd="/")
    origin = scripts.stdout.strip()
    if scripts.returncode:
        report("FAIL", "scripts", f"not installed in {OBI_ONE_PYTHON}; run: {install}")
    elif not origin.startswith(str(REPO / "scripts")):
        what = "a namespace package of other packages' files" if origin == "None" else origin
        report("FAIL", "scripts", f"`import scripts` resolves to {what}, not {REPO}; reinstall with: {install} (pyproject.toml sets the compat editable mode this needs)")
    else:
        report("OK", "scripts", f"installed in editable mode from {REPO}")


def check_service(url: str) -> None:
    status, detail = http_status(url.rstrip("/") + "/docs")
    if status != 200:
        report("FAIL", "service", f"{url} does not answer ({status or detail}); start it with bin/serve_branch.sh start <pin sha>")
        return
    port = url.rsplit(":", 1)[-1].strip("/")
    ref = STATE_DIR / f"service-{port}.ref"
    if ref.exists():
        values = dict(line.split("=", 1) for line in ref.read_text().splitlines() if "=" in line)
        report("OK", "service", f"{url} serves {values.get('code_dir')} @ {values.get('code_head', '')[:8]}, "
               f"jobs run commit:{values.get('launch_commit')}")
    else:
        report("WARN", "service", f"{url} answers, but was not started by bin/serve_branch.sh, so the commit its jobs run is unknown")


def check_tunnel() -> None:
    status, detail = http_status(TUNNEL_URL)
    if status == 200:
        report("OK", "tunnel", f"launch-system {json.loads(detail).get('app_version', '?')} at {TUNNEL_URL}")
    else:
        report("FAIL", "tunnel", f"launch-system does not answer at {TUNNEL_URL} ({status or detail}); run bin/tunnel.sh start")


def check_aws() -> None:
    profile = os.environ.get("AWS_PROFILE", "BastionUserAccess-staging")
    try:
        result = run(["aws", "sts", "get-caller-identity", "--profile", profile], timeout=30)
    except (FileNotFoundError, subprocess.TimeoutExpired) as error:
        report("WARN", "aws session", f"cannot check ({error})")
        return
    if result.returncode:
        report("WARN", "aws session", f"expired for {profile}: the tunnel cannot be restarted until `aws sso login --profile {profile}`")
    else:
        report("OK", "aws session", f"{profile} valid")


def check_platform_token() -> None:
    try:
        token = access_token(min_minutes=0)
    except PlatformTokenError as error:
        report("FAIL", "platform token", str(error))
        return
    left = minutes_left(token)
    detail = f"client {claims(token).get('azp')}, {left:.0f} min left"
    report("WARN" if left < 15 else "OK", "platform token", detail + (" - refresh it before a long run" if left < 15 else ""))


def check_obi_auth() -> None:
    if not OBI_ONE_PYTHON.exists():
        return
    try:
        result = run(
            [str(OBI_ONE_PYTHON), "-c", "from obi_auth import get_token; print(len(get_token(environment='staging')))"],
            timeout=45,
        )
    except subprocess.TimeoutExpired:
        report("WARN", "obi_auth token", "timed out; it may be waiting for a browser login")
        return
    if result.returncode:
        report("WARN", "obi_auth token", f"unavailable: {result.stderr.strip().splitlines()[-1] if result.stderr else '?'}")
    else:
        report("OK", "obi_auth token", "available (entitycore calls)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.environ.get("OBI_ONE_URL", "http://127.0.0.1:8101"))
    args = parser.parse_args()
    check_checkout()
    check_service(args.url)
    check_tunnel()
    check_aws()
    check_platform_token()
    check_obi_auth()
    failed = [check for level, check, _ in results if level == "FAIL"]
    print(f"\n{'NOT READY: ' + ', '.join(failed) if failed else 'Ready to launch.'}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
