"use client";

import { DashLink as Link } from "@/components/dashboard/dash-link";
import { Panel } from "@/components/registry/panel";
import { Badge } from "@/components/ui/badge";
import { buildQueue, type AttentionItem } from "@/lib/dashboard/attention";

/**
 * Prioritized queue. "My work" is explicitly actionable by the viewer; the rest
 * is visible in scope but not assigned. A failed source marks the queue partial
 * and is never read as "nothing needs attention".
 */
export function AttentionQueue({
  items,
  failedSources = [],
  viewAllHref,
}: {
  items: readonly AttentionItem[];
  failedSources?: readonly string[];
  viewAllHref?: string;
}) {
  const queue = buildQueue(items);
  return (
    <Panel
      title="Needs attention"
      description={
        queue.mine > 0 ? `${queue.mine} of ${queue.total} are yours to act on.` : undefined
      }
      actions={
        viewAllHref ? (
          <Link href={viewAllHref} className="text-sm font-semibold text-accent-700">
            View all
          </Link>
        ) : undefined
      }
    >
      {failedSources.length > 0 ? (
        <p role="alert" className="mb-2 text-xs text-warn-700">
          Partial queue: could not load {failedSources.join(", ")}.
        </p>
      ) : null}
      {queue.total === 0 ? (
        <p className="text-sm text-ink-500">
          {failedSources.length > 0
            ? "No items from the sources that loaded."
            : "Nothing needs attention right now."}
        </p>
      ) : (
        <>
          <ul className="space-y-2 text-sm">
            {queue.preview.map((item) => (
              <li key={item.sourceKey} className="flex items-center justify-between gap-3">
                <Link
                  href={item.href}
                  className="min-w-0 truncate font-medium text-ink-900 hover:text-accent-700"
                >
                  {item.title}
                </Link>
                <span className="flex shrink-0 items-center gap-2 text-xs text-ink-500">
                  {item.kind === "my_work" ? <Badge variant="neutral">Yours</Badge> : null}
                  {item.systemName ?? null}
                  <Badge
                    variant={
                      item.severity === "CRITICAL"
                        ? "danger"
                        : item.severity === "HIGH" || item.severity === "MEDIUM"
                          ? "warn"
                          : "neutral"
                    }
                  >
                    {item.severity}
                  </Badge>
                </span>
              </li>
            ))}
          </ul>
          {queue.total > queue.preview.length ? (
            <p className="mt-2 text-xs text-ink-500">
              Showing {queue.preview.length} of {queue.total}.
            </p>
          ) : null}
        </>
      )}
    </Panel>
  );
}
