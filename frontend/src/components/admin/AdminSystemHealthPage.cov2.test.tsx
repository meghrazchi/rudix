import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSystemHealthPage } from "@/components/admin/AdminSystemHealthPage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  health: vi.fn(),
  ready: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/lib/realtime/polling", () => ({
  useRealtimeAwareInterval: () => false,
}));
vi.mock("@/lib/api/health", () => ({
  getHealth: () => m.health(),
  getReadiness: () => m.ready(),
}));

function dep(over: Record<string, unknown> = {}) {
  return { ok: true, detail: "Connected", metadata: {}, ...over };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminSystemHealthPage />
    </QueryClientProvider>,
  );
}

const card = (label: string) =>
  screen.getAllByLabelText(`${label} dependency card`)[0];

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.health.mockResolvedValue({
    status: "ok",
    timestamp: "2026-05-18T10:00:00Z",
    dependencies: {},
    failed_dependencies: [],
  });
  m.ready.mockResolvedValue({
    status: "ready",
    timestamp: "2026-05-18T10:00:00Z",
    dependencies: {},
    failed_dependencies: [],
  });
});

afterEach(() => {
  vi.resetModules();
  delete process.env.NEXT_PUBLIC_ADMIN_HEALTH_REFRESH_INTERVAL_MS;
});

describe("AdminSystemHealthPage cov2", () => {
  it("maps dependency aliases, sanitizes metadata and states", async () => {
    m.health.mockResolvedValue({
      status: "degraded",
      timestamp: "not-a-date",
      dependencies: {
        Database: dep({
          metadata: {
            latency_ms: 12,
            long: "x".repeat(130),
            plain: " ok ",
            nested: { a: 1 },
            api_key: "sk-secret",
            Token: "t",
            extra_seventh: "dropped",
          },
        }),
        cache: dep({ ok: false, detail: "  ", metadata: null }),
        "rabbit-mq": dep({ ok: false, detail: "timeout" }),
        blob: dep({
          detail: null,
          metadata: {
            flag: true,
            off: false,
            nan: Number.NaN,
            nothing: null,
            blank: "   ",
          },
        }),
      },
      failed_dependencies: ["redis", "rabbitmq"],
    });
    renderPage();
    await screen.findAllByText("Updated: not-a-date");
    const pg = within(card("PostgreSQL"));
    expect(pg.getByText("Healthy")).toHaveClass("bg-emerald-100");
    expect(pg.getByText("12")).toBeInTheDocument();
    const minio = within(card("MinIO"));
    expect(minio.getByText("true")).toBeInTheDocument();
    expect(minio.getByText("false")).toBeInTheDocument();
    expect(minio.getAllByText("-")).toHaveLength(3);
    expect(pg.getByText(`${"x".repeat(117)}...`)).toBeInTheDocument();
    expect(pg.getByText("ok")).toBeInTheDocument();
    expect(pg.getAllByText("[redacted]")).toHaveLength(3);
    expect(pg.queryByText("dropped")).toBeNull();
    const redis = within(card("Redis"));
    expect(redis.getByText("Degraded")).toHaveClass("bg-rose-100");
    expect(redis.getByText("No detail provided.")).toBeInTheDocument();
    expect(within(card("RabbitMQ")).getByText("timeout")).toBeInTheDocument();
    expect(
      within(card("MinIO")).getByText("No detail provided."),
    ).toBeInTheDocument();
    const qdrant = within(card("Qdrant"));
    expect(qdrant.getByText("Unavailable")).toHaveClass("bg-slate-200");
    expect(qdrant.getByText("Not reported by backend.")).toBeInTheDocument();
    expect(screen.getAllByText("Degraded")[0]).toHaveClass("bg-rose-100");
    expect(screen.getByText(/Failed dependencies:/)).toBeInTheDocument();
    expect(screen.getByText("Ready")).toHaveClass("bg-emerald-100");
  });

  it("renders unknown statuses, missing dependencies and timestamps", async () => {
    m.health.mockResolvedValue({ status: "weird" });
    m.ready.mockResolvedValue({ status: null, timestamp: null });
    renderPage();
    await screen
      .findByText("Unknown", { selector: "span.bg-slate-200" })
      .catch(() => null);
    await waitFor(() =>
      expect(screen.getAllByText("Updated: N/A")).toHaveLength(2),
    );
    expect(
      screen.getAllByText("All reported dependencies are healthy."),
    ).toHaveLength(2);
    expect(screen.getAllByText("Unknown").length).toBeGreaterThan(0);
  });

  it("shows loading and error states with section retries", async () => {
    const user = userEvent.setup();
    m.health.mockRejectedValueOnce(
      new ApiClientError({
        status: 503,
        code: "unknown_error" as never,
        message: "m",
        details: null,
        requestId: null,
        userMessage: "health down",
        actionMessage: null,
        retryable: false,
      }),
    );
    m.ready.mockReturnValueOnce(new Promise(() => {}));
    renderPage();
    expect(
      screen.getAllByText("Loading health status...").length,
    ).toBeGreaterThan(0);
    await screen.findByText("health down");
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await waitFor(() => expect(m.health).toHaveBeenCalledTimes(2));
  });

  it("retries the readiness section and refreshes both checks", async () => {
    const user = userEvent.setup();
    m.ready.mockRejectedValueOnce(new Error("ready down"));
    renderPage();
    await screen.findByText("ready down");
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await waitFor(() => expect(m.ready).toHaveBeenCalledTimes(2));
    await user.click(screen.getByRole("button", { name: "Refresh checks" }));
    await waitFor(() => expect(m.health).toHaveBeenCalledTimes(2));
    expect(m.ready).toHaveBeenCalledTimes(3);
  });

  it("shows the refreshing label and disabled auto-refresh by default", async () => {
    const user = userEvent.setup();
    renderPage();
    expect(screen.getByText("Auto-refresh: disabled")).toBeInTheDocument();
    await screen.findAllByText("All reported dependencies are healthy.");
    m.health.mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: "Refresh checks" }));
    expect(
      await screen.findByRole("button", { name: "Refreshing..." }),
    ).toBeDisabled();
  });

  it("restricts non-admin users", () => {
    m.role = "member";
    renderPage();
    expect(screen.getByText("Admin health restricted")).toBeInTheDocument();
    expect(m.health).not.toHaveBeenCalled();
  });

  describe("refresh interval configuration", () => {
    async function loadWith(value: string) {
      process.env.NEXT_PUBLIC_ADMIN_HEALTH_REFRESH_INTERVAL_MS = value;
      vi.resetModules();
      const rtl = await import("@testing-library/react");
      const rq = await import("@tanstack/react-query");
      const mod = await import("@/components/admin/AdminSystemHealthPage");
      const qc = new rq.QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      rtl.render(
        <rq.QueryClientProvider client={qc}>
          <mod.AdminSystemHealthPage />
        </rq.QueryClientProvider>,
      );
      return rtl.screen;
    }

    it.each([
      ["30000", "Auto-refresh: 30s"],
      ["400", "Auto-refresh: 1s"],
      ["abc", "Auto-refresh: disabled"],
      ["-5", "Auto-refresh: disabled"],
      ["   ", "Auto-refresh: disabled"],
    ])("parses %j", async (raw, label) => {
      const s = await loadWith(raw);
      expect(await s.findByText(label)).toBeInTheDocument();
    });
  });
});
