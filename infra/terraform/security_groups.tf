# ==============================================================================
# ECG-CTMT Platform — Security Groups Matrix
# Satisfies: GAP-04 (Network & Ingress Security Isolation)
# Principle: Strict Least Privilege — No direct public database access
# ==============================================================================

# --- 1. Application Load Balancer Security Group ---
resource "aws_security_group" "alb_sg" {
  name        = "ecg-ctmt-staging-alb-sg"
  description = "Controls public inbound traffic to the staging ALB"
  vpc_id      = aws_vpc.staging_vpc.id

  ingress {
    description = "Allow HTTPS inbound from authorized sources"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = var.allowed_ingress_cidrs
  }

  ingress {
    description = "Allow HTTP inbound for HTTPS redirect"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = var.allowed_ingress_cidrs
  }

  egress {
    description = "Allow outbound to EC2 application hosts"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    security_groups = [aws_security_group.ec2_sg.id]
  }

  tags = {
    Name = "ecg-ctmt-staging-alb-sg"
  }
}

# --- 2. EC2 Compute Host Security Group ---
resource "aws_security_group" "ec2_sg" {
  name        = "ecg-ctmt-staging-ec2-sg"
  description = "Controls traffic for the staging Docker Compose EC2 host"
  vpc_id      = aws_vpc.staging_vpc.id

  ingress {
    description     = "Allow HTTP from ALB only"
    from_port       = 80
    to_port         = 80
    protocol        = "tcp"
    security_groups = [aws_security_group.alb_sg.id]
  }

  # MANDATORY SECURITY RULE: Port 22 (SSH) is completely disabled.
  # Remote management is performed exclusively via AWS Systems Manager Session Manager.

  egress {
    description = "Allow outbound HTTPS for AWS APIs, ECR, S3, and SSM"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    description = "Allow outbound PostgreSQL connection to RDS"
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    security_groups = [aws_security_group.rds_sg.id]
  }

  tags = {
    Name = "ecg-ctmt-staging-ec2-sg"
  }
}

# --- 3. Amazon RDS PostgreSQL Security Group ---
resource "aws_security_group" "rds_sg" {
  name        = "ecg-ctmt-staging-rds-sg"
  description = "Controls access to PostgreSQL database (internal only)"
  vpc_id      = aws_vpc.staging_vpc.id

  ingress {
    description     = "Allow PostgreSQL access strictly from EC2 compute host"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.ec2_sg.id]
  }

  # RDS requires zero outbound egress rules
  tags = {
    Name = "ecg-ctmt-staging-rds-sg"
  }
}
