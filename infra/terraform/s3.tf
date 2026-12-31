# ==============================================================================
# ECG-CTMT Platform — Amazon S3 Staging Storage
# Satisfies: Task 8 (S3 bucket) & Task 11 (Versioning & recovery configuration)
# ==============================================================================

resource "aws_s3_bucket" "uploads_bucket" {
  bucket        = "ecg-ctmt-staging-uploads-${random_id.suffix.hex}"
  force_destroy = false # Protect against accidental deletion

  tags = {
    Name        = "ecg-ctmt-staging-uploads"
    DataClass   = "Synthetic-Non-Clinical"
  }
}

# --- S3 Versioning (Mandatory for Ransomware & Accidental Deletion Protection) ---
resource "aws_s3_bucket_versioning" "uploads_versioning" {
  bucket = aws_s3_bucket.uploads_bucket.id

  versioning_configuration {
    status = "Enabled"
  }
}

# --- Default Server-Side Encryption (AES256) ---
resource "aws_s3_bucket_server_side_encryption_configuration" "uploads_encryption" {
  bucket = aws_s3_bucket.uploads_bucket.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
    bucket_key_enabled = true
  }
}

# --- Block All Public Access (Strict Enclosure) ---
resource "aws_s3_bucket_public_access_block" "uploads_public_block" {
  bucket = aws_s3_bucket.uploads_bucket.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# --- Bucket Lifecycle Rules (Synthetic Test Data Expiration) ---
resource "aws_s3_bucket_lifecycle_configuration" "uploads_lifecycle" {
  bucket = aws_s3_bucket.uploads_bucket.id

  rule {
    id     = "expire-noncurrent-versions-and-aborted-uploads"
    status = "Enabled"

    # Clean up noncurrent versions after 30 days to limit storage costs
    noncurrent_version_expiration {
      noncurrent_days = 30
    }

    # Automatically abort failed multipart uploads after 7 days
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

# --- Bucket Policy: Deny Unencrypted Uploads & Deny Plaintext HTTP ---
resource "aws_s3_bucket_policy" "uploads_security_policy" {
  bucket = aws_s3_bucket.uploads_bucket.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EnforceTLSRequestsOnly"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          aws_s3_bucket.uploads_bucket.arn,
          "${aws_s3_bucket.uploads_bucket.arn}/*"
        ]
        Condition = {
          Bool = {
            "aws:SecureTransport" = "false"
          }
        }
      },
      {
        Sid       = "DenyUnencryptedObjectUploads"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:PutObject"
        Resource  = "${aws_s3_bucket.uploads_bucket.arn}/*"
        Condition = {
          StringNotEquals = {
            "s3:x-amz-server-side-encryption" = "AES256"
          }
        }
      }
    ]
  })
}
