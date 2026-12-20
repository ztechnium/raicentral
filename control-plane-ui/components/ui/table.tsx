import { cn } from "@/lib/utils";

export function Table({
  columns,
  rows,
  onRowClick,
  rowTestIds,
  label = "Data table",
  compact = false,
}: {
  columns: string[];
  rows: Array<Array<React.ReactNode>>;
  /** When provided, clicking a row (outside nested controls) invokes this handler. */
  onRowClick?: (index: number) => void;
  rowTestIds?: Array<string | null | undefined>;
  /** Accessible name of the scrollable region. */
  label?: string;
  /** Fit the container instead of enforcing the wide-table minimum (few columns, narrow panels). */
  compact?: boolean;
}) {
  return (
    // Focusable so keyboard users can scroll a wide table (WCAG 2.1.1).
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <div className="rai-table-shell" role="region" aria-label={label} tabIndex={0}>
      <table className={cn("w-full text-left text-sm", !compact && "min-w-[720px]")}>
        <thead className="border-b border-base-200 bg-surface-muted text-ink-500">
          <tr>
            {columns.map((column, index) => (
              <th
                key={column || `col-${index}`}
                className="sticky top-0 z-[1] bg-surface-muted px-3 py-2.5 text-left text-[10px] font-semibold uppercase tracking-[0.08em]"
              >
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-base-200">
          {rows.map((row, index) => {
            const testId = rowTestIds?.[index] ?? undefined;
            return (
              <tr
                key={index}
                data-testid={testId}
                className={cn(
                  "h-12 bg-surface transition-colors",
                  onRowClick && "cursor-pointer hover:bg-surface-hover",
                )}
                onClick={
                  onRowClick
                    ? (event) => {
                        const target = event.target as HTMLElement;
                        if (target.closest("a,button,input,select,textarea,label")) {
                          return;
                        }
                        onRowClick(index);
                      }
                    : undefined
                }
              >
                {row.map((cell, cellIndex) => (
                  <td key={cellIndex} className="px-3 py-2.5 text-xs font-normal text-ink-700">
                    {cell}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
