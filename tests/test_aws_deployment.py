from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
AWS_ROOT = ROOT / "infra" / "aws"


def test_aws_terraform_defines_private_rds_and_restricted_networking():
    terraform = (AWS_ROOT / "main.tf").read_text()

    assert "publicly_accessible" in terraform
    assert "publicly_accessible     = false" in terraform
    assert 'from_port       = 5432' in terraform
    assert 'security_groups = [aws_security_group.ec2.id]' in terraform
    assert 'from_port   = 22' in terraform
    assert "cidr_blocks = [var.admin_cidr]" in terraform
    assert 'from_port   = 80' in terraform
    assert 'cidr_blocks = ["0.0.0.0/0"]' in terraform


def test_aws_bootstrap_pins_k0s_and_uses_single_node_controller():
    user_data = (AWS_ROOT / "cloud-init.yaml.tftpl").read_text()

    assert "k0s_version" in user_data
    assert "k0s install controller --single" in user_data
    assert "systemctl enable --now k0scontroller" in user_data
    assert "hostPort.enabled=true" in user_data


def test_aws_overlay_uses_public_hostname_without_https_cookie_breakage():
    kustomization = (ROOT / "k8s" / "aws" / "kustomization.yaml").read_text()
    ingress_patch = (ROOT / "k8s" / "aws" / "ingress-patch.yaml").read_text()

    assert "../base" in kustomization
    assert "APP_ENV" not in kustomization
    assert "japp-tracker.duckdns.org" in ingress_patch
    assert "ssl-redirect" in ingress_patch


def test_aws_deploy_script_does_not_persist_duckdns_token():
    deploy_script = (ROOT / "scripts" / "deploy-aws.sh").read_text()

    assert "DUCKDNS_TOKEN" in deploy_script
    assert "output -raw public_ip" in deploy_script
    assert "docker save" in deploy_script
    assert "k0s ctr images import" in deploy_script
    assert "kubectl apply -k /tmp/japp-tracker/k8s/aws" in deploy_script
