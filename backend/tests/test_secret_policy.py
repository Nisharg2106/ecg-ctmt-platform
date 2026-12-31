"""Unit tests for the deployment-secret policy. No database / pydantic needed (pure functions)."""
import re
import unittest
from pathlib import Path

from app.core.secret_policy import looks_like_placeholder, s3_put_extra_args, secret_problems

STRONG = dict(
    environment="production",
    jwt_secret="kR9vX2mQ7pL4wZ8nB3tY6uF1cH5jG0sD-aE",
    s3_access_key="AKRealLookingAccessId1234",
    s3_secret_key="s3cr3tValueWithEntropy9f8e7d6c5b4a",
    database_url="postgresql+asyncpg://app_user:Xp4$kR9mQ2vL7wZ8@db.internal:5432/ecg",
)


def problems(**over):
    return secret_problems(**{**STRONG, **over})


class SecretPolicyTests(unittest.TestCase):
    def test_strong_production_config_is_accepted(self):
        self.assertEqual(problems(), [])

    def test_dev_environment_is_never_blocked(self):
        self.assertEqual(problems(environment="dev", jwt_secret="x", s3_access_key="", database_url="x"), [])

    def test_staging_is_treated_like_production(self):
        self.assertTrue(problems(environment="staging", jwt_secret="short"))

    def test_short_jwt_rejected(self):
        self.assertTrue(any("JWT_SECRET_KEY" in p for p in problems(jwt_secret="a1B2c3D4e5F6")))

    def test_template_placeholder_jwt_rejected(self):
        # The literal text shipped in infra/backend.env.example (34 chars) used to PASS the guard.
        self.assertTrue(any("JWT" in p for p in problems(jwt_secret="<generate: >=32 random characters>")))

    def test_every_template_value_in_the_repo_is_rejected(self):
        tmpl = Path(__file__).resolve().parents[2] / "infra" / "backend.env.example"
        vals = {}
        for line in tmpl.read_text().splitlines():
            m = re.match(r"^([A-Z0-9_]+)=(.*)$", line)
            if m:
                vals[m.group(1)] = m.group(2).strip()
        got = secret_problems(environment="production", jwt_secret=vals["JWT_SECRET_KEY"],
                              s3_access_key=vals["S3_ACCESS_KEY"], s3_secret_key=vals["S3_SECRET_KEY"],
                              database_url=vals["DATABASE_URL"])
        self.assertEqual(len(got), 4, got)  # JWT, S3 access, S3 secret, DB password all flagged

    def test_low_entropy_long_value_rejected(self):
        self.assertTrue(problems(jwt_secret="a" * 64))
        self.assertTrue(problems(jwt_secret="0123" * 12))

    def test_dev_defaults_rejected_for_s3_and_db(self):
        self.assertTrue(any("S3_ACCESS_KEY" in p for p in problems(s3_access_key="minio_dev_access_key")))
        self.assertTrue(any("S3_SECRET_KEY" in p for p in problems(s3_secret_key="minio_dev_secret_key")))
        self.assertTrue(any("DATABASE_URL" in p for p in problems(database_url="postgresql+asyncpg://ecg_app:ecg_app_dev_password@postgres:5432/ecg")))

    def test_empty_or_missing_credentials_rejected(self):
        self.assertTrue(problems(s3_access_key=""))
        self.assertTrue(problems(database_url="postgresql+asyncpg://user@host/db"))

    def test_messages_never_contain_the_secret_values(self):
        bad = "<generate: >=32 random characters>"
        self.assertFalse(any(bad in p for p in problems(jwt_secret=bad)))

    def test_placeholder_detector(self):
        for v in ("<x>", "CHANGE_ME", "change-me-please", "your_key_here", "example", "dev_only"):
            self.assertTrue(looks_like_placeholder(v), v)
        self.assertFalse(looks_like_placeholder("kR9vX2mQ7pL4wZ8nB3tY6uF1"))


class SseArgsTests(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertEqual(s3_put_extra_args(None), {})
        self.assertEqual(s3_put_extra_args(""), {})

    def test_aes256_and_kms(self):
        self.assertEqual(s3_put_extra_args("AES256"), {"ServerSideEncryption": "AES256"})
        self.assertEqual(s3_put_extra_args("aws:kms", "k1"), {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": "k1"})

    def test_invalid_mode_rejected(self):
        with self.assertRaises(ValueError):
            s3_put_extra_args("rot13")


if __name__ == "__main__":
    unittest.main()
