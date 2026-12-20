export const CHART = {
  accent: "var(--accent-600)",
  accentSoft: "var(--accent-500)",
  warn: "var(--warn-600)",
  danger: "var(--danger-600)",
  ink: "var(--ink-400)",
  grid: "var(--base-300)",
  tick: "var(--ink-500)",
  critical: "var(--danger-600)",
  high: "var(--warn-600)",
  medium: "var(--accent-500)",
  low: "var(--ink-400)",
  navy: "var(--chart-navy)",
  navySoft: "var(--chart-navy-soft)",
  teal: "var(--chart-teal)",
  tealSoft: "var(--chart-teal-soft)",
} as const;

/** Navy/teal categorical sequence; red/amber/green are reserved for status. */
export const SERIES_COLORS = [
  "var(--chart-teal)",
  "var(--chart-navy)",
  "var(--chart-teal-soft)",
  "var(--chart-navy-soft)",
  "var(--ink-400)",
] as const;

export const chartTooltipStyle = {
  background: "var(--base-50)",
  border: "1px solid var(--base-200)",
  borderRadius: 8,
  color: "var(--ink-900)",
  fontSize: 12,
};
