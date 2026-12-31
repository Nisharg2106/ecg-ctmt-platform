# AWS Staging Phase 2: Monthly Infrastructure Cost Estimate

**Target**: ECG-CTMT Multimodal Cardiac Research Platform  
**Document ID**: `AWS-STAGING-COST-002`  
**Version**: 2.0.0 (Cost Model)  
**Date**: October 30, 2026  
**AWS Region**: `ap-south-1` (Mumbai, India)  
**Auditor / Author Roles**: Senior Cloud Solutions Architect, DevOps Financial Analyst  
**Operational Status**: **Non-Clinical Staging Cost Projection**  

---

## 1. Executive Cost Summary

This document provides a realistic, itemized monthly cost projection for hosting the ECG-CTMT isolated staging platform in AWS Mumbai (`ap-south-1`).

The infrastructure leverages **AWS Graviton (ARM64)** processors for compute and database instances, offering up to **$20\%$ better price-performance** compared to equivalent x86 instances.

| Cost Category | 24/7 Always-On Baseline | Off-Hours Scheduled (12h/5d) | Notes |
| :--- | :---: | :---: | :--- |
| **Compute (EC2 + EBS)** | $106.11 / month | $41.80 / month | 1x `t4g.xlarge` (4 vCPU, 16 GB RAM) + 100 GB gp3 |
| **Database (RDS + Storage)** | $59.48 / month | $24.70 / month | 1x `db.t4g.medium` (2 vCPU, 4 GB RAM) + 50 GB gp3 |
| **Ingress (ALB)** | $21.43 / month | $21.43 / month | 1x Application Load Balancer + LCUs |
| **Networking (NAT Gateway)** | $35.10 / month | $35.10 / month | 1x NAT Gateway + Data Processing |
| **Storage (S3 + ECR)** | $5.30 / month | $5.30 / month | 100 GB S3 Uploads + 20 GB ECR Container Images |
| **Security & Secrets** | $0.50 / month | $0.50 / month | AWS Secrets Manager (1 secret + API requests) |
| **Observability (CloudWatch)**| $5.40 / month | $3.50 / month | 10 GB Logs + 4 Metric Alarms |
| **TOTAL ESTIMATED COST** | **$233.32 / month** | **$132.33 / month** | **Billed in USD to AWS Account** |

---

## 2. Itemized Cost Breakdown (AWS Mumbai ap-south-1)

### 2.1. Compute Tier (EC2 Host)
- **EC2 Instance (`t4g.xlarge`)**:
  - Specifications: 4 vCPU (Graviton2), 16 GB RAM, up to 5 Gbps network.
  - Hourly On-Demand Rate (`ap-south-1`): `$0.1344` / hour.
  - Monthly compute cost (730 hours): `730 * $0.1344 = $98.11`.
- **EBS Storage (100 GB gp3 Root Volume)**:
  - Base gp3 storage rate: `$0.08` per GB-month.
  - Monthly EBS storage: `100 GB * $0.08 = $8.00`.
  - Baseline performance (3,000 IOPS, 125 MB/s) is free.
- **Compute Subtotal**: **`$106.11 / month`**.

### 2.2. Relational Database Tier (Amazon RDS PostgreSQL 16)
- **RDS Instance (`db.t4g.medium`, Single-AZ)**:
  - Specifications: 2 vCPU, 4 GB RAM.
  - Hourly On-Demand Rate (`ap-south-1`): `$0.0736` / hour.
  - Monthly instance cost (730 hours): `730 * $0.0736 = $53.73`.
- **RDS Storage (50 GB gp3 Database Volume)**:
  - Rate: `$0.115` per GB-month.
  - Monthly storage cost: `50 GB * $0.115 = $5.75`.
- **Automated Backup Storage**:
  - AWS provides free backup storage equal to 100% of allocated database storage (50 GB).
  - Cost for 14-day rolling retention: `$0.00`.
- **Performance Insights**: 7-day retention is included at no additional charge.
- **Database Subtotal**: **`$59.48 / month`**.

### 2.3. Networking & Ingress Tier
- **Application Load Balancer (ALB)**:
  - Hourly rate: `$0.0225` / hour $\rightarrow$ `730 * $0.0225 = $16.43`.
  - Load Balancer Capacity Units (LCUs): ~$5.00 for staging synthetic traffic.
  - ALB subtotal: `$21.43 / month`.
- **NAT Gateway (Public Subnet 1a)**:
  - Hourly rate: `$0.045` / hour $\rightarrow$ `730 * $0.045 = $32.85`.
  - Data processing: 50 GB egress $\times$ `$0.045` per GB = `$2.25`.
  - NAT Gateway subtotal: `$35.10 / month`.
- **Networking Subtotal**: **`$56.53 / month`**.

### 2.4. Storage Tier (Amazon S3 & Amazon ECR)
- **Amazon S3 (`ecg-ctmt-staging-uploads`)**:
  - 100 GB synthetic PDF and digitized CSV storage: `100 * $0.023 = $2.30`.
  - Lifecycle management and API PUT/GET requests: ~$1.00.
  - S3 subtotal: `$3.30 / month`.
- **Amazon ECR (Container Registries)**:
  - 20 GB stored Docker layers across backend and frontend: `20 * $0.10 = $2.00`.
  - ECR subtotal: `$2.00 / month`.
- **Storage Subtotal**: **`$5.30 / month`**.

### 2.5. Security, Secrets & Monitoring
- **AWS Secrets Manager**:
  - 1 secret (`ecg-ctmt/staging/credentials`): `$0.40` per secret-month + API requests = **`$0.50 / month`**.
- **Amazon CloudWatch**:
  - Log ingestion: 10 GB per month $\times$ `$0.50` = `$5.00`.
  - 4 Metric Alarms (EC2 CPU, RDS Storage, RDS CPU, ALB 5xx): `4 * $0.10 = $0.40`.
  - CloudWatch subtotal: **`$5.40 / month`**.

---

## 3. High-Impact Cost Optimization Recommendations

1. **Staging Instance Scheduling (Save $100.99 / month — ~43% Reduction)**:
   - Non-clinical staging environments do not require 24/7 uptime.
   - Using AWS Instance Scheduler to stop EC2 and RDS instances during non-working hours (active 08:00 to 20:00 IST, Monday through Friday, 260 hours/month):
     * EC2 compute reduces from $98.11 to $34.94.
     * RDS instance reduces from $53.73 to $19.14.
     * **Total Monthly Cost drops to ~$132.33 / month**.
2. **Single-AZ RDS Selection in Staging**:
   - Setting `rds_multi_az = false` in staging saves **50% on RDS costs** while preserving identical PostgreSQL 16 and pgvector features.
3. **Compute Savings Plans / 1-Year Reserved Instances**:
   - If staging runs continuously for $\ge 1\text{ year}$, committing to an EC2 Instance Savings Plan yields an additional **30% discount** on compute.
