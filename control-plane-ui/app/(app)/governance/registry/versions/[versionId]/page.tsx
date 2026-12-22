"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { SectionHeader } from "@/components/section-header";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { Tabs } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { Table } from "@/components/ui/table";
import { Breadcrumbs } from "@/components/registry/breadcrumbs";
import { FormField } from "@/components/registry/form-field";
import { LifecycleActions } from "@/components/registry/lifecycle-actions";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { VersionDependencies } from "@/components/registry/version-dependencies";
import { VersionAssurancePanel } from "@/components/registry/version-assurance-panel";
import { VersionMaterialChangesPanel } from "@/components/registry/version-material-changes-panel";
import { VersionRiskAssessmentPanel } from "@/components/registry/version-risk-assessment-panel";
import { VersionRiskIntelligencePanel } from "@/components/registry/version-risk-intelligence-panel";
import {
  getAgent,
  getAgentVersion,
  getDeploymentReadiness,
  getMaterialChanges,
  getRuntimeIdentities,
  getVersionAssurance,
  getVersionDependencies,
  getVersionRiskAssessments,
  getVersionRiskGovernance,
  setVersionContentCapture,
  setVersionContentRuleMode,
  transitionAgentVersion,
  updateAgentVersion,
} from "@/lib/api";
import { RISK_TIERS } from "@/lib/registry-constants";
import type {
  AgentSummary,
  AgentVersionSummary,
  DeploymentReadiness,
  MaterialChange,
  RiskAssessmentSummary,
  RuntimeIdentitySummary,
  VersionAssurance,
  VersionDependency,
  VersionRiskGovernance,
} from "@/lib/types";

/** Evidence content modes; keep aligned with backend ContentHandlingMode. */
const CAPTURE_MODES = [
  { value: "", label: "Not captured (default)" },
  { value: "REDACTED", label: "Capture text, secrets redacted" },
  { value: "FULL", label: "Capture full text (secrets still scrubbed)" },
  { value: "HASH_ONLY", label: "Hash only" },
  { value: "METADATA_ONLY", label: "Metadata only" },
] as const;

const CONTENT_RULE_MODES = [
  { value: "ENFORCE", label: "Enforce: evaluate before the call and block violated DENY rules" },
  { value: "OBSERVE", label: "Observe: evaluate after the response, record only, never block" },
  { value: "OFF", label: "Off: ignore Content Rules for this version" },
] as const;

export default function VersionDetailPage() {
  const params = useParams();
  const versionId = params.versionId as string;
  const [version, setVersion] = useState<AgentVersionSummary | null>(null);
  const [agent, setAgent] = useState<AgentSummary | null>(null);
  const [dependencies, setDependencies] = useState<VersionDependency[]>([]);
  const [changes, setChanges] = useState<MaterialChange[]>([]);
  const [assessments, setAssessments] = useState<RiskAssessmentSummary[]>([]);
  const [runtimeIdentities, setRuntimeIdentities] = useState<RuntimeIdentitySummary[]>([]);
  const [assurance, setAssurance] = useState<VersionAssurance | null>(null);
  const [readiness, setReadiness] = useState<DeploymentReadiness | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [environment, setEnvironment] = useState("PRODUCTION");
  const [governance, setGovernance] = useState<VersionRiskGovernance | null>(null);
  const [history, setHistory] = useState<MaterialChange[] | null>(null);
  // Per-source failure flags: a failed fetch is UNKNOWN, never "eligible" or "zero".
  const [readinessFailed, setReadinessFailed] = useState(false);
  const [governanceFailed, setGovernanceFailed] = useState(false);
  const [screen, setScreen] = useState("Overview");

  const isDraft =
    version?.lifecycle_status === "DRAFT" || version?.lifecycle_status === "REASSESSMENT_REQUIRED";

  const environmentRef = useRef(environment);
  environmentRef.current = environment;

  const loadLinked = useCallback(
    async (env: string) => {
      const [assuranceRes, readinessRes, governanceRes] = await Promise.all([
        getVersionAssurance(versionId, { environment: env }).catch(() => null),
        getDeploymentReadiness(versionId, env).catch(() => null),
        getVersionRiskGovernance(versionId).catch(() => null),
      ]);
      setAssurance(assuranceRes?.data ?? null);
      setReadiness(readinessRes?.data ?? null);
      setReadinessFailed(readinessRes === null);
      setGovernance(governanceRes?.data ?? null);
      setGovernanceFailed(governanceRes === null);
    },
    [versionId],
  );

  // Initial load shows the spinner; later refreshes keep the page (and panel state) mounted.
  const load = useCallback(() => {
    setHistory(null);
    getAgentVersion(versionId)
      .then(async (versionRes) => {
        const v = versionRes.data;
        setVersion(v);
        const agentRes = await getAgent(v.agent_id);
        setAgent(agentRes.data);
        const [deps, mats, risks, identities] = await Promise.all([
          getVersionDependencies(versionId),
          getMaterialChanges(versionId),
          getVersionRiskAssessments(versionId),
          getRuntimeIdentities({ agent_version_id: versionId }),
        ]);
        setDependencies(deps.data);
        setChanges(mats.data);
        setAssessments(risks.data);
        setRuntimeIdentities(Array.isArray(identities.data) ? identities.data : []);
        await loadLinked(environmentRef.current);
        setError(null);
      })
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  }, [versionId, loadLinked]);

  useEffect(() => {
    load();
  }, [load]);

  const firstEnvRender = useRef(true);
  useEffect(() => {
    if (firstEnvRender.current) {
      firstEnvRender.current = false;
      return;
    }
    // Environment switch refetches only readiness/assurance, not the whole page.
    setReadiness(null);
    setReadinessFailed(false);
    void loadLinked(environment);
  }, [environment, loadLinked]);

  if (loading) {
    return <div className="p-8 text-center text-sm text-ink-500">Loading version...</div>;
  }

  if (error || !version || !agent) {
    return (
      <div className="rounded-xl bg-danger-50 p-6 text-sm text-danger-600">
        {error ?? "Not found"}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <Breadcrumbs
        items={[
          { label: "Registry", href: "/governance/registry" },
          {
            label: "System",
            href: `/governance/registry/${agent.ai_system_id}`,
          },
          {
            label: agent.name,
            href: `/governance/registry/agents/${agent.id}`,
          },
          { label: `v${version.version_number}` },
        ]}
      />

      <SectionHeader
        title={version.version_label ?? `Version ${version.version_number}`}
        subtitle={version.change_summary ?? "Immutable governed version"}
        actions={
          <div className="flex gap-2">
            <StatusBadge status={version.lifecycle_status} />
            {version.material_change_status !== "NONE" && (
              <StatusBadge status={version.material_change_status} />
            )}
          </div>
        }
      />

      <Tabs tabs={["Overview", "Workflow"]} active={screen} onChange={setScreen} />

      {screen === "Workflow" ? (
        <div className="space-y-4">
          <div>
            <h2 className="text-lg font-semibold text-ink-900">Workflow</h2>
            <p className="mt-1 text-sm text-ink-500">
              Current status is {version.lifecycle_status.replace(/_/g, " ").toLowerCase()}.
            </p>
          </div>
          <LifecycleActions
            entityKind="version"
            currentStatus={version.lifecycle_status}
            onTransition={async (status) => {
              await transitionAgentVersion(versionId, status);
              load();
            }}
          />
        </div>
      ) : (
        <div className="space-y-6">
          <Panel title="Version Configuration">
            {isDraft ? (
              <div className="space-y-4">
                <FormField label="Change Summary">
                  <Textarea
                    rows={2}
                    defaultValue={version.change_summary ?? ""}
                    onBlur={async (e) => {
                      await updateAgentVersion(versionId, { change_summary: e.target.value });
                      load();
                    }}
                  />
                </FormField>
                <FormField label="Risk Tier">
                  <Select
                    defaultValue={version.risk_tier ?? "MEDIUM"}
                    onChange={async (e) => {
                      await updateAgentVersion(versionId, { risk_tier: e.target.value });
                      load();
                    }}
                  >
                    {RISK_TIERS.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </Select>
                </FormField>
              </div>
            ) : (
              <dl className="grid gap-3 text-sm">
                <div>
                  <dt className="text-xs uppercase text-ink-400">Summary</dt>
                  <dd>{version.change_summary ?? "—"}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase text-ink-400">Risk Tier</dt>
                  <dd>{version.risk_tier ?? "—"}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase text-ink-400">Approved</dt>
                  <dd>
                    {version.approved_at ? new Date(version.approved_at).toLocaleString() : "—"}
                  </dd>
                </div>
              </dl>
            )}
          </Panel>

          <Panel
            title="Trajectory Content Capture"
            description="Choose whether the gateway keeps this version's prompts and model responses in trajectory evidence. Applies to new calls on any lifecycle status; nothing is captured unless set."
          >
            <div className="grid gap-4 md:grid-cols-2">
              {(
                [
                  ["prompt", "Prompt"],
                  ["model_response", "Model response"],
                ] as const
              ).map(([kind, label]) => (
                <FormField key={kind} label={label}>
                  <Select
                    value={version.evidence_content_policy?.[kind] ?? ""}
                    onChange={async (e) => {
                      await setVersionContentCapture(versionId, {
                        prompt: version.evidence_content_policy?.prompt,
                        model_response: version.evidence_content_policy?.model_response,
                        [kind]: e.target.value || undefined,
                      });
                      load();
                    }}
                  >
                    {CAPTURE_MODES.map((m) => (
                      <option key={m.value} value={m.value}>
                        {m.label}
                      </option>
                    ))}
                  </Select>
                </FormField>
              ))}
            </div>
          </Panel>

          <Panel
            title="Content Rules"
            description="How the gateway applies this AI system's Content Rules to calls made by this version. Enforce adds one evaluator call before each request; Observe waits until the response is complete and only records the result on the trajectory."
          >
            <FormField label="Mode">
              <Select
                value={version.content_rule_mode ?? "ENFORCE"}
                onChange={async (e) => {
                  await setVersionContentRuleMode(versionId, e.target.value);
                  load();
                }}
              >
                {CONTENT_RULE_MODES.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </Select>
            </FormField>
          </Panel>

          <VersionDependencies
            versionId={versionId}
            dependencies={dependencies}
            editable={isDraft}
            onChanged={load}
          />

          <Panel
            title="Runtime Identities"
            description="Executable identities bound to this exact agent version."
            actions={
              <Link href={`/governance/runtime-identities?agent_version_id=${versionId}`}>
                <Button variant="secondary">Create Runtime Identity</Button>
              </Link>
            }
          >
            {version.lifecycle_status === "APPROVED" && runtimeIdentities.length === 0 && (
              <p className="mb-3 text-sm text-warning-700">
                This approved version has no runtime identity yet.
              </p>
            )}
            {runtimeIdentities.length === 0 ? (
              <p className="text-sm text-ink-500">No runtime identities bound to this version.</p>
            ) : (
              <Table
                columns={["Name", "Status", "Environment", "Last Auth", ""]}
                rows={runtimeIdentities.map((identity) => [
                  identity.name,
                  identity.status,
                  identity.environment ?? "—",
                  identity.last_authenticated_at
                    ? new Date(identity.last_authenticated_at).toLocaleString()
                    : "Never",
                  <Link
                    key={identity.id}
                    href={`/governance/runtime-identities/${identity.id}`}
                    className="text-sm font-medium text-brand-600 hover:underline"
                  >
                    View
                  </Link>,
                ])}
              />
            )}
          </Panel>

          <VersionAssurancePanel
            version={version}
            environment={environment}
            onEnvironmentChange={setEnvironment}
            readiness={readiness}
            assurance={assurance}
            fetchFailed={readinessFailed}
          />

          <div className="grid gap-4 lg:grid-cols-2">
            <VersionMaterialChangesPanel
              version={version}
              changes={changes}
              history={history}
              onLoadHistory={async () => {
                const res = await getMaterialChanges(versionId, { includeHistory: true });
                setHistory(res.data);
              }}
            />
            <VersionRiskAssessmentPanel
              versionId={versionId}
              aiSystemId={agent.ai_system_id}
              assessments={assessments}
              onAssessmentsChange={setAssessments}
              onFullRefresh={load}
              onLinkedRefresh={() => void loadLinked(environmentRef.current)}
            />
          </div>

          <VersionRiskIntelligencePanel
            versionId={versionId}
            governance={governance}
            fetchFailed={governanceFailed}
            onChanged={load}
          />
        </div>
      )}
    </div>
  );
}
