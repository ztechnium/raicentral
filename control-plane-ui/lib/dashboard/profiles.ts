/**
 * Role-based home dashboard profiles (UX routing only — the API stays
 * authoritative for every request).
 *
 * Profiles are derived from the caller's real tenant roles, never from a stored
 * claim. Unknown roles map to no profile (fail closed). Selecting a profile is a
 * view choice and never changes what the API allows.
 */

export type DashboardProfileId =
  | "organization_admin"
  | "rai_officer"
  | "compliance"
  | "information_security"
  | "financial"
  | "business_owner"
  | "ai_system_owner";

/** Default precedence when several profiles are valid and no preference is saved. */
export const PROFILE_PRECEDENCE: readonly DashboardProfileId[] = [
  "organization_admin",
  "rai_officer",
  "compliance",
  "information_security",
  "financial",
  "business_owner",
  "ai_system_owner",
];

const ROLE_TO_PROFILE: Record<string, DashboardProfileId> = {
  ORGANIZATION_ADMIN: "organization_admin",
  RAI_OFFICER: "rai_officer",
  COMPLIANCE_OFFICER: "compliance",
  INFORMATION_SECURITY_OFFICER: "information_security",
  FINANCIAL_OFFICER: "financial",
  BUSINESS_OWNER: "business_owner",
  AI_SYSTEM_OWNER: "ai_system_owner",
};

export const PROFILE_LABELS: Record<DashboardProfileId, string> = {
  organization_admin: "Organization Admin",
  rai_officer: "RAI Officer",
  compliance: "Compliance Officer",
  information_security: "Information Security Officer",
  financial: "Financial Officer",
  business_owner: "Business Owner",
  ai_system_owner: "AI System Owner",
};

/**
 * Roles that restrict a caller to the systems they are accountable for.
 * Mirrors `registry/ownership.py`.
 */
const SCOPED_ROLES = new Set(["AI_SYSTEM_OWNER", "BUSINESS_OWNER"]);
/** Roles that never widen an owner scope. Mirrors `_NON_WIDENING_ROLES`. */
const NON_WIDENING_ROLES = new Set([
  "FINANCIAL_OFFICER",
  "INFORMATION_SECURITY_OFFICER",
  "COMPLIANCE_OFFICER",
]);

export function isOwnerScopedRoles(roles: readonly string[], isPlatformAdmin = false): boolean {
  if (isPlatformAdmin) return false;
  const effective = roles.filter((role) => !NON_WIDENING_ROLES.has(role));
  return effective.length > 0 && effective.every((role) => SCOPED_ROLES.has(role));
}

/** Authorized profiles for these roles, in precedence order. Empty = use the fallback. */
export function availableProfiles(roles: readonly string[]): DashboardProfileId[] {
  const valid = new Set<DashboardProfileId>();
  for (const role of roles) {
    const profile = ROLE_TO_PROFILE[role];
    if (profile) valid.add(profile);
  }
  return PROFILE_PRECEDENCE.filter((profile) => valid.has(profile));
}

/**
 * Pick the profile to render. A saved preference is honoured only while it is
 * still authorized; otherwise the precedence default applies. `null` means no
 * dedicated profile — render the permission-filtered fallback.
 */
export function resolveProfile(
  roles: readonly string[],
  preferred?: string | null,
): DashboardProfileId | null {
  const available = availableProfiles(roles);
  if (available.length === 0) return null;
  if (preferred && (available as string[]).includes(preferred)) {
    return preferred as DashboardProfileId;
  }
  return available[0];
}

/** Preference key per user and organization, never a single global role key. */
export function profilePreferenceKey(userId: string, organizationId: string): string {
  return `rai.cp.dashboardProfile.${userId}.${organizationId}`;
}
