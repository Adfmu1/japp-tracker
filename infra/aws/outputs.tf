output "public_ip" {
  description = "Public IPv4 address of the k0s EC2 node."
  value       = aws_instance.k0s.public_ip
}

output "ssh_private_key_path" {
  description = "Local path to the generated SSH private key."
  value       = abspath(local_sensitive_file.ssh_private_key.filename)
}

output "ssh_command" {
  description = "SSH command for the operator."
  value       = "ssh -i ${abspath(local_sensitive_file.ssh_private_key.filename)} ubuntu@${aws_instance.k0s.public_ip}"
}

output "db_endpoint" {
  description = "Private RDS endpoint address."
  value       = aws_db_instance.postgres.address
}

output "db_password" {
  description = "Generated RDS master password."
  value       = random_password.db.result
  sensitive   = true
}

output "db_name" {
  description = "Application database name."
  value       = var.db_name
}

output "db_username" {
  description = "Application database username."
  value       = var.db_username
}
