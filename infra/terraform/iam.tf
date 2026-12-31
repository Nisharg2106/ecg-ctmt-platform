# ==============================================================================
# ECG-CTMT Platform — IAM Roles & Least Privilege Policies
# Satisfies: Task 8 (IAM roles & Systems Manager access)
# ==============================================================================

# --- EC2 Instance IAM Role ---
resource "aws_iam_role" "ec2_role" {
  name = "ecg-ctmt-staging-ec2-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Service = "ec2.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })

  tags = {
    Name = "ecg-ctmt-staging-ec2-role"
  }
}

# --- Attach AWS Systems Manager (SSM) Managed Policy ---
# Enables secure shell access, inventory, and Run Command without open SSH port 22
resource "aws_iam_role_policy_attachment" "ssm_core" {
  role       = aws_iam_role.ec2_role.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

# --- Least-Privilege Custom Policy for S3, Secrets Manager, ECR, and CloudWatch ---
resource "aws_iam_policy" "staging_runtime_policy" {
  name        = "ecg-ctmt-staging-runtime-policy"
  description = "Allows EC2 staging host to pull ECR images, read secrets, access S3, and ship logs"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      # Read Staging Secret
      {
        Sid    = "SecretsManagerRead"
        Effect = "Allow"
        Action = [
          "secretsmanager:GetSecretValue",
          "secretsmanager:DescribeSecret"
        ]
        Resource = aws_secretsmanager_secret.staging_credentials.arn
      },
      # S3 Uploads Bucket Access
      {
        Sid    = "S3UploadsAccess"
        Effect = "Allow"
        Action = [
          "s3:ListBucket",
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject"
        ]
        Resource = [
          aws_s3_bucket.uploads_bucket.arn,
          "${aws_s3_bucket.uploads_bucket.arn}/*"
        ]
      },
      # ECR Image Pull Access
      {
        Sid    = "ECRToken"
        Effect = "Allow"
        Action = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Sid    = "ECRPull"
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:GetDownloadUrlForLayer",
          "ecr:BatchGetImage"
        ]
        Resource = [
          aws_ecr_repository.backend.arn,
          aws_ecr_repository.frontend.arn
        ]
      },
      # CloudWatch Logs Shipping
      {
        Sid    = "CloudWatchLogs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents",
          "logs:DescribeLogStreams"
        ]
        Resource = "${aws_cloudwatch_log_group.staging_logs.arn}:*"
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "runtime_policy_attach" {
  role       = aws_iam_role.ec2_role.name
  policy_arn = aws_iam_policy.staging_runtime_policy.arn
}

# --- Instance Profile for EC2 Host ---
resource "aws_iam_instance_profile" "ec2_profile" {
  name = "ecg-ctmt-staging-ec2-profile"
  role = aws_iam_role.ec2_role.name
}
