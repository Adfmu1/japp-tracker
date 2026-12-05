resource "aws_db_subnet_group" "this" {
  name       = "japp-tracker-rds"
  subnet_ids = [for subnet in aws_subnet.rds : subnet.id]
}

resource "random_password" "db" {
  length  = 32
  special = false
}

resource "aws_db_instance" "postgres" {
  identifier              = "japp-tracker-postgres"
  engine                  = "postgres"
  engine_version          = "17"
  instance_class          = "db.t3.micro"
  allocated_storage       = 20
  storage_type            = "gp3"
  storage_encrypted       = true
  db_name                 = var.db_name
  username                = var.db_username
  password                = random_password.db.result
  port                    = 5432
  db_subnet_group_name    = aws_db_subnet_group.this.name
  vpc_security_group_ids  = [aws_security_group.rds.id]
  publicly_accessible     = false
  multi_az                = false
  backup_retention_period = 0
  apply_immediately       = true
  skip_final_snapshot     = true
  deletion_protection     = false

  lifecycle {
    prevent_destroy = true
  }
}
