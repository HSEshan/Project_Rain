variable "region" {
  type    = string
  default = "us-east-1"
}

variable "alert_email" {
  description = "Who the budget writes to"
  type        = string
}

variable "my_ip" {
  description = "The only address that may talk to the cluster, as 203.0.113.7/32"
  type        = string
  validation {
    condition     = can(cidrhost(var.my_ip, 0)) && endswith(var.my_ip, "/32")
    error_message = "One address, ending in /32."
  }
}

variable "stop_at" {
  description = "When the expensive parts stop by themselves, UTC, as 2027-01-10T22:00:00"
  type        = string
  validation {
    condition     = can(regex("^\\d{4}-\\d\\d-\\d\\dT\\d\\d:\\d\\d:\\d\\d$", var.stop_at))
    error_message = "Use the form 2027-01-10T22:00:00, in UTC."
  }
}

variable "budget_usd" {
  description = "Where the warning emails start counting. A budget warns, it stops nothing"
  type        = number
  default     = 25
}

# Small by default. The 50,000 run overrides these four in terraform.tfvars.
variable "app_nodes" {
  description = "Machines for Rain (c7i.2xlarge: 8 vCPU, 16 GB)"
  type        = number
  default     = 2
}

variable "load_nodes" {
  description = "Machines that play the users, same size"
  type        = number
  default     = 1
}

variable "db_class" {
  type    = string
  default = "db.m7g.large"
}

variable "redis_type" {
  type    = string
  default = "cache.m7g.large"
}
