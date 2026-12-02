"""Launch an existing config through the obi-one service and follow its job.

    uv run bin/launch.py <task_type> <config_id> [--expect <task_type>] [--no-wait] [--log PATH]

Estimates, launches, then follows the job until it ends and saves its logs (default
``out/launches/<job_id>.log``). Prints one JSON line with the task types, job id, activity id and
final status, and exits 1 unless the job ends ``done``. With ``--no-wait`` it prints the
submission and exits; follow it later with ``bin/job.py follow <job_id>``.

``--expect`` checks what the service resolves *task_type* to, e.g. ``circuit_simulation`` ->
``circuit_simulation_nest_machine``. The service is ``OBI_ONE_URL`` (default
http://127.0.0.1:8101); the platform token is ``ACCESS_TOKEN``, ``ACCESS_TOKEN_FILE`` or, by default, obi_auth (see platform_token).
"""

import argparse
import json
import logging
import sys
from pathlib import Path

from obi_one_scripts.scripts import obi_launch
from obi_one_scripts.scripts.paths import OUT_DIR


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("task_type")
    parser.add_argument("config_id")
    parser.add_argument("--expect", help="The task type the service must resolve task_type to.")
    parser.add_argument("--no-wait", action="store_true", help="Submit and exit.")
    parser.add_argument("--log", type=Path, help="Where to save the job's logs.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    submitted = obi_launch.submit(args.task_type, args.config_id, expected_task_type=args.expect)
    if args.no_wait:
        print(json.dumps(submitted))
        return
    log = args.log or OUT_DIR / "launches" / f"{submitted['job_id']}.log"
    try:
        job = obi_launch.follow(submitted["job_id"], log, activity_id=submitted["activity_id"])
        status = job["status"]
    except obi_launch.JobFollowError as error:
        print(json.dumps({**submitted, "status": "unknown", "error": str(error)}))
        sys.exit(1)
    except RuntimeError as error:
        print(json.dumps({**submitted, "status": "failed", "error": str(error), "log": str(log)}))
        sys.exit(1)
    print(json.dumps({**submitted, "status": status, "log": str(log)}))


if __name__ == "__main__":
    main()
