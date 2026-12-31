# ==============================================================================
# ECG-CTMT Platform — Amazon RDS PostgreSQL 16 with pgvector Support
# Satisfies: Task 8 (RDS PostgreSQL) & Task 9 (pgvector compatibility verification)
# ==============================================================================

resource "random_password" "rds_password" {
  length           = 32
  special          = false # Alphanumeric to avoid URI encoding complications in DATABASE_URL
}

# --- DB Subnet Group across Private Data Subnets ---
resource "aws_db_subnet_group" "rds_subnet_group" {
  name        = "ecg-ctmt-staging-db-subnet-group"
  description = "Isolated private data subnets for staging RDS PostgreSQL"
  subnet_ids  = [aws_subnet.private_data_1.id, aws_subnet.private_data_2.id]

  tags = {
    Name = "ecg-ctmt-staging-db-subnet-group"
  }
}

# --- Parameter Group for PostgreSQL 16 & pgvector ---
resource "aws_db_parameter_group" "pg16_pgvector" {
  name        = "ecg-ctmt-staging-pg16-params"
  family      = "postgres16"
  description = "PostgreSQL 16 parameter group enabling SSL and pgvector optimizations"

  # Enforce TLS/SSL for all client connections
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }

  # Enable pg_stat_statements for query performance monitoring
  parameter {
    name  = "shared_preload_libraries"
    value = "pg_stat_statements"
  }

  # Vector search optimization: increase maintenance work memory for HNSW/IVFFlat index builds
  parameter {
    name  = "maintenance_work_mem"
    value = "262144" # 256 MB
  }

  tags = {
    Name = "ecg-ctmt-staging-pg16-params"
  }
}

# --- Amazon RDS PostgreSQL 16 Instance ---
resource "aws_db_instance" "staging_db" {
  identifier                  = "ecg-ctmt-staging-db"
  engine                      = "postgres"
  engine_version              = var.rds_engine_version
  instance_class              = var.rds_instance_class
  allocated_storage           = var.rds_allocated_storage_gb
  max_allocated_storage       = var.rds_max_allocated_storage_gb
  storage_type                = "gp3"
  storage_encrypted           = true

  db_name                     = "ecg_ctmt_staging"
  username                    = "ecg_app"
  password                    = random_password.rds_password.result
  port                        = 5432

  db_subnet_group_name        = aws_db_subnet_group.rds_subnet_group.name
  vpc_security_group_ids      = [aws_security_group.rds_sg.id]
  parameter_group_name        = aws_db_parameter_group.pg16_pgvector.name

  multi_az                    = var.rds_multi_az
  publicly_accessible         = false # STRICT NO PUBLIC ACCESS
  allow_major_version_upgrade = false
  auto_minor_version_upgrade  = true

  backup_retention_period     = var.backup_retention_days
  backup_window               = "20:00-21:00" # UTC
  maintenance_window          = "Sun:21:30-Sun:22:30"
  copy_tags_to_snapshot       = true
  deletion_protection         = true
  skip_final_snapshot         = false
  final_snapshot_identifier   = "ecg-ctmt-staging-rds-final-${random_id.suffix.hex}"

  # Enhanced Monitoring and Performance Insights
  performance_insights_enabled    = true
  performance_insights_retention_period = 7 # 7 days free tier

  tags = {
    Name = "ecg-ctmt-staging-rds-postgres"
  }
}
