# ==============================================================================
# ECG-CTMT Platform — Isolated VPC and Subnet Layout
# Satisfies: GAP-04 (Network & Ingress Security Isolation)
# ==============================================================================

resource "aws_vpc" "staging_vpc" {
  cidr_block           = var.vpc_cidr
  enable_dns_hostnames = true
  enable_dns_support   = true

  tags = {
    Name = "ecg-ctmt-staging-vpc"
  }
}

# --- Internet Gateway (for Public Subnets) ---
resource "aws_internet_gateway" "igw" {
  vpc_id = aws_vpc.staging_vpc.id

  tags = {
    Name = "ecg-ctmt-staging-igw"
  }
}

# --- Public Ingress Subnets (for ALB / NAT Gateway) ---
resource "aws_subnet" "public_1" {
  vpc_id                  = aws_vpc.staging_vpc.id
  cidr_block              = "10.100.1.0/24"
  availability_zone       = data.aws_availability_zones.available.names[0]
  map_public_ip_on_launch = true

  tags = {
    Name = "ecg-ctmt-staging-public-1a"
    Tier = "Public"
  }
}

resource "aws_subnet" "public_2" {
  vpc_id                  = aws_vpc.staging_vpc.id
  cidr_block              = "10.100.2.0/24"
  availability_zone       = data.aws_availability_zones.available.names[1]
  map_public_ip_on_launch = true

  tags = {
    Name = "ecg-ctmt-staging-public-1b"
    Tier = "Public"
  }
}

# --- Elastic IP & NAT Gateway (for Private Subnet Outbound Access) ---
resource "aws_eip" "nat_eip" {
  domain     = "vpc"
  depends_on = [aws_internet_gateway.igw]

  tags = {
    Name = "ecg-ctmt-staging-nat-eip"
  }
}

resource "aws_nat_gateway" "nat_gw" {
  allocation_id = aws_eip.nat_eip.id
  subnet_id     = aws_subnet.public_1.id
  depends_on    = [aws_internet_gateway.igw]

  tags = {
    Name = "ecg-ctmt-staging-nat-gw"
  }
}

# --- Private Application Subnets (for EC2 Compute Host) ---
resource "aws_subnet" "private_app_1" {
  vpc_id                  = aws_vpc.staging_vpc.id
  cidr_block              = "10.100.11.0/24"
  availability_zone       = data.aws_availability_zones.available.names[0]
  map_public_ip_on_launch = false

  tags = {
    Name = "ecg-ctmt-staging-private-app-1a"
    Tier = "Private-App"
  }
}

resource "aws_subnet" "private_app_2" {
  vpc_id                  = aws_vpc.staging_vpc.id
  cidr_block              = "10.100.12.0/24"
  availability_zone       = data.aws_availability_zones.available.names[1]
  map_public_ip_on_launch = false

  tags = {
    Name = "ecg-ctmt-staging-private-app-1b"
    Tier = "Private-App"
  }
}

# --- Private Data Subnets (for RDS PostgreSQL) ---
resource "aws_subnet" "private_data_1" {
  vpc_id                  = aws_vpc.staging_vpc.id
  cidr_block              = "10.100.21.0/24"
  availability_zone       = data.aws_availability_zones.available.names[0]
  map_public_ip_on_launch = false

  tags = {
    Name = "ecg-ctmt-staging-private-data-1a"
    Tier = "Private-Data"
  }
}

resource "aws_subnet" "private_data_2" {
  vpc_id                  = aws_vpc.staging_vpc.id
  cidr_block              = "10.100.22.0/24"
  availability_zone       = data.aws_availability_zones.available.names[1]
  map_public_ip_on_launch = false

  tags = {
    Name = "ecg-ctmt-staging-private-data-1b"
    Tier = "Private-Data"
  }
}

# --- Route Tables & Associations ---
resource "aws_route_table" "public_rt" {
  vpc_id = aws_vpc.staging_vpc.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.igw.id
  }

  tags = {
    Name = "ecg-ctmt-staging-public-rt"
  }
}

resource "aws_route_table_association" "public_1" {
  subnet_id      = aws_subnet.public_1.id
  route_table_id = aws_route_table.public_rt.id
}

resource "aws_route_table_association" "public_2" {
  subnet_id      = aws_subnet.public_2.id
  route_table_id = aws_route_table.public_rt.id
}

resource "aws_route_table" "private_rt" {
  vpc_id = aws_vpc.staging_vpc.id

  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.nat_gw.id
  }

  tags = {
    Name = "ecg-ctmt-staging-private-rt"
  }
}

resource "aws_route_table_association" "private_app_1" {
  subnet_id      = aws_subnet.private_app_1.id
  route_table_id = aws_route_table.private_rt.id
}

resource "aws_route_table_association" "private_app_2" {
  subnet_id      = aws_subnet.private_app_2.id
  route_table_id = aws_route_table.private_rt.id
}

resource "aws_route_table_association" "private_data_1" {
  subnet_id      = aws_subnet.private_data_1.id
  route_table_id = aws_route_table.private_rt.id
}

resource "aws_route_table_association" "private_data_2" {
  subnet_id      = aws_subnet.private_data_2.id
  route_table_id = aws_route_table.private_rt.id
}
