import { act, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  pathname: "/documents",
  auth: {
    state: { status: "authenticated", session: null } as {
      status: string;
      session: Record<string, unknown> | null;
    },
    signOut: vi.fn(),
    boundaryEvent: null as { redirectTo?: string } | null,
  },
  breadcrumb: vi.fn(),
  effective: {
    permissions: null as ReadonlySet<string> | null,
    isLoading: false,
  },
  appShellProps: null as Record<string, unknown> | null,
}));

vi.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
  useRouter: () => ({ replace: mocks.replace, push: vi.fn() }),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => mocks.auth,
}));
vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => mocks.effective,
}));
vi.mock("@/lib/observability", () => ({
  addFrontendBreadcrumb: mocks.breadcrumb,
}));
vi.mock("@/lib/auth/use-step-up", () => ({
  StepUpHost: () => <div data-testid="step-up-host" />,
}));
vi.mock("@/components/layout/MfaEnrolmentBanner", () => ({
  default: () => <div data-testid="mfa-banner" />,
}));
vi.mock("@/components/protect/MonitoringNotice", () => ({
  default: ({ organizationId }: { organizationId: string | null }) => (
    <div data-testid="monitoring-notice">{organizationId}</div>
  ),
}));
vi.mock("@/components/layout/AppShell", () => ({
  AppShell: (props: { children: React.ReactNode; onSignOut: () => void }) => {
    mocks.appShellProps = props as unknown as Record<string, unknown>;
    return (
      <div data-testid="app-shell">
        <button type="button" onClick={props.onSignOut}>
          sign-out
        </button>
        {props.children}
      </div>
    );
  },
}));

import { ProtectedAppLayout } from "@/components/layout/ProtectedAppLayout";
import enMessages from "@/i18n/messages/en.json";

function renderLayout() {
  return render(
    <NextIntlClientProvider locale="en" messages={enMessages}>
      <ProtectedAppLayout>
        <p>page body</p>
      </ProtectedAppLayout>
    </NextIntlClientProvider>,
  );
}

const session = {
  userId: "u1",
  email: "a@b.co",
  role: "admin",
  organizationId: "org-1",
  organizationName: "Org",
};

beforeEach(() => {
  mocks.replace.mockReset();
  mocks.breadcrumb.mockReset();
  mocks.auth.signOut = vi.fn().mockResolvedValue(undefined);
  mocks.auth.boundaryEvent = null;
  mocks.auth.state = { status: "authenticated", session };
  mocks.pathname = "/documents";
  mocks.appShellProps = null;
  mocks.effective = { permissions: null, isLoading: false };
});

describe("ProtectedAppLayout", () => {
  it("shows the loading status while the session loads", () => {
    mocks.auth.state = { status: "loading", session: null };
    renderLayout();
    expect(
      screen.getByRole("heading", { name: "Loading session" }),
    ).toBeInTheDocument();
    expect(mocks.replace).not.toHaveBeenCalled();
    expect(screen.queryByTestId("app-shell")).toBeNull();
  });

  it("redirects unauthenticated users to login with the next path", async () => {
    mocks.auth.state = { status: "unauthenticated", session: null };
    renderLayout();
    expect(
      screen.getByRole("heading", { name: "Redirecting" }),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/login?next=%2Fdocuments"),
    );
    expect(screen.queryByText("page body")).toBeNull();
  });

  it("prefers the auth boundary redirect when there is no session", async () => {
    mocks.auth.state = { status: "unauthenticated", session: null };
    mocks.auth.boundaryEvent = { redirectTo: "/login?reason=expired" };
    renderLayout();
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/login?reason=expired"),
    );
  });

  it("asks for a session on routes that need none of the redirect rules", () => {
    mocks.pathname = "/not-an-app-route";
    mocks.auth.state = { status: "unauthenticated", session: null };
    renderLayout();
    expect(
      screen.getByRole("heading", { name: "Session required" }),
    ).toBeInTheDocument();
    expect(mocks.replace).not.toHaveBeenCalled();
  });

  it("renders the shell with children, banner and step-up host for a session", async () => {
    renderLayout();
    expect(screen.getByTestId("app-shell")).toBeInTheDocument();
    expect(screen.getByText("page body")).toBeInTheDocument();
    expect(screen.getByTestId("step-up-host")).toBeInTheDocument();
    expect(await screen.findByTestId("mfa-banner")).toBeInTheDocument();
    expect(screen.getByTestId("monitoring-notice")).toHaveTextContent(
      String(session.organizationId),
    );
    expect(mocks.replace).not.toHaveBeenCalled();
    expect(mocks.appShellProps?.session).toBe(session);
    expect(mocks.appShellProps?.permissions).toBeNull();
  });

  it("sends someone without access to the forbidden page", async () => {
    mocks.pathname = "/admin/organization";
    mocks.auth.state = {
      status: "authenticated",
      session: { ...session, role: "member" },
    };
    renderLayout();
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/forbidden"),
    );
    expect(screen.queryByText("page body")).toBeNull();
  });

  it("waits for the effective permissions before sending someone away", () => {
    mocks.effective = { permissions: null, isLoading: true };
    mocks.pathname = "/admin/organization";
    mocks.auth.state = {
      status: "authenticated",
      session: { ...session, role: "member" },
    };
    renderLayout();
    expect(
      screen.getByRole("heading", { name: "Loading session" }),
    ).toBeInTheDocument();
    expect(mocks.replace).not.toHaveBeenCalled();
  });

  it("records a route transition breadcrumb for authenticated users", () => {
    renderLayout();
    expect(mocks.breadcrumb).toHaveBeenCalledWith({
      category: "route.transition",
      message: "Navigated within authenticated workspace",
      level: "info",
      data: { route: "/documents", role: "admin" },
    });
  });

  it("does not record a breadcrumb without a role", () => {
    mocks.auth.state = {
      status: "authenticated",
      session: { ...session, role: undefined },
    };
    renderLayout();
    expect(mocks.breadcrumb).not.toHaveBeenCalled();
  });

  it("signs out and returns to the login page", async () => {
    renderLayout();
    await act(async () => {
      screen.getByRole("button", { name: "sign-out" }).click();
    });
    expect(mocks.auth.signOut).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/login?reason=signed_out"),
    );
  });

  it("shows an unknown path inside the shell", () => {
    mocks.pathname = "/some/unknown/path";
    renderLayout();
    expect(screen.getByText("page body")).toBeInTheDocument();
  });
});
