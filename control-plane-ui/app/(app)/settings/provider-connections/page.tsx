"use client";

import { useCallback, useEffect, useState } from "react";
import { FormField } from "@/components/registry/form-field";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { SectionHeader } from "@/components/section-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table } from "@/components/ui/table";
import {
  createProviderConnection,
  grantProviderConnection,
  listProviderConnections,
  revokeProviderConnection,
  rotateProviderConnection,
  validateProviderConnection,
} from "@/lib/api";
import { usePermissions } from "@/lib/hooks/use-auth";
import type { ProviderConnectionSummary } from "@/lib/types";

export default function ProviderConnectionsPage() {
  const { tenant } = usePermissions();
  const permissions = tenant?.permissions ?? [];
  const canRead = permissions.includes("*") || permissions.includes("provider_credentials:read");
  const canManage =
    permissions.includes("*") || permissions.includes("provider_credentials:manage");
  const [connections, setConnections] = useState<ProviderConnectionSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [form, setForm] = useState({
    credential_key: "",
    provider: "openai",
    display_name: "",
    secret_reference: "",
    environment: "production",
  });
  const [grantForm, setGrantForm] = useState({ connectionId: "", runtime_identity_id: "" });

  const load = useCallback(() => {
    if (!canRead) {
      setLoading(false);
      return;
    }
    setLoading(true);
    listProviderConnections()
      .then((res) => {
        setConnections(res.data.connections);
        setError(null);
      })
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  }, [canRead]);

  useEffect(() => {
    load();
  }, [load]);

  if (!canRead) {
    return (
      <p className="p-8 text-sm text-ink-500">
        You do not have permission to view provider connections.
      </p>
    );
  }

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Provider Connections"
        subtitle="Customer-owned upstream credentials stored as secret references. Raw provider secrets are never returned."
      />
      {canManage && (
        <Panel
          title="Register connection"
          description="Use an ENVIRONMENT variable name already provisioned on the server. Do not paste the upstream secret here."
        >
          <div className="grid gap-4 md:grid-cols-2">
            <FormField label="Credential key" required>
              <Input
                value={form.credential_key}
                onChange={(e) => setForm({ ...form, credential_key: e.target.value })}
              />
            </FormField>
            <FormField label="Provider" required>
              <Input
                value={form.provider}
                onChange={(e) => setForm({ ...form, provider: e.target.value })}
              />
            </FormField>
            <FormField label="Display name">
              <Input
                value={form.display_name}
                onChange={(e) => setForm({ ...form, display_name: e.target.value })}
              />
            </FormField>
            <FormField label="Secret reference" hint="Example: RAI_PROVIDER_OPENAI_PROD" required>
              <Input
                value={form.secret_reference}
                onChange={(e) => setForm({ ...form, secret_reference: e.target.value })}
              />
            </FormField>
            <FormField label="Environment">
              <Input
                value={form.environment}
                onChange={(e) => setForm({ ...form, environment: e.target.value })}
              />
            </FormField>
          </div>
          <div className="mt-4">
            <Button
              variant="primary"
              onClick={() =>
                void createProviderConnection(form)
                  .then(() => {
                    setForm({
                      credential_key: "",
                      provider: "openai",
                      display_name: "",
                      secret_reference: "",
                      environment: "production",
                    });
                    load();
                  })
                  .catch((err: Error) => setError(err.message))
              }
            >
              Save connection
            </Button>
          </div>
        </Panel>
      )}

      <Panel title="Connections">
        {loading ? (
          <p className="text-sm text-ink-500">Loading connections...</p>
        ) : error ? (
          <p className="text-sm text-danger-600">{error}</p>
        ) : connections.length === 0 ? (
          <p className="text-sm text-ink-500">No provider connections yet.</p>
        ) : (
          <Table
            columns={["Key", "Provider", "Status", "Secret", "Grants", "Actions"]}
            rows={connections.map((conn) => [
              conn.credential_key,
              conn.provider,
              <StatusBadge key={`s-${conn.id}`} status={conn.status} />,
              conn.secret_reference_masked ?? (conn.secret_configured ? "configured" : "missing"),
              String(conn.grants?.length ?? 0),
              canManage ? (
                <div key={`a-${conn.id}`} className="flex gap-2">
                  <button
                    type="button"
                    className="text-sm text-brand-600 hover:underline"
                    onClick={() => void validateProviderConnection(conn.id).then(load)}
                  >
                    Validate
                  </button>
                  <button
                    type="button"
                    className="text-sm text-brand-600 hover:underline"
                    onClick={() => {
                      const pending = prompt(
                        "Pending RAI_* environment variable name for rotation",
                      );
                      if (!pending) return;
                      void rotateProviderConnection(conn.id, pending)
                        .then(load)
                        .catch((err: Error) => setError(err.message));
                    }}
                  >
                    Rotate
                  </button>
                  <button
                    type="button"
                    className="text-sm text-danger-600 hover:underline"
                    onClick={() =>
                      void revokeProviderConnection(conn.id)
                        .then(load)
                        .catch((err: Error) => setError(err.message))
                    }
                  >
                    Revoke
                  </button>
                </div>
              ) : (
                "—"
              ),
            ])}
          />
        )}
      </Panel>

      {canManage && (
        <Panel title="Grant connection to a runtime identity">
          <div className="grid gap-4 md:grid-cols-2">
            <FormField label="Connection ID" required>
              <Input
                value={grantForm.connectionId}
                onChange={(e) => setGrantForm({ ...grantForm, connectionId: e.target.value })}
              />
            </FormField>
            <FormField label="Runtime identity ID" required>
              <Input
                value={grantForm.runtime_identity_id}
                onChange={(e) =>
                  setGrantForm({ ...grantForm, runtime_identity_id: e.target.value })
                }
              />
            </FormField>
          </div>
          <div className="mt-4">
            <Button
              variant="primary"
              onClick={() =>
                void grantProviderConnection(grantForm.connectionId, {
                  runtime_identity_id: grantForm.runtime_identity_id,
                })
                  .then(load)
                  .catch((err: Error) => setError(err.message))
              }
            >
              Grant
            </Button>
          </div>
        </Panel>
      )}
    </div>
  );
}
