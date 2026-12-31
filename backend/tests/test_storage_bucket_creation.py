"""ensure_bucket must create buckets the way S3 requires outside us-east-1 (found by the Phase 8 browser E2E run)."""
import pytest

from app.services import storage_service as svc


class _FakeS3:
    def __init__(self):
        self.created = []

    def list_buckets(self):
        return {"Buckets": []}

    def create_bucket(self, **kw):
        self.created.append(kw)


@pytest.mark.parametrize("region,expected", [
    ("ap-south-1", {"Bucket": "b", "CreateBucketConfiguration": {"LocationConstraint": "ap-south-1"}}),
    ("eu-west-1", {"Bucket": "b", "CreateBucketConfiguration": {"LocationConstraint": "eu-west-1"}}),
    ("us-east-1", {"Bucket": "b"}),
])
def test_create_bucket_sends_location_constraint_except_us_east_1(monkeypatch, region, expected):
    fake = _FakeS3()
    monkeypatch.setattr(svc, "_client", fake)
    monkeypatch.setattr(svc._settings, "s3_region", region)
    svc.ensure_bucket("b")
    assert fake.created == [expected]


def test_existing_bucket_is_left_alone(monkeypatch):
    fake = _FakeS3()
    fake.list_buckets = lambda: {"Buckets": [{"Name": "b"}]}
    monkeypatch.setattr(svc, "_client", fake)
    svc.ensure_bucket("b")
    assert fake.created == []
