import json
import uuid
from pathlib import Path

import httpx
import pytest

from campaigns import run_campaigns_via_ui as driver
from scripts import obi_launch


@pytest.fixture
def run(tmp_path):
    """A summary with one campaign of three simulations, and their activity ids."""
    summary = driver.Summary(tmp_path / "summary.json")
    sims = [{"id": f"s{i}", "name": f"S{i}", "dir": str(tmp_path / f"S{i}")} for i in range(3)]
    summary.data["c"] = {
        "expect_refusal": False,
        "generate_status": 200,
        "simulations": sims,
        "task_type": "circuit_simulation",
        "expected_task_type": "circuit_simulation_nest_machine",
    }
    activities = {sim["id"]: str(uuid.uuid4()) for sim in sims}
    return summary, sims, activities


def downloads_into_results(monkeypatch):
    def download(_db, _activity, out, **_kwargs):
        Path(out).mkdir(parents=True, exist_ok=True)
        return {"downloaded": True}

    monkeypatch.setattr(obi_launch, "download_result", download)


class TestLaunch:
    def test_job_ids_are_saved_at_submission_and_failures_kept(self, monkeypatch, run):
        summary, sims, activities = run

        def launch_and_wait(task_type, config_id, log, expected_task_type=None, on_submitted=None):
            on_submitted({"job_id": f"job-{config_id}", "activity_id": activities[config_id]})
            if config_id == "s0":
                raise obi_launch.JobFollowError("tunnel gone", job_id="job-s0", activity_id=activities["s0"])
            if config_id == "s1":
                raise httpx.ConnectError("service down")
            return {"job_id": f"job-{config_id}", "activity_id": activities[config_id], "status": "done"}

        def failing_download(*_args, **_kwargs):
            raise RuntimeError("entitycore 502")

        monkeypatch.setattr(obi_launch, "launch_and_wait", launch_and_wait)
        monkeypatch.setattr(obi_launch, "download_result", failing_download)
        pairs = [(sim, summary.data["c"]) for sim in sims]
        driver.run_parallel(lambda s, r: driver.launch_simulation(None, s, r, summary.save), pairs, 3)

        on_disk = json.loads(summary.path.read_text())["c"]["simulations"]
        assert [s["job"]["job_id"] for s in on_disk] == ["job-s0", "job-s1", "job-s2"]
        assert [s["job"]["resumable"] for s in on_disk] == [True, False, False]
        assert "entitycore 502" in on_disk[2]["job"]["error"]
        assert driver.campaign_ok(summary.data["c"]) is False


class TestResume:
    def test_follows_downloads_relaunches_or_launches(self, monkeypatch, run):
        summary, sims, activities = run
        sims[0]["job"] = {"job_id": "job-s0", "activity_id": activities["s0"], "error": "x", "resumable": True}
        sims[1]["job"] = {"job_id": "job-s1", "activity_id": activities["s1"], "error": "y"}
        sims[2]["job"] = {"job_id": "job-s2", "activity_id": activities["s2"], "status": "done"}
        sims.append({"id": "s3", "name": "S3", "dir": str(Path(sims[0]["dir"]).parent / "S3")})
        activities["s3"] = str(uuid.uuid4())
        states = {"job-s0": "running", "job-s1": "error"}
        monkeypatch.setattr(obi_launch, "job_status", lambda job_id, **_kw: {"status": states[job_id]})
        monkeypatch.setattr(obi_launch, "follow", lambda job_id, log, **_kw: {"status": "done"})
        launched = []

        def launch_and_wait(task_type, config_id, log, expected_task_type=None, on_submitted=None):
            launched.append(config_id)
            on_submitted({"job_id": f"new-{config_id}", "activity_id": activities[config_id]})
            return {"job_id": f"new-{config_id}", "activity_id": activities[config_id], "status": "done"}

        monkeypatch.setattr(obi_launch, "launch_and_wait", launch_and_wait)
        downloads_into_results(monkeypatch)

        actions = [driver.resume_simulation(None, s, summary.data["c"], summary.save) for s in sims]

        assert actions[0].startswith("followed job job-s0")  # still running: followed, not relaunched
        assert actions[1].startswith("relaunched")  # ended in error
        assert actions[2] == "downloaded"  # done, results missing locally
        assert actions[3] == "launched"  # never submitted
        assert launched == ["s1", "s3"]
        assert sims[0]["job"]["job_id"] == "job-s0"
        assert driver.campaign_ok(summary.data["c"])


class TestCampaignOk:
    def test_refusal_needs_400_or_422(self):
        assert driver.campaign_ok({"expect_refusal": True, "generate_status": 422})
        assert not driver.campaign_ok({"expect_refusal": True, "generate_status": 200})

    def test_generate_only(self):
        assert driver.campaign_ok({"expect_refusal": False, "generate_status": 200, "generate_only": True, "simulations": []})

    def test_never_launched_is_not_ok(self):
        row = {"expect_refusal": False, "generate_status": 200, "simulations": [{"id": "s"}]}
        assert not driver.campaign_ok(row)
