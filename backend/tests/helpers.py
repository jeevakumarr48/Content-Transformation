import time


def wait_for_job(client, job_id, timeout=60.0, statuses=("completed", "failed", "cancelled")):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/jobs/{job_id}").json()
        if data["status"] in statuses:
            return data
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish: {data}")
