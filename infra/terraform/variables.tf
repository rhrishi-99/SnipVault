variable "region" {
  description = "AWS region."
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Environment name, used in resource names and tags."
  type        = string
  default     = "production"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.environment))
    error_message = "Use 2-21 lowercase letters, digits, or hyphens."
  }
}

# ---------------------------------------------------------------- network

variable "vpc_cidr" {
  description = "VPC address range; subnets are carved from it (network.tf)."
  type        = string
  default     = "10.0.0.0/16"

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0)) && endswith(var.vpc_cidr, "/16")
    error_message = "Must be a /16 (the subnet layout in network.tf assumes it)."
  }
}

variable "single_nat_gateway" {
  description = "One NAT gateway for all AZs (cheaper) instead of one per AZ (survives an AZ outage)."
  type        = bool
  default     = false
}

# ---------------------------------------------------------------- Kubernetes

variable "kubernetes_version" {
  description = "EKS Kubernetes version."
  type        = string
  default     = "1.33"
}

variable "cluster_endpoint_allowed_cidrs" {
  description = "CIDRs allowed to reach the Kubernetes API endpoint (your office or VPN). No default: choose deliberately."
  type        = list(string)

  validation {
    condition     = length(var.cluster_endpoint_allowed_cidrs) > 0 && !contains(var.cluster_endpoint_allowed_cidrs, "0.0.0.0/0")
    error_message = "List at least one CIDR, and not 0.0.0.0/0."
  }
}

variable "node_instance_types" {
  description = "Instance types for the managed node group."
  type        = list(string)
  default     = ["t3.medium"]
}

variable "node_min_size" {
  description = "Minimum number of worker nodes."
  type        = number
  default     = 2
}

variable "node_max_size" {
  description = "Maximum number of worker nodes."
  type        = number
  default     = 4
}

# ---------------------------------------------------------------- Postgres

variable "db_instance_class" {
  description = "RDS instance class. Its max_connections must cover the pods' pool sizes (docs/infrastructure.md)."
  type        = string
  default     = "db.t4g.small"
}

variable "db_allocated_storage_gb" {
  description = "Initial storage; RDS grows it automatically up to 5x."
  type        = number
  default     = 20
}

variable "db_multi_az" {
  description = "Keep a synchronous standby in a second AZ, with automatic failover."
  type        = bool
  default     = true
}

# ---------------------------------------------------------------- Redis

variable "redis_node_type" {
  description = "ElastiCache node type."
  type        = string
  default     = "cache.t4g.micro"
}
