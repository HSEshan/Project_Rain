# Against a forgotten cluster. The budget only writes emails, hours late. At
# `stop_at` the schedules below remove what costs the most: the machines, the
# database and Redis. What is left (the control plane, 10 cents an hour) waits
# for `down.py`, which still has to be run.
resource "aws_budgets_budget" "this" {
  name         = local.name
  budget_type  = "COST"
  limit_amount = tostring(var.budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = [50, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.alert_email]
    }
  }
}

data "aws_iam_policy_document" "stop_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "stop" {
  statement {
    actions   = ["eks:UpdateNodegroupConfig"]
    resources = [for group in aws_eks_node_group.this : group.arn]
  }
  statement {
    actions   = ["rds:DeleteDBInstance"]
    resources = [aws_db_instance.this.arn]
  }
  statement {
    actions   = ["elasticache:DeleteCacheCluster"]
    resources = [aws_elasticache_cluster.this.arn]
  }
}

resource "aws_iam_role" "stop" {
  name_prefix        = "${local.name}-stop-"
  assume_role_policy = data.aws_iam_policy_document.stop_assume.json
}

resource "aws_iam_role_policy" "stop" {
  role   = aws_iam_role.stop.id
  policy = data.aws_iam_policy_document.stop.json
}

locals {
  # EventBridge can call any AWS operation itself, so there is no code to run
  stops = merge(
    {
      for name, group in aws_eks_node_group.this : "nodes-${name}" => {
        call = "eks:updateNodegroupConfig"
        input = {
          ClusterName   = aws_eks_cluster.this.name
          NodegroupName = group.node_group_name
          ScalingConfig = { MinSize = 0, DesiredSize = 0 }
        }
      }
    },
    {
      database = {
        call = "rds:deleteDBInstance"
        input = {
          DbInstanceIdentifier   = aws_db_instance.this.identifier
          SkipFinalSnapshot      = true
          DeleteAutomatedBackups = true
        }
      }
      redis = {
        call  = "elasticache:deleteCacheCluster"
        input = { CacheClusterId = aws_elasticache_cluster.this.cluster_id }
      }
    },
  )
}

resource "aws_scheduler_schedule" "stop" {
  for_each                     = local.stops
  name                         = "${local.name}-stop-${each.key}"
  schedule_expression          = "at(${var.stop_at})"
  schedule_expression_timezone = "UTC"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = "arn:aws:scheduler:::aws-sdk:${each.value.call}"
    role_arn = aws_iam_role.stop.arn
    input    = jsonencode(each.value.input)
  }
}
