variable "aws_region" {
  description = "AWS deployment region (ap-south-1 Mumbai confirmed)"
  type        = string
  default     = "ap-south-1"
}

variable "vpc_cidr" {
  description = "CIDR block for the isolated staging VPC"
  type        = string
  default     = "10.100.0.0/16"
}

variable "environment" {
  description = "Deployment environment name"
  type        = string
  default     = "staging"
}

variable "ec2_instance_type" {
  description = "EC2 compute instance type for Docker Compose host"
  type        = string
  default     = "t4g.xlarge" # 4 vCPU, 16 GB RAM (Graviton2, cost-effective in ap-south-1)
}

variable "ec2_volume_size_gb" {
  description = "Size of encrypted gp3 root EBS volume in GB"
  type        = number
  default     = 100
}

variable "rds_engine_version" {
  description = "PostgreSQL engine version supporting pgvector"
  type        = string
  default     = "16.3"
}

variable "rds_instance_class" {
  description = "RDS DB instance class"
  type        = string
  default     = "db.t4g.medium" # 2 vCPU, 4 GB RAM
}

variable "rds_allocated_storage_gb" {
  description = "Allocated gp3 storage for RDS database in GB"
  type        = number
  default     = 50
}

variable "rds_max_allocated_storage_gb" {
  description = "Autoscaling storage upper threshold for RDS in GB"
  type        = number
  default     = 200
}

variable "rds_multi_az" {
  description = "Enable Multi-AZ deployment for high availability"
  type        = bool
  default     = false # Set false in staging to reduce costs; true for production
}

variable "backup_retention_days" {
  description = "Automated backup retention window in days"
  type        = number
  default     = 14
}

variable "allowed_ingress_cidrs" {
  description = "List of authorized CIDR blocks allowed to access staging ALB"
  type        = list(string)
  default     = ["0.0.0.0/0"] # Restrict to corporate VPN / office IPs in actual deployment
}
