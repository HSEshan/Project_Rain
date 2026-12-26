# Sized ahead and never autoscaled: changing either takes minutes.
resource "random_password" "db" {
  length  = 40
  special = false # it goes into a connection URL
}

resource "aws_db_subnet_group" "this" {
  name_prefix = "${local.name}-"
  subnet_ids  = aws_subnet.public[*].id
}

resource "aws_db_instance" "this" {
  identifier             = local.name
  engine                 = "postgres"
  engine_version         = "16"
  instance_class         = var.db_class
  db_name                = "raindb"
  username               = "rain"
  password               = random_password.db.result
  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [aws_security_group.data.id]
  availability_zone      = aws_subnet.public[0].availability_zone
  publicly_accessible    = false
  storage_encrypted      = true

  # Above 400 GB gp3 gives 12,000 writes a second, where the default is 3,000.
  # Billed by the hour, so an afternoon of it is small.
  storage_type      = "gp3"
  allocated_storage = 400

  performance_insights_enabled = true # what it was waiting for, for free

  # Holds only loadtest_* accounts, so it goes without a last copy
  backup_retention_period = 0
  skip_final_snapshot     = true
  deletion_protection     = false
  apply_immediately       = true
}

resource "aws_elasticache_subnet_group" "this" {
  name       = local.name
  subnet_ids = aws_subnet.public[*].id
}

# Same limit as docker-compose-prod.yml: a gateway too slow to read is dropped
resource "aws_elasticache_parameter_group" "this" {
  name   = local.name
  family = "redis7"
  parameter {
    name  = "client-output-buffer-limit-pubsub-hard-limit"
    value = "16777216"
  }
  parameter {
    name  = "client-output-buffer-limit-pubsub-soft-limit"
    value = "4194304"
  }
  parameter {
    name  = "client-output-buffer-limit-pubsub-soft-seconds"
    value = "30"
  }
}

# No password and no TLS, as on the server: only the cluster can reach it, and
# nothing real is ever in it
resource "aws_elasticache_cluster" "this" {
  cluster_id           = local.name
  engine               = "redis"
  engine_version       = "7.1"
  node_type            = var.redis_type
  num_cache_nodes      = 1
  parameter_group_name = aws_elasticache_parameter_group.this.name
  subnet_group_name    = aws_elasticache_subnet_group.this.name
  security_group_ids   = [aws_security_group.data.id]
  availability_zone    = aws_subnet.public[0].availability_zone
}
