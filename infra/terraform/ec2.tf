# ==============================================================================
# ECG-CTMT Platform — EC2 Compute Host & Application Load Balancer
# Satisfies: Confirmed decision (Single hardened EC2 VM with Docker Compose)
# ==============================================================================

# Fetch latest Ubuntu 22.04 LTS ARM64 AMI for t4g Graviton instance
data "aws_ami" "ubuntu_arm64" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd/ubuntu-jammy-22.04-arm64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

# --- Hardened EC2 Compute Instance ---
resource "aws_instance" "staging_host" {
  ami                  = data.aws_ami.ubuntu_arm64.id
  instance_type        = var.ec2_instance_type
  subnet_id            = aws_subnet.private_app_1.id
  vpc_security_group_ids = [aws_security_group.ec2_sg.id]
  iam_instance_profile = aws_iam_instance_profile.ec2_profile.name

  # Enforce IMDSv2 Strictly (Prevents SSRF credential exfiltration)
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  # Encrypted gp3 Root Block Device
  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.ec2_volume_size_gb
    encrypted             = true
    delete_on_termination = true

    tags = {
      Name = "ecg-ctmt-staging-root-ebs"
    }
  }

  user_data = <<-EOF
              #!/bin/bash
              set -e
              # System updates & Docker installation
              apt-get update
              apt-get install -y ca-certificates curl gnupg lsb-release awscli jq
              mkdir -p /etc/apt/keyrings
              curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
              echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | tee /etc/apt/sources.list.d/docker.list > /dev/null
              apt-get update
              apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

              # Systemd Docker configuration
              systemctl enable docker
              systemctl start docker

              # Setup application directory
              mkdir -p /opt/ecg-ctmt-platform
              chown -R ubuntu:ubuntu /opt/ecg-ctmt-platform
              EOF

  tags = {
    Name = "ecg-ctmt-staging-compute-host"
  }
}

# --- Application Load Balancer (Public Ingress) ---
resource "aws_lb" "staging_alb" {
  name               = "ecg-ctmt-staging-alb"
  internal           = false
  load_balancer_type = "application"
  security_groups    = [aws_security_group.alb_sg.id]
  subnets            = [aws_subnet.public_1.id, aws_subnet.public_2.id]

  drop_invalid_header_fields = true

  tags = {
    Name = "ecg-ctmt-staging-alb"
  }
}

# --- ALB Target Group for EC2 Ingress ---
resource "aws_lb_target_group" "staging_tg" {
  name        = "ecg-ctmt-staging-tg"
  port        = 80
  protocol    = "HTTP"
  vpc_id      = aws_vpc.staging_vpc.id
  target_type = "instance"

  health_check {
    enabled             = true
    path                = "/healthz"
    port                = "80"
    protocol            = "HTTP"
    matcher             = "200"
    interval            = 30
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }

  tags = {
    Name = "ecg-ctmt-staging-tg"
  }
}

resource "aws_lb_target_group_attachment" "staging_attach" {
  target_group_arn = aws_lb_target_group.staging_tg.arn
  target_id        = aws_instance.staging_host.id
  port             = 80
}

# --- ALB HTTP Listener (Port 80) ---
resource "aws_lb_listener" "staging_http" {
  load_balancer_arn = aws_lb_staging_alb.arn
  port              = "80"
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.staging_tg.arn
  }
}
