# The cluster: AWS runs the control plane, two groups of machines run the pods.
data "aws_iam_policy_document" "assume" {
  for_each = toset(["eks", "ec2"])
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["${each.key}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "cluster" {
  name_prefix        = "${local.name}-cluster-"
  assume_role_policy = data.aws_iam_policy_document.assume["eks"].json
}

resource "aws_iam_role_policy_attachment" "cluster" {
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy"
}

resource "aws_iam_role" "node" {
  name_prefix        = "${local.name}-node-"
  assume_role_policy = data.aws_iam_policy_document.assume["ec2"].json
}

# Join the cluster, give pods addresses, and pull our images. Nothing else.
resource "aws_iam_role_policy_attachment" "node" {
  for_each   = toset(["AmazonEKSWorkerNodePolicy", "AmazonEKS_CNI_Policy", "AmazonEC2ContainerRegistryPullOnly"])
  role       = aws_iam_role.node.name
  policy_arn = "arn:aws:iam::aws:policy/${each.key}"
}

resource "aws_eks_cluster" "this" {
  name     = local.name
  role_arn = aws_iam_role.cluster.arn
  # The version the local cluster runs (k8s/local/kind.yaml)
  version = "1.35"

  vpc_config {
    subnet_ids              = aws_subnet.public[*].id
    endpoint_public_access  = true
    public_access_cidrs     = [var.my_ip]
    endpoint_private_access = true
  }

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = true
  }

  depends_on = [aws_iam_role_policy_attachment.cluster]
}

resource "aws_eks_node_group" "this" {
  for_each = { app = var.app_nodes, load = var.load_nodes }

  cluster_name    = aws_eks_cluster.this.name
  node_group_name = each.key
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = [aws_subnet.public[0].id]
  instance_types  = ["c7i.2xlarge"]
  labels          = { role = each.key }

  # Pods come and go with load, machines do not: starting one takes minutes, and
  # the run is an hour. min 0, so the automatic stop below can remove them.
  scaling_config {
    desired_size = each.value
    min_size     = 0
    max_size     = max(each.value, 1)
  }

  # Only pods that say they belong with the load generators may land there, so
  # the users never take CPU from what they are testing
  dynamic "taint" {
    for_each = each.key == "load" ? [1] : []
    content {
      key    = "role"
      value  = "load"
      effect = "NO_SCHEDULE"
    }
  }

  depends_on = [aws_iam_role_policy_attachment.node]
}

# Our three images. force_delete, so removing a repository removes its images.
resource "aws_ecr_repository" "this" {
  for_each     = toset(["rest-api", "ws-gateway", "frontend"])
  name         = "rain/${each.key}"
  force_delete = true
}
