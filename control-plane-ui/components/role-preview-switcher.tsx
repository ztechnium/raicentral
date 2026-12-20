"use client";

import { Eye } from "lucide-react";
import { PREVIEWABLE_ROLES, useRolePreview } from "@/lib/hooks/use-role-preview";

/**
 * Org-admin-only "View as" control. UX preview only: API calls still run with
 * the admin's real permissions.
 */
export function RolePreviewSwitcher() {
  const { canPreview, previewRole, isPreviewing, setPreviewRole } = useRolePreview();

  if (!canPreview) return null;

  return (
    <label
      className="flex items-center gap-1.5 text-xs text-ink-500"
      title="Preview the navigation as another role. Does not change API permissions."
    >
      <Eye className={isPreviewing ? "size-4 text-accent-500" : "size-4"} aria-hidden />
      <span className="sr-only sm:not-sr-only">View as</span>
      <select
        value={previewRole ?? "ORGANIZATION_ADMIN"}
        onChange={(e) => setPreviewRole(e.target.value)}
        aria-label="View as role"
        className="rounded-md border border-base-200 bg-base-50 px-2 py-1 text-xs text-ink-700"
      >
        {PREVIEWABLE_ROLES.map((role) => (
          <option key={role.id} value={role.id}>
            {role.label}
          </option>
        ))}
      </select>
    </label>
  );
}
