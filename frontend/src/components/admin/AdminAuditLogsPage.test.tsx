import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminAuditLogsPage } from "@/components/admin/AdminAuditLogsPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  session: null as unknown,
  exports: true,
  list: vi.fn(),
  download: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { session: m.session } }),
}));
vi.mock("@/lib/runtime-config", async (original) => ({
  ...(await original<typeof import("@/lib/runtime-config")>()),
  getFrontendRuntimeConfig: () => ({ features: { exports: m.exports } }),
}));
vi.mock("@/lib/api/admin-usage", () => ({
  listAuditLogs: (query: unknown) => m.list(query),
  exportAuditLogs: (...args: unknown[]) => m.download(...args),
}));

const event = (over: Record<string, unknown> = {}) => ({
  audit_log_id: "a1",
  organization_id: "org-1",
  user_id: "user-1",
  action: "chat.query.completed",
  resource_type: "chat_session",
  resource_id: "s1",
  request_id: "req-1",
  result: "success",
  severity: null,
  metadata: { status_code: 200, authorization: "Bearer test-token" },
  created_at: "2026-05-14T12:00:00Z",
  ...over,
});
const press = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const lastQuery = () => m.list.mock.lastCall?.[0];

beforeEach(() => {
  vi.resetAllMocks();
  m.exports = true;
  m.session = { role: "owner", organizationId: "org-1" };
  m.list.mockResolvedValue({ items: [event()], total: 60 });
});
afterEach(() => vi.unstubAllGlobals());

describe("AdminAuditLogsPage", () => {
  it("is closed to other roles and when the server denies access", async () => {
    m.session = { role: "member" };
    const { unmount } = renderWithProviders(<AdminAuditLogsPage />);
    expect(screen.getByText(/Only owner and admin/)).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
    unmount();
    m.session = { role: "admin" };
    m.list.mockRejectedValue(apiError(403, "no", "req_12345678"));
    renderWithProviders(<AdminAuditLogsPage />);
    expect(
      await screen.findByText("Audit logs unavailable"),
    ).toBeInTheDocument();
    expect(screen.getByText(/req_12345678/)).toBeInTheDocument();
  });

  it("lists events of the last 30 days and pages through them", async () => {
    renderWithProviders(<AdminAuditLogsPage />);
    expect(await screen.findByText("Chat query completed")).toBeVisible();
    expect(screen.getByText("user-1")).toBeInTheDocument();
    expect(lastQuery()).toMatchObject({
      organization_id: "org-1",
      result: "all",
      limit: 25,
      offset: 0,
    });
    press(/next/i);
    await waitFor(() => expect(lastQuery().offset).toBe(25));
    type("Result", "failure");
    await waitFor(() =>
      expect(lastQuery()).toMatchObject({ result: "failure", offset: 0 }),
    );
    const from = lastQuery().from;
    type("Date range", "90d");
    await waitFor(() => expect(lastQuery().from < from).toBe(true));
    type("Date range", "");
    await waitFor(() => expect(lastQuery().from).toBe(from));
    fireEvent.change(screen.getByPlaceholderText("Search events"), {
      target: { value: " req-1 " },
    });
    await waitFor(() => expect(lastQuery().search).toBe("req-1"));
  });

  it("applies exact filters together and clears them", async () => {
    renderWithProviders(<AdminAuditLogsPage />);
    await screen.findByText("Chat query completed");
    press("More filters");
    type("Severity", "critical");
    type("Action type", "auth.login.succeeded");
    type("Person", " a@x.test ");
    type("Resource ID", "   ");
    m.list.mockResolvedValue({ items: [], total: 0 });
    press("Apply filters");
    await waitFor(() =>
      expect(lastQuery()).toMatchObject({
        severity: "critical",
        action: "auth.login.succeeded",
        actor: "a@x.test",
      }),
    );
    expect(lastQuery()).not.toHaveProperty("resource_id");
    expect(await screen.findByText("Nothing matches")).toBeInTheDocument();
    press("More filters (3)");
    expect(screen.getByLabelText("Person")).toHaveValue("a@x.test");
    fireEvent.click(screen.getAllByRole("button", { name: "Cancel" })[0]);
    press("Remove extra filters");
    await waitFor(() => expect(lastQuery()).not.toHaveProperty("actor"));
  });

  it("shows problems, unknown results and an empty period", async () => {
    m.list.mockResolvedValue({
      items: [
        event({ result: "failure" }),
        event({
          audit_log_id: "a2",
          user_id: null,
          metadata: {},
          result: null,
          severity: "info",
          ip_address: "10.0.0.1",
        }),
      ],
      total: 2,
    });
    const { unmount } = renderWithProviders(<AdminAuditLogsPage />);
    const table = within(await screen.findByRole("table"));
    expect(await table.findByText("Failure")).toBeInTheDocument();
    expect(table.getByText("Unknown")).toBeInTheDocument();
    expect(table.getByText("System")).toBeInTheDocument();
    press("Columns");
    fireEvent.click(screen.getByLabelText("Severity"));
    fireEvent.click(screen.getByLabelText("IP address"));
    expect(table.getByText("10.0.0.1")).toBeInTheDocument();
    expect(table.getByText("info")).toBeInTheDocument();
    unmount();
    m.list.mockResolvedValue({ items: [], total: 0 });
    renderWithProviders(<AdminAuditLogsPage />);
    expect(await screen.findByText("Nothing matches")).toBeVisible();
  });

  it("shows an error with retry, and a missing endpoint in words", async () => {
    m.list.mockRejectedValue(apiError(500));
    const { unmount } = renderWithProviders(<AdminAuditLogsPage />);
    const retry = await screen.findByRole("button", { name: "Retry" });
    m.list.mockResolvedValue({ items: [event()], total: 1 });
    fireEvent.click(retry);
    expect(await screen.findByText("Chat query completed")).toBeVisible();
    unmount();
    m.list.mockRejectedValue(apiError(404));
    renderWithProviders(<AdminAuditLogsPage />);
    expect(
      await screen.findByText("This installation does not offer the audit log"),
    ).toBeInTheDocument();
  });

  it("shows one event without secrets", async () => {
    m.list.mockResolvedValue({
      items: [
        event({
          metadata: {
            authorization: "Bearer test-token",
            before: { role: "member" },
            after: { role: "admin" },
            changed_fields: ["role", "name"],
          },
        }),
        event({
          audit_log_id: "a2",
          action: "system.cleanup",
          user_id: null,
          resource_type: null,
          resource_id: null,
          request_id: null,
          result: null,
          severity: "warning",
          metadata: {},
        }),
      ],
      total: 2,
    });
    renderWithProviders(<AdminAuditLogsPage />);
    fireEvent.click(await screen.findByText("Chat query completed"));
    const drawer = within(screen.getByRole("dialog"));
    expect(drawer.getByText("role, name")).toBeInTheDocument();
    expect(drawer.getByRole("region", { name: "Before" })).toHaveTextContent(
      "member",
    );
    expect(drawer.getByRole("region", { name: "After" })).toHaveTextContent(
      "admin",
    );
    expect(
      drawer.getByRole("link", { name: "Open chat session" }),
    ).toHaveAttribute("href", "/chat?session_id=s1");
    expect(drawer.getByText("chat.query.completed")).toBeInTheDocument();
    expect(drawer.getByText("chat_session / s1")).toBeInTheDocument();
    expect(drawer.getByText(/\[redacted\]/)).toBeInTheDocument();
    expect(screen.queryByText(/test-token/)).toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    fireEvent.click(screen.getByText("System cleanup"));
    const second = within(screen.getByRole("dialog"));
    expect(second.queryByRole("link")).toBeNull();
    expect(second.queryByRole("region")).toBeNull();
    expect(second.getByText("Unknown")).toBeInTheDocument();
  });

  it("downloads the filtered events and shows a failure", async () => {
    const createObjectURL = vi.fn(() => "blob:x");
    vi.stubGlobal(
      "URL",
      Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }),
    );
    m.download.mockRejectedValueOnce(apiError(500, "Too many events"));
    renderWithProviders(<AdminAuditLogsPage />);
    await screen.findByText("Chat query completed");
    press("Export CSV");
    expect(await screen.findByText("Too many events")).toBeInTheDocument();
    press("Dismiss");
    await waitFor(() =>
      expect(screen.queryByText("Too many events")).toBeNull(),
    );
    let finish = (_file: Blob) => {};
    m.download.mockReturnValue(
      new Promise<Blob>((resolve) => (finish = resolve)),
    );
    press("Export JSON");
    // One download at a time.
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Export CSV" })).toBeDisabled(),
    );
    finish(new Blob(["x"]));
    await waitFor(() => expect(createObjectURL).toHaveBeenCalled());
    const [format, filters] = m.download.mock.lastCall ?? [];
    expect(format).toBe("json");
    expect(filters).toMatchObject({ organization_id: "org-1" });
    expect(filters).not.toHaveProperty("limit");
  });

  it("hides the export when the installation turned it off", async () => {
    m.exports = false;
    renderWithProviders(<AdminAuditLogsPage />);
    await screen.findByText("Chat query completed");
    expect(screen.queryByRole("button", { name: /Export/ })).toBeNull();
  });
});
