/**
 * Generic Kubernetes example for RaiCentral (RAI-WP27).
 *
 * Prerequisites:
 *   1. kubeconfig pointing at the target cluster
 *   2. Secret `rai-db` already created in the namespace (see README)
 *
 * This example ships no credentials.
 */

terraform {
  required_version = ">= 1.5.0"

  required_providers {
    helm = {
      source  = "hashicorp/helm"
      version = ">= 2.12.0, < 3.0.0"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = ">= 2.25.0, < 3.0.0"
    }
  }
}

provider "kubernetes" {
  # Override with -var='kubeconfig_path=/path/to/config' when needed.
  config_path = var.kubeconfig_path
}

provider "helm" {
  kubernetes {
    config_path = var.kubeconfig_path
  }
}

variable "kubeconfig_path" {
  type        = string
  description = "Path to kubeconfig for plan/apply (not required for validate)."
  default     = "~/.kube/config"
}

variable "namespace" {
  type    = string
  default = "raicentral"
}

variable "existing_secret_name" {
  type    = string
  default = "rai-db"
}

variable "ha" {
  type    = bool
  default = false
}

module "rai_control_plane" {
  source = "../.."

  namespace            = var.namespace
  create_namespace     = true
  release_name         = "rai"
  existing_secret_name = var.existing_secret_name
  ha                   = var.ha
  # Chart lives next to this module tree in the repo checkout.
  chart_path = "../../helm/rai-control-plane"
}

output "release_name" {
  value = module.rai_control_plane.release_name
}

output "namespace" {
  value = module.rai_control_plane.namespace
}
