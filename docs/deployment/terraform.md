# Deploy with Terraform (RAI-WP27)

Terraform module that installs the Community Edition Helm chart via
`helm_release`. Powered by [Ztechnium](https://ztechnium.com).

Module path: `deploy/terraform/rai-control-plane/`

## Design rules

1. **No secret values in Terraform variables.** Pass only the Secret *name*
   (`existing_secret_name`). Create credentials with kubectl, a vault, or
   External Secrets before `terraform apply`.
2. The module applies `values.yaml` and optionally `values-ha.yaml`.
3. Providers `kubernetes` and `helm` are configured by the **root** module
   (see `examples/generic-k8s/`).

## Validate

Syntax validation does not need a live cluster:

```bash
cd deploy/terraform/rai-control-plane/examples/generic-k8s
terraform init -backend=false
terraform validate
```

## Apply (cluster required)

```bash
# Create namespace + Secret first (see kubernetes.md), then:
cd deploy/terraform/rai-control-plane/examples/generic-k8s
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform plan
terraform apply
```

## Module inputs (summary)

| Input | Default | Notes |
|---|---|---|
| `namespace` | `raicentral` | Target namespace |
| `existing_secret_name` | `rai-db` | Must already exist |
| `ha` | `false` | Enables HA overlay |
| `image_repository` / `image_tag` | `rai-gateway` / `latest` | Gateway image |
| `chart_path` | `../../helm/rai-control-plane` | Relative to the module |

## Related

- Kubernetes Helm guide: [kubernetes.md](kubernetes.md)
- Network-enforcement cloud Terraform (firewall/NSG only): `deploy/network-enforcement/*/terraform/`
