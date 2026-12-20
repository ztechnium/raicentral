import type { ReactNode } from "react";
import { DashLink } from "@/components/dashboard/dash-link";
import { cn } from "@/lib/utils";

/**
 * Explains why there is nothing to show and, when the caller may act, where to do it.
 * The action is a permission-aware link, so it disappears into inert text when not allowed.
 */
export function DashboardEmptyState({
  title,
  reason,
  action,
  icon,
  className,
}: {
  title: string;
  reason?: string;
  action?: { label: string; href: string };
  icon?: ReactNode;
  className?: string;
}) {
  return (
    <div
      role="status"
      className={cn(
        "flex min-h-[96px] flex-col items-center justify-center gap-1 px-3 py-4 text-center",
        className,
      )}
    >
      {icon ? <div className="text-ink-400">{icon}</div> : null}
      <p className="text-sm font-medium text-ink-700">{title}</p>
      {reason ? <p className="max-w-sm text-xs text-ink-500">{reason}</p> : null}
      {action ? (
        <DashLink href={action.href} className="mt-1 text-xs font-semibold text-accent-700">
          {action.label}
        </DashLink>
      ) : null}
    </div>
  );
}
