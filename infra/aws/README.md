# AWS deployment

This directory is the Terraform root for the JApp AWS development deployment.
It provisions a VPC, a single Ubuntu 24.04 `t3.medium` EC2 instance running
single-node k0s, and a private PostgreSQL `db.t3.micro` RDS instance in
`eu-central-1`.

The root configuration is grouped by concern:

- `network.tf` — VPC, subnets, routes, and security groups.
- `compute.tf` — EC2 node, SSH key pair, and local private-key file.
- `database.tf` — RDS subnet group, generated password, and PostgreSQL.
- `variables.tf`, `outputs.tf`, and `versions.tf` — root inputs, outputs, and
  provider constraints.
- `cloud-init.yaml.tftpl` — first-boot k0s and ingress-nginx installation.

Terraform resource addresses remain in one root state. Do not move these
resources into child modules without a reviewed state migration.

## Access and prerequisites

Install Terraform 1.10 or later, AWS CLI, Docker, `kubectl`, `helm`, and SSH.
Use the authorized non-root AWS identity/profile for this deployment. The
operator needs permission to manage this stack, including stopping, resizing,
and starting the EC2 instance.

Set `admin_cidr` to the operator's current public IPv4 address with a `/32`
mask. `infra/aws/terraform.tfvars.example` is a template; replace the example
value before use. Keep the actual `terraform.tfvars` local and untracked.

The Terraform-generated SSH private key is written under `infra/aws/.keys/`
with mode `0600`. Never copy it into source control or expose its contents.

## Provision or update infrastructure

Run commands from the repository root:

```bash
mkdir -p infra/aws/.keys
terraform -chdir=infra/aws init
terraform -chdir=infra/aws fmt -check -recursive
terraform -chdir=infra/aws validate
terraform -chdir=infra/aws plan -var-file=terraform.tfvars -out=tfplan
terraform -chdir=infra/aws show tfplan
```

Inspect the complete saved plan, especially instance replacements, database
changes, and destroys. Apply only that exact reviewed plan after explicit
approval:

```bash
terraform -chdir=infra/aws apply tfplan
```

Do not apply a stale plan; create and review a fresh one. Terraform state and
saved plans are local and sensitive. State contains database credentials and
private-key material. Keep both out of Git and restrict local file access.

## Deploy the application

The first-boot script installs k0s and ingress-nginx. It does **not** install
cert-manager. Install cert-manager and wait for its workloads to become
available before applying the AWS Kubernetes overlay, which contains a
`ClusterIssuer` and TLS-configured Ingress:

```bash
helm repo add jetstack https://charts.jetstack.io
helm repo update
helm upgrade --install cert-manager jetstack/cert-manager \
  --namespace cert-manager \
  --create-namespace \
  --version v1.18.1 \
  --set crds.enabled=true \
  --wait \
  --timeout 5m
```

Provide the DuckDNS token through the environment, not a tracked file, then
deploy:

```bash
export DUCKDNS_TOKEN='your-token'
./scripts/deploy-aws.sh
```

The script builds and transfers the `japp-tracker:aws` image over SSH, preserves
the existing application secret key when possible, creates the application
Secret from Terraform outputs, runs the classified migration job, applies
`k8s/aws`, updates DuckDNS, and verifies HTTPS health. Expand migrations can run
automatically. If a pending contract/destructive migration exists, the job first
applies only the permitted expansion prefix and then stops. Review the migration
and database state before explicitly approving a rerun:

```bash
./scripts/deploy-aws.sh --approve-contract-migrations
```

The approval flag only permits contract revisions when the migration planner
actually finds them; it does not skip classification. A failed migration is
never automatically reversed. If the application rollout or HTTPS health check
fails after migrations, the script restores and verifies the previous app image
but leaves database changes intact. `DUCKDNS_TOKEN` and database credentials
must not be printed or committed.

Automatic recovery covers the previous application image only. Changes to
Kubernetes ConfigMaps, Ingress, or certificate resources from the same overlay
are not automatically reverted; inspect and recover those separately if a
release changes them.

The AWS overlay requests a production Let's Encrypt certificate for
`japp-tracker.duckdns.org` using cert-manager's HTTP-01 solver. DNS must resolve
to the current EC2 public IP and inbound TCP ports 80 and 443 must be reachable.
Issuance can take a few minutes after DNS updates.

Verify certificate issuance and HTTPS:

```bash
ssh -i infra/aws/.keys/japp-tracker-aws.pem ubuntu@"$(terraform -chdir=infra/aws output -raw public_ip)" \
  'sudo k0s kubectl -n japp get certificate japp-tracker-tls'
curl --fail --show-error --silent https://japp-tracker.duckdns.org/
```

The certificate should report `READY=True`; `curl` should succeed without
disabling certificate verification. Ingress routing is hostname-based, so
requests to the raw IP do not match the application host rule.

## Operational notes

- The EC2 instance has a public IP; an in-place stop/start resize can change it.
  The deployment script updates DuckDNS, but allow for DNS propagation.
- SSH is restricted by `admin_cidr`; HTTP and HTTPS are public. PostgreSQL is
  private and accepts traffic only from the EC2 security group.
- RDS backup retention is disabled and deletion snapshots are skipped in this
  development configuration. Keep independent backups before relying on the
  database for durable data.
- The Terraform `prevent_destroy` lifecycle guard protects the RDS instance
  from Terraform-planned destruction while the resource remains configured; it
  is not a backup or protection against out-of-band deletion.
