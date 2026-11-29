import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ActiveSessionsSection } from "@/components/settings/security/ActiveSessionsSection";
import { ApiClientError } from "@/lib/api/errors";
import type { SecurityCapabilities, SecuritySession } from "@/lib/api/security";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getSessions: vi.fn(),
  revokeSession: vi.fn(),
  revokeAllOtherSessions: vi.fn(),
}));

vi.mock("@/lib/api/security", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/security")>();
  return {
    ...actual,
    getSessions: () => api.getSessions(),
    revokeSession: (id: string) => api.revokeSession(id),
    revokeAllOtherSessions: () => api.revokeAllOtherSessions(),
  };
});

function capabilities(
  overrides: Partial<SecurityCapabilities> = {},
): SecurityCapabilities {
  return {
    sessionsEnabled: true,
    revokeSessionEnabled: true,
    revokeAllSessionsEnabled: true,
    loginPolicyEnabled: false,
    postureEnabled: false,
    auditEnabled: false,
    auditExportEnabled: false,
    ...overrides,
  };
}

function session(overrides: Partial<SecuritySession> = {}): SecuritySession {
  return {
    id: "sess-1",
    device: "Laptop",
    ip_address: null,
    location: "Berlin",
    created_at: null,
    last_active_at: null,
    is_current: false,
    ...overrides,
  };
}

const TWO_SESSIONS = [
  session({ id: "current", device: "Desktop", is_current: true }),
  session({ id: "other", device: "Phone", location: null }),
];

function apiError(status: number, userMessage: string): ApiClientError {
  return new ApiClientError({
    status,
    code: "failed",
    message: userMessage,
    details: null,
    requestId: null,
    userMessage,
    actionMessage: null,
    retryable: false,
  });
}

beforeEach(() => {
  vi.restoreAllMocks();
  api.getSessions.mockReset();
  api.revokeSession.mockReset();
  api.revokeAllOtherSessions.mockReset();
  api.getSessions.mockResolvedValue(TWO_SESSIONS);
});

function renderSection(overrides: Partial<SecurityCapabilities> = {}) {
  return renderWithProviders(
    <ActiveSessionsSection capabilities={capabilities(overrides)} />,
  );
}

const revokeButton = () => screen.findByRole("button", { name: "Revoke" });
const revokeAllButton = () =>
  screen.findByRole("button", { name: "Revoke all other sessions" });

describe("ActiveSessionsSection revoking", () => {
  it("shows progress, then confirms and reloads after revoking one", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let resolve: () => void = () => undefined;
    api.revokeSession.mockReturnValue(
      new Promise<void>((done) => {
        resolve = done;
      }),
    );
    renderSection();

    // two missing "last active" cells plus one missing location
    expect(
      await screen.findAllByText("Unknown", { selector: "td" }),
    ).toHaveLength(3);
    await userEvent.click(await revokeButton());
    expect(
      await screen.findByRole("button", { name: "Revoking…" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Revoke all other sessions" }),
    ).toBeDisabled();
    resolve();

    expect(await screen.findByText("Session revoked.")).toBeInTheDocument();
    expect(api.revokeSession).toHaveBeenCalledWith("other");
    await waitFor(() => expect(api.getSessions).toHaveBeenCalledTimes(2));
    expect(await revokeButton()).toBeEnabled();
  });

  it("reports a failed single revoke", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    api.revokeSession.mockRejectedValue(apiError(500, "Revoke failed."));
    renderSection();
    await userEvent.click(await revokeButton());

    expect(await screen.findByText("Revoke failed.")).toBeInTheDocument();
    expect(await revokeButton()).toBeEnabled();
  });

  it("does nothing when either confirmation is declined", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    renderSection();
    await userEvent.click(await revokeButton());
    await userEvent.click(await revokeAllButton());

    expect(api.revokeSession).not.toHaveBeenCalled();
    expect(api.revokeAllOtherSessions).not.toHaveBeenCalled();
  });

  it("revokes all other sessions and confirms it", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let resolve: () => void = () => undefined;
    api.revokeAllOtherSessions.mockReturnValue(
      new Promise<void>((done) => {
        resolve = done;
      }),
    );
    renderSection();
    await userEvent.click(await revokeAllButton());
    expect(
      await screen.findByRole("button", { name: "Revoking all…" }),
    ).toBeDisabled();
    resolve();

    expect(
      await screen.findByText("All other sessions revoked."),
    ).toBeInTheDocument();
    await waitFor(() => expect(api.getSessions).toHaveBeenCalledTimes(2));
  });

  it("reports a failed revoke-all", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    api.revokeAllOtherSessions.mockRejectedValue(
      apiError(500, "Could not revoke."),
    );
    renderSection();
    await userEvent.click(await revokeAllButton());

    expect(await screen.findByText("Could not revoke.")).toBeInTheDocument();
  });

  it("shows feedback below the table when revoke-all is unavailable", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    api.revokeSession.mockResolvedValue(undefined);
    renderSection({ revokeAllSessionsEnabled: false });
    await userEvent.click(await revokeButton());

    expect(await screen.findByText("Session revoked.")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Revoke all other sessions" }),
    ).not.toBeInTheDocument();
  });

  it("offers no revoke action without the capability", async () => {
    renderSection({ revokeSessionEnabled: false });

    expect(await screen.findByText("Phone")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Revoke" }),
    ).not.toBeInTheDocument();
  });
});

describe("ActiveSessionsSection states", () => {
  it("shows an empty table row and no bulk action", async () => {
    api.getSessions.mockResolvedValue([]);
    renderSection();

    expect(
      await screen.findByText("No active sessions found."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Revoke all other sessions" }),
    ).not.toBeInTheDocument();
  });

  it("retries after a rate limit", async () => {
    api.getSessions.mockRejectedValueOnce(apiError(429, "Slow down."));
    renderSection();
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Phone")).toBeInTheDocument();
    expect(api.getSessions).toHaveBeenCalledTimes(2);
  });

  it("shows the restricted state on 403", async () => {
    api.getSessions.mockRejectedValue(apiError(403, "Forbidden."));
    renderSection();

    expect(await screen.findByText("Sessions restricted")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to dashboard" }),
    ).toHaveAttribute("href", "/dashboard");
  });

  it("retries after a generic error", async () => {
    api.getSessions.mockRejectedValueOnce(apiError(500, "Sessions are down."));
    renderSection();
    expect(await screen.findByText("Sessions are down.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Phone")).toBeInTheDocument();
  });
});
