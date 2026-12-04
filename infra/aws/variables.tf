variable "region" {
  description = "AWS region for the deployment."
  type        = string
  default     = "eu-central-1"
}

variable "admin_cidr" {
  description = "The operator IPv4 CIDR allowed to SSH to the EC2 node."
  type        = string

  validation {
    condition     = can(cidrhost(var.admin_cidr, 0))
    error_message = "admin_cidr must be a valid IPv4 or IPv6 CIDR."
  }
}

variable "key_pair_name" {
  description = "AWS EC2 key-pair name."
  type        = string
  default     = "japp-tracker-aws"
}

variable "ssh_private_key_path" {
  description = "Local path for the generated SSH private key."
  type        = string
  default     = "./.keys/japp-tracker-aws.pem"
}

variable "vpc_cidr" {
  description = "CIDR block for the application VPC."
  type        = string
  default     = "10.20.0.0/16"
}

variable "k0s_version" {
  description = "Pinned k0s release installed by cloud-init."
  type        = string
  default     = "1.37.2+k0s.1"
}

variable "db_name" {
  description = "Initial PostgreSQL database name."
  type        = string
  default     = "japp"
}

variable "db_username" {
  description = "RDS master username."
  type        = string
  default     = "japp"
}
