"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { SectionHeader } from "@/components/section-header";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Table } from "@/components/ui/table";
import { decideGovernanceReview, listGovernanceReviews } from "@/lib/api";
import type { GovernanceReview } from "@/lib/types";

export default function RiskReviewsPage() {
  const [items, setItems] = useState<GovernanceReview[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listGovernanceReviews({ limit: 50 });
      const next = res.data.items ?? [];
      setItems(next);
      setSelectedId((prev) => prev ?? next[0]?.id ?? null);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load reviews");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const selected = useMemo(
    () => items.find((i) => i.id === selectedId) ?? null,
    [items, selectedId],
  );

  const rows = useMemo(
    () =>
      items.map((review) => [
        <button
          key={`${review.id}-type`}
          type="button"
          className="text-left text-sm font-medium text-accent-700 hover:underline"
          onClick={() => setSelectedId(review.id)}
        >
          {review.review_type}
        </button>,
        <StatusBadge key={`${review.id}-st`} status={review.status} />,
        review.decision || "—",
        review.requested_by || "—",
        review.created_at ? new Date(review.created_at).toLocaleString() : "—",
      ]),
    [items],
  );

  async function decide(decision: string) {
    if (!selectedId) return;
    setBusy(true);
    setError(null);
    try {
      await decideGovernanceReview(selectedId, {
        decision,
        decision_reason: `Console decision: ${decision}`,
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Decision failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6" data-testid="risk-reviews-page">
      <SectionHeader
        title="Reviews"
        subtitle="Governance review lifecycle — request through decide (RAI-WP37)."
      />
      {error ? <p className="text-sm text-red-600">{error}</p> : null}
      {loading ? <p className="text-sm text-muted-foreground">Loading…</p> : null}

      <Panel title="Reviews">
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="reviews-empty">
            No governance reviews yet.
          </p>
        ) : (
          <div data-testid="reviews-table">
            <Table
              columns={["Type", "Status", "Decision", "Requested by", "Created"]}
              rows={rows}
            />
          </div>
        )}
      </Panel>

      <Panel title="Selected review">
        {selected ? (
          <div className="space-y-3" data-testid="review-detail">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-base font-semibold text-ink-900">{selected.review_type}</h3>
              <StatusBadge status={selected.status} />
            </div>
            <p className="text-sm text-ink-600">
              Decision: {selected.decision || "Pending"} · Reason:{" "}
              {selected.decision_reason || "—"}
            </p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
                disabled={busy || selected.status === "COMPLETED"}
                onClick={() => void decide("APPROVE")}
              >
                Approve
              </button>
              <button
                type="button"
                className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
                disabled={busy || selected.status === "COMPLETED"}
                onClick={() => void decide("RETURN_FOR_REMEDIATION")}
              >
                Return for remediation
              </button>
            </div>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">Select a review.</p>
        )}
      </Panel>
    </div>
  );
}
