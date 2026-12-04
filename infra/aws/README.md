# AWS development deployment

This root module provisions the agreed low-cost development topology in
`eu-central-1`:

- one public Ubuntu 24.04 `t3.micro` instance running single-node k0s;
- one private PostgreSQL RDS `db.t3.micro` instance;
- one public subnet for the node and two private subnets for the RDS subnet
  group;
- SSH restricted to `admin_cidr`, HTTP open on port 80, and PostgreSQL
  restricted to the EC2 security group.

Free-tier eligibility depends on the AWS account, region, current AWS offer,
storage, and public IPv4 usage. Review the saved plan before applying it.

## Prerequisites

1. Use a non-root AWS IAM identity with only the permissions needed to manage
   this stack. Do not use the account root identity.
2. Install Terraform 1.10+ and authenticate the AWS CLI with that identity.
3. Confirm that `admin_cidr` is your current public IPv4 address with `/32`.
4. Ensure the parent directory for `ssh_private_key_path` exists.

Create a local, ignored variable file:

```hcl
admin_cidr = "YOUR_PUBLIC_IPV4/32"
```

Save it as `terraform.tfvars` in this directory, or pass variables through
`TF_VAR_*` environment variables.

## Safe Terraform workflow

Run from the repository root:

```bash
mkdir -p infra/aws/.keys
terraform -chdir=infra/aws init
terraform -chdir=infra/aws fmt -check -recursive
terraform -chdir=infra/aws validate
terraform -chdir=infra/aws plan -var-file=terraform.tfvars -out=tfplan
terraform -chdir=infra/aws show tfplan
```

Stop and review the plan. Apply only the reviewed plan after explicit
approval:

```bash
terraform -chdir=infra/aws apply tfplan
```

The generated private key is written to `infra/aws/.keys/` with mode `0600`.
Terraform state contains the RDS password and private key material, so keep
the state local and protected until a remote encrypted backend is deliberately
configured.

## Application deployment

After applying Terraform, export the DuckDNS token without placing it in a
file tracked by Git:

```bash
export DUCKDNS_TOKEN='your-token'
./scripts/deploy-aws.sh
```

The script builds the image locally, transfers it over SSH, runs the database
migration, applies the `k8s/aws` overlay, and updates
`japp-tracker.duckdns.org`. It does not configure HTTPS.
