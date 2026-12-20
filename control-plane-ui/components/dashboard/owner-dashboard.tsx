"use client";

import { AssignedSystemsDashboard } from "@/components/dashboard/profiles/assigned-systems-dashboard";

/** AI system owner home. Kept as an export for existing imports; see the shared profile. */
export function OwnerDashboard() {
  return <AssignedSystemsDashboard kind="owner" />;
}
