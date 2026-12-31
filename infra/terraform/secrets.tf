# ==============================================================================
# ECG-CTMT Platform — AWS Secrets Manager Integration
# Satisfies: GAP-02 (Cloud Secret Management & Zero Plaintext Secrets on Disk)
# ==============================================================================

resource "random_password" "jwt_secret" {
  length  = 64
  special = false
}

resource "random_password" "redis_password" {
  length  = 32
  special = false
}

resource "aws_secretsmanager_secret" "staging_credentials" {
  name                    = "ecg-ctmt/staging/credentials"
  description             = "Runtime credentials for ECG-CTMT Staging Environment"
  recovery_window_in_days = 0 # Immediate deletion on destroy for staging tear-down

  tags = {
    Name = "ecg-ctmt-staging-credentials"
  }
}

resource "aws_secretsmanager_secret_version" "staging_credentials_val" {
  secret_id = aws_secretsmanager_secret.staging_credentials.id

  secret_string = jsonencode({
    ENVIRONMENT                  = "staging"
    CLINICAL_PREDICTIONS_ENABLED = "false"
    DATABASE_URL                 = "postgresql+asyncpg://ecg_app:${random_password.rds_password.result}@${aws_db_instance.staging_db.address}:5432/ecg_ctmt_staging"
    JWT_SECRET_KEY               = random_password.jwt_secret.result
    REDIS_PASSWORD               = random_password.redis_password.result
    S3_BUCKET_UPLOADS            = aws_s3_bucket.uploads_bucket.id
    S3_REGION                    = var.aws_region
    CORS_ALLOWED_ORIGINS         = "https://staging.ecg-ctmt.internal"
  })
}
