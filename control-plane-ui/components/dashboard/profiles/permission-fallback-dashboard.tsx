"use client";

import Link from "next/link";
import { Panel } from "@/components/registry/panel";
import { DashboardShell } from "@/components/dashboard/dashboard-shell";
import { usePermissions } from "@/lib/hooks/use-auth";

const DESTINATIONS: { permission: string; label: string; href: string }[] = [
  { permission: "reports:read", label: "Reports", href: "/reports" },
  { permission: "portfolio:read", label: "Portfolio", href: "/portfolio" },
  { permission: "registry:read", label: "AI systems", href: "/governance/registry" },
  { permission: "approvals:read", label: "Approvals", href: "/governance/approvals" },
  { permission: "incident:read", label: "Incidents", href: "/risk/incidents" },
  { permission: "risk:read", label: "Risk findings", href: "/risk/findings" },
  { permission: "finops:read", label: "FinOps", href: "/finops" },
  { permission: "governance_review:read", label: "Governance reviews", href: "/risk/reviews" },
];

/**
 * For roles without a dedicated home. Makes no data requests: it only lists the
 * destinations the caller's permissions open, and never falls back to admin data.
 */
export function PermissionFallbackDashboard() {
  const { tenant } = usePermissions();
  const granted = new Set(tenant?.permissions ?? []);
  const available = DESTINATIONS.filter((d) => granted.has(d.permission));
  return (
    <DashboardShell
      title="Welcome"
      subtitle="Your role does not have a dedicated overview. Open what you have access to."
      scope="Navigation limited to your permissions"
    >
      <Panel title="Available to you">
        {available.length === 0 ? (
          <p className="text-sm text-ink-500">
            No workspace destinations are available for your current role.
          </p>
        ) : (
          <ul className="grid gap-2 text-sm sm:grid-cols-2">
            {available.map((d) => (
              <li key={d.href}>
                <Link href={d.href} className="font-semibold text-accent-700">
                  {d.label}
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </DashboardShell>
  );
}
