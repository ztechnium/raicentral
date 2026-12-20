/**
 * Which permission a dashboard destination needs.
 *
 * UX only: the backend remains authoritative. The map mirrors the permission
 * the destination page's own API calls require (see profile_guard ROUTE_RULES and
 * the route dependencies), so a role is never offered a link that ends in a 403.
 * Unmapped destinations stay enabled and the server decides.
 */
const DESTINATION_PERMISSIONS: ReadonlyArray<readonly [string, readonly string[]]> = [
  ["/finops", ["finops:read"]],
  ["/portfolio", ["portfolio:read"]],
  ["/reports", ["reports:read"]],
  ["/governance/registry", ["registry:read"]],
  ["/governance/runtime-identities", ["registry:read"]],
  ["/governance/approvals", ["approvals:read"]],
  ["/runtime/trajectories", ["finops:read"]],
  ["/risk/incidents", ["incident:read"]],
  ["/risk/findings", ["risk:read"]],
  ["/risk/reviews", ["governance_review:read"]],
  ["/risk/exceptions", ["exception:read"]],
  ["/risk/compliance", ["control:read"]],
  ["/risk/evidence-packages", ["evidence_package:read"]],
];

/** Longest matching prefix wins. */
export function requiredPermissions(href: string): readonly string[] | null {
  const path = href.split(/[?#]/)[0] ?? href;
  let best: readonly [string, readonly string[]] | null = null;
  for (const entry of DESTINATION_PERMISSIONS) {
    const [prefix] = entry;
    if (path === prefix || path.startsWith(`${prefix}/`)) {
      if (!best || prefix.length > best[0].length) best = entry;
    }
  }
  return best ? best[1] : null;
}

/**
 * `permissions` null means "unknown" (still loading or the context failed): do
 * not hide anything then, the server will still refuse what it must.
 */
export function canOpenDestination(
  href: string,
  permissions: readonly string[] | null,
  isPlatformAdmin = false,
): boolean {
  if (isPlatformAdmin || permissions === null) return true;
  if (permissions.includes("*")) return true;
  const needed = requiredPermissions(href);
  if (!needed) return true;
  return needed.some((p) => permissions.includes(p));
}
