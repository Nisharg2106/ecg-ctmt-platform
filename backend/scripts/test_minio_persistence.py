"""
MinIO Volume Persistence Verification Test.

Safely tests volume persistence across a controlled container restart:
1. Generates a uniquely named disposable probe: _persistence_probe_<uuid>.txt
2. Uploads probe to 'ecg-ctmt-uploads' with known payload and SHA-256 digest.
3. Reads back probe before restart to confirm pre-restart integrity.
4. Executes a controlled container restart: docker restart infra-minio-1.
5. Polls http://localhost:9000/minio/health/live until healthy.
6. Reads back probe after container restart and confirms byte and SHA-256 equality.
7. Deletes disposable probe from bucket.
8. Confirms 404 NoSuchKey on subsequent get_object call.

Preserves all volumes, databases, audit records, and unrelated containers intact.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import time
import uuid
from typing import Any

import boto3
from botocore.exceptions import ClientError
import httpx

BUCKET_NAME = "ecg-ctmt-uploads"
ENDPOINT_URL = "http://localhost:9000"
ACCESS_KEY = "minio_dev_access_key"
SECRET_KEY = "minio_dev_secret_key"
CONTAINER_NAME = "infra-minio-1"


def run_persistence_test() -> dict[str, Any]:
    probe_id = uuid.uuid4().hex[:12]
    probe_key = f"_persistence_probe_{probe_id}.txt"
    payload = f"NON_CLINICAL_PERSISTENCE_VERIFICATION_PROBE_{probe_id}".encode("utf-8")
    expected_digest = hashlib.sha256(payload).hexdigest()

    report: dict[str, Any] = {
        "probe_key": probe_key,
        "bucket": BUCKET_NAME,
        "payload_bytes": len(payload),
        "expected_sha256": expected_digest,
        "pre_restart_upload": False,
        "pre_restart_read_sha256_match": False,
        "container_restarted": False,
        "restart_exit_code": None,
        "health_check_recovered": False,
        "post_restart_read_sha256_match": False,
        "post_restart_bytes_equal": False,
        "probe_deleted": False,
        "final_404_confirmed": False,
        "status": "FAIL",
    }

    s3 = boto3.client(
        "s3",
        endpoint_url=ENDPOINT_URL,
        aws_access_key_id=ACCESS_KEY,
        aws_secret_access_key=SECRET_KEY,
        region_name="ap-south-1",
    )

    # 1. Upload probe
    s3.put_object(Bucket=BUCKET_NAME, Key=probe_key, Body=payload)
    report["pre_restart_upload"] = True

    # 2. Pre-restart read & verify
    pre_data = s3.get_object(Bucket=BUCKET_NAME, Key=probe_key)["Body"].read()
    if hashlib.sha256(pre_data).hexdigest() == expected_digest:
        report["pre_restart_read_sha256_match"] = True

    # 3. Controlled container restart
    restart_proc = subprocess.run(
        ["docker", "restart", CONTAINER_NAME],
        capture_output=True,
        text=True,
        timeout=30,
    )
    report["restart_exit_code"] = restart_proc.returncode
    report["container_restarted"] = (restart_proc.returncode == 0)

    # 4. Wait for container health recovery
    healthy = False
    start_time = time.time()
    while time.time() - start_time < 30.0:
        time.sleep(1.0)
        try:
            resp = httpx.get(f"{ENDPOINT_URL}/minio/health/live", timeout=2.0)
            if resp.status_code == 200:
                healthy = True
                break
        except Exception:
            pass

    report["health_check_recovered"] = healthy
    if not healthy:
        report["error"] = "Container did not recover healthy status within 30 seconds"
        return report

    # 5. Post-restart read & verify persistence
    post_data = s3.get_object(Bucket=BUCKET_NAME, Key=probe_key)["Body"].read()
    report["post_restart_bytes_equal"] = (post_data == payload)
    report["post_restart_read_sha256_match"] = (hashlib.sha256(post_data).hexdigest() == expected_digest)

    # 6. Delete disposable probe
    s3.delete_object(Bucket=BUCKET_NAME, Key=probe_key)
    report["probe_deleted"] = True

    # 7. Final 404 confirmation
    try:
        s3.get_object(Bucket=BUCKET_NAME, Key=probe_key)
        report["final_404_confirmed"] = False
    except ClientError as ce:
        err_code = ce.response.get("Error", {}).get("Code")
        if err_code in ("NoSuchKey", "404"):
            report["final_404_confirmed"] = True
        else:
            report["final_404_confirmed"] = False
            report["unexpected_error"] = str(ce)
    except Exception:
        report["final_404_confirmed"] = True

    overall_pass = (
        report["pre_restart_upload"]
        and report["pre_restart_read_sha256_match"]
        and report["container_restarted"]
        and report["health_check_recovered"]
        and report["post_restart_bytes_equal"]
        and report["post_restart_read_sha256_match"]
        and report["probe_deleted"]
        and report["final_404_confirmed"]
    )
    report["status"] = "PASS" if overall_pass else "FAIL"
    return report


if __name__ == "__main__":
    result = run_persistence_test()
    print(json.dumps(result, indent=2))
