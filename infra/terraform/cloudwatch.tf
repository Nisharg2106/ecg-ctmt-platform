# ==============================================================================
# ECG-CTMT Platform — CloudWatch Monitoring & Metric Alarms
# Satisfies: Task 8 (CloudWatch Monitoring & Alerting)
# ==============================================================================

resource "aws_cloudwatch_log_group" "staging_logs" {
  name              = "/ecg-ctmt/staging"
  retention_in_days = 30

  tags = {
    Name = "ecg-ctmt-staging-logs"
  }
}

# --- CloudWatch Metric Alarm: EC2 High CPU ---
resource "aws_cloudwatch_metric_alarm" "ec2_cpu_high" {
  alarm_name          = "ecg-ctmt-staging-ec2-cpu-high"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "CPUUtilization"
  namespace           = "AWS/EC2"
  period              = 300 # 5 minutes
  statistic           = "Average"
  threshold           = 80
  alarm_description   = "Triggers when staging EC2 CPU exceeds 80% for 10 minutes"

  dimensions = {
    InstanceId = aws_instance.staging_host.id
  }

  tags = {
    Severity = "Warning"
  }
}

# --- CloudWatch Metric Alarm: RDS Low Storage Space ---
resource "aws_cloudwatch_metric_alarm" "rds_storage_low" {
  alarm_name          = "ecg-ctmt-staging-rds-storage-low"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 1
  metric_name         = "FreeStorageSpace"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 10737418240 # 10 GB in bytes
  alarm_description   = "Triggers when staging RDS free storage drops below 10 GB"

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.staging_db.identifier
  }

  tags = {
    Severity = "Critical"
  }
}

# --- CloudWatch Metric Alarm: RDS High CPU ---
resource "aws_cloudwatch_metric_alarm" "rds_cpu_high" {
  alarm_name          = "ecg-ctmt-staging-rds-cpu-high"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "CPUUtilization"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 80
  alarm_description   = "Triggers when staging RDS CPU exceeds 80% for 10 minutes"

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.staging_db.identifier
  }

  tags = {
    Severity = "Warning"
  }
}

# --- CloudWatch Metric Alarm: ALB 5XX HTTP Errors ---
resource "aws_cloudwatch_metric_alarm" "alb_5xx_errors" {
  alarm_name          = "ecg-ctmt-staging-alb-5xx-high"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "HTTPCode_Target_5XX_Count"
  namespace           = "AWS/ApplicationELB"
  period              = 300
  statistic           = "Sum"
  threshold           = 10
  alarm_description   = "Triggers when target group produces more than 10 5XX errors in 5 minutes"

  dimensions = {
    LoadBalancer = aws_lb.staging_alb.arn_suffix
    TargetGroup  = aws_lb_target_group.staging_tg.arn_suffix
  }

  tags = {
    Severity = "High"
  }
}
