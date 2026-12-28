import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  roles: [] as string[],
  previewing: false,
  platformAdmin: false,
  authLoading: false,
  permsLoading: false,
  user: { id: "u1" } as { id: string } | null,
  org: { id: "o1" } as { id: string } | null,
  permissions: [] as string[],
  features: undefined as { role_dashboards?: boolean } | undefined,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/hooks/use-auth", () => ({
  useAuth: () => ({ user: state.user, isLoading: state.authLoading }),
  useOrganization: () => ({ activeOrganization: state.org }),
  usePermissions: () => ({
    isLoading: state.permsLoading,
    tenant: { permissions: state.permissions },
    features: state.features,
  }),
}));
vi.mock("@/lib/hooks/use-role-preview", () => ({
  useRolePreview: () => ({
    effectiveRoles: state.roles,
    effectiveIsPlatformAdmin: state.platformAdmin,
    isPreviewing: state.previewing,
  }),
}));
const marker = vi.hoisted(() => (name: string) => {
  const ProfileMarker = () => <div data-testid="profile">{name}</div>;
  return ProfileMarker;
});
vi.mock("@/components/dashboard/profiles/organization-admin-dashboard", () => ({
  OrganizationAdminDashboard: marker("organization_admin"),
}));
vi.mock("@/components/dashboard/profiles/rai-officer-dashboard", () => ({
  RaiOfficerDashboard: marker("rai_officer"),
}));
vi.mock("@/components/dashboard/profiles/compliance-dashboard", () => ({
  ComplianceDashboard: marker("compliance"),
}));
vi.mock("@/components/dashboard/profiles/information-security-dashboard", () => ({
  InformationSecurityDashboard: marker("information_security"),
}));
vi.mock("@/components/dashboard/profiles/financial-dashboard", () => ({
  FinancialDashboard: marker("financial"),
}));
vi.mock("@/components/dashboard/profiles/assigned-systems-dashboard", () => ({
  AssignedSystemsDashboard: ({ kind }: { kind: string }) => (
    <div data-testid="profile">assigned:{kind}</div>
  ),
}));

import DashboardPage from "@/app/(app)/dashboard/page";

beforeEach(() => {
  Object.assign(state, {
    roles: [],
    previewing: false,
    platformAdmin: false,
    authLoading: false,
    permsLoading: false,
    user: { id: "u1" },
    org: { id: "o1" },
    permissions: [],
    features: undefined,
  });
  window.localStorage.clear();
});

describe("dashboard router (TEST-02)", () => {
  it.each([
    ["ORGANIZATION_ADMIN", "organization_admin"],
    ["RAI_OFFICER", "rai_officer"],
    ["COMPLIANCE_OFFICER", "compliance"],
    ["INFORMATION_SECURITY_OFFICER", "information_security"],
    ["FINANCIAL_OFFICER", "financial"],
    ["BUSINESS_OWNER", "assigned:business"],
    ["AI_SYSTEM_OWNER", "assigned:owner"],
  ])("%s gets its own profile", (role, expected) => {
    state.roles = [role];
    render(<DashboardPage />);
    expect(screen.getByTestId("profile").textContent).toBe(expected);
  });

  it("renders nothing personal while identity or permissions are unresolved", () => {
    state.roles = ["FINANCIAL_OFFICER"];
    state.permsLoading = true;
    render(<DashboardPage />);
    expect(screen.queryByTestId("profile")).toBeNull();
    expect(screen.getByText(/Loading overview/)).toBeTruthy();
  });

  it("falls back safely for unsupported roles without admin data", () => {
    state.roles = ["AUDITOR"];
    state.permissions = ["reports:read", "audit:read"];
    render(<DashboardPage />);
    expect(screen.queryByTestId("profile")).toBeNull();
    expect(screen.getByText("Reports")).toBeTruthy();
    expect(screen.queryByText("FinOps")).toBeNull();
  });

  it("offers only authorized profiles and persists a per-user, per-org preference", () => {
    state.roles = ["RAI_OFFICER", "FINANCIAL_OFFICER"];
    render(<DashboardPage />);
    expect(screen.getByTestId("profile").textContent).toBe("rai_officer");
    const select = screen.getByLabelText("Dashboard profile") as HTMLSelectElement;
    expect([...select.options].map((o) => o.value)).toEqual(["rai_officer", "financial"]);
    fireEvent.change(select, { target: { value: "financial" } });
    expect(screen.getByTestId("profile").textContent).toBe("financial");
    expect(window.localStorage.getItem("rai.cp.dashboardProfile.u1.o1")).toBe("financial");
  });

  it("ignores a stored preference that is no longer authorized", () => {
    window.localStorage.setItem("rai.cp.dashboardProfile.u1.o1", "organization_admin");
    state.roles = ["FINANCIAL_OFFICER"];
    render(<DashboardPage />);
    expect(screen.getByTestId("profile").textContent).toBe("financial");
  });

  it("does not reuse another organization's preference", () => {
    window.localStorage.setItem("rai.cp.dashboardProfile.u1.o2", "financial");
    state.roles = ["RAI_OFFICER", "FINANCIAL_OFFICER"];
    render(<DashboardPage />);
    expect(screen.getByTestId("profile").textContent).toBe("rai_officer");
  });

  it("labels preview and does not impersonate assigned-systems personas", () => {
    state.previewing = true;
    state.roles = ["BUSINESS_OWNER"];
    render(<DashboardPage />);
    expect(screen.getByTestId("preview-banner").textContent).toContain(
      "administrator permissions remain active",
    );
    expect(screen.queryByTestId("profile")).toBeNull();
    expect(screen.getByText(/not rendered in preview/)).toBeTruthy();
  });

  it("keeps the organization overview for a platform operator without tenant roles", () => {
    state.platformAdmin = true;
    state.roles = [];
    render(<DashboardPage />);
    expect(screen.getByTestId("profile").textContent).toBe("organization_admin");
  });
});

describe("role dashboards feature flag (rollback)", () => {
  it.each([
    ["ORGANIZATION_ADMIN", "organization_admin"],
    ["RAI_OFFICER", "rai_officer"],
  ])("flag off keeps %s on its pre-existing overview", (role, expected) => {
    state.roles = [role];
    state.features = { role_dashboards: false };
    render(<DashboardPage />);
    expect(screen.getByTestId("profile").textContent).toBe(expected);
  });

  it.each(["COMPLIANCE_OFFICER", "FINANCIAL_OFFICER", "BUSINESS_OWNER", "AI_SYSTEM_OWNER"])(
    "flag off sends %s to the permission-based welcome with no profile dashboard",
    (role) => {
      state.roles = [role];
      state.features = { role_dashboards: false };
      render(<DashboardPage />);
      expect(screen.queryByTestId("profile")).toBeNull();
      expect(screen.getByText("Welcome")).toBeTruthy();
    },
  );

  it("an unreported flag leaves the dashboards on", () => {
    state.roles = ["FINANCIAL_OFFICER"];
    state.features = undefined;
    render(<DashboardPage />);
    expect(screen.getByTestId("profile").textContent).toBe("financial");
  });
});
