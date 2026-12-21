"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/registry/panel";
import { SectionHeader } from "@/components/section-header";
import { Button } from "@/components/ui/button";
import { Modal } from "@/components/ui/modal";
import { ApiError, getGovernanceProfile, resetOrganization, seedOrganizationData } from "@/lib/api";
import { useRolePreview } from "@/lib/hooks/use-role-preview";

const CONFIRMATION_PHRASE = "DELETE ALL DATA";

export default function OrganizationSettingsPage() {
  const { realRoles } = useRolePreview();
  const isAdmin = realRoles.includes("ORGANIZATION_ADMIN");
  const [orgName, setOrgName] = useState("");
  const [open, setOpen] = useState(false);
  const [phrase, setPhrase] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [seeding, setSeeding] = useState(false);
  const [seedMessage, setSeedMessage] = useState<string | null>(null);
  const [seedFailed, setSeedFailed] = useState(false);

  useEffect(() => {
    getGovernanceProfile()
      .then((profile) => setOrgName(profile.data.name ?? ""))
      .catch(() => setOrgName(""));
  }, []);

  const canSubmit =
    !busy && phrase.trim() === CONFIRMATION_PHRASE && name.trim() === orgName.trim();

  function close() {
    if (busy) return;
    setOpen(false);
    setPhrase("");
    setName("");
    setError(null);
  }

  async function onReset() {
    setBusy(true);
    setError(null);
    try {
      await resetOrganization({ confirmation: phrase.trim(), organization_name: name.trim() });
      // Hard navigation so every cached client-side store is discarded.
      window.location.assign("/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Reset failed. Nothing was confirmed.");
      setBusy(false);
    }
  }

  async function onSeed() {
    setSeeding(true);
    setSeedMessage(null);
    setSeedFailed(false);
    try {
      const { data } = await seedOrganizationData();
      const entries = Object.entries(data.steps);
      const label = (name: string) => name.replace(/_/g, " ");
      const failed = entries.filter(([, step]) => step.status === "FAILED");
      const skipped = entries.filter(([, step]) => step.status === "SKIPPED");
      setSeedFailed(failed.length > 0);
      const parts = [
        failed.length === 0
          ? "Seeding finished."
          : `Failed: ${failed.map(([n]) => label(n)).join(", ")}.`,
        ...skipped.map(([n, step]) => `Skipped ${label(n)}: ${step.reason}`),
      ];
      setSeedMessage(parts.join(" "));
    } catch (err) {
      setSeedFailed(true);
      setSeedMessage(err instanceof ApiError ? err.message : "Seeding failed.");
    } finally {
      setSeeding(false);
    }
  }

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Organization settings"
        subtitle="Destructive actions for the whole organization."
      />
      {!isAdmin ? (
        <p className="text-sm text-ink-500">
          Only an Organization Admin can manage these settings.
        </p>
      ) : (
        <>
          <Panel
            title="Seed all data"
            description="Safe to run more than once. Existing records are updated, not duplicated."
          >
            <div className="space-y-3 text-sm text-ink-700">
              <p>
                Loads the built-in control frameworks, policy library, MCP catalog, model pricing
                the example AI systems with their agents, tools and policies, and (on demo
                instances) synthetic spend, incidents, findings and controls so reports and
                dashboards are populated.
              </p>
              <Button onClick={onSeed} disabled={seeding}>
                {seeding ? "Seeding…" : "Seed all data"}
              </Button>
              {seedMessage && (
                <p role="status" className={seedFailed ? "text-danger-600" : "text-ink-700"}>
                  {seedMessage}
                </p>
              )}
            </div>
          </Panel>
          <Panel
            title="Delete all data and start a new organization"
            description="Irreversible. Cannot be undone."
            className="border-danger-600/40"
          >
            <div className="space-y-3 text-sm text-ink-700">
              <p>
                Permanently erases every AI system, agent, policy, risk, evidence record, incident,
                approval, evaluation, onboarding source, integration, API key, audit log and team
                membership. Other people lose access. Your own account and your Organization Admin
                role are kept so you can set up a new organization right away.
              </p>
              <Button variant="danger" onClick={() => setOpen(true)}>
                Delete all data…
              </Button>
            </div>
          </Panel>
        </>
      )}

      <Modal
        open={open}
        onClose={close}
        title="Delete all organization data?"
        description="This cannot be undone."
        footer={
          <>
            <Button variant="secondary" onClick={close} disabled={busy}>
              Cancel
            </Button>
            <Button variant="danger" onClick={onReset} disabled={!canSubmit}>
              {busy ? "Deleting…" : "Permanently delete everything"}
            </Button>
          </>
        }
      >
        <div className="space-y-4 text-sm">
          <label className="block space-y-1">
            <span className="text-ink-700">
              Type the organization name <strong>{orgName || "(unnamed)"}</strong>
            </span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-md border border-base-200 bg-base-50 px-3 py-2"
              aria-label="Organization name"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-ink-700">
              Type <strong>{CONFIRMATION_PHRASE}</strong> to confirm
            </span>
            <input
              value={phrase}
              onChange={(e) => setPhrase(e.target.value)}
              className="w-full rounded-md border border-base-200 bg-base-50 px-3 py-2"
              aria-label="Confirmation phrase"
            />
          </label>
          {error && (
            <p role="alert" className="text-danger-600">
              {error}
            </p>
          )}
        </div>
      </Modal>
    </div>
  );
}
