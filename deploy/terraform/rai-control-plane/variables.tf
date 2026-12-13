variable "namespace" {
  type        = string
  description = "Kubernetes namespace for the RaiCentral release."
  default     = "raicentral"
}

variable "create_namespace" {
  type        = bool
  description = "Create the namespace if it does not exist."
  default     = true
}

variable "release_name" {
  type        = string
  description = "Helm release name."
  default     = "rai"
}

variable "chart_path" {
  type        = string
  description = "Path to the rai-control-plane Helm chart (absolute or relative to the module)."
  default     = "../../helm/rai-control-plane"
}

variable "chart_version" {
  type        = string
  description = "Optional chart version label for the release metadata (local chart ignores registry version)."
  default     = null
}

variable "ha" {
  type        = bool
  description = "Apply the HA values overlay (PDB + HPA)."
  default     = false
}

variable "existing_secret_name" {
  type        = string
  description = "Kubernetes Secret holding DATABASE_URL, JWT_SECRET_KEY, EVIDENCE_ENCRYPTION_KEY."
  default     = "rai-db"
}

variable "image_repository" {
  type        = string
  description = "Gateway image repository."
  default     = "rai-gateway"
}

variable "image_tag" {
  type        = string
  description = "Gateway image tag."
  default     = "latest"
}

variable "extra_set" {
  type = list(object({
    name  = string
    value = string
  }))
  description = "Additional --set style values."
  default     = []
}

variable "timeout_seconds" {
  type        = number
  description = "Helm release timeout."
  default     = 600
}
