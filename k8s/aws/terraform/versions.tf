terraform {
  required_version = ">= 1.9"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
  # State stays in this folder, gitignored: it holds the database password.
}

provider "aws" {
  region = var.region
  # On everything, so `down.py` can prove that nothing was left behind
  default_tags {
    tags = { Project = local.name }
  }
}

locals {
  name = "rain-loadtest"
}
