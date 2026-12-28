"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { FormField } from "@/components/registry/form-field";
import { Panel } from "@/components/registry/panel";
import { SectionHeader } from "@/components/section-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { SideDrawer } from "@/components/ui/side-drawer";
import { Textarea } from "@/components/ui/textarea";
import {
  addRagSource,
  approveRagDomain,
  archiveRagDomain,
  createRagDomain,
  getRagDomains,
  getRagSource,
  getRagSources,
  setRagSourceStatus,
} from "@/lib/api";
import type { RagDomainSummary, RagSourceDetail, RagSourceSummary } from "@/lib/types";

const EMPTY_DOMAIN = { domain_id: "", name: "", description: "" };
const EMPTY_SOURCE = { source_id: "", source_name: "", content: "", leakage_risk_level: "medium" };

function statusVariant(status?: string) {
  if (status === "active" || status === "approved") return "accent" as const;
  if (status === "revoked" || status === "archived") return "danger" as const;
  return "neutral" as const;
}

export default function RagDomainsPage() {
  const [domains, setDomains] = useState<RagDomainSummary[] | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [sources, setSources] = useState<RagSourceSummary[]>([]);
  const [viewing, setViewing] = useState<RagSourceDetail | null>(null);
  const [adding, setAdding] = useState<"domain" | "source" | null>(null);
  const [domainForm, setDomainForm] = useState(EMPTY_DOMAIN);
  const [sourceForm, setSourceForm] = useState(EMPTY_SOURCE);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadDomains = useCallback(async () => setDomains(await getRagDomains()), []);

  /** Runs one action and shows its error. True when it worked. */
  const attempt = useCallback(async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "The request failed");
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void attempt(loadDomains);
  }, [attempt, loadDomains]);

  useEffect(() => {
    let current = true;
    setSources([]);
    if (selectedId) {
      void attempt(async () => {
        const rows = await getRagSources(selectedId);
        if (current) setSources(rows);
      });
    }
    return () => {
      current = false;
    };
  }, [attempt, selectedId]);

  const selected = domains?.find((domain) => domain.domain_id === selectedId);

  async function submitDomain(event: FormEvent) {
    event.preventDefault();
    const saved = await attempt(async () => {
      await createRagDomain(domainForm);
      await loadDomains();
    });
    if (!saved) return;
    setSelectedId(domainForm.domain_id);
    setDomainForm(EMPTY_DOMAIN);
    setAdding(null);
  }

  async function submitSource(event: FormEvent) {
    event.preventDefault();
    const saved = await attempt(async () => {
      await addRagSource(selectedId, { ...sourceForm, source_type: "document" });
      setSources(await getRagSources(selectedId));
    });
    if (!saved) return;
    setSourceForm(EMPTY_SOURCE);
    setAdding(null);
  }

  async function changeSource(action: "approve" | "revoke") {
    if (!viewing) return;
    const saved = await attempt(async () => {
      await setRagSourceStatus(viewing.domain_id, viewing.source_id, action);
      setSources(await getRagSources(viewing.domain_id));
    });
    if (saved) setViewing(null);
  }

  const alert = error ? (
    <div
      role="alert"
      className="rounded-lg border border-danger-200 bg-danger-50 px-4 py-3 text-sm text-danger-700"
    >
      {error}
    </div>
  ) : null;

  return (
    <div className="space-y-6">
      <SectionHeader
        eyebrow="Risk intelligence"
        title="RAG Domains"
        subtitle="Documents that governed prompts can search and cite. Prompts only see approved sources in active domains."
      />

      {!adding && !viewing ? alert : null}

      <Panel
        title="Domains"
        actions={
          <Button size="sm" onClick={() => setAdding("domain")}>
            New domain
          </Button>
        }
      >
        {domains === null ? (
          <p className="text-sm text-ink-500">{error ? "Not available" : "Loading domains…"}</p>
        ) : domains.length === 0 ? (
          <p className="text-sm text-ink-500">No domains yet.</p>
        ) : (
          <ul className="divide-y divide-base-200">
            {domains.map((domain) => (
              <li key={domain.domain_id}>
                <button
                  type="button"
                  aria-pressed={domain.domain_id === selectedId}
                  className="flex w-full items-center justify-between gap-3 rounded-md px-2 py-3 text-left hover:bg-surface-muted aria-pressed:bg-surface-muted"
                  onClick={() => setSelectedId(domain.domain_id)}
                >
                  <span>
                    <span className="block text-sm font-semibold text-ink-900">{domain.name}</span>
                    <span className="block text-xs text-ink-500">
                      {domain.domain_id}
                      {domain.description ? ` · ${domain.description}` : ""}
                    </span>
                  </span>
                  <Badge variant={statusVariant(domain.status)}>{domain.status}</Badge>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {selected ? (
        <Panel
          title={`Sources in ${selected.name}`}
          actions={
            <div className="flex gap-2">
              {selected.status === "active" ? (
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy}
                  onClick={() =>
                    void attempt(async () => {
                      await archiveRagDomain(selected.domain_id);
                      await loadDomains();
                    })
                  }
                >
                  Archive domain
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy}
                  onClick={() =>
                    void attempt(async () => {
                      await approveRagDomain(selected.domain_id);
                      await loadDomains();
                    })
                  }
                >
                  Activate domain
                </Button>
              )}
              <Button size="sm" onClick={() => setAdding("source")}>
                Add document
              </Button>
            </div>
          }
        >
          {sources.length === 0 ? (
            <p className="text-sm text-ink-500">No sources in this domain.</p>
          ) : (
            <ul className="divide-y divide-base-200">
              {sources.map((source) => (
                <li
                  key={source.source_id}
                  className="flex flex-wrap items-center justify-between gap-3 py-3"
                >
                  <div>
                    <p className="text-sm font-semibold text-ink-900">{source.source_name}</p>
                    <p className="text-xs text-ink-500">
                      {source.content_length
                        ? `${source.content_length.toLocaleString("en-US")} characters`
                        : "No text stored, so prompts cannot search it"}
                      {" · "}
                      {source.leakage_risk_level} leakage risk
                    </p>
                  </div>
                  <div className="flex items-center gap-3">
                    <Badge variant={statusVariant(source.status)}>{source.status}</Badge>
                    <Button
                      size="sm"
                      variant="secondary"
                      aria-label={`Review ${source.source_name}`}
                      onClick={() =>
                        void attempt(async () =>
                          setViewing(await getRagSource(selected.domain_id, source.source_id)),
                        )
                      }
                    >
                      Review
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      ) : null}

      <SideDrawer
        open={adding === "domain"}
        onClose={() => setAdding(null)}
        title="New domain"
        description="A group of sources with one owner. It starts inactive."
      >
        <form className="space-y-4" onSubmit={submitDomain}>
          {alert}
          <FormField label="Domain ID" hint="Prompts refer to this ID." required>
            <Input
              required
              value={domainForm.domain_id}
              onChange={(e) => setDomainForm({ ...domainForm, domain_id: e.target.value })}
            />
          </FormField>
          <FormField label="Name" required>
            <Input
              required
              value={domainForm.name}
              onChange={(e) => setDomainForm({ ...domainForm, name: e.target.value })}
            />
          </FormField>
          <FormField label="Description">
            <Input
              value={domainForm.description}
              onChange={(e) => setDomainForm({ ...domainForm, description: e.target.value })}
            />
          </FormField>
          <Button type="submit" disabled={busy}>
            Create domain
          </Button>
        </form>
      </SideDrawer>

      <SideDrawer
        open={adding === "source"}
        onClose={() => setAdding(null)}
        title="Add document"
        description="Paste the text. Prompts can search it after someone approves it."
        width="xl"
      >
        <form className="space-y-4" onSubmit={submitSource}>
          {alert}
          <FormField label="Source ID" required>
            <Input
              required
              value={sourceForm.source_id}
              onChange={(e) => setSourceForm({ ...sourceForm, source_id: e.target.value })}
            />
          </FormField>
          <FormField label="Name" hint="Shown to the model and in citations." required>
            <Input
              required
              value={sourceForm.source_name}
              onChange={(e) => setSourceForm({ ...sourceForm, source_name: e.target.value })}
            />
          </FormField>
          <FormField label="Leakage risk" hint="High masks personal data before the model sees it.">
            <Select
              value={sourceForm.leakage_risk_level}
              onChange={(e) => setSourceForm({ ...sourceForm, leakage_risk_level: e.target.value })}
            >
              <option value="low">Low</option>
              <option value="medium">Medium</option>
              <option value="high">High</option>
            </Select>
          </FormField>
          <FormField label="Text" required>
            <Textarea
              required
              rows={14}
              value={sourceForm.content}
              onChange={(e) => setSourceForm({ ...sourceForm, content: e.target.value })}
            />
          </FormField>
          <Button type="submit" disabled={busy}>
            Add document
          </Button>
        </form>
      </SideDrawer>

      <SideDrawer
        open={viewing !== null}
        onClose={() => setViewing(null)}
        title={viewing?.source_name ?? ""}
        description={`Status: ${viewing?.status ?? ""}`}
        width="xl"
      >
        <div className="space-y-4">
          {alert}
          <pre
            dir="auto"
            className="max-h-[60vh] overflow-auto whitespace-pre-wrap rounded-lg border border-base-200 bg-surface-muted p-4 text-sm text-ink-700"
          >
            {viewing?.content ?? "No text is stored for this source."}
          </pre>
          <div className="flex gap-2">
            {viewing?.status === "draft" ? (
              <Button disabled={busy} onClick={() => void changeSource("approve")}>
                Approve
              </Button>
            ) : null}
            {viewing && viewing.status !== "revoked" ? (
              <Button
                variant="secondary"
                disabled={busy}
                onClick={() => void changeSource("revoke")}
              >
                Revoke
              </Button>
            ) : null}
          </div>
        </div>
      </SideDrawer>
    </div>
  );
}
