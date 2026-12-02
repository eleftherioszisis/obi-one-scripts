"""Inspect or follow a launched job through the obi-one service.

    uv run bin/job.py status <job_id>             one line: status (exit 0 if done, 2 if still active, 1 otherwise)
    uv run bin/job.py logs <job_id> [--stderr] [--tail N]
    uv run bin/job.py follow <job_id> [--log PATH]  wait until it ends, save its logs (exit 0 if done)

The service is ``OBI_ONE_URL`` (default http://127.0.0.1:8101); the platform token is
``ACCESS_TOKEN``, ``ACCESS_TOKEN_FILE`` or, by default, obi_auth (see platform_token).
"""

import argparse
import logging
import sys
from pathlib import Path

from obi_one_scripts.scripts import obi_launch
from obi_one_scripts.scripts.paths import OUT_DIR


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status").add_argument("job_id")
    logs = commands.add_parser("logs")
    logs.add_argument("job_id")
    logs.add_argument("--stderr", action="store_true", help="Only the stderr lines.")
    logs.add_argument("--tail", type=int, help="Only the last N lines.")
    follow = commands.add_parser("follow")
    follow.add_argument("job_id")
    follow.add_argument("--log", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.command == "status":
        status = obi_launch.job_status(args.job_id)["status"]
        print(status)
        sys.exit(0 if status == "done" else 2 if status in obi_launch.ACTIVE_JOB_STATES else 1)
    if args.command == "logs":
        lines = obi_launch.job_log_lines(obi_launch.job_status(args.job_id))
        if args.stderr:
            lines = [line for line in lines if line.startswith("[stderr]")]
        print("\n".join(lines[-args.tail:] if args.tail else lines))
        return
    log = args.log or OUT_DIR / "launches" / f"{args.job_id}.log"
    try:
        job = obi_launch.follow(args.job_id, log)
    except RuntimeError as error:
        print(error, file=sys.stderr)
        sys.exit(1)
    print(f"{job['status']} (logs: {log})")


if __name__ == "__main__":
    main()
