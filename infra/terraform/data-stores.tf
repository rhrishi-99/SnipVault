# Postgres (source of truth) and Redis (cache and Celery broker), reachable only from the
# EKS nodes, encrypted at rest and in transit.

# ---------------------------------------------------------------- security groups

resource "aws_security_group" "postgres" {
  name        = "${local.name}-postgres"
  description = "Postgres, from EKS nodes only"
  vpc_id      = module.vpc.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "postgres_from_nodes" {
  security_group_id            = aws_security_group.postgres.id
  referenced_security_group_id = module.eks.node_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  description                  = "SnipVault pods"
}

resource "aws_security_group" "redis" {
  name        = "${local.name}-redis"
  description = "Redis, from EKS nodes only"
  vpc_id      = module.vpc.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "redis_from_nodes" {
  security_group_id            = aws_security_group.redis.id
  referenced_security_group_id = module.eks.node_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 6379
  to_port                      = 6379
  description                  = "SnipVault pods"
}

# ---------------------------------------------------------------- Postgres (RDS)

# Letters and digits only, so it needs no escaping inside a URL. Generated here so the full
# connection URL can go into one secret (app.tf). Like everything Terraform generates, it
# is in the state file, which is why the state bucket is encrypted and access-restricted.
resource "random_password" "postgres" {
  length  = 40
  special = false
}

resource "aws_db_parameter_group" "postgres" {
  name   = "${local.name}-postgres16"
  family = "postgres16"

  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }

  # Log any statement slower than 500 ms (complements the app's query-duration metric).
  parameter {
    name  = "log_min_duration_statement"
    value = "500"
  }
}

resource "aws_db_instance" "postgres" {
  identifier     = local.name
  engine         = "postgres"
  engine_version = "16"
  instance_class = var.db_instance_class

  db_name  = "snipvault"
  username = "snipvault"
  password = random_password.postgres.result

  allocated_storage     = var.db_allocated_storage_gb
  max_allocated_storage = var.db_allocated_storage_gb * 5
  storage_type          = "gp3"
  storage_encrypted     = true

  db_subnet_group_name   = module.vpc.database_subnet_group_name
  vpc_security_group_ids = [aws_security_group.postgres.id]
  parameter_group_name   = aws_db_parameter_group.postgres.name
  publicly_accessible    = false
  multi_az               = var.db_multi_az

  backup_retention_period    = 7
  copy_tags_to_snapshot      = true
  auto_minor_version_upgrade = true
  apply_immediately          = false

  # Hard to destroy by accident: deletion is refused, and a forced one keeps a snapshot.
  deletion_protection       = true
  skip_final_snapshot       = false
  final_snapshot_identifier = "${local.name}-final"

  performance_insights_enabled = true
}

# ---------------------------------------------------------------- Redis (ElastiCache)

resource "random_password" "redis" {
  length  = 40
  special = false
}

# volatile-lru evicts only keys that have a TTL. Cache entries and job results have one;
# Celery's queues don't, so memory pressure can drop cached data but never a queued job.
resource "aws_elasticache_parameter_group" "redis" {
  name   = "${local.name}-redis7"
  family = "redis7"

  parameter {
    name  = "maxmemory-policy"
    value = "volatile-lru"
  }
}

resource "aws_elasticache_replication_group" "redis" {
  replication_group_id = local.name
  description          = "SnipVault cache and Celery broker"

  engine               = "redis"
  engine_version       = "7.1"
  node_type            = var.redis_node_type
  port                 = 6379
  parameter_group_name = aws_elasticache_parameter_group.redis.name

  # A primary and a replica in different AZs, with automatic failover.
  num_cache_clusters         = 2
  automatic_failover_enabled = true
  multi_az_enabled           = true

  subnet_group_name  = module.vpc.elasticache_subnet_group_name
  security_group_ids = [aws_security_group.redis.id]

  at_rest_encryption_enabled = true
  transit_encryption_enabled = true
  auth_token                 = random_password.redis.result

  # Redis holds only derived data (caches, counters): nothing to back up.
  snapshot_retention_limit = 0
  apply_immediately        = false
}
