output "release_name" {
  description = "Helm release name."
  value       = helm_release.rai_control_plane.name
}

output "namespace" {
  description = "Kubernetes namespace."
  value       = var.namespace
}

output "chart_path" {
  description = "Resolved chart directory used by the release."
  value       = abspath("${path.module}/${var.chart_path}")
  # Prefer local.chart_dir at apply-time; abspath here matches module input.
}

output "existing_secret_name" {
  description = "Secret referenced for runtime credentials (never the secret value)."
  value       = var.existing_secret_name
}
