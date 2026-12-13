/**
 * RAI-WP27 — Terraform module wrapping the Community Edition Helm chart.
 *
 * Providers `helm` and `kubernetes` must be configured by the root module
 * (kubeconfig or in-cluster). This module never embeds secret values; pass
 * `existing_secret_name` for a Secret created out-of-band.
 */

resource "kubernetes_namespace_v1" "rai" {
  count = var.create_namespace ? 1 : 0

  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/part-of" = "raicentral"
      "raicentral.com/edition"    = "community"
    }
  }
}

locals {
  chart_dir = abspath("${path.module}/${var.chart_path}")
  values_files = compact([
    "${local.chart_dir}/values.yaml",
    var.ha ? "${local.chart_dir}/values-ha.yaml" : null,
  ])
}

resource "helm_release" "rai_control_plane" {
  name        = var.release_name
  namespace   = var.namespace
  chart       = local.chart_dir
  version     = var.chart_version
  timeout     = var.timeout_seconds
  atomic      = true
  wait        = true
  max_history = 5

  dependency_update = false
  create_namespace  = false

  values = [
    for f in local.values_files : file(f)
  ]

  set {
    name  = "secrets.existingSecret"
    value = var.existing_secret_name
  }

  set {
    name  = "postgresql.existingSecret"
    value = ""
  }

  set {
    name  = "image.repository"
    value = var.image_repository
  }

  set {
    name  = "image.tag"
    value = var.image_tag
  }

  dynamic "set" {
    for_each = var.extra_set
    content {
      name  = set.value.name
      value = set.value.value
    }
  }

  depends_on = [kubernetes_namespace_v1.rai]
}
