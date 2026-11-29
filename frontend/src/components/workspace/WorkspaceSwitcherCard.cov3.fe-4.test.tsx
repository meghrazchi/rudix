import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { WorkspaceSwitcherCard } from "@/components/workspace/WorkspaceSwitcherCard";
import { ApiClientError, normalizeApiError } from "@/lib/api/errors";
import type { AuthenticatedSession } from "@/lib/auth-session";

const mockOrg = vi.hoisted(() => ({
  profileEnabled: true,
  getOrganizationProfile: vi.fn(),
}));

vi.mock("@/lib/api/organization", () => ({
  getOrganizationCapabilities: () => ({
    profileEnabled: mockOrg.profileEnabled,
  }),
  getOrganizationProfile: () => mockOrg.getOrganizationProfile(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/documents",
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    href,
    onClick,
    ...props
  }: AnchorHTMLAttributes<HTMLAnchorElement> & {
    children: ReactNode;
    href: string;
  }) => (
    <a
      {...props}
      href={href}
      onClick={(event) => {
        event.preventDefault();
        onClick?.(event);
      }}
    >
      {children}
    </a>
  ),
}));

function session(
  overrides: Partial<AuthenticatedSession> = {},
): AuthenticatedSession {
  return {
    userId: "u-1",
    email: "user@example.com",
    role: "admin",
    organizationId: "org-1",
    organizationName: "Acme Labs",
    ...overrides,
  };
}

function renderCard(value: AuthenticatedSession = session()) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <WorkspaceSwitcherCard session={value} />
    </QueryClientProvider>,
  );
  return queryClient;
}

function trigger() {
  return screen.getByRole("button", { name: /Open workspace menu/ });
}

beforeEach(() => {
  mockOrg.profileEnabled = true;
  mockOrg.getOrganizationProfile.mockReset();
  mockOrg.getOrganizationProfile.mockResolvedValue({ plan: "enterprise" });
});

describe("WorkspaceSwitcherCard", () => {
  it("prompts for setup when the account has no workspace", () => {
    mockOrg.profileEnabled = false;
    renderCard(session({ organizationId: null, organizationName: null }));

    expect(screen.getByText("No workspace")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Set up workspace" }),
    ).toHaveAttribute("href", "/organization-onboarding");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("shows the name, role and plan of the workspace", async () => {
    renderCard();

    expect(await screen.findByText("Enterprise")).toBeInTheDocument();
    expect(trigger()).toHaveTextContent("AL");
    expect(trigger()).toHaveTextContent("Acme Labs");
    expect(trigger()).toHaveTextContent("Admin");
    expect(trigger()).toHaveAttribute("aria-expanded", "false");
  });

  it("falls back to the id and a built-in role label", () => {
    mockOrg.profileEnabled = false;
    renderCard(session({ organizationName: null, role: "security_admin" }));

    expect(trigger()).toHaveTextContent("org-1");
    expect(trigger()).toHaveTextContent("Security Admin");
    expect(mockOrg.getOrganizationProfile).not.toHaveBeenCalled();
  });

  it("offers settings links to admins and closes after choosing one", async () => {
    const user = userEvent.setup();
    renderCard();

    for (const [name, href] of [
      ["Organization settings", "/settings?tab=organization"],
      ["Security settings", "/settings?tab=security"],
      [
        "Sign in to another workspace",
        "/login?reason=workspace_switch&next=%2Fdocuments",
      ],
    ]) {
      await user.click(trigger());
      const item = screen.getByRole("menuitem", { name });
      expect(item).toHaveAttribute("href", href);
      await user.click(item);
      expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    }
  });

  it("hides admin entries from members", async () => {
    const user = userEvent.setup();
    renderCard(session({ role: "member" }));

    await user.click(trigger());

    expect(
      screen.getByRole("menu", { name: "Workspace menu" }),
    ).toHaveTextContent("org-1");
    expect(screen.getAllByRole("menuitem")).toHaveLength(1);
  });

  it("closes on outside press or Escape but not on inside input", async () => {
    const user = userEvent.setup();
    renderCard();

    await user.click(trigger());
    fireEvent.pointerDown(screen.getByText("Current workspace"));
    fireEvent.keyDown(document, { key: "Tab" });
    expect(screen.getByRole("menu")).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    await user.click(trigger());
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    await user.click(trigger());
    await user.click(trigger());
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it.each([403, 404, 410])(
    "flags a %i profile response as an access issue",
    async (status) => {
      const user = userEvent.setup();
      mockOrg.getOrganizationProfile.mockRejectedValue(
        normalizeApiError({ status, payload: {} }),
      );
      renderCard();

      expect(
        await screen.findByLabelText("Workspace access issue"),
      ).toBeInTheDocument();
      await user.click(trigger());
      expect(screen.getByRole("menu")).toHaveTextContent(
        normalizeApiError({ status, payload: {} }).userMessage,
      );
    },
  );

  it("uses the generic access text when the error has no message", async () => {
    const user = userEvent.setup();
    mockOrg.getOrganizationProfile.mockRejectedValue(
      new ApiClientError({
        status: 403,
        code: "forbidden",
        message: "",
        details: null,
        requestId: null,
        userMessage: "",
        actionMessage: null,
        retryable: false,
      }),
    );
    renderCard();

    await screen.findByLabelText("Workspace access issue");
    await user.click(trigger());

    expect(
      screen.getByText("Workspace access issue detected."),
    ).toBeInTheDocument();
  });

  it.each([
    ["a server error", normalizeApiError({ status: 500, payload: {} })],
    ["a non-API error", new Error("offline")],
  ])("does not flag %s as an access issue", async (_label, error) => {
    mockOrg.getOrganizationProfile.mockRejectedValue(error);
    const queryClient = renderCard();

    await waitFor(() =>
      expect(
        queryClient.getQueryState(["organization", "profile"])?.status,
      ).toBe("error"),
    );

    expect(
      screen.queryByLabelText("Workspace access issue"),
    ).not.toBeInTheDocument();
  });
});
