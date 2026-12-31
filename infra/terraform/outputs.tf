output "vpc_id" {
  description = "ID of the isolated staging VPC"
  value       = aws_vpc.staging_vpc.id
}

output "ec2_instance_id" {
  description = "ID of the staging Docker Compose host EC2 instance"
  value       = aws_instance.staging_host.id
}

output "ec2_private_ip" {
  description = "Private IP address of the staging EC2 host"
  value       = aws_instance.staging_host.private_ip
}

output "alb_dns_name" {
  description = "Public DNS name of the staging Application Load Balancer"
  value       = aws_lb.staging_alb.dns_name
}

output "rds_endpoint" {
  description = "Full connection endpoint for staging RDS PostgreSQL"
  value       = aws_db_instance.staging_db.endpoint
}

output "rds_address" {
  description = "Hostname address for staging RDS PostgreSQL"
  value       = aws_db_instance.staging_db.address
}

output "s3_bucket_name" {
  description = "Name of the staging S3 uploads bucket"
  value       = aws_s3_bucket.uploads_bucket.id
}

output "ecr_backend_repo_url" {
  description = "ECR repository URL for backend container image"
  value       = aws_ecr_repository.backend.repository_url
}

output "ecr_frontend_repo_url" {
  description = "ECR repository URL for frontend container image"
  value       = aws_ecr_repository.frontend.repository_url
}

output "secretsmanager_secret_arn" {
  description = "ARN of the Secrets Manager secret storing staging credentials"
  value       = aws_secretsmanager_secret.staging_credentials.arn
}

output "cloudwatch_log_group" {
  description = "Name of the CloudWatch log group for staging logs"
  value       = aws_cloudwatch_log_group.staging_logs.name
}
