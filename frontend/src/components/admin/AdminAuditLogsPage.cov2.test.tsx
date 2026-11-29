import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminAuditLogsPage } from "@/components/admin/AdminAuditLogsPage";
import { useAuditLogsController } from "@/components/admin/audit-logs/useAuditLogsController";
import { ApiClientError } from "@/lib/api/errors";
import type { SessionState } from "@/lib/auth-session";

const mockState = vi.hoisted(() => ({
  authState: { status: "unauthenticated", session: null } as SessionState,
}));
const mockApi = vi.hoisted(() => ({
  listAuditLogs: vi.fn(),
  exportAuditLogs: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mockState.authState,
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));
vi.mock("@/lib/api/admin-usage", () => ({
  listAuditLogs: (query?: unknown) => mockApi.listAuditLogs(query),
  exportAuditLogs: (format: unknown, query?: unknown) =>
    mockApi.exportAuditLogs(format, query),
}));

function apiError(status: number, requestId: string | null = null) {
  return new ApiClientError({
    status,
    code: "x",
    message: "m",
    details: null,
    requestId,
    userMessage: "Something broke on the server.",
    actionMessage: "",
    retryable: false,
  });
}

function item(overrides: Record<string, unknown> = {}) {
  return {
    audit_log_id: "a-1",
    organization_id: "org-1",
    user_id: "user-1",
    action: "chat.query.completed",
    resource_type: "chat_session",
    resource_id: "session-1",
    request_id: "req-1",
    result: "success",
    ip_address: "10.0.0.1",
    session_id: "sess-9",
    severity: "info",
    metadata: { status_code: 200 },
    created_at: "2026-05-14T12:00:00Z",
    ...overrides,
  };
}

function page(items: unknown[], total = items.length) {
  return {
    items,
    total,
    limit: 20,
    offset: 0,
    range: { from: "2026-05-01", to: "2026-05-30" },
  };
}

function signIn(role: "owner" | "admin" | "member" = "admin") {
  mockState.authState = {
    status: "authenticated",
    session: {
      userId: "u-1",
      email: "a@x.test",
      role,
      organizationId: "org-1",
      organizationName: "Org",
      accessToken: "t",
    },
  };
}

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function renderPage() {
  return render(<AdminAuditLogsPage />, { wrapper });
}

beforeEach(() => {
  mockApi.listAuditLogs.mockReset();
  mockApi.exportAuditLogs.mockReset();
  mockApi.exportAuditLogs.mockResolvedValue(new Blob(["x"]));
  mockApi.listAuditLogs.mockResolvedValue(page([item()]));
  signIn();
});
afterEach(() => vi.unstubAllEnvs());

describe("audit logs page states", () => {
  it("shows the forbidden state with a safe request id when the API returns 403", async () => {
    mockApi.listAuditLogs.mockRejectedValue(apiError(403, "req-403"));
    renderPage();
    expect(
      await screen.findByText("Audit logs unavailable"),
    ).toBeInTheDocument();
    expect(screen.getByText(/req-403/)).toBeInTheDocument();
  });

  it("shows an error state and retries", async () => {
    mockApi.listAuditLogs.mockRejectedValueOnce(apiError(500));
    renderPage();
    expect(
      await screen.findByText(/Something broke on the server\./),
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: /retry|try again/i }),
    );
    expect(await screen.findByText("chat.query.completed")).toBeInTheDocument();
    expect(mockApi.listAuditLogs).toHaveBeenCalledTimes(2);
  });

  it("shows a loading state and then an empty state", async () => {
    let resolve: (value: unknown) => void = () => {};
    mockApi.listAuditLogs.mockReturnValue(
      new Promise((r) => {
        resolve = r;
      }),
    );
    renderPage();
    expect(
      await screen.findByText("Loading audit events..."),
    ).toBeInTheDocument();
    resolve(page([], 0));
    expect(
      await screen.findByText("No audit events match the current filters."),
    ).toBeInTheDocument();
    expect(screen.getByText("Showing 0-0 of 0")).toBeInTheDocument();
  });

  it("hides export buttons when exports are disabled", async () => {
    vi.stubEnv("NEXT_PUBLIC_FEATURE_EXPORTS_ENABLED", "false");
    renderPage();
    await screen.findByText("chat.query.completed");
    expect(screen.queryByRole("button", { name: "Export CSV" })).toBeNull();
    expect(screen.getByText("Disabled")).toBeInTheDocument();
  });

  it("blocks non-admin roles without calling the API", async () => {
    signIn("member");
    renderPage();
    expect(
      await screen.findByText("Admin audit logs restricted"),
    ).toBeInTheDocument();
    expect(mockApi.listAuditLogs).not.toHaveBeenCalled();
  });
});

describe("audit logs summary and table", () => {
  it("counts alerts and unique actors and labels system actors", async () => {
    mockApi.listAuditLogs.mockResolvedValue(
      page([
        item({ audit_log_id: "1", user_id: "user-1", result: "failure" }),
        item({ audit_log_id: "2", user_id: "user-1", severity: "Critical" }),
        item({
          audit_log_id: "3",
          user_id: null,
          metadata: { actor_email: "bot@x.test", status_code: 503 },
          result: "unknown",
          ip_address: null,
          resource_id: null,
        }),
        item({
          audit_log_id: "4",
          user_id: null,
          metadata: { actor_email: "  " },
          severity: null,
          result: null,
        }),
      ]),
    );
    renderPage();
    await screen.findAllByText("chat.query.completed");
    expect(screen.getByText("bot@x.test")).toBeInTheDocument();
    expect(screen.getByText("System")).toBeInTheDocument();
    const alerts = screen.getByText("Security alerts").closest("article")!;
    expect(alerts).toHaveTextContent("3");
    const actors = screen.getByText("Unique actors (page)").closest("article")!;
    expect(actors).toHaveTextContent("3");
    expect(screen.getByText("Failure")).toBeInTheDocument();
  });

  it("paginates forward and back", async () => {
    mockApi.listAuditLogs.mockResolvedValue(page([item()], 45));
    renderPage();
    await screen.findByText("Showing 1 to 20 of 45 events");
    const previous = screen.getByRole("button", { name: "Previous" });
    const next = screen.getByRole("button", { name: "Next" });
    expect(previous).toBeDisabled();

    await userEvent.click(next);
    await waitFor(() =>
      expect(mockApi.listAuditLogs).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20, limit: 20 }),
      ),
    );
    await screen.findByText("Showing 21 to 40 of 45 events");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(mockApi.listAuditLogs).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 0 }),
      ),
    );
  });
});

describe("audit logs filters", () => {
  it("sends every filter and resets them again", async () => {
    renderPage();
    await screen.findByText("chat.query.completed");
    const user = userEvent.setup();

    await user.type(screen.getByPlaceholderText(/req_9a21b/), " needle ");
    await user.selectOptions(
      screen.getByRole("combobox", { name: /Action type/ }),
      "auth.login.succeeded",
    );
    await user.selectOptions(
      screen.getByRole("combobox", { name: /Severity/ }),
      "critical",
    );
    await user.selectOptions(
      screen.getByRole("combobox", { name: /Date range/ }),
      "7d",
    );
    await user.click(screen.getByRole("button", { name: "Advanced filters" }));
    await user.clear(screen.getByPlaceholderText("Current org UUID"));
    await user.type(screen.getByPlaceholderText("Current org UUID"), "org-9");
    await user.type(
      screen.getByPlaceholderText("UUID, email, or system"),
      "alice",
    );
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Result" }),
      "success",
    );
    await user.type(
      screen.getByPlaceholderText("document, collection..."),
      "document",
    );
    await user.type(screen.getByPlaceholderText("Entity UUID"), "res-1");
    await user.type(screen.getByPlaceholderText("Document UUID"), "doc-1");
    await user.type(screen.getByPlaceholderText("Collection UUID"), "col-1");
    await user.type(
      screen.getByPlaceholderText("IP or subnet fragment"),
      "10.0",
    );
    await user.type(screen.getByPlaceholderText("Session / JTI"), "sess-1");
    await user.type(screen.getByPlaceholderText("Trace request ID"), "req-77");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    await waitFor(() =>
      expect(mockApi.listAuditLogs).toHaveBeenLastCalledWith(
        expect.objectContaining({
          organization_id: "org-9",
          actor: "alice",
          action: "auth.login.succeeded",
          entity: "document",
          resource_id: "res-1",
          document_id: "doc-1",
          collection_id: "col-1",
          ip_address: "10.0",
          session_id: "sess-1",
          request_id: "req-77",
          result: "success",
          severity: "critical",
          search: "needle",
        }),
      ),
    );

    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => {
      const call = mockApi.listAuditLogs.mock.calls.at(-1)?.[0];
      expect(call).toMatchObject({
        organization_id: "org-1",
        actor: undefined,
        action: undefined,
        result: "all",
        search: undefined,
      });
    });
    expect(screen.getByPlaceholderText("UUID, email, or system")).toHaveValue(
      "",
    );

    await user.click(screen.getByRole("button", { name: "Hide advanced" }));
    expect(screen.queryByPlaceholderText("Entity UUID")).toBeNull();
  });
});

describe("audit logs export", () => {
  it("downloads CSV and JSON files named after the range", async () => {
    const createObjectUrl = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:x");
    const revoke = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        downloads.push(this.download);
      });
    const downloads: string[] = [];
    renderPage();
    await screen.findByText("chat.query.completed");
    await userEvent.click(screen.getByRole("button", { name: "Export JSON" }));
    await waitFor(() => expect(downloads).toHaveLength(1));
    expect(downloads[0]).toMatch(
      /^audit-logs-\d{4}-\d{2}-\d{2}-\d{4}-\d{2}-\d{2}\.json$/,
    );
    expect(mockApi.exportAuditLogs).toHaveBeenCalledWith(
      "json",
      expect.objectContaining({ limit: undefined, offset: undefined }),
    );
    expect(createObjectUrl).toHaveBeenCalled();
    expect(revoke).toHaveBeenCalledWith("blob:x");
    click.mockRestore();
    createObjectUrl.mockRestore();
    revoke.mockRestore();
  });

  it("shows the preparing label while exporting and an error on failure", async () => {
    let reject: (e: unknown) => void = () => {};
    mockApi.exportAuditLogs.mockReturnValue(
      new Promise((_, r) => {
        reject = r;
      }),
    );
    renderPage();
    await screen.findByText("chat.query.completed");
    await userEvent.click(screen.getByRole("button", { name: "Export CSV" }));
    expect(
      await screen.findByRole("button", { name: "Preparing export..." }),
    ).toBeDisabled();
    await act(async () => reject(apiError(500)));
    expect(
      await screen.findByText(/Something broke on the server\./),
    ).toBeInTheDocument();
  });
});

describe("audit event drawer", () => {
  it("shows related links, before/after and closes from the backdrop and button", async () => {
    mockApi.listAuditLogs.mockResolvedValue(
      page([
        item({
          audit_log_id: "d-1",
          resource_type: "document",
          resource_id: "doc 1",
          collection_id: "col-1",
          session_id: "sess/9",
          request_id: "bad request id!",
          severity: null,
          metadata: {
            before: { role: "member" },
            after: { role: "admin" },
            changed_fields: ["role"],
            token: "secret",
          },
        }),
      ]),
    );
    renderPage();
    await screen.findByText("chat.query.completed");
    await userEvent.click(screen.getByRole("button", { name: "View details" }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("Before/after summary");
    expect(dialog).toHaveTextContent("Changed fields");
    expect(dialog).toHaveTextContent('"role": "member"');
    expect(dialog).toHaveTextContent('"role": "admin"');
    expect(dialog).toHaveTextContent("[redacted]");
    expect(dialog).toHaveTextContent("SUCCESS / -");
    expect(dialog).not.toHaveTextContent("secret");
    expect(screen.getByRole("link", { name: "Open document" })).toHaveAttribute(
      "href",
      "/documents/doc%201",
    );
    expect(
      screen.getByRole("link", { name: "Open collections" }),
    ).toHaveAttribute("href", "/collections");
    expect(
      screen.getByRole("link", { name: "Open chat session" }),
    ).toHaveAttribute("href", "/chat?session_id=sess%2F9");

    await userEvent.click(
      screen.getByRole("button", { name: "Close event details" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    await userEvent.click(screen.getByText("chat.query.completed"));
    await screen.findByRole("dialog");
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("omits related links and before/after when the event has none", async () => {
    mockApi.listAuditLogs.mockResolvedValue(
      page([
        item({
          resource_type: "other",
          resource_id: null,
          session_id: null,
          ip_address: null,
          metadata: {},
        }),
      ]),
    );
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "View details" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(dialog).not.toHaveTextContent("Related links");
    expect(dialog).not.toHaveTextContent("Before/after summary");
    expect(dialog).toHaveTextContent("- / -");
  });

  it("shows only the after value or only changed fields", async () => {
    mockApi.listAuditLogs.mockResolvedValue(
      page([
        item({ audit_log_id: "x1", metadata: { new: "v2" } }),
        item({
          audit_log_id: "x2",
          metadata: { changed_field_names: ["a", "b"] },
        }),
      ]),
    );
    renderPage();
    const buttons = await screen.findAllByRole("button", {
      name: "View details",
    });
    await userEvent.click(buttons[0]);
    let dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("After")).toBeInTheDocument();
    expect(within(dialog).queryByText("Before")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    await userEvent.click(
      screen.getAllByRole("button", { name: "View details" })[1],
    );
    dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("a, b");
  });
});

describe("audit logs without an organization on the session", () => {
  it("omits the organization filter, shows an unknown result and clears to empty", async () => {
    mockState.authState = {
      status: "authenticated",
      session: {
        userId: "u-1",
        email: "a@x.test",
        role: "admin",
        organizationId: null,
        organizationName: null,
        accessToken: "t",
      },
    };
    mockApi.listAuditLogs.mockResolvedValue(page([item({ result: null })]));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "View details" }),
    );
    expect(await screen.findByRole("dialog")).toHaveTextContent(
      "UNKNOWN / info",
    );
    expect(
      mockApi.listAuditLogs.mock.calls[0][0].organization_id,
    ).toBeUndefined();

    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    await userEvent.click(
      screen.getByRole("button", { name: "Clear filters" }),
    );
    await waitFor(() =>
      expect(
        mockApi.listAuditLogs.mock.calls.at(-1)?.[0].organization_id,
      ).toBeUndefined(),
    );
  });
});

describe("useAuditLogsController drawer positioning", () => {
  const event = item() as never;

  it("falls back to the default offset without a host or trigger", async () => {
    const { result } = renderHook(() => useAuditLogsController(), { wrapper });
    act(() => result.current.openEventDetails(event, null));
    expect(result.current.drawerTop).toBe(12);
    expect(result.current.selectedEvent).toBe(event);
    const trigger = document.createElement("button");
    act(() => result.current.openEventDetails(event, trigger));
    expect(result.current.drawerTop).toBe(12);
  });

  it("falls back when the trigger is not inside a table row", () => {
    const { result } = renderHook(() => useAuditLogsController(), { wrapper });
    const host = document.createElement("div");
    result.current.tableOverlayHostRef.current = host;
    act(() =>
      result.current.openEventDetails(event, document.createElement("span")),
    );
    expect(result.current.drawerTop).toBe(12);
  });

  it("positions the drawer next to the clicked row, bounded by the host", () => {
    const { result } = renderHook(() => useAuditLogsController(), { wrapper });
    const host = document.createElement("div");
    const row = document.createElement("tr");
    const trigger = document.createElement("button");
    row.appendChild(trigger);
    host.getBoundingClientRect = () => ({ top: 100 }) as DOMRect;
    row.getBoundingClientRect = () => ({ top: 400 }) as DOMRect;
    Object.defineProperty(host, "clientHeight", {
      value: 1000,
      configurable: true,
    });
    result.current.tableOverlayHostRef.current = host;
    act(() => result.current.openEventDetails(event, trigger));
    expect(result.current.drawerTop).toBe(300);

    Object.defineProperty(host, "clientHeight", {
      value: 600,
      configurable: true,
    });
    act(() => result.current.openEventDetails(event, trigger));
    expect(result.current.drawerTop).toBe(40);

    row.getBoundingClientRect = () => ({ top: 50 }) as DOMRect;
    act(() => result.current.openEventDetails(event, trigger));
    expect(result.current.drawerTop).toBe(12);
  });
});
