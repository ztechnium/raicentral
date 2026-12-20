import { describe, expect, it } from "vitest";
import {
  availableProfiles,
  isOwnerScopedRoles,
  profilePreferenceKey,
  resolveProfile,
} from "@/lib/dashboard/profiles";

describe("dashboard profiles", () => {
  it("maps each of the seven roles to a distinct profile", () => {
    const roles = [
      "ORGANIZATION_ADMIN",
      "RAI_OFFICER",
      "COMPLIANCE_OFFICER",
      "INFORMATION_SECURITY_OFFICER",
      "FINANCIAL_OFFICER",
      "BUSINESS_OWNER",
      "AI_SYSTEM_OWNER",
    ];
    const profiles = roles.map((role) => resolveProfile([role]));
    expect(new Set(profiles).size).toBe(7);
    expect(profiles).not.toContain(null);
  });

  it("fails closed for unmapped or unknown roles", () => {
    expect(resolveProfile(["AUDITOR"])).toBeNull();
    expect(resolveProfile(["SOMETHING_NEW"])).toBeNull();
    expect(resolveProfile([])).toBeNull();
  });

  it("uses precedence when several profiles are valid", () => {
    expect(availableProfiles(["AI_SYSTEM_OWNER", "FINANCIAL_OFFICER", "RAI_OFFICER"])).toEqual([
      "rai_officer",
      "financial",
      "ai_system_owner",
    ]);
  });

  it("honours a preference only while it is still authorized", () => {
    expect(resolveProfile(["RAI_OFFICER", "FINANCIAL_OFFICER"], "financial")).toBe("financial");
    expect(resolveProfile(["RAI_OFFICER"], "financial")).toBe("rai_officer");
    expect(resolveProfile(["RAI_OFFICER"], "organization_admin")).toBe("rai_officer");
  });

  it("scopes preference per user and organization", () => {
    expect(profilePreferenceKey("u1", "o1")).not.toBe(profilePreferenceKey("u1", "o2"));
    expect(profilePreferenceKey("u1", "o1")).not.toBe(profilePreferenceKey("u2", "o1"));
  });

  it("mirrors the server owner-scope rule", () => {
    expect(isOwnerScopedRoles(["AI_SYSTEM_OWNER"])).toBe(true);
    expect(isOwnerScopedRoles(["BUSINESS_OWNER"])).toBe(true);
    expect(isOwnerScopedRoles(["BUSINESS_OWNER", "AI_SYSTEM_OWNER"])).toBe(true);
    expect(isOwnerScopedRoles(["BUSINESS_OWNER", "FINANCIAL_OFFICER"])).toBe(true);
    expect(isOwnerScopedRoles(["BUSINESS_OWNER", "AUDITOR"])).toBe(false);
    expect(isOwnerScopedRoles(["FINANCIAL_OFFICER"])).toBe(false);
    expect(isOwnerScopedRoles([])).toBe(false);
    expect(isOwnerScopedRoles(["BUSINESS_OWNER"], true)).toBe(false);
  });
});
