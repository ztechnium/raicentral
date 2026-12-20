"use client";

import { useAuth, useOrganization } from "@/lib/hooks/use-auth";

/**
 * Cache identity for widget requests: user + organization + profile. Changing any of
 * them changes the key, so a previous context's data (or a late response) is never shown.
 */
export function useDashboardKey(profile: string): string {
  const { user } = useAuth();
  const { activeOrganization } = useOrganization();
  return `${user?.id ?? "anon"}|${activeOrganization?.id ?? "none"}|${profile}`;
}
