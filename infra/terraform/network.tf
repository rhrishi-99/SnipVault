locals {
  name = "snipvault-${var.environment}"
  azs  = slice(data.aws_availability_zones.available.names, 0, 3)
}

data "aws_availability_zones" "available" {
  state = "available"
}

# Three AZs. Subnet layout in a /16 (example: 10.0.0.0/16):
#   public       10.0.0.0/24  - 10.0.2.0/24     load balancers, NAT gateways
#   database     10.0.10.0/24 - 10.0.12.0/24    RDS
#   elasticache  10.0.13.0/24 - 10.0.15.0/24    Redis
#   private      10.0.16.0/20 - 10.0.48.0/20    nodes and pods (the VPC CNI gives every
#                                               pod a VPC address, so these are large)
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 5.21"

  name = local.name
  cidr = var.vpc_cidr
  azs  = local.azs

  public_subnets      = [for i, _ in local.azs : cidrsubnet(var.vpc_cidr, 8, i)]
  database_subnets    = [for i, _ in local.azs : cidrsubnet(var.vpc_cidr, 8, i + 10)]
  elasticache_subnets = [for i, _ in local.azs : cidrsubnet(var.vpc_cidr, 8, i + 13)]
  private_subnets     = [for i, _ in local.azs : cidrsubnet(var.vpc_cidr, 4, i + 1)]

  enable_nat_gateway     = true
  single_nat_gateway     = var.single_nat_gateway
  one_nat_gateway_per_az = !var.single_nat_gateway
  enable_dns_hostnames   = true

  # Databases get subnet groups but no route to the internet.
  create_database_subnet_group           = true
  create_database_subnet_route_table     = true
  create_database_internet_gateway_route = false
  create_elasticache_subnet_group        = true

  # Where the AWS load balancer integration may place load balancers.
  public_subnet_tags  = { "kubernetes.io/role/elb" = 1 }
  private_subnet_tags = { "kubernetes.io/role/internal-elb" = 1 }
}
