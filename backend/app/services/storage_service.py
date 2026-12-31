"""Thin wrapper around boto3 for the S3-compatible object store (MinIO in
dev, AWS S3 ap-south-1 / India cloud in production — same interface, §2.1)."""
import boto3
from botocore.client import Config

from app.core.config import get_settings
from app.core.secret_policy import s3_put_extra_args

_settings = get_settings()

_client = boto3.client(
    "s3",
    endpoint_url=_settings.s3_endpoint_url,
    aws_access_key_id=_settings.s3_access_key,
    aws_secret_access_key=_settings.s3_secret_key,
    region_name=_settings.s3_region,
    config=Config(signature_version="s3v4"),
)


def ensure_bucket(bucket: str) -> None:
    existing = {b["Name"] for b in _client.list_buckets().get("Buckets", [])}
    if bucket not in existing:
        # S3 rejects CreateBucket without a LocationConstraint in every region except us-east-1
        # (IllegalLocationConstraintException), so a bucket that does not exist yet could never be created elsewhere.
        kwargs: dict = {"Bucket": bucket}
        if _settings.s3_region and _settings.s3_region != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": _settings.s3_region}
        _client.create_bucket(**kwargs)


def put_object(bucket: str, key: str, data: bytes) -> str:
    ensure_bucket(bucket)
    _client.put_object(
        Bucket=bucket, Key=key, Body=data,
        **s3_put_extra_args(_settings.s3_server_side_encryption, _settings.s3_kms_key_id),
    )
    return f"s3://{bucket}/{key}"


def get_object(bucket: str, key: str) -> bytes:
    resp = _client.get_object(Bucket=bucket, Key=key)
    return resp["Body"].read()
