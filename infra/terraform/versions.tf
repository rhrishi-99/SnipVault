terraform {
  required_version = ">= 1.10" # S3 native state locking (use_lockfile)

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # State lives in S3 (encrypted, versioned). The bucket is configured per environment:
  #   terraform init -backend-config=backend.hcl     (see backend.hcl.example)
  backend "s3" {}
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "snipvault"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}
