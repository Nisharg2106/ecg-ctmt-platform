terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.50"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # In actual deployment, configure remote S3 backend with DynamoDB state locking
  # backend "s3" {
  #   bucket         = "ecg-ctmt-terraform-state-ap-south-1"
  #   key            = "staging/terraform.tfstate"
  #   region         = "ap-south-1"
  #   dynamodb_table = "ecg-ctmt-tf-locks"
  #   encrypt        = true
  # }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "ECG-CTMT-Platform"
      Environment = "Staging"
      ManagedBy   = "Terraform"
      Compliance  = "Non-Clinical-Research"
    }
  }
}

data "aws_availability_zones" "available" {
  state = "available"
}

resource "random_id" "suffix" {
  byte_length = 4
}
