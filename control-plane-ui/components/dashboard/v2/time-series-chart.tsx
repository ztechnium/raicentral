"use client";

import { useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { CHART, SERIES_COLORS, chartTooltipStyle } from "@/components/reporting/chart-colors";
import { DashboardEmptyState } from "./empty-state";
import { cn } from "@/lib/utils";

export interface SeriesDef {
  key: string;
  label: string;
  color?: string;
}

export interface TimeSeriesMetric {
  id: string;
  label: string;
  series: SeriesDef[];
  format: (value: number) => string;
  /** When set the metric is shown disabled with this reason instead of being hidden. */
  disabledReason?: string;
}

export interface TimeSeriesPoint {
  /** ISO timestamp or date of the bucket start. */
  date: string;
  /** null = unknown for that bucket (a gap), never zero. */
  values: Record<string, number | null | undefined>;
}

export type Granularity = "day" | "week";

/** Monday (UTC) of the week containing `iso`, as YYYY-MM-DD. */
export function weekStart(iso: string): string {
  const d = new Date(iso);
  const day = (d.getUTCDay() + 6) % 7;
  d.setUTCDate(d.getUTCDate() - day);
  return d.toISOString().slice(0, 10);
}

/**
 * Sum daily buckets into weeks. A week with no known value for a series stays unknown (null);
 * unknown days never contribute a zero. Only valid for additive measures (cost, tokens, counts).
 */
export function aggregateWeekly(points: TimeSeriesPoint[]): TimeSeriesPoint[] {
  const weeks = new Map<string, Record<string, number | null>>();
  for (const p of points) {
    const key = weekStart(p.date);
    const acc = weeks.get(key) ?? {};
    for (const [k, v] of Object.entries(p.values)) {
      if (typeof v === "number") acc[k] = (acc[k] ?? 0) + v;
      else if (!(k in acc)) acc[k] = null;
    }
    weeks.set(key, acc);
  }
  return [...weeks.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, values]) => ({ date, values }));
}

function label(date: string, g: Granularity) {
  const d = new Date(date);
  const text = d.toLocaleDateString("en-GB", { month: "short", day: "numeric", timeZone: "UTC" });
  return g === "week" ? `Wk ${text}` : text;
}

/** Stacked daily/weekly bars with a metric switcher. No axes are drawn without data. */
export function TimeSeriesChart({
  title,
  points,
  metrics,
  initialMetric,
  height = 240,
  emptyTitle = "No activity in this period",
  emptyReason,
  className,
}: {
  title: string;
  points: TimeSeriesPoint[];
  metrics: TimeSeriesMetric[];
  initialMetric?: string;
  height?: number;
  emptyTitle?: string;
  emptyReason?: string;
  className?: string;
}) {
  const firstEnabled = metrics.find((m) => !m.disabledReason)?.id ?? metrics[0]?.id;
  const [metricId, setMetricId] = useState(initialMetric ?? firstEnabled);
  const [granularity, setGranularity] = useState<Granularity>("day");
  const metric = metrics.find((m) => m.id === metricId) ?? metrics[0];

  const data = useMemo(() => {
    const source = granularity === "week" ? aggregateWeekly(points) : points;
    return source.map((p) => ({
      name: label(p.date, granularity),
      ...Object.fromEntries(
        (metric?.series ?? []).map((s) => [
          s.key,
          typeof p.values[s.key] === "number" ? p.values[s.key] : undefined,
        ]),
      ),
    }));
  }, [points, granularity, metric]);

  const hasValues =
    !!metric &&
    data.some((row) =>
      metric.series.some((s) => typeof (row as Record<string, unknown>)[s.key] === "number"),
    );

  return (
    <section
      aria-label={title}
      className={cn("rounded-lg border border-base-200 bg-base-50 p-3", className)}
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink-900">{title}</h2>
        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label="Metric"
            className="flex overflow-hidden rounded-md border border-base-200"
          >
            {metrics.map((m) => (
              <button
                key={m.id}
                type="button"
                disabled={!!m.disabledReason}
                title={m.disabledReason}
                aria-pressed={m.id === metric?.id}
                onClick={() => setMetricId(m.id)}
                className={cn(
                  "px-2.5 py-1 text-xs font-medium disabled:cursor-not-allowed disabled:text-ink-300",
                  m.id === metric?.id
                    ? "bg-accent-600 text-white"
                    : "bg-base-50 text-ink-600 hover:bg-base-100",
                )}
              >
                {m.label}
              </button>
            ))}
          </div>
          <div
            role="group"
            aria-label="Aggregation"
            className="flex overflow-hidden rounded-md border border-base-200"
          >
            {(["day", "week"] as const).map((g) => (
              <button
                key={g}
                type="button"
                aria-pressed={granularity === g}
                onClick={() => setGranularity(g)}
                className={cn(
                  "px-2.5 py-1 text-xs font-medium",
                  granularity === g
                    ? "bg-accent-600 text-white"
                    : "bg-base-50 text-ink-600 hover:bg-base-100",
                )}
              >
                {g === "day" ? "Daily" : "Weekly"}
              </button>
            ))}
          </div>
        </div>
      </div>
      {!hasValues || !metric ? (
        <DashboardEmptyState title={emptyTitle} reason={emptyReason} />
      ) : (
        <div style={{ height }} className="w-full min-w-0">
          <ResponsiveContainer width="100%" height="100%" minWidth={0}>
            <BarChart data={data} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid stroke={CHART.grid} strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="name" tick={{ fill: CHART.tick, fontSize: 11 }} tickLine={false} />
              <YAxis
                tick={{ fill: CHART.tick, fontSize: 11 }}
                tickLine={false}
                axisLine={false}
                width={48}
                allowDecimals={false}
                tickFormatter={(v: number) => metric.format(v)}
              />
              <Tooltip
                contentStyle={chartTooltipStyle}
                formatter={(v: number, name: string) => [metric.format(v), name]}
                cursor={{ fill: "var(--base-100)" }}
              />
              {metric.series.length > 1 ? (
                <Legend iconType="square" wrapperStyle={{ fontSize: 11 }} />
              ) : null}
              {metric.series.map((s, i) => (
                <Bar
                  key={s.key}
                  dataKey={s.key}
                  name={s.label}
                  stackId="a"
                  fill={s.color ?? SERIES_COLORS[i % SERIES_COLORS.length]}
                  radius={i === metric.series.length - 1 ? [3, 3, 0, 0] : 0}
                  isAnimationActive={false}
                />
              ))}
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
    </section>
  );
}
