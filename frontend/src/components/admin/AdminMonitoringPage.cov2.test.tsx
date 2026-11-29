import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminMonitoringPage } from "@/components/admin/AdminMonitoringPage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  docs: vi.fn(),
  audit: vi.fn(),
  usage: vi.fn(),
  notes: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/lib/api/documents", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/documents")>()),
  listDocuments: (q: unknown) => m.docs(q),
}));
vi.mock("@/lib/api/admin-usage", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/admin-usage")>()),
  listAuditLogs: (q: unknown) => m.audit(q),
  getUsageSummary: (q: unknown) => m.usage(q),
}));
vi.mock("@/lib/api/notifications", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/notifications")>()),
  getTopBarNotifications: (e: string) => m.notes(e),
}));

const originalEnv = { ...process.env };

function apiError(status: number) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `m${status}`,
    details: null,
    requestId: null,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

function ev(
  id: string,
  action: string,
  metadata: Record<string, unknown> = {},
  over = {},
) {
  return {
    audit_log_id: id,
    organization_id: "o",
    user_id: "u",
    action,
    resource_type: "x",
    resource_id: null,
    request_id: "r",
    metadata,
    created_at: "2026-05-20T08:00:00Z",
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminMonitoringPage />
    </QueryClientProvider>,
  );
}

const emptyUsage = { totals: {} };

beforeEach(() => {
  vi.clearAllMocks();
  process.env = { ...originalEnv };
  for (const k of Object.keys(process.env)) {
    if (
      k.startsWith("NEXT_PUBLIC_") &&
      /(MONITORING|SENTRY|LOGS|METRICS|TRACING|TOPBAR)/.test(k)
    ) {
      delete process.env[k];
    }
  }
  m.role = "admin";
  m.docs.mockResolvedValue({ items: [], total: 0 });
  m.audit.mockResolvedValue({ items: [] });
  m.usage.mockResolvedValue(emptyUsage);
});

afterEach(() => {
  process.env = { ...originalEnv };
});

describe("AdminMonitoringPage cov2", () => {
  it("renders empty states when nothing is configured", async () => {
    renderPage();
    await screen.findByText("No failed document jobs in the selected window.");
    expect(
      screen.getByText("No high-risk chat or evaluation events in this range."),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Aggregation feed is not configured for this deployment.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText("External observability links are not configured."),
    ).toBeInTheDocument();
    expect(m.notes).not.toHaveBeenCalled();
    expect(
      screen.getByText("Chat events below confidence 65%."),
    ).toBeInTheDocument();
    expect(screen.getByText("Chat events above 2000 ms.")).toBeInTheDocument();
    const dl = screen.getByText("Tracked events").closest("div");
    expect(within(dl as HTMLElement).getByText("0")).toBeInTheDocument();
  });

  it("classifies audit events using configured thresholds", async () => {
    process.env.NEXT_PUBLIC_MONITORING_LOW_CONFIDENCE_THRESHOLD = "0.5";
    process.env.NEXT_PUBLIC_MONITORING_HIGH_LATENCY_MS_THRESHOLD = "100";
    process.env.NEXT_PUBLIC_ADMIN_MONITORING_URL = "https://mon.example.com";
    process.env.NEXT_PUBLIC_SENTRY_URL = "/internal/sentry";
    process.env.NEXT_PUBLIC_LOGS_URL = "javascript:alert(1)";
    process.env.NEXT_PUBLIC_METRICS_URL = "   ";
    m.docs.mockResolvedValue({
      items: [
        {
          document_id: "d 1",
          filename: "old.pdf",
          error_message: null,
          updated_at: "2026-05-01T00:00:00Z",
        },
        {
          document_id: "d2",
          filename: "new.pdf",
          error_message: "Boom",
          updated_at: "2026-05-02T00:00:00Z",
        },
        {
          document_id: "d3",
          filename: "bad-date.pdf",
          error_message: "x",
          updated_at: "garbage",
        },
      ],
      total: 3,
    });
    m.audit.mockResolvedValue({
      items: [
        ev("e1", "evaluations.run.failed", {}, { resource_id: "run-9" }),
        ev("e2", "evaluation.finished", { statusCode: "502" }),
        ev("e3", "evaluation.finished", { http_status: 200 }),
        ev("e4", "evaluation.finished", { status_code: "abc" }),
        ev("l1", "chat.low_confidence"),
        ev("l2", "query.done", { answer_confidence: "0.1" }),
        ev("l3", "query.done", { confidence: 0.9 }),
        ev("l4", "chat.done", { confidence: "n/a" }),
        ev("h1", "chat.high_latency"),
        ev("h2", "query.done", { duration_ms: 500 }),
        ev("h3", "query.done", { latency_ms: 5 }),
        ev("h4", "document.upload", { confidence: 0.01, latency_ms: 9999 }),
      ],
    });
    renderPage();
    await screen.findByText("new.pdf");
    const metric = (title: string) =>
      screen.getByText(title).closest("article") as HTMLElement;
    expect(
      within(metric("Failed document jobs")).getByText("3"),
    ).toBeInTheDocument();
    expect(
      within(metric("Failed document jobs")).getByText("Critical"),
    ).toBeInTheDocument();
    expect(
      within(metric("Failed evaluation runs")).getByText("2"),
    ).toBeInTheDocument();
    expect(
      within(metric("Failed evaluation runs")).getByText("High"),
    ).toBeInTheDocument();
    expect(
      within(metric("Low-confidence events")).getByText("2"),
    ).toBeInTheDocument();
    expect(
      within(metric("High-latency events")).getByText("2"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Chat events below confidence 50%."),
    ).toBeInTheDocument();
    expect(screen.getByText("Chat events above 100 ms.")).toBeInTheDocument();
    expect(
      screen.getByText("Evaluation run run-9 failed."),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Evaluation run failed.").length).toBe(1);
    expect(screen.getByText("Document processing failed.")).toBeInTheDocument();
    const docLinks = screen.getAllByRole("link", { name: "View document" });
    expect(docLinks.map((l) => l.getAttribute("href"))).toContain(
      "/documents/d%201",
    );
    // external vs internal observability links
    const mon = screen.getByRole("link", { name: "Monitoring dashboard" });
    expect(mon).toHaveAttribute("target", "_blank");
    expect(mon).toHaveAttribute("rel", "noreferrer noopener");
    const sentry = screen.getByRole("link", { name: "Sentry" });
    expect(sentry).not.toHaveAttribute("target");
    expect(screen.queryByRole("link", { name: "Logs" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Metrics" })).toBeNull();
  });

  it("falls back to default thresholds for unparseable env values", async () => {
    process.env.NEXT_PUBLIC_MONITORING_LOW_CONFIDENCE_THRESHOLD = "nope";
    process.env.NEXT_PUBLIC_MONITORING_HIGH_LATENCY_MS_THRESHOLD = "nah";
    renderPage();
    await screen.findByText("Chat events below confidence 65%.");
    expect(screen.getByText("Chat events above 2000 ms.")).toBeInTheDocument();
  });

  it("shows telemetry totals and risk signal cards with open links", async () => {
    m.usage.mockResolvedValue({
      totals: {
        avg_latency_ms: 1200,
        avg_confidence: 0.82,
        cost_usd: 3.5,
        event_count: 42,
      },
    });
    m.audit.mockResolvedValue({
      items: [ev("l1", "chat.low_confidence")],
    });
    renderPage();
    await screen.findByText("Open related page");
    expect(screen.getByText("42")).toBeInTheDocument();
    expect(screen.getByText("Low-confidence chat answer")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open related page" }),
    ).toHaveAttribute("href", "/chat");
  });

  it("renders the notifications feed with and without optional fields", async () => {
    process.env.NEXT_PUBLIC_TOPBAR_NOTIFICATIONS_URL = "/notifications";
    m.notes.mockResolvedValue({
      items: [
        {
          id: "n1",
          title: "Job failed",
          severity: "high",
          message: "details",
          created_at: "2026-05-20T09:00:00Z",
        },
        {
          id: "n2",
          title: "Plain",
          severity: "info",
          message: null,
          created_at: null,
        },
      ],
    });
    renderPage();
    await screen.findByText("Job failed");
    expect(m.notes).toHaveBeenCalledWith("/notifications");
    expect(screen.getByText("details")).toBeInTheDocument();
    expect(screen.getByText("Plain")).toBeInTheDocument();
    expect(screen.getByText("available")).toBeInTheDocument();
  });

  it("shows an empty feed, an unavailable feed and a retryable feed error", async () => {
    const user = userEvent.setup();
    process.env.NEXT_PUBLIC_TOPBAR_NOTIFICATIONS_URL = "/notifications";
    m.notes.mockResolvedValueOnce({ items: [] });
    const first = renderPage();
    await screen.findByText("No current alerts in the feed.");
    first.unmount();

    m.notes.mockRejectedValueOnce(apiError(404));
    const second = renderPage();
    await screen.findByText("Monitoring feed endpoint is unavailable.");
    second.unmount();

    m.notes.mockRejectedValueOnce(apiError(500));
    renderPage();
    await screen.findByText("user-500");
    m.notes.mockResolvedValue({ items: [] });
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await screen.findByText("No current alerts in the feed.");
  });

  it.each([
    ["docs", "user-500"],
    ["audit", "user-502"],
    ["usage", "user-503"],
  ])("retries the %s query from its own section", async (which, text) => {
    const user = userEvent.setup();
    const target =
      which === "docs" ? m.docs : which === "audit" ? m.audit : m.usage;
    target.mockRejectedValueOnce(
      apiError(which === "docs" ? 500 : which === "audit" ? 502 : 503),
    );
    renderPage();
    await screen.findAllByText(text);
    const retries = screen.getAllByRole("button", { name: /retry|try again/i });
    expect(retries).toHaveLength(2);
    await user.click(retries[1]);
    await waitFor(() => expect(target.mock.calls.length).toBe(2));
    await waitFor(() => expect(screen.queryByText(text)).toBeNull());
  });

  it("retries every failing query from the overview error", async () => {
    const user = userEvent.setup();
    m.docs.mockRejectedValueOnce(apiError(500));
    m.audit.mockRejectedValueOnce(apiError(502));
    m.usage.mockRejectedValueOnce(apiError(503));
    renderPage();
    await screen.findAllByText("user-503");
    const retries = screen.getAllByRole("button", { name: /retry|try again/i });
    expect(retries).toHaveLength(4);
    await user.click(retries[0]);
    await waitFor(() => expect(m.docs.mock.calls.length).toBe(2));
    expect(m.usage.mock.calls.length).toBe(2);
    expect(m.audit.mock.calls.length).toBe(2);
  });

  it("shows N/A for a failed document without a timestamp", async () => {
    m.docs.mockResolvedValue({
      items: [
        {
          document_id: "d",
          filename: "f.pdf",
          error_message: "e",
          updated_at: "",
        },
      ],
      total: 1,
    });
    renderPage();
    await screen.findByText("f.pdf");
    const item = screen.getByText("f.pdf").closest("li") as HTMLElement;
    expect(within(item).getByText("N/A")).toBeInTheDocument();
  });

  it("shows loading placeholders while queries are pending", () => {
    m.docs.mockReturnValue(new Promise(() => {}));
    m.audit.mockReturnValue(new Promise(() => {}));
    m.usage.mockReturnValue(new Promise(() => {}));
    renderPage();
    expect(
      screen.getByText("Loading monitoring signals..."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Loading failed document jobs..."),
    ).toBeInTheDocument();
    expect(screen.getByText("Loading risk signals...")).toBeInTheDocument();
    expect(
      screen.getByText("Loading telemetry metrics..."),
    ).toBeInTheDocument();
  });

  it("shows the feed loading state", () => {
    process.env.NEXT_PUBLIC_TOPBAR_NOTIFICATIONS_URL = "/notifications";
    m.notes.mockReturnValue(new Promise(() => {}));
    renderPage();
    expect(screen.getByText("Loading monitoring feed...")).toBeInTheDocument();
  });

  it("restricts non-admin roles", () => {
    m.role = "member";
    renderPage();
    expect(screen.getByText("Admin monitoring restricted")).toBeInTheDocument();
    expect(m.docs).not.toHaveBeenCalled();
  });
});
