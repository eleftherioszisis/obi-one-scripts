"""``RemoteTaskManager`` and HTTP clients for obi-one, launch-system and entitycore.

The obi-one service of a ``"local"`` deployment is ``obi_launch.service_url()``: ``OBI_ONE_URL``
if set, else the branch service (:8101, ``bin/serve_branch.sh``) if it answers, else the local
service (:8100, ``make run-local``). Submitting logs which service is used and what its jobs run. obi-one
calls read the platform token again on every request (``ACCESS_TOKEN``, ``ACCESS_TOKEN_FILE`` or obi_auth,
see ``platform_token``), so a long run survives a token being replaced.
"""

import json
import logging
import shutil
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from time import sleep
from uuid import UUID

import entitysdk
import httpx
from entitysdk.token_manager import TokenFromFunction, TokenManager
from obi_auth import get_token
from pydantic import BaseModel
from rich.console import Console

from obi_one import LAB_ID_STAGING_TEST, PROJECT_ID_STAGING_TEST
from scripts import obi_launch
from scripts.logs import redact
from scripts.platform_token import access_token

L = logging.getLogger(__name__)

# Job logs contain `[...]` and `:name:` (e.g. WARNING:x:), which rich would read as markup and
# emoji codes; print them as plain text.
CONSOLE = Console(markup=False, highlight=False, emoji=False)

DEFAULT_DOMAINS = {
    "cell_a": {
        "virtual_lab_id": LAB_ID_STAGING_TEST,
        "project_id": PROJECT_ID_STAGING_TEST,
    },
    "cell_b": {
        "virtual_lab_id": "47280b42-f521-4343-adda-8a2aef504f0c",
        "project_id": "afa210d1-ed66-429f-b0b4-3df85e667f4d",
    },
}


def obi_one_url(deployment: str) -> str:
    return {
        "local": obi_launch.service_url(),
        "staging": "https://staging.cell-a.openbraininstitute.org/api/obi-one",
    }[deployment]


class TaskInfo(BaseModel):
    job_id: UUID
    activity_id: UUID


def clean_dir_if_exists(path):
    """Start *path* empty, keeping the previous run's outputs in ``<path>.previous``."""
    path = Path(path)
    if path.exists():
        previous = path.with_name(path.name + ".previous")
        if previous.exists():
            shutil.rmtree(previous)
        path.rename(previous)
        L.warning("Moved the previous outputs of %s to %s", path, previous)
    path.mkdir(parents=True)
    return path


class RemoteTaskManager:
    def __init__(
        self,
        *,
        output_dir,
        task_type,
        subdomain,
        obi_one_deployment,
        launch_system_deployment,
        db_deployment,
        domains=DEFAULT_DOMAINS,
        token=None,
    ):
        data = domains[subdomain]
        self._virtual_lab_id = data["virtual_lab_id"]
        self._project_id = data["project_id"]

        # From the platform, for obi-one and launch-system. Read on every request unless given.
        self._token = token
        access_token()  # fail now, not after the config was registered, if there is none

        # from obi_auth, for long lasting operations as it refreshes the token
        self._token_manager = TokenFromFunction(partial(get_token, environment=db_deployment))

        self.output_dir = clean_dir_if_exists(output_dir)
        self._task_type = task_type
        self._obi_one_deployment = obi_one_deployment
        self._launch_system_deployment = launch_system_deployment
        self._db_deployment = db_deployment
        self._domains = domains

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._token or access_token()}",
            "virtual-lab-id": str(self._virtual_lab_id),
            "project-id": str(self._project_id),
        }

    @property
    def obi_one_url(self) -> str:
        return obi_one_url(self._obi_one_deployment)

    @property
    def obi_one_client(self):
        return OBIClient(httpx.Client(base_url=self.obi_one_url, timeout=300), self._headers)

    @property
    def launch_system_client(self):
        """Get launch-system client.

        Note: Using token manager because jobs are submitted from obi-one.
        This means that we don't need to pass persistent-token stuff here.
        """
        return get_launch_system_client(
            deployment=self._launch_system_deployment,
            token_manager=self._token_manager,
        )

    @property
    def db_client(self):
        return DBClient(
            project_context=entitysdk.ProjectContext(
                virtual_lab_id=self._virtual_lab_id,
                project_id=self._project_id,
                environment=self._db_deployment,
            ),
            token_manager=self._token_manager,
            environment=self._db_deployment,
        )

    def submit_task(self, *, config_id) -> TaskInfo:
        obi_launch.announce_service(self.obi_one_url)
        data = self.obi_one_client.launch_task(task_type=self._task_type, config_id=config_id)
        L.info("Job submitted: %s", data)
        return TaskInfo.model_validate(data)

    def monitor_task(self, task: TaskInfo, check_mode: str, **kwargs) -> dict | None:
        """Follow the job. ``"obi-one"`` (recommended) polls quietly, saves the job's logs to
        ``<output_dir>/job.log`` and prints their tail; it raises unless the job ends ``done``."""
        match check_mode:
            case "stream":
                self.launch_system_client.pprint_messages(task.job_id)
            case "activity":
                self.db_client.poll_status(
                    activity_id=task.activity_id,
                    activity_type=kwargs["activity_type"],
                )
            case "job":
                while True:
                    job = self.launch_system_client.get_job(task.job_id)
                    CONSOLE.print(f"STATUS: {job['status']}")
                    if job["status"] not in obi_launch.ACTIVE_JOB_STATES:
                        if logs := job["logs"]:
                            print_messages(logs=logs["stream"])
                        return job
                    sleep(10)
            case "obi-one":
                job = obi_launch.follow(
                    str(task.job_id),
                    self.output_dir / "job.log",
                    activity_id=str(task.activity_id),
                    base_url=self.obi_one_url,
                    headers=self._headers,
                )
                print("\n".join(obi_launch.job_log_lines(job)[-40:]))
                return job
            case _:
                raise ValueError(f"unknown check_mode {check_mode!r}")
        return None

    def run_task(self, *, config_id, check_mode: str = "obi-one", **kwargs):
        task = self.submit_task(config_id=config_id)
        return self.monitor_task(task=task, check_mode=check_mode, **kwargs)


class OBIClient:
    def __init__(self, http_client, headers=None):
        self._http_client = http_client
        self._headers = headers or obi_launch.obi_one_headers

    def launch_task(self, task_type: str, config_id: str):
        payload = {"task_type": str(task_type), "config_id": str(config_id)}
        response = self._http_client.post(
            "/declared/task/launch", json=payload, headers=self._headers(), timeout=300.0
        )
        if response.is_error:
            msg = f"/declared/task/launch failed {response.status_code}: {response.text}"
            if response.status_code >= 500:
                msg += f"\nService log: {obi_launch.service_log_hint(str(self._http_client.base_url))}"
            raise RuntimeError(msg)
        return response.json()

    def get_task(self, job_id) -> dict:
        return (
            self._http_client.get(f"/declared/task/{job_id}", headers=self._headers())
            .raise_for_status()
            .json()
        )


class LaunchClient:
    def __init__(self, http_client, token_manager):
        self._http_client = http_client
        self._token_manager = token_manager

    def _get_token(self):
        return (
            self._token_manager
            if isinstance(self._token_manager, str)
            else self._token_manager.get_token()
        )

    def get_job(self, job_id: str):
        token = self._get_token()
        return (
            self._http_client.get(
                url=f"/job/{job_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            .raise_for_status()
            .json()
        )

    def stream_messages(self, job_id: str):
        token = self._get_token()
        with self._http_client.stream(
            "GET",
            url=f"/job/{job_id}/stream",
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(connect=10.0, read=None, write=10.0, pool=60.0),
        ) as response:
            response.raise_for_status()
            for msg in response.iter_lines():
                yield json.loads(msg)

    def pprint_messages(self, job_id: str):
        print_messages(self.stream_messages(job_id))


LEVEL_STYLES = {
    "INFO": "dodger_blue1",
    "WARNING": "yellow",
    "DEBUG": "sky_blue1",
    "ERROR": "red",
    "CRITICAL": "bold white on red",
}


def print_messages(logs):
    """Print job log entries, colored by kind, without interpreting their text as markup."""
    for dct in logs:
        dct = {key: redact(value) if isinstance(value, str) else value for key, value in dct.items()}
        match dct["message_type"]:
            case "stdout":
                CONSOLE.print(f"STDOUT: {dct['stdout']}", style="white")
            case "stderr":
                CONSOLE.print(f"STDERR: {dct['stderr']}", style="orange1")
            case "log":
                CONSOLE.print(f"{dct['level']}:{dct['message']}", style=LEVEL_STYLES.get(dct["level"]))
            case "status":
                CONSOLE.print(f"STATUS: {dct['status']}", style="magenta")
            case _:
                CONSOLE.print(str(dct))


class DBClient(entitysdk.Client):
    def poll_status(self, activity_id, activity_type):
        """Poll an activity until it is no longer pending or running; returns it."""
        while True:
            activity = self.get_entity(entity_type=activity_type, entity_id=activity_id)
            CONSOLE.print(f"Status: {activity.status}")
            if activity.status not in {"created", "pending", "running"}:
                return activity
            sleep(10)


def create_activity(
    *,
    client,
    activity_type,
    activity_status: str = "created",  # TODO: Use ActivityStatus when available
    used,
):
    """Creates and registers an activity of the given type."""
    activity = activity_type(
        start_time=datetime.now(UTC),
        used=used,
        status=activity_status,
        authorized_public=False,
    )
    activity = client.register_entity(activity)
    L.info(f"Activity {activity.id} of type '{activity_type.__name__}' created")
    return activity


def get_vlab_proj(subdomain, deployment):
    assert deployment == "staging"
    return DEFAULT_DOMAINS[subdomain]


def get_obi_one_client(virtual_lab_id, project_id, deployment, token=None) -> OBIClient:
    def headers():
        return {
            "Authorization": f"Bearer {token or access_token()}",
            "virtual-lab-id": str(virtual_lab_id),
            "project-id": str(project_id),
        }

    base_url = obi_one_url(deployment)
    L.info("OBI client base_url=%s, vlab_id=%s, proj_id=%s", base_url, virtual_lab_id, project_id)
    return OBIClient(httpx.Client(base_url=base_url, timeout=300), headers)


def get_launch_system_client(deployment, token_manager: str | TokenManager) -> LaunchClient:
    base_url = {
        "local": "http://127.0.0.1:8001",
        "staging": "https://127.0.0.1:4444/api/launch-system",
    }[deployment]
    http_client = httpx.Client(base_url=base_url, verify=False)
    L.info("launch-system client base_url=%s", base_url)
    return LaunchClient(http_client=http_client, token_manager=token_manager)


def get_db_client(*, subdomain, token, project_context=None):
    if project_context is None:
        data = get_vlab_proj(subdomain, "staging")
        project_context = entitysdk.ProjectContext(
            virtual_lab_id=data["virtual_lab_id"],
            project_id=data["project_id"],
            environment="staging",
        )
    L.info("DB client project_context=%s", project_context)
    return DBClient(project_context=project_context, token_manager=token, environment="staging")


def run_cloud_task(task_type, config_id, subdomain, environment):
    """Launch an existing config and stream its job's messages from launch-system."""
    data = get_vlab_proj(subdomain, "staging")
    L.info("vlab-proj: %s", data)
    obi_client = get_obi_one_client(
        virtual_lab_id=data["virtual_lab_id"],
        project_id=data["project_id"],
        deployment=environment,
    )
    ls_client = get_launch_system_client("staging", token_manager=access_token())
    data = obi_client.launch_task(task_type=task_type, config_id=config_id)
    L.info("OBI response: %s", data)
    ls_client.pprint_messages(data["job_id"])
