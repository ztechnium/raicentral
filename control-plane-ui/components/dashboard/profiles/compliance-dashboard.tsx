"use client";

import {
  CalendarClock,
  ClipboardCheck,
  FileCheck2,
  ListX,
  ShieldCheck,
  TimerOff,
} from "lucide-react";
import { DashLink as Link } from "@/components/dashboard/dash-link";
import { WidgetBody } from "@/components/dashboard/widget-body";
import { ResultBody } from "@/components/dashboard/widget-result";
import {
  AttentionPanel,
  DashboardEmptyState,
  DashboardHeader,
  DistributionChart,
  MetricCard,
  RankedBreakdown,
  type DistributionItem,
  type RankedRow,
} from "@/components/dashboard/v2";
import type { AttentionItem } from "@/lib/dashboard/attention";
import { getComplianceSummary, type PostureTally } from "@/lib/dashboard/projections";
import { useDashboardKey } from "@/lib/dashboard/use-dashboard-key";
import { useWidget } from "@/lib/dashboard/use-widget";

const pct = (r: number | null) => (r === null ? null : r * 100);
const rate = (t: PostureTally) =>
  t.satisfaction_rate === null ? "Unavailable" : `${(t.satisfaction_rate * 100).toFixed(1)}%`;
const titleCase = (v: string) => {
  const t = v.replace(/_/g, " ").toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
};

const STATE_COLOR: Record<string, string> = {
  satisfied: "var(--chart-teal)",
  exception_approved: "var(--chart-navy)",
  partially_satisfied: "var(--warn-600)",
  unassessed: "var(--ink-300)",
  not_satisfied: "var(--danger-600)",
  expired: "var(--danger-600)",
};
const ASSESSMENT_ORDER = [
  "satisfied",
  "exception_approved",
  "partially_satisfied",
  "not_satisfied",
  "expired",
  "unassessed",
];
const ASSURANCE_COLOR: Record<string, string> = {
  VALID: "var(--chart-teal)",
  CONDITIONAL: "var(--warn-600)",
  EXPIRED: "var(--danger-600)",
  FAILED: "var(--danger-600)",
  UNASSESSED: "var(--ink-300)",
};

/**
 * Obligations, control effectiveness and review deadlines. Framework names reflect
 * configured mappings only; nothing here certifies legal or regulatory compliance.
 */
export function ComplianceDashboard() {
  const key = useDashboardKey("compliance");
  const [summary, retry] = useWidget(`cmp|${key}`, () => getComplianceSummary());

  return (
    <div className="space-y-3">
      <DashboardHeader
        title="Compliance readiness"
        scope="Current organization, compliance metadata only"
        extra={
          <span className="text-[11px] text-ink-500">
            Current state; the period filter does not apply.
          </span>
        }
      />
      <WidgetBody state={summary} label="compliance posture" onRetry={retry}>
        {(data) => {
          const assurance =
            data.widgets.assurance.state === "ready" ? data.widgets.assurance.data : null;
          const controls =
            data.widgets.controls.state === "ready" || data.widgets.controls.state === "partial"
              ? data.widgets.controls.data
              : null;
          const work =
            data.widgets.governance_work.state === "ready"
              ? data.widgets.governance_work.data
              : null;
          const evidence =
            data.widgets.evidence.state === "ready" ? data.widgets.evidence.data : null;

          const attention: AttentionItem[] = [];
          if (work && work.reviews.overdue > 0) {
            attention.push({
              sourceKey: "reviews:overdue",
              kind: "in_scope",
              severity: "HIGH",
              title: `${work.reviews.overdue} governance reviews are overdue`,
              href: "/risk/reviews",
            });
          }
          if (work && work.reviews.due_within_horizon > 0) {
            attention.push({
              sourceKey: "reviews:due-soon",
              kind: "in_scope",
              severity: "MEDIUM",
              title: `${work.reviews.due_within_horizon} reviews due within ${work.horizon_days} days`,
              href: "/risk/reviews",
            });
          }
          if (work && work.exceptions.approved_expiring_within_horizon > 0) {
            attention.push({
              sourceKey: "exceptions:expiring",
              kind: "in_scope",
              severity: "MEDIUM",
              title: `${work.exceptions.approved_expiring_within_horizon} approved exceptions expire within ${work.horizon_days} days`,
              href: "/risk/exceptions",
            });
          }
          if (work && work.exceptions.approved_past_valid_until > 0) {
            attention.push({
              sourceKey: "exceptions:lapsed",
              kind: "in_scope",
              severity: "HIGH",
              title: `${work.exceptions.approved_past_valid_until} approved exceptions are past their end date`,
              href: "/risk/exceptions",
            });
          }
          if (controls && controls.overall.gaps > 0) {
            attention.push({
              sourceKey: "controls:gaps",
              kind: "in_scope",
              severity: "HIGH",
              title: `${controls.overall.gaps} applicable controls are not satisfied or unassessed`,
              href: "/risk/compliance",
            });
          }

          const statusItems: DistributionItem[] = controls
            ? ASSESSMENT_ORDER.map((k) => ({
                key: k,
                label: titleCase(k),
                value: controls.overall.counts[k] ?? 0,
                color: STATE_COLOR[k],
              }))
            : [];
          const frameworkRows: RankedRow[] = controls
            ? Object.entries(controls.by_framework).map(([fw, t]) => ({
                id: fw,
                label: fw,
                metrics: { rate: pct(t.satisfaction_rate), gaps: t.gaps },
                cells: { rate: rate(t), applicable: String(t.applicable), gaps: String(t.gaps) },
              }))
            : [];
          const systemGapRows: RankedRow[] = (controls?.by_system ?? [])
            .filter((s) => s.gaps > 0)
            .map((s) => ({
              id: s.ai_system_id,
              label: s.name ?? s.ai_system_id,
              href: `/governance/registry/${s.ai_system_id}`,
              metrics: { gaps: s.gaps },
              cells: { gaps: String(s.gaps), applicable: String(s.applicable) },
            }));
          const assuranceItems: DistributionItem[] = assurance
            ? Object.entries(
                (assurance.by_system ?? []).reduce<Record<string, number>>((acc, s) => {
                  acc[s.status] = (acc[s.status] ?? 0) + 1;
                  return acc;
                }, {}),
              ).map(([k, v]) => ({
                key: k,
                label: titleCase(k),
                value: v,
                color: ASSURANCE_COLOR[k],
              }))
            : [];
          const missingEvidence = evidence
            ? evidence.satisfied_controls - evidence.citing_evidence
            : null;
          const evidenceItems: DistributionItem[] = evidence
            ? [
                {
                  key: "cites",
                  label: "Cites evidence",
                  value: evidence.citing_evidence,
                  color: "var(--chart-teal)",
                },
                {
                  key: "none",
                  label: "No reference",
                  value: missingEvidence ?? 0,
                  color: "var(--warn-600)",
                },
              ]
            : [];
          const expiring = work
            ? work.exceptions.approved_expiring_within_horizon +
              work.exceptions.approved_past_valid_until
            : null;

          return (
            <>
              <section
                aria-label="Key metrics"
                className="grid grid-cols-2 gap-3 lg:grid-cols-3 2xl:grid-cols-6"
              >
                <MetricCard
                  title="Applicable control satisfaction"
                  icon={ShieldCheck}
                  value={controls ? rate(controls.overall) : "Unavailable"}
                  support={
                    controls
                      ? `${controls.overall.counts.satisfied ?? 0} of ${controls.overall.applicable} applicable system-control records`
                      : data.widgets.controls.state === "no_data"
                        ? data.widgets.controls.reason
                        : undefined
                  }
                  progress={controls ? pct(controls.overall.satisfaction_rate) : null}
                  href="/risk/compliance"
                />
                <MetricCard
                  title="Control gaps"
                  icon={ListX}
                  value={controls ? String(controls.overall.gaps) : "Unavailable"}
                  support="not satisfied, partial, unassessed or expired"
                  tone={controls && controls.overall.gaps > 0 ? "warn" : "neutral"}
                  href="/risk/compliance"
                />
                <MetricCard
                  title="Valid assurance coverage"
                  icon={ClipboardCheck}
                  value={assurance ? `${assurance.coverage_pct?.toFixed(1)}%` : "Unavailable"}
                  support={
                    assurance
                      ? `${assurance.valid} of ${assurance.registered_systems} systems · ${assurance.unassessed} unassessed`
                      : "reason" in data.widgets.assurance
                        ? data.widgets.assurance.reason
                        : undefined
                  }
                  progress={assurance?.coverage_pct ?? null}
                  tone={assurance && (assurance.coverage_pct ?? 0) < 100 ? "warn" : "neutral"}
                />
                <MetricCard
                  title="Evidence reference coverage"
                  icon={FileCheck2}
                  value={
                    evidence && evidence.citing_rate !== null
                      ? `${(evidence.citing_rate * 100).toFixed(1)}%`
                      : "Unavailable"
                  }
                  support={
                    evidence
                      ? `${evidence.citing_evidence} of ${evidence.satisfied_controls} satisfied controls cite a reference`
                      : "reason" in data.widgets.evidence
                        ? data.widgets.evidence.reason
                        : undefined
                  }
                  progress={evidence ? pct(evidence.citing_rate) : null}
                  href="/risk/evidence-packages"
                />
                <MetricCard
                  title="Overdue governance reviews"
                  icon={CalendarClock}
                  value={work ? String(work.reviews.overdue) : "Unavailable"}
                  support={
                    work
                      ? `${work.reviews.due_within_horizon} more due within ${work.horizon_days} days`
                      : undefined
                  }
                  tone={work && work.reviews.overdue > 0 ? "danger" : "neutral"}
                  href="/risk/reviews"
                />
                <MetricCard
                  title="Expiring exceptions"
                  icon={TimerOff}
                  value={expiring === null ? "Unavailable" : String(expiring)}
                  support={
                    work
                      ? `within ${work.horizon_days} days or already lapsed · waivers not included`
                      : undefined
                  }
                  tone={expiring ? "warn" : "neutral"}
                  href="/risk/exceptions"
                />
              </section>

              <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
                <div className="xl:col-span-4">
                  <ResultBody result={data.widgets.controls}>
                    {() => (
                      <DistributionChart
                        title="Assessment status"
                        items={statusItems}
                        totalLabel="applicable"
                        emptyTitle="No applicable assessments"
                      />
                    )}
                  </ResultBody>
                </div>
                <div className="xl:col-span-5">
                  {controls && frameworkRows.length > 0 ? (
                    <RankedBreakdown
                      title="Effectiveness by framework"
                      barMetric="rate"
                      rows={frameworkRows}
                      columns={[
                        { id: "rate", header: "Satisfied", metric: "rate" },
                        { id: "applicable", header: "Applicable" },
                        { id: "gaps", header: "Gaps", metric: "gaps" },
                      ]}
                      footer="Configured mappings only. Frameworks are not summed. This is not a certification of legal or regulatory compliance."
                    />
                  ) : (
                    <section
                      aria-label="Effectiveness by framework"
                      className="rounded-lg border border-base-200 bg-base-50 p-3"
                    >
                      <h2 className="mb-1 text-sm font-semibold text-ink-900">
                        Effectiveness by framework
                      </h2>
                      <DashboardEmptyState
                        title="No control is mapped to a framework yet"
                        reason="Control assessment statistics are shown instead (assessment status)."
                        className="min-h-[88px]"
                      />
                      <p className="mt-1 text-[11px] text-ink-500">
                        This is not a certification of legal or regulatory compliance.
                      </p>
                    </section>
                  )}
                </div>
                <div className="xl:col-span-3">
                  <AttentionPanel
                    title="Needs attention"
                    items={attention}
                    viewAllHref="/risk/reviews"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
                <div className="xl:col-span-5">
                  <RankedBreakdown
                    title="Control gaps by system"
                    barMetric="gaps"
                    rows={systemGapRows}
                    columns={[{ id: "gaps", header: "Gaps", metric: "gaps" }]}
                    emptyTitle={
                      controls ? "No system has control gaps" : "Control data unavailable"
                    }
                  />
                </div>
                <div className="space-y-3 xl:col-span-4">
                  <DistributionChart
                    title="Assurance by system"
                    items={assuranceItems}
                    totalLabel="systems"
                    emptyTitle="No assurance data"
                  />
                  <DistributionChart
                    title="Evidence references on satisfied controls"
                    variant="bar"
                    totalLabel="satisfied"
                    items={evidenceItems}
                    emptyTitle="No satisfied controls yet"
                  />
                </div>
                <div className="xl:col-span-3">
                  <section
                    aria-label="Upcoming deadlines"
                    className="h-full rounded-lg border border-base-200 bg-base-50 p-3"
                  >
                    <h2 className="mb-1 text-sm font-semibold text-ink-900">
                      Upcoming and overdue
                    </h2>
                    {!work ? (
                      <p className="text-xs text-ink-500">Unavailable</p>
                    ) : (work.upcoming ?? []).length === 0 ? (
                      <DashboardEmptyState
                        title={`Nothing due within ${work.horizon_days} days`}
                        className="min-h-[64px]"
                      />
                    ) : (
                      <ul className="divide-y divide-base-200 text-xs">
                        {(work.upcoming ?? []).map((d, i) => (
                          <li key={`${d.kind}-${i}`} className="py-1.5">
                            <Link
                              href={d.kind === "review" ? "/risk/reviews" : "/risk/exceptions"}
                              className="font-medium text-ink-900 hover:text-accent-700"
                            >
                              {d.kind === "review" ? "Review" : "Exception ends"} ·{" "}
                              {d.ai_system_name ?? "—"}
                            </Link>
                            <span
                              className={d.overdue ? "block text-danger-700" : "block text-ink-500"}
                            >
                              {d.overdue ? "Overdue since " : "Due "}
                              {new Date(d.due_at).toLocaleDateString()}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
                <section
                  aria-label="Unsatisfied and unassessed controls"
                  className="rounded-lg border border-base-200 bg-base-50 p-3"
                >
                  <h2 className="mb-1 text-sm font-semibold text-ink-900">
                    Unsatisfied and unassessed controls
                  </h2>
                  {!controls ? (
                    <p className="text-xs text-ink-500">Unavailable</p>
                  ) : (controls.gap_records ?? []).length === 0 ? (
                    <DashboardEmptyState
                      title="No unsatisfied or unassessed controls"
                      className="min-h-[56px]"
                    />
                  ) : (
                    <ul className="divide-y divide-base-200 text-xs">
                      {(controls.gap_records ?? []).map((g, i) => (
                        <li
                          key={`${g.ai_system_id}-${g.requirement_key}-${i}`}
                          className="flex justify-between gap-2 py-1.5"
                        >
                          <Link
                            href="/risk/compliance"
                            className="truncate font-medium text-ink-900 hover:text-accent-700"
                          >
                            {g.requirement_key ?? "Control"} · {g.ai_system_name ?? "—"}
                          </Link>
                          <span className="shrink-0 text-ink-500">{titleCase(g.state)}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
                <section
                  aria-label="Mappings and evidence"
                  className="rounded-lg border border-base-200 bg-base-50 p-3"
                >
                  <h2 className="mb-1 text-sm font-semibold text-ink-900">Mappings and evidence</h2>
                  {!controls ? (
                    <p className="text-xs text-ink-500">Unavailable</p>
                  ) : (
                    <ul className="space-y-1 text-xs text-ink-700">
                      <li>
                        <span className="font-mono font-semibold text-ink-900">
                          {controls.records_without_framework_mapping}
                        </span>{" "}
                        records have no framework mapping
                      </li>
                      <li>
                        <span className="font-mono font-semibold text-ink-900">
                          {missingEvidence ?? "—"}
                        </span>{" "}
                        satisfied controls have no evidence reference
                      </li>
                      <li className="text-[11px] text-ink-500">
                        References are recorded on the assessment; whether the evidence exists or is
                        sufficient is not evaluated here.
                      </li>
                    </ul>
                  )}
                </section>
                <section
                  aria-label="Reports and evidence packages"
                  className="rounded-lg border border-base-200 bg-base-50 p-3"
                >
                  <h2 className="mb-1 text-sm font-semibold text-ink-900">Reports and evidence</h2>
                  <ul className="space-y-1 text-xs">
                    <li>
                      <Link
                        href="/risk/evidence-packages"
                        className="font-semibold text-accent-700"
                      >
                        Open evidence packages
                      </Link>
                    </li>
                    <li>
                      <Link href="/reports" className="font-semibold text-accent-700">
                        Open compliance reports
                      </Link>
                    </li>
                  </ul>
                </section>
              </div>
            </>
          );
        }}
      </WidgetBody>
    </div>
  );
}
