# Terraform: RaiCentral control plane

Wraps `deploy/helm/rai-control-plane` for reproducible applies (**RAI-WP27**).

## Requirements

- Terraform >= 1.5
- Configured `kubernetes` and `helm` providers
- Pre-created Kubernetes Secret (`existing_secret_name`) with application credentials

## Example

See `examples/generic-k8s/`.

```hcl
module "rai" {
  source               = "../.."
  namespace            = "raicentral"
  existing_secret_name = "rai-db"
  ha                   = true
  image_tag            = "1.0.2"
}
```

This module does **not** accept plaintext JWT or database passwords as variables.
Create the Secret with kubectl, External Secrets, or your platform vault.

## Validate (no cluster required for syntax)

```bash
cd deploy/terraform/rai-control-plane
terraform init -backend=false
terraform validate
```
