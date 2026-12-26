output "region" { value = var.region }
output "cluster" { value = aws_eks_cluster.this.name }
output "registry" { value = split("/", aws_ecr_repository.this["rest-api"].repository_url)[0] }
output "postgres_host" { value = aws_db_instance.this.address }
output "redis_host" { value = aws_elasticache_cluster.this.cache_nodes[0].address }
output "postgres_password" {
  value     = random_password.db.result
  sensitive = true
}
