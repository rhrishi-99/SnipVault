# What the application itself needs: an image registry and its secrets.

resource "aws_ecr_repository" "snipvault" {
  name = "snipvault"

  # A tag always names the same image, so a deployment can't change under you.
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}

resource "aws_ecr_lifecycle_policy" "snipvault" {
  repository = aws_ecr_repository.snipvault.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Drop untagged images after a week"
        selection = {
          tagStatus   = "untagged"
          countType   = "sinceImagePushed"
          countUnit   = "days"
          countNumber = 7
        }
        action = { type = "expire" }
      },
      {
        rulePriority = 2
        description  = "Keep the 30 most recent tagged images"
        selection = {
          tagStatus      = "tagged"
          tagPatternList = ["*"]
          countType      = "imageCountMoreThan"
          countNumber    = 30
        }
        action = { type = "expire" }
      },
    ]
  })
}

resource "random_password" "jwt" {
  length  = 64
  special = false
}

# The three required settings, as the keys of the Kubernetes Secret "snipvault-secrets"
# (docs/infrastructure.md shows how to sync it). tests/unit/test_deploy_config.py checks
# these keys are exactly the settings with no default.
resource "aws_secretsmanager_secret" "app" {
  name                    = "snipvault/${var.environment}/app"
  description             = "SnipVault runtime secrets (SNIPVAULT_* environment variables)"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "app" {
  secret_id = aws_secretsmanager_secret.app.id

  secret_string = jsonencode({
    SNIPVAULT_DATABASE_URL = "postgresql+asyncpg://${aws_db_instance.postgres.username}:${random_password.postgres.result}@${aws_db_instance.postgres.address}:${aws_db_instance.postgres.port}/${aws_db_instance.postgres.db_name}?ssl=require"
    SNIPVAULT_REDIS_URL    = "rediss://:${random_password.redis.result}@${aws_elasticache_replication_group.redis.primary_endpoint_address}:6379/0?ssl_cert_reqs=required"
    SNIPVAULT_JWT_SECRET   = random_password.jwt.result
  })
}
