import { cn } from "@/lib/utils";

export type DataQuality = "measured" | "estimated" | "partial" | "unavailable";

const COPY: Record<DataQuality, { label: string; help: string; cls: string }> = {
  measured: {
    label: "Measured",
    help: "Recorded from observed usage or records.",
    cls: "border-accent-200 bg-accent-50 text-accent-700",
  },
  estimated: {
    label: "Estimated",
    help: "A pre-execution or projected estimate, not confirmed.",
    cls: "border-base-300 bg-base-100 text-ink-700",
  },
  partial: {
    label: "Partial",
    help: "Some sources or records are missing; the figure is a floor.",
    cls: "border-warn-100 bg-warn-50 text-warn-700",
  },
  unavailable: {
    label: "Unavailable",
    help: "The data cannot be defended, so no value is shown.",
    cls: "border-base-300 bg-base-100 text-ink-500",
  },
};

/** Says whether a figure is measured, estimated, partial or unavailable. Never colour-only. */
export function DataQualityIndicator({
  quality,
  detail,
  className,
}: {
  quality: DataQuality;
  detail?: string;
  className?: string;
}) {
  const c = COPY[quality];
  return (
    <span
      title={detail ? `${c.help} ${detail}` : c.help}
      data-quality={quality}
      className={cn(
        "inline-flex items-center rounded border px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide",
        c.cls,
        className,
      )}
    >
      {c.label}
    </span>
  );
}
