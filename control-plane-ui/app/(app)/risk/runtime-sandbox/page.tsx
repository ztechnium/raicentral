"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { SectionHeader } from "@/components/section-header";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Table } from "@/components/ui/table";
import {
  createSandboxProfile,
  listPeerTrustReceipts,
  listSandboxProfiles,
  listSandboxSessions,
} from "@/lib/api";

type Profile = {
  id: string;
  profile_key: string;
  name: string;
  status: string;
};

type Session = {
  id: string;
  profile_id: string;
  runtime_identity_id: string;
  status: string;
};

type Receipt = {
  id: string;
  result: string;
  reason_code: string;
  left_runtime_identity_id: string;
  right_runtime_identity_id: string;
};

export default function RiskRuntimeSandboxPage() {
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [receipts, setReceipts] = useState<Receipt[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [p, s, r] = await Promise.all([
        listSandboxProfiles({ limit: 50 }),
        listSandboxSessions({ limit: 50 }),
        listPeerTrustReceipts({ limit: 50 }),
      ]);
      setProfiles((p.data.items ?? []) as Profile[]);
      setSessions((s.data.items ?? []) as Session[]);
      setReceipts((r.data.items ?? []) as Receipt[]);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load sandbox data");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const profileRows = useMemo(
    () =>
      profiles.map((item) => [
        item.name,
        item.profile_key,
        <StatusBadge key={`${item.id}-st`} status={item.status} />,
      ]),
    [profiles],
  );

  const sessionRows = useMemo(
    () =>
      sessions.map((item) => [
        item.id.slice(0, 8),
        item.profile_id.slice(0, 8),
        item.runtime_identity_id.slice(0, 8),
        <StatusBadge key={`${item.id}-st`} status={item.status} />,
      ]),
    [sessions],
  );

  const receiptRows = useMemo(
    () =>
      receipts.map((item) => [
        <StatusBadge key={`${item.id}-res`} status={item.result} />,
        item.reason_code,
        item.left_runtime_identity_id.slice(0, 8),
        item.right_runtime_identity_id.slice(0, 8),
      ]),
    [receipts],
  );

  async function addDefaultProfile() {
    setBusy(true);
    try {
      const key = `default-${Date.now().toString(36)}`;
      await createSandboxProfile({
        profile_key: key,
        name: "Default isolated profile",
        description: "Path-jailed profile with network allowlist empty (RAI-WP64)",
        constraints: {
          allowed_path_roots: ["/sandbox"],
          network_mode: "ALLOWLIST",
          network_allowlist: [],
          allow_shell: false,
          allow_env_read: false,
          allow_process: false,
        },
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create profile");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6" data-testid="risk-runtime-sandbox-page">
      <SectionHeader
        title="Runtime sandbox"
        subtitle="Isolated execution profiles, sessions, peer trust, and escape checks (RAI-WP64)."
      />
      {error ? <p className="text-sm text-red-600">{error}</p> : null}
      {loading ? <p className="text-sm text-muted-foreground">Loading…</p> : null}

      <Panel title="Actions">
        <button
          type="button"
          className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
          disabled={busy}
          data-testid="sandbox-add-profile"
          onClick={() => void addDefaultProfile()}
        >
          Add default sandbox profile
        </button>
      </Panel>

      <Panel title="Sandbox profiles">
        {profiles.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="sandbox-profiles-empty">
            No sandbox profiles yet.
          </p>
        ) : (
          <div data-testid="sandbox-profiles-table">
            <Table columns={["Name", "Key", "Status"]} rows={profileRows} />
          </div>
        )}
      </Panel>

      <Panel title="Sandbox sessions">
        {sessions.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="sandbox-sessions-empty">
            No sandbox sessions yet. Open a session via API after binding a runtime identity.
          </p>
        ) : (
          <div data-testid="sandbox-sessions-table">
            <Table
              columns={["Session", "Profile", "Identity", "Status"]}
              rows={sessionRows}
            />
          </div>
        )}
      </Panel>

      <Panel title="Peer trust receipts">
        {receipts.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="sandbox-peer-empty">
            No peer trust receipts yet.
          </p>
        ) : (
          <div data-testid="sandbox-peer-table">
            <Table
              columns={["Result", "Reason", "Left", "Right"]}
              rows={receiptRows}
            />
          </div>
        )}
      </Panel>
    </div>
  );
}
