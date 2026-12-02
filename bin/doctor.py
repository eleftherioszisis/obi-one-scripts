"""Check that everything a cloud task launch needs is in place, before launching.

    make doctor            # or: python3 bin/doctor.py [--url http://127.0.0.1:8101]

Checks the scripts' venv (installed by `make install`, and where obi-one comes from), the obi-one checkout a local service serves and its interpreter, the service and the commit
its jobs will run, the launch-system tunnel, the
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

# Runs with any python3 (standard library only): the token helper is imported from the repo.
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts.platform_token import (  # noqa: E402
    OBI_AUTH_SOURCE,
    PlatformTokenError,
    access_token,
    claims,
    minutes_left,
    token_source,
)

OBI_ONE_DIR = Path(os.environ.get("OBI_ONE_DIR", REPO.parent / "obi-one")).resolve()
OBI_ONE_PYTHON = Path(os.environ.get("OBI_ONE_PYTHON", OBI_ONE_DIR / ".venv/bin/python"))
STATE_DIR = Path(os.environ.get("OBI_SCRIPTS_STATE", "/tmp/obi-one-scripts"))
TUNNEL_URL = "https://127.0.0.1:4444/api/launch-system/version"
LOCAL_SERVICES = ("http://127.0.0.1:8101", "http://127.0.0.1:8100")
STAGING_SERVICE = "https://staging.cell-a.openbraininstitute.org/api/obi-one"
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


def check_scripts_env() -> None:
    """The repo's own venv (make install), which every script runs in through `uv run`."""
    python = REPO / ".venv/bin/python"
    if not python.exists():
        report("FAIL", "scripts venv", f"{python} missing; run `make install` in {REPO}")
        return
    probe = run(
        [str(python), "-c",
         "import json, obi_one, scripts.paths, scripts, importlib.metadata as m; "
         "print(json.dumps({'scripts': str(scripts.__file__), 'obi_one': obi_one.__file__, "
         "'version': m.version('obi-one')}))"],
        cwd="/",
    )
    if probe.returncode:
        report("FAIL", "scripts venv", f"cannot import the scripts' dependencies: {probe.stderr.strip()[-300:]}; run `make install`")
        return
    found = json.loads(probe.stdout.strip().splitlines()[-1])
    if not found["scripts"].startswith(str(REPO / "scripts")):
        what = "a namespace package of other packages' files" if found["scripts"] == "None" else found["scripts"]
        report("FAIL", "scripts venv", f"`import scripts` resolves to {what}, not {REPO}; run `make install` from {REPO} (pyproject.toml sets the compat editable mode this needs)")
        return
    source = found["obi_one"].removesuffix("/obi_one/__init__.py")
    if "site-packages" in source:
        report("OK", "scripts venv", f"{REPO}/.venv, obi-one {found['version']} (the release in uv.lock)")
        return
    head = run(["git", "-C", source, "log", "-1", "--format=%h %s"]).stdout.strip()
    branch = run(["git", "-C", source, "branch", "--show-current"]).stdout.strip()
    report("OK", "scripts venv", f"{REPO}/.venv, obi-one from {source} (PYTHONPATH) on {branch or 'detached'}: {head}")


def check_service_checkout() -> None:
    """The obi-one checkout that a local service (make run-local, bin/serve_branch.sh) serves."""
    if not (OBI_ONE_DIR / "app/application.py").exists():
        report("WARN", "obi-one checkout", f"{OBI_ONE_DIR} is not an obi-one checkout (set OBI_ONE_DIR); needed only to serve obi-one locally")
        return
    head = run(["git", "-C", str(OBI_ONE_DIR), "log", "-1", "--format=%h %s"]).stdout.strip()
    branch = run(["git", "-C", str(OBI_ONE_DIR), "branch", "--show-current"]).stdout.strip()
    report("OK", "obi-one checkout", f"{OBI_ONE_DIR} on {branch or 'detached'}: {head}")
    if not OBI_ONE_PYTHON.exists():
        report("WARN", "service interpreter", f"{OBI_ONE_PYTHON} missing (run `make install-service` in the checkout, or set OBI_ONE_PYTHON)")
        return
    probe = run(
        [str(OBI_ONE_PYTHON), "-c",
         "import json, importlib.metadata as m, obi_one; print(json.dumps({'obi_one': obi_one.__file__, "
         f"**{{p: m.version(p) for p in {LOCKED_PACKAGES!r}}}}}))"],
        env={**os.environ, "PYTHONPATH": str(OBI_ONE_DIR)},
        cwd=str(OBI_ONE_DIR),
    )
    if probe.returncode:
        report("WARN", "service interpreter", f"cannot import obi_one: {probe.stderr.strip()[-300:]}")
        return
    installed = json.loads(probe.stdout.strip().splitlines()[-1])
    lock = (OBI_ONE_DIR / "uv.lock").read_text() if (OBI_ONE_DIR / "uv.lock").exists() else ""
    mismatched = []
    for package in LOCKED_PACKAGES:
        match = re.search(rf'^name = "{package}"\nversion = "([^"]+)"', lock, re.MULTILINE)
        if match and match.group(1) != installed[package]:
            mismatched.append(f"{package} {installed[package]} (lock {match.group(1)})")
    if mismatched:
        report("WARN", "service interpreter", "versions differ from the checkout's uv.lock: " + ", ".join(mismatched))
    else:
        report("OK", "service interpreter", f"{OBI_ONE_PYTHON} matches the checkout's uv.lock")


def service_url(url: str | None) -> str | None:
    """The given URL, else the first local service that answers (branch service, then run-local)."""
    if url:
        return url
    for candidate in LOCAL_SERVICES:
        if http_status(candidate + "/docs")[0] == 200:
            return candidate
    return None


def check_service(url: str | None) -> None:
    found = service_url(url)
    if found is None:
        report("FAIL", "service", f"no obi-one service at {' or '.join(LOCAL_SERVICES)}: start one (bin/serve_branch.sh start <pin sha>, "
               "or make run-local in the obi-one checkout). Scripts that use the deployed staging obi-one "
               f"(obi_one_deployment='staging') need none: check it with OBI_ONE_URL={STAGING_SERVICE} make doctor")
        return
    status, detail = http_status(found.rstrip("/") + "/docs")
    if status != 200:
        report("FAIL", "service", f"{found} does not answer ({status or detail})")
        return
    if not found.startswith("http://127.0.0.1"):
        report("OK", "service", f"{found} answers (deployed obi-one: jobs run its release)")
        return
    port = found.rsplit(":", 1)[-1].strip("/")
    ref = STATE_DIR / f"service-{port}.ref"
    if not ref.exists():
        report("WARN", "service", f"{found} answers, but was not started by bin/serve_branch.sh (e.g. make run-local): it serves "
               "its checkout's code and jobs run the last release tag")
        return
    values = dict(line.split("=", 1) for line in ref.read_text().splitlines() if "=" in line)
    code_dir, head, pin = values.get("code_dir", ""), values.get("code_head", ""), values.get("launch_commit", "")
    detail = f"{found} serves {code_dir} @ {head[:8]}, jobs run commit:{pin}"
    parent = run(["git", "-C", code_dir, "rev-parse", f"{pin}^"]).stdout.strip()
    current = run(["git", "-C", code_dir, "rev-parse", "HEAD"]).stdout.strip()
    if head not in {parent, pin} or current != head:
        report("WARN", "service", f"{detail}; but the pin was made from {parent[:8]} and the checkout is now at {current[:8]}: "
               "the service serves different code than the workers run (restart it on the feature commit)")
    else:
        report("OK", "service", detail)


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
    source = token_source()
    try:
        token = access_token(min_minutes=0)
    except PlatformTokenError as error:
        report("FAIL", "platform token", str(error))
        return
    left = minutes_left(token)
    detail = f"from {source}, client {claims(token).get('azp')}, {left:.0f} min left"
    if source == OBI_AUTH_SOURCE:
        report("OK", "platform token", detail + " (refreshed automatically; single-node jobs only, cluster jobs need a UI token)")
    elif left < 15:
        report("WARN", "platform token", detail + " - refresh it before a long run")
    else:
        report("OK", "platform token", detail)


def check_obi_auth() -> None:
    python = REPO / ".venv/bin/python"
    if not python.exists():
        return
    try:
        result = run(
            [str(python), "-c", "from obi_auth import get_token; print(len(get_token(environment='staging')))"],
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
    parser.add_argument("--url", default=os.environ.get("OBI_ONE_URL"), help="The obi-one service the scripts use (default: OBI_ONE_URL, else the first of :8101 and :8100 that answers).")
    args = parser.parse_args()
    check_scripts_env()
    check_service_checkout()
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
