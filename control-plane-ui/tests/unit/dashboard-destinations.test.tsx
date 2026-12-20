import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { canOpenDestination, requiredPermissions } from "@/lib/dashboard/destinations";

const perms = vi.hoisted(() => ({
  value: {
    tenant: { permissions: ["finops:read"] } as { permissions: string[] } | null,
    platform: { roles: [] as string[], isPlatformAdmin: false },
    error: null as string | null,
  },
}));
vi.mock("@/lib/hooks/use-auth", () => ({ usePermissions: () => perms.value }));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

import { DashLink } from "@/components/dashboard/dash-link";

describe("destination permissions", () => {
  it("uses the longest matching prefix and ignores the query string", () => {
    expect(requiredPermissions("/finops/budgets?x=1")).toEqual(["finops:read"]);
    expect(requiredPermissions("/risk/findings?status=OPEN")).toEqual(["risk:read"]);
    expect(requiredPermissions("/settings/integrations")).toBeNull();
  });

  it("does not match a sibling that merely shares a prefix", () => {
    expect(requiredPermissions("/finopsx")).toBeNull();
  });

  it("allows when permissions are unknown, or for wildcard and platform admins", () => {
    expect(canOpenDestination("/risk/incidents", null)).toBe(true);
    expect(canOpenDestination("/risk/incidents", ["*"])).toBe(true);
    expect(canOpenDestination("/risk/incidents", [], true)).toBe(true);
  });

  it("denies a destination the permissions do not open", () => {
    expect(canOpenDestination("/risk/incidents", ["finops:read"])).toBe(false);
    expect(canOpenDestination("/finops", ["finops:read"])).toBe(true);
  });
});

describe("DashLink", () => {
  it("renders a link when allowed", () => {
    perms.value.tenant = { permissions: ["finops:read"] };
    render(<DashLink href="/finops">Spend</DashLink>);
    expect(screen.getByRole("link", { name: "Spend" })).toBeTruthy();
  });

  it("renders inert text, not a link, when not allowed", () => {
    perms.value.tenant = { permissions: ["finops:read"] };
    render(<DashLink href="/risk/incidents">Incidents</DashLink>);
    expect(screen.queryByRole("link", { name: "Incidents" })).toBeNull();
    expect(screen.getByText("Incidents").getAttribute("aria-disabled")).toBe("true");
  });

  it("keeps the link when the permission context failed to load", () => {
    perms.value.tenant = { permissions: [] };
    perms.value.error = "boom";
    render(<DashLink href="/risk/incidents">Incidents</DashLink>);
    expect(screen.getByRole("link", { name: "Incidents" })).toBeTruthy();
    perms.value.error = null;
  });
});
