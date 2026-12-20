"use client";

import { useCallback, useMemo, useSyncExternalStore } from "react";
import { useAuth, useOrganization, usePermissions } from "@/lib/hooks/use-auth";
import { isOwnerScopedRoles } from "@/lib/dashboard/profiles";

/**
 * "View as role" preview (UX only).
 *
 * Lets a real ORGANIZATION_ADMIN see the navigation and role-guarded sections
 * exactly as another tenant role would. It never changes what the API allows:
 * requests are still authorized as the real user by the gateway.
 */

export const PREVIEW_ROLE_STORAGE_KEY = "rai.cp.previewRole";
const PREVIEW_EVENT = "rai:preview-role-change";

/** Mirrors `GovernanceRole` in src/rai_gateway/governance/domain.py. */
export const PREVIEWABLE_ROLES: { id: string; label: string }[] = [
  { id: "ORGANIZATION_ADMIN", label: "Organization Admin" },
  { id: "RAI_OFFICER", label: "RAI Officer" },
  { id: "RISK_COMPLIANCE_REVIEWER", label: "Risk & Compliance Reviewer" },
  { id: "BUSINESS_APPROVER", label: "Business Approver" },
  { id: "AUDITOR", label: "Auditor" },
  { id: "INCIDENT_MANAGER", label: "Incident Manager" },
  { id: "AI_SYSTEM_OWNER", label: "AI System Owner" },
  { id: "BUSINESS_OWNER", label: "Business Owner" },
  { id: "TECHNICAL_OWNER", label: "Technical Owner" },
  { id: "FINANCIAL_OFFICER", label: "Financial Officer" },
  { id: "INFORMATION_SECURITY_OFFICER", label: "Information Security Officer" },
  { id: "COMPLIANCE_OFFICER", label: "Compliance Officer" },
];

function subscribe(onChange: () => void): () => void {
  window.addEventListener(PREVIEW_EVENT, onChange);
  window.addEventListener("storage", onChange);
  return () => {
    window.removeEventListener(PREVIEW_EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
}

function getSnapshot(): string | null {
  return window.localStorage.getItem(PREVIEW_ROLE_STORAGE_KEY);
}

function getServerSnapshot(): string | null {
  return null;
}

/**
 * Real vs. effective roles. Components that filter UI by role should use
 * `effectiveRoles` / `effectiveIsPlatformAdmin`; the real values stay available
 * so the switcher itself never disappears while previewing.
 */
export function useRolePreview() {
  const { isPlatformAdmin } = useAuth();
  const { activeOrganization } = useOrganization();
  const { tenant } = usePermissions();
  const stored = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);

  const realRoles = useMemo(
    () => (tenant?.roles?.length ? tenant.roles : (activeOrganization?.roles ?? [])),
    [tenant?.roles, activeOrganization?.roles],
  );

  const canPreview = realRoles.includes("ORGANIZATION_ADMIN");
  const previewRole =
    canPreview && stored && PREVIEWABLE_ROLES.some((r) => r.id === stored) ? stored : null;
  const isPreviewing = previewRole !== null && previewRole !== "ORGANIZATION_ADMIN";

  const setPreviewRole = useCallback((role: string | null) => {
    if (role && role !== "ORGANIZATION_ADMIN") {
      window.localStorage.setItem(PREVIEW_ROLE_STORAGE_KEY, role);
    } else {
      window.localStorage.removeItem(PREVIEW_ROLE_STORAGE_KEY);
    }
    window.dispatchEvent(new Event(PREVIEW_EVENT));
  }, []);

  const effectiveRoles = isPreviewing ? [previewRole as string] : realRoles;
  const effectiveIsPlatformAdmin = isPreviewing ? false : isPlatformAdmin;
  // Mirrors the gateway rule (registry/ownership.py).
  const isOwnerScoped = isOwnerScopedRoles(effectiveRoles, effectiveIsPlatformAdmin);

  return {
    canPreview,
    previewRole,
    isPreviewing,
    setPreviewRole,
    realRoles,
    effectiveRoles,
    // A platform admin would otherwise see everything, which defeats the preview.
    effectiveIsPlatformAdmin,
    isOwnerScoped,
  };
}
