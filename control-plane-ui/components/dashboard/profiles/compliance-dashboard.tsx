"use client";

import { DashLink as Link } from "@/components/dashboard/dash-link";
import { Panel } from "@/components/registry/panel";
import { Table } from "@/components/ui/table";
import { DashboardShell } from "@/components/dashboard/dashboard-shell";
import { AttentionQueue } from "@/components/dashboard/attention-queue";
import { WidgetBody } from "@/components/dashboard/widget-body";
import { Kpi, ResultBody } from "@/components/dashboard/widget-result";
import type { AttentionItem } from "@/lib/dashboard/attention";
import { getComplianceSummary, type PostureTally } from "@/lib/dashboard/projections";
import { useDashboardKey } from "@/lib/dashboard/use-dashboard-key";
import { useWidget } from "@/lib/dashboard/use-widget";

const rate = (t: PostureTally) =>
  t.satisfaction_rate === null ? "Unavailable" : `${(t.satisfaction_rate * 100).toFixed(1)}%`;

/**
 * Obligations, control effectiveness and review deadlines. Framework names reflect
 * configured mappings only; nothing here certifies legal or regulatory compliance.
 */
export function ComplianceDashboard() {
  const key = useDashboardKey("compliance");
  const [summary, retry] = useWidget(`cmp|${key}`, () => getComplianceSummary());

  return (
    <DashboardShell
      title="Compliance readiness"
      subtitle="Which applicable controls are assessed, which are not satisfied and what is due."
      scope="Current organization, compliance metadata only"
    >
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
          if (controls && controls.overall.gaps > 0) {
            attention.push({
              sourceKey: "controls:gaps",
              kind: "in_scope",
              severity: "HIGH",
              title: `${controls.overall.gaps} applicable controls are not satisfied or unassessed`,
              href: "/risk/compliance",
            });
          }
          return (
            <>
              <section
                aria-label="Key metrics"
                className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4"
              >
                <Kpi
                  title="Applicable control satisfaction"
                  value={controls ? rate(controls.overall) : "Unavailable"}
                  detail={
                    controls
                      ? `${controls.overall.counts.satisfied ?? 0} of ${controls.overall.applicable} applicable system-control records · current`
                      : data.widgets.controls.state === "no_data"
                        ? data.widgets.controls.reason
                        : undefined
                  }
                  href="/risk/compliance"
                />
                <Kpi
                  title="Control gaps"
                  value={controls ? String(controls.overall.gaps) : "Unavailable"}
                  detail="not satisfied, partial, unassessed or expired · approved exceptions counted separately"
                  tone={controls && controls.overall.gaps > 0 ? "warn" : "neutral"}
                  href="/risk/compliance"
                />
                <Kpi
                  title="Valid assurance coverage"
                  value={assurance ? `${assurance.coverage_pct?.toFixed(1)}%` : "Unavailable"}
                  detail={
                    assurance
                      ? `${assurance.valid} of ${assurance.registered_systems} registered systems have current valid assurance · ${assurance.unassessed} unassessed`
                      : "reason" in data.widgets.assurance
                        ? data.widgets.assurance.reason
                        : undefined
                  }
                  tone={assurance && (assurance.coverage_pct ?? 0) < 100 ? "warn" : "neutral"}
                />
                <Kpi
                  title="Overdue governance reviews"
                  value={work ? String(work.reviews.overdue) : "Unavailable"}
                  detail={
                    work
                      ? `${work.reviews.due_within_horizon} more due within ${work.horizon_days} days`
                      : undefined
                  }
                  tone={work && work.reviews.overdue > 0 ? "danger" : "neutral"}
                  href="/risk/reviews"
                />
              </section>
              <div className="grid gap-4 lg:grid-cols-2">
                <Panel
                  title="Controls by framework"
                  description="Configured mappings only. Frameworks are not summed."
                >
                  <ResultBody result={data.widgets.controls}>
                    {(d) =>
                      Object.keys(d.by_framework).length === 0 ? (
                        <p className="text-sm text-ink-500">
                          No control is mapped to a framework yet.
                        </p>
                      ) : (
                        <Table
                          compact
                          columns={["Framework", "Applicable", "Satisfaction", "Gaps"]}
                          rows={Object.entries(d.by_framework).map(([fw, t]) => [
                            fw,
                            String(t.applicable),
                            rate(t),
                            String(t.gaps),
                          ])}
                        />
                      )
                    }
                  </ResultBody>
                  <p className="mt-2 text-xs text-ink-500">
                    This is not a certification of legal or regulatory compliance.
                  </p>
                </Panel>
                <AttentionQueue items={attention} viewAllHref="/risk/reviews" />
              </div>
              <Panel title="Evidence">
                <ResultBody result={data.widgets.evidence}>
                  {(d) => (
                    <p className="mb-2 text-sm text-ink-700">
                      {d.citing_evidence} of {d.satisfied_controls} satisfied controls cite at least
                      one evidence reference
                      {d.citing_rate === null ? "" : ` (${(d.citing_rate * 100).toFixed(1)}%)`}.
                      <span className="mt-1 block text-xs text-ink-500">
                        References are recorded on the assessment; whether the evidence exists or is
                        sufficient is not evaluated here.
                      </span>
                    </p>
                  )}
                </ResultBody>
                <Link
                  href="/risk/evidence-packages"
                  className="text-sm font-semibold text-accent-700"
                >
                  Open evidence packages
                </Link>
              </Panel>
            </>
          );
        }}
      </WidgetBody>
    </DashboardShell>
  );
}
