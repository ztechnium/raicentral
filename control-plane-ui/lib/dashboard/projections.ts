import { apiGet } from "@/lib/api";

/** Typed widget result from the dashboard projection endpoints. */
export type WidgetResult<T> =
  | { state: "ready"; data: T; asOf: string; source: string }
  | { state: "partial"; data: T; reason: string; asOf: string; source: string }
  | { state: "no_data"; reason: string }
  | { state: "unavailable"; reason: string };

export type PeriodParam = "24h" | "7d" | "30d";

export interface AssignedCost {
  currency: string;
  measured: number | null;
  estimated: number | null;
  spans: number;
  unpriced_spans: number;
}

export interface AssignedSystemRow {
  ai_system_id: string;
  name: string;
  status: string;
  executions: number;
  open_incidents: number;
  open_critical_high_findings: number;
  open_findings: number;
  cost: AssignedCost[];
}

export interface AssignedSummary {
  profile: "business_owner" | "ai_system_owner";
  scope: { mode: "assigned"; periodStart: string; periodEnd: string; systemCount: number };
  widgets: {
    systems: WidgetResult<{ total: number; by_status: Record<string, number> }>;
    executions?: WidgetResult<{ trajectories_started: number }>;
    cost?: WidgetResult<{ by_currency: AssignedCost[] }>;
    incidents?: WidgetResult<{ open_total: number; by_severity: Record<string, number> }>;
    findings?: WidgetResult<{
      open_total: number;
      open_critical_high: number;
      by_severity: Record<string, number>;
    }>;
  };
  systems: AssignedSystemRow[];
}

export function getAssignedSummary(kind: "business" | "owner", period: PeriodParam) {
  return apiGet<AssignedSummary>(`/v1/dashboard/${kind}/summary?period=${period}`);
}

export interface SecuritySummary {
  widgets: {
    incidents: WidgetResult<{
      open_total: number;
      open_critical_high: number;
      by_category: Record<string, number>;
      by_severity: Record<string, number>;
      top_systems: { ai_system_id: string; name: string | null; open_incidents: number }[];
      categories_counted: string[];
      /** Incidents raised per day in the period, counts by severity only. */
      trend: { date: string; by_severity: Record<string, number> }[];
      /** Sanitized triage rows: identifiers and classification only, never titles or text. */
      needs_investigation: {
        incident_id: string;
        severity: string;
        category: string;
        status: string;
        ai_system_id: string | null;
        ai_system_name: string | null;
        created_at: string | null;
      }[];
    }>;
    /** Open runtime findings whose category is configured as security. Counts only. */
    findings?: WidgetResult<{
      open_total: number;
      open_critical_high: number;
      new_in_period: number;
      by_severity: Record<string, number>;
      by_category: Record<string, number>;
      categories_counted: string[];
    }>;
    /** Gaps among controls whose objective category is configured as security. */
    control_gaps?: WidgetResult<{
      applicable: number;
      gaps: number;
      satisfaction_rate: number | null;
      counts: Record<string, number>;
      gap_records: {
        ai_system_id: string;
        ai_system_name: string | null;
        requirement_key: string | null;
        state: string;
      }[];
      categories_counted: string[];
    }>;
    identity: WidgetResult<{
      credentials_by_status: Record<string, number>;
      active_past_expiry: number;
    }>;
    gateway_traffic: WidgetResult<{
      share_pct: number;
      observed_ai_connections: number;
      via_gateway: number;
      direct: number;
      unclassified_ai_destinations: number;
      last_observed_at: string | null;
    }>;
  };
}

export function getSecuritySummary(period: PeriodParam = "30d") {
  return apiGet<SecuritySummary>(`/v1/dashboard/security/summary?period=${period}`);
}

export interface PostureTally {
  applicable: number;
  satisfaction_rate: number | null;
  counts: Record<string, number>;
  gaps: number;
}

export interface ComplianceSummary {
  asOf: string;
  widgets: {
    controls: WidgetResult<{
      grain: string;
      overall: PostureTally;
      by_framework: Record<string, PostureTally>;
      records_without_framework_mapping: number;
      /** Systems with the most gaps (identifiers and counts only). */
      by_system?: {
        ai_system_id: string;
        name: string | null;
        applicable: number;
        satisfied: number;
        gaps: number;
      }[];
      /** Sample of unsatisfied/unassessed records: requirement key and state, no content. */
      gap_records?: {
        ai_system_id: string;
        ai_system_name: string | null;
        requirement_key: string | null;
        state: string;
      }[];
      evidence_references?: {
        satisfied_controls: number;
        citing_evidence: number;
        citing_rate: number | null;
        basis: string;
      };
      note: string;
    }>;
    governance_work: WidgetResult<{
      horizon_days: number;
      upcoming?: {
        kind: "review" | "exception_expiry";
        due_at: string;
        overdue: boolean;
        ai_system_id: string | null;
        ai_system_name: string | null;
      }[];
      reviews: {
        open: number;
        overdue: number;
        due_within_horizon: number;
        open_without_due_date: number;
      };
      exceptions: {
        approved_expiring_within_horizon: number;
        approved_past_valid_until: number;
      };
    }>;
    assurance: WidgetResult<{
      by_system?: { ai_system_id: string; name: string | null; status: string }[];
      registered_systems: number;
      valid: number;
      coverage_pct: number | null;
      by_status: Record<string, number>;
      unassessed: number;
    }>;
    evidence: WidgetResult<{
      satisfied_controls: number;
      citing_evidence: number;
      citing_rate: number | null;
      basis: string;
    }>;
  };
}

export function getComplianceSummary() {
  return apiGet<ComplianceSummary>("/v1/dashboard/compliance/summary");
}
