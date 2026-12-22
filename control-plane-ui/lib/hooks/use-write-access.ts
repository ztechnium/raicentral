import { useContext } from "react";
import { PermissionContext } from "@/lib/auth-context";

/**
 * UX-only hint for showing write actions. The backend re-authorizes every call.
 * When permissions are unknown (no provider, load error, empty list) this returns
 * true so the server - not the browser - produces the denial.
 */
export function useWriteAccess(): boolean {
  const ctx = useContext(PermissionContext);
  if (!ctx || ctx.error || ctx.isLoading || !ctx.tenant) return true;
  const perms = (ctx.tenant as { permissions?: string[] }).permissions ?? [];
  if (perms.length === 0) return true;
  return perms.some((p) => p === "registry:write" || p === "registry:manage");
}
