"use client";

import { Suspense, useEffect, useState } from "react";
import { AssignedSystemsDashboard } from "@/components/dashboard/profiles/assigned-systems-dashboard";
import { ComplianceDashboard } from "@/components/dashboard/profiles/compliance-dashboard";
import { FinancialDashboard } from "@/components/dashboard/profiles/financial-dashboard";
import { InformationSecurityDashboard } from "@/components/dashboard/profiles/information-security-dashboard";
import { OrganizationAdminDashboard } from "@/components/dashboard/profiles/organization-admin-dashboard";
import { PermissionFallbackDashboard } from "@/components/dashboard/profiles/permission-fallback-dashboard";
import { RaiOfficerDashboard } from "@/components/dashboard/profiles/rai-officer-dashboard";
import {
  PROFILE_LABELS,
  availableProfiles,
  profilePreferenceKey,
  resolveProfile,
  type DashboardProfileId,
} from "@/lib/dashboard/profiles";
import { useAuth, useOrganization, usePermissions } from "@/lib/hooks/use-auth";
import { useRolePreview } from "@/lib/hooks/use-role-preview";

const LEGACY_PROFILES: DashboardProfileId[] = ["organization_admin", "rai_officer"];
const PERSONAL_PROFILES: DashboardProfileId[] = ["business_owner", "ai_system_owner"];

function ProfileView({ profile }: { profile: DashboardProfileId }) {
  switch (profile) {
    case "organization_admin":
      return <OrganizationAdminDashboard />;
    case "rai_officer":
      return <RaiOfficerDashboard />;
    case "compliance":
      return <ComplianceDashboard />;
    case "information_security":
      return <InformationSecurityDashboard />;
    case "financial":
      return <FinancialDashboard />;
    case "business_owner":
      return <AssignedSystemsDashboard kind="business" />;
    case "ai_system_owner":
      return <AssignedSystemsDashboard kind="owner" />;
  }
}

function DashboardRouter() {
  const { user, isLoading: authLoading } = useAuth();
  const { activeOrganization } = useOrganization();
  const { isLoading: permissionsLoading, features } = usePermissions();
  // Rollback switch: false restores the pre-role-dashboards behaviour (admin overview for
  // administrators and RAI officers, a permission-based welcome for everyone else).
  const profilesEnabled = features?.role_dashboards !== false;
  const { effectiveRoles, effectiveIsPlatformAdmin, isPreviewing } = useRolePreview();
  const [preferred, setPreferred] = useState<string | null>(null);

  const userId = user?.id ?? null;
  const orgId = activeOrganization?.id ?? null;
  const prefKey = userId && orgId ? profilePreferenceKey(userId, orgId) : null;

  // The preference is per user and organization and is revalidated on every render below.
  useEffect(() => {
    setPreferred(prefKey ? window.localStorage.getItem(prefKey) : null);
  }, [prefKey]);

  // No requests while identity or permissions are unresolved.
  if (authLoading || permissionsLoading || !userId || !orgId) {
    return <p className="text-sm text-ink-500">Loading overview…</p>;
  }

  const roles = effectiveRoles;
  const options = availableProfiles(roles).filter(
    (id) => profilesEnabled || LEGACY_PROFILES.includes(id),
  );
  // A platform operator without tenant roles keeps the organization overview.
  const resolved: DashboardProfileId | null =
    resolveProfile(roles, preferred) ??
    (effectiveIsPlatformAdmin && roles.length === 0 ? "organization_admin" : null);
  const profile =
    resolved && (profilesEnabled || LEGACY_PROFILES.includes(resolved)) ? resolved : null;

  const choose = (next: string) => {
    if (prefKey) window.localStorage.setItem(prefKey, next);
    setPreferred(next);
  };

  return (
    <div className="space-y-4">
      {isPreviewing ? (
        <p
          role="note"
          className="rounded-md border border-warn-200 bg-warn-50 p-3 text-xs text-ink-700"
          data-testid="preview-banner"
        >
          Preview — administrator permissions remain active. Data is loaded with your own
          permissions and does not represent another member&apos;s assignments.
        </p>
      ) : null}
      {options.length > 1 ? (
        <label className="flex items-center gap-2 text-xs text-ink-500">
          <span>Overview</span>
          <select
            aria-label="Dashboard profile"
            value={profile ?? options[0]}
            onChange={(e) => choose(e.target.value)}
            className="rounded-md border border-base-200 bg-base-50 px-2 py-1 text-xs text-ink-700"
          >
            {options.map((id) => (
              <option key={id} value={id}>
                {PROFILE_LABELS[id]}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {profile === null ? (
        <PermissionFallbackDashboard />
      ) : isPreviewing && PERSONAL_PROFILES.includes(profile) ? (
        // Assigned-systems data cannot represent a persona an admin is previewing.
        <p
          role="note"
          className="rounded-md border border-base-200 bg-base-50 p-4 text-sm text-ink-600"
        >
          The {PROFILE_LABELS[profile]} overview shows only systems assigned to the signed-in
          member, so it is not rendered in preview.
        </p>
      ) : (
        // Key by user, organization and profile so no state or response crosses contexts.
        <ProfileView key={`${userId}|${orgId}|${profile}`} profile={profile} />
      )}
    </div>
  );
}

export default function DashboardPage() {
  return (
    <Suspense fallback={<p className="text-sm text-ink-500">Loading overview…</p>}>
      <DashboardRouter />
    </Suspense>
  );
}
