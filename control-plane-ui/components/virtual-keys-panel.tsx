"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { FormField } from "@/components/registry/form-field";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table } from "@/components/ui/table";
import {
  getProviderConnectionReadiness,
  getVirtualKeyUsage,
  issueVirtualKey,
  listVirtualKeys,
  revokeVirtualKey,
} from "@/lib/api";
import { usePermissions } from "@/lib/hooks/use-auth";
import type { ProviderConnectionReadiness, VirtualKeySummary, VirtualKeyUsage } from "@/lib/types";

function splitCsv(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function hasPermission(permissions: string[] | undefined, permission: string) {
  return Boolean(permissions?.includes("*") || permissions?.includes(permission));
}

export function VirtualKeysPanel({
  identityId,
  identityStatus,
  identityEnvironment,
}: {
  identityId: string;
  identityStatus: string;
  identityEnvironment?: string | null;
}) {
  const { tenant } = usePermissions();
  const permissions = tenant?.permissions;
  const canRead = hasPermission(permissions, "virtual_keys:read");
  const canIssue = hasPermission(permissions, "virtual_keys:issue");
  const canRevoke = hasPermission(permissions, "virtual_keys:revoke");

  const [keys, setKeys] = useState<VirtualKeySummary[]>([]);
  const [readiness, setReadiness] = useState<ProviderConnectionReadiness | null>(null);
  const [usageById, setUsageById] = useState<Record<string, VirtualKeyUsage | "failed">>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [issuedSecret, setIssuedSecret] = useState<string | null>(null);
  const [secretAcknowledged, setSecretAcknowledged] = useState(false);
  const [form, setForm] = useState({
    name: "",
    allowed_providers: "openai",
    allowed_models: "",
    allowed_environments: identityEnvironment ?? "",
    rpm_limit: "60",
    tpm_limit: "",
    budget_token_limit: "",
    budget_window_seconds: "3600",
    expires_at: "",
    unrestricted: false,
  });

  const load = useCallback(() => {
    if (!canRead) {
      setLoading(false);
      return;
    }
    setLoading(true);
    Promise.all([
      listVirtualKeys({
        runtime_identity_id: identityId,
        search: search || undefined,
        status: statusFilter || undefined,
        provider: providerFilter || undefined,
      }),
      getProviderConnectionReadiness(identityId).catch(() => null),
    ])
      .then(([keysRes, readinessRes]) => {
        setKeys(keysRes.data.virtual_keys);
        setReadiness(readinessRes?.data ?? null);
        setError(null);
      })
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  }, [canRead, identityId, search, statusFilter, providerFilter]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    return () => {
      setIssuedSecret(null);
    };
  }, []);

  const loadUsage = async (keyId: string) => {
    try {
      const res = await getVirtualKeyUsage(keyId);
      setUsageById((prev) => ({ ...prev, [keyId]: res.data }));
    } catch {
      setUsageById((prev) => ({ ...prev, [keyId]: "failed" }));
    }
  };

  const handleIssue = async () => {
    if (!form.name.trim()) return;
    if (
      form.unrestricted &&
      !confirm(
        "Issue an unrestricted virtual key? Empty scopes allow every provider, model, and environment currently authorized for this identity.",
      )
    ) {
      return;
    }
    try {
      const res = await issueVirtualKey({
        name: form.name.trim(),
        runtime_identity_id: identityId,
        allowed_providers: form.unrestricted ? [] : splitCsv(form.allowed_providers),
        allowed_models: form.unrestricted ? [] : splitCsv(form.allowed_models),
        allowed_environments: form.unrestricted ? [] : splitCsv(form.allowed_environments),
        rpm_limit: form.rpm_limit ? Number(form.rpm_limit) : undefined,
        tpm_limit: form.tpm_limit ? Number(form.tpm_limit) : undefined,
        budget_token_limit: form.budget_token_limit ? Number(form.budget_token_limit) : undefined,
        budget_window_seconds: form.budget_window_seconds
          ? Number(form.budget_window_seconds)
          : undefined,
        expires_at: form.expires_at ? new Date(form.expires_at).toISOString() : undefined,
      });
      setIssuedSecret(res.data.plaintext_secret ?? null);
      setSecretAcknowledged(false);
      setShowForm(false);
      setForm((prev) => ({ ...prev, name: "" }));
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to issue virtual key");
    }
  };

  const handleRevoke = async (key: VirtualKeySummary) => {
    const reason = prompt(
      `Revoke virtual key ${key.key_prefix}? Applications using it will immediately lose gateway access.`,
    );
    if (reason === null) return;
    try {
      await revokeVirtualKey(key.id, reason || "revoked");
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to revoke virtual key");
    }
  };

  const snippet = useMemo(
    () => `from openai import OpenAI
import os

client = OpenAI(
    api_key=os.environ["RAI_VIRTUAL_KEY"],
    base_url="https://rai.example.com/providers/openai/v1",
)`,
    [],
  );

  if (!canRead) {
    return (
      <Panel
        title="Virtual API Keys"
        description="You do not have permission to view virtual keys."
      >
        <p className="text-sm text-ink-500">
          Ask an organization admin to grant virtual_keys:read.
        </p>
      </Panel>
    );
  }

  return (
    <Panel
      title="Virtual API Keys"
      description="Scoped gateway credentials for this runtime identity. Secrets are shown once."
      actions={
        canIssue && identityStatus === "ACTIVE" ? (
          <Button variant="primary" onClick={() => setShowForm((value) => !value)}>
            {showForm ? "Cancel" : "Issue Virtual Key"}
          </Button>
        ) : undefined
      }
    >
      {readiness && !readiness.ready && (
        <p className="mb-4 rounded-lg border border-warning-200 bg-warning-50 p-3 text-sm text-ink-700">
          No active provider credential grant is attached to this identity. Virtual keys still
          authenticate, but isolated BYOK routing will fail closed until a connection is granted.{" "}
          <Link href="/settings/provider-connections" className="text-brand-600 hover:underline">
            Configure provider connections
          </Link>
        </p>
      )}
      {readiness?.ready && (
        <p className="mb-4 text-sm text-ink-500">
          Provider connection ready for: {readiness.grants.map((g) => g.provider).join(", ")}
        </p>
      )}

      {issuedSecret && !secretAcknowledged && (
        <div className="mb-4 rounded-lg border border-warning-200 bg-warning-50 p-4">
          <p className="text-sm font-semibold text-ink-900">Virtual key secret — shown once</p>
          <code className="mt-2 block break-all text-sm text-ink-900">{issuedSecret}</code>
          <pre className="mt-3 overflow-x-auto rounded bg-surface p-3 text-xs text-ink-700">
            {snippet}
          </pre>
          <div className="mt-4 flex gap-2">
            <Button variant="secondary" onClick={() => navigator.clipboard.writeText(issuedSecret)}>
              Copy Key
            </Button>
            <Button
              variant="primary"
              onClick={() => {
                setIssuedSecret(null);
                setSecretAcknowledged(true);
              }}
            >
              I have saved this secret
            </Button>
          </div>
        </div>
      )}

      {showForm && (
        <div className="mb-6 space-y-4 rounded-lg border border-base-200 p-4">
          <div className="grid gap-4 md:grid-cols-2">
            <FormField label="Name" required>
              <Input
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </FormField>
            <FormField
              label="Providers"
              hint="Comma-separated. Leave scoped unless unrestricted is confirmed."
            >
              <Input
                value={form.allowed_providers}
                disabled={form.unrestricted}
                onChange={(e) => setForm({ ...form, allowed_providers: e.target.value })}
              />
            </FormField>
            <FormField label="Models" hint="Comma-separated model names">
              <Input
                value={form.allowed_models}
                disabled={form.unrestricted}
                onChange={(e) => setForm({ ...form, allowed_models: e.target.value })}
              />
            </FormField>
            <FormField label="Environments">
              <Input
                value={form.allowed_environments}
                disabled={form.unrestricted}
                onChange={(e) => setForm({ ...form, allowed_environments: e.target.value })}
              />
            </FormField>
            <FormField label="RPM limit">
              <Input
                value={form.rpm_limit}
                onChange={(e) => setForm({ ...form, rpm_limit: e.target.value })}
              />
            </FormField>
            <FormField label="TPM limit">
              <Input
                value={form.tpm_limit}
                onChange={(e) => setForm({ ...form, tpm_limit: e.target.value })}
              />
            </FormField>
            <FormField label="Token budget">
              <Input
                value={form.budget_token_limit}
                onChange={(e) => setForm({ ...form, budget_token_limit: e.target.value })}
              />
            </FormField>
            <FormField label="Budget window (seconds)">
              <Input
                value={form.budget_window_seconds}
                onChange={(e) => setForm({ ...form, budget_window_seconds: e.target.value })}
              />
            </FormField>
            <FormField label="Expires at" hint="Optional UTC expiry">
              <Input
                type="datetime-local"
                value={form.expires_at}
                onChange={(e) => setForm({ ...form, expires_at: e.target.value })}
              />
            </FormField>
          </div>
          <label className="flex items-center gap-2 text-sm text-ink-700">
            <input
              type="checkbox"
              checked={form.unrestricted}
              onChange={(e) => setForm({ ...form, unrestricted: e.target.checked })}
            />
            Unrestricted scope (empty lists). Confirm before issuing.
          </label>
          <Button variant="primary" onClick={() => void handleIssue()}>
            Issue key
          </Button>
        </div>
      )}

      <div className="mb-4 flex flex-wrap gap-2">
        <Input
          placeholder="Search name or prefix"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Input
          placeholder="Status filter"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
        />
        <Input
          placeholder="Provider filter"
          value={providerFilter}
          onChange={(e) => setProviderFilter(e.target.value)}
        />
      </div>

      {loading ? (
        <p className="text-sm text-ink-500">Loading virtual keys...</p>
      ) : error ? (
        <p className="text-sm text-danger-600">{error}</p>
      ) : keys.length === 0 ? (
        <p className="text-sm text-ink-500">No virtual keys issued yet.</p>
      ) : (
        <Table
          columns={["Name", "Prefix", "Status", "Scope", "Limits", "Usage", "Actions"]}
          rows={keys.map((key) => {
            const usage = usageById[key.id];
            return [
              key.name,
              <span key={`p-${key.id}`} className="font-mono text-sm">
                {key.key_prefix}
              </span>,
              <StatusBadge key={`s-${key.id}`} status={key.status} />,
              [
                key.allowed_providers.length
                  ? key.allowed_providers.join(", ")
                  : "unrestricted providers",
                key.allowed_models.length ? key.allowed_models.join(", ") : "unrestricted models",
                key.allowed_environments.length
                  ? key.allowed_environments.join(", ")
                  : "unrestricted environments",
              ].join(" · "),
              `RPM ${key.rpm_limit ?? "Unlimited"} · TPM ${key.tpm_limit ?? "Unlimited"}`,
              usage === undefined ? (
                <button
                  key={`u-${key.id}`}
                  type="button"
                  className="text-sm text-brand-600 hover:underline"
                  onClick={() => void loadUsage(key.id)}
                >
                  Load usage
                </button>
              ) : usage === "failed" ? (
                "Failed"
              ) : Object.keys(usage.current_window).length === 0 ? (
                "No data"
              ) : (
                Object.entries(usage.current_window)
                  .map(
                    ([metric, window]) =>
                      `${metric}: ${window.usage} used / ${window.reserved} reserved`,
                  )
                  .join("; ")
              ),
              key.status === "ACTIVE" && canRevoke ? (
                <button
                  key={`r-${key.id}`}
                  type="button"
                  className="text-sm text-danger-600 hover:underline"
                  onClick={() => void handleRevoke(key)}
                >
                  Revoke
                </button>
              ) : (
                "—"
              ),
            ];
          })}
        />
      )}
    </Panel>
  );
}
