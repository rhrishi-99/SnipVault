output "cluster_name" {
  description = "EKS cluster name."
  value       = module.eks.cluster_name
}

output "configure_kubectl" {
  description = "Command that points kubectl at the cluster."
  value       = "aws eks update-kubeconfig --region ${var.region} --name ${module.eks.cluster_name}"
}

output "ecr_repository_url" {
  description = "Push images here; set it as newName in infra/k8s/overlays/production."
  value       = aws_ecr_repository.snipvault.repository_url
}

output "app_secret_arn" {
  description = "Secrets Manager secret holding the app's SNIPVAULT_* secrets."
  value       = aws_secretsmanager_secret.app.arn
}

output "postgres_endpoint" {
  description = "RDS endpoint (host:port)."
  value       = aws_db_instance.postgres.endpoint
}

output "redis_endpoint" {
  description = "ElastiCache primary endpoint."
  value       = aws_elasticache_replication_group.redis.primary_endpoint_address
}
