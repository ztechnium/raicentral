{{/*
Expand the name of the chart.
*/}}
{{- define "rai-control-plane.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "rai-control-plane.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Common labels
*/}}
{{- define "rai-control-plane.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | quote }}
app.kubernetes.io/name: {{ include "rai-control-plane.name" . }}
app.kubernetes.io/instance: {{ .Release.Name | quote }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service | quote }}
app.kubernetes.io/part-of: raicentral
{{- end -}}

{{/*
Selector labels
*/}}
{{- define "rai-control-plane.selectorLabels" -}}
app.kubernetes.io/name: {{ include "rai-control-plane.name" . }}
app.kubernetes.io/instance: {{ .Release.Name | quote }}
{{- end -}}

{{/*
Service account name
*/}}
{{- define "rai-control-plane.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "rai-control-plane.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{/*
Resolve the Kubernetes Secret that holds runtime credentials.
Prefers secrets.existingSecret, then postgresql.existingSecret, then the
chart-managed secret name when secrets.create is true.
*/}}
{{- define "rai-control-plane.secretName" -}}
{{- if .Values.secrets.existingSecret -}}
{{- .Values.secrets.existingSecret -}}
{{- else if .Values.postgresql.existingSecret -}}
{{- .Values.postgresql.existingSecret -}}
{{- else if .Values.secrets.create -}}
{{- printf "%s-secrets" (include "rai-control-plane.fullname" .) -}}
{{- else -}}
{{- fail "Set secrets.existingSecret (or postgresql.existingSecret), or set secrets.create=true for lab-only installs." -}}
{{- end -}}
{{- end -}}

{{- define "rai-control-plane.databaseUrlKey" -}}
{{- if and .Values.postgresql.urlKey (not .Values.secrets.existingSecret) -}}
{{- .Values.postgresql.urlKey -}}
{{- else -}}
{{- .Values.secrets.keys.databaseUrl -}}
{{- end -}}
{{- end -}}
