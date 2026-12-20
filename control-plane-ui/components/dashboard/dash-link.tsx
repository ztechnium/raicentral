"use client";

import Link from "next/link";
import type { ComponentProps } from "react";
import { canOpenDestination } from "@/lib/dashboard/destinations";
import { usePermissions } from "@/lib/hooks/use-auth";

/**
 * Link that degrades to inert text when the caller's permissions do not open
 * the destination, instead of leading to a 403 page.
 */
export function DashLink({ href, children, className, ...rest }: ComponentProps<typeof Link>) {
  const { tenant, platform, error } = usePermissions();
  // An empty list with an error is "unknown", not "none".
  const permissions = tenant && !error ? tenant.permissions : null;
  const target = typeof href === "string" ? href : (href.pathname ?? "");
  if (!canOpenDestination(target, permissions, platform?.isPlatformAdmin)) {
    return (
      <span
        aria-disabled="true"
        title="Not available for your role"
        className="cursor-not-allowed text-ink-400"
      >
        {children}
      </span>
    );
  }
  return (
    <Link href={href} className={className} {...rest}>
      {children}
    </Link>
  );
}
