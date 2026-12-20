import type { LucideIcon } from "lucide-react";
import { ArrowDownRight, ArrowUpRight } from "lucide-react";
import { DashLink } from "@/components/dashboard/dash-link";
import { DataQualityIndicator, type DataQuality } from "./data-quality-indicator";
import { cn } from "@/lib/utils";

export interface MetricTrend {
  /** Signed percentage change versus the previous period; null hides the trend. */
  pct: number | null;
  /** Whether an increase is good, bad, or neither (neutral never uses status colours). */
  goodWhen?: "up" | "down" | "neutral";
}

const TONE = {
  neutral: "text-ink-900",
  warn: "text-warn-700",
  danger: "text-danger-700",
} as const;

const BAR = {
  neutral: "bg-accent-600",
  warn: "bg-warn-600",
  danger: "bg-danger-600",
} as const;

/** Large KPI with a supporting metric, optional icon, trend and progress. */
export function MetricCard({
  title,
  value,
  support,
  icon: Icon,
  trend,
  progress,
  tone = "neutral",
  quality,
  href,
  className,
}: {
  title: string;
  value: string;
  support?: string;
  icon?: LucideIcon;
  trend?: MetricTrend;
  /** 0-100. Rendered as a thin bar; omit when the figure is not a proportion. */
  progress?: number | null;
  tone?: keyof typeof TONE;
  quality?: DataQuality;
  href?: string;
  className?: string;
}) {
  const showTrend = trend && trend.pct !== null && Number.isFinite(trend.pct);
  const up = (trend?.pct ?? 0) >= 0;
  const good =
    trend?.goodWhen === "neutral" || !trend?.goodWhen ? null : trend.goodWhen === "up" ? up : !up;
  const trendCls =
    good === null ? "text-ink-500" : good ? "text-accent-700" : "text-danger-700";
  const body = (
    <div
      className={cn(
        "flex h-full min-h-[104px] flex-col justify-between rounded-lg border border-base-200 bg-base-50 px-4 py-3",
        href && "transition-colors hover:border-accent-500",
        className,
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-500">{title}</p>
        {Icon ? <Icon aria-hidden className="h-4 w-4 shrink-0 text-ink-400" /> : null}
      </div>
      <p className={cn("mt-1 font-mono text-2xl font-semibold leading-tight", TONE[tone])}>
        {value}
      </p>
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-ink-500">
        {support ? <span>{support}</span> : null}
        {showTrend ? (
          <span className={cn("inline-flex items-center font-semibold", trendCls)}>
            {up ? (
              <ArrowUpRight aria-hidden className="h-3 w-3" />
            ) : (
              <ArrowDownRight aria-hidden className="h-3 w-3" />
            )}
            {Math.abs(trend!.pct!).toFixed(1)}% vs previous
          </span>
        ) : null}
        {quality ? <DataQualityIndicator quality={quality} /> : null}
      </div>
      {progress !== undefined && progress !== null ? (
        <div
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(Math.min(100, Math.max(0, progress)))}
          aria-label={`${title} progress`}
          className="mt-2 h-1 w-full overflow-hidden rounded bg-base-200"
        >
          <div
            className={cn("h-full rounded", BAR[tone])}
            style={{ width: `${Math.min(100, Math.max(0, progress))}%` }}
          />
        </div>
      ) : null}
    </div>
  );
  return href ? (
    <DashLink
      href={href}
      className="block h-full focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-600"
    >
      {body}
    </DashLink>
  ) : (
    body
  );
}
