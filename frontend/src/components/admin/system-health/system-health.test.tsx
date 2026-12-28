import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminMonitoringPage } from "@/components/admin/AdminMonitoringPage";
import { AdminObservabilityPage } from "@/components/admin/AdminObservabilityPage";
import { AdminSystemHealthPage } from "@/components/admin/AdminSystemHealthPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/system/health",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

const FIGURES = "/admin/observability";
const PROVIDERS = "/admin/provider-observability";
const figures = (over: Record<string, object> = {}) => ({
  api_metrics: {
    total_requests: 1000,
    error_rate: 0.004,
    avg_latency_ms: 180,
    p95_latency_ms: 920,
    ...over.api,
  },
  llm_metrics: {
    total_events: 400,
    error_rate: 0.01,
    avg_latency_ms: 2100,
    top_models: [{ model_name: "gpt-x", event_count: 390, error_count: 4 }],
    ...over.ai,
  },
  indexing_metrics: {
    total_jobs: 50,
    succeeded_jobs: 49,
    failed_jobs: 1,
    in_progress_jobs: 0,
    success_rate: 0.98,
    ...over.jobs,
  },
  storage_metrics: {
    total_documents: 100,
    indexed_documents: 95,
    failed_documents: 1,
    pending_documents: 4,
    total_chunks: 5000,
    ...over.storage,
  },
});
const provider = (over: Record<string, unknown> = {}) => ({
  provider_key: "anthropic",
  total_events: 300,
  failed_events: 36,
  failure_rate: 0.12,
  timed_out_events: 0,
  timeout_rate: 0,
  fallback_events: 0,
  fallback_rate: null,
  retry_events: 3,
  retry_rate: 0.01,
  avg_retry_count: 0.041,
  avg_latency_ms: 3000,
  p95_latency_ms: 9100,
  slo_suggestions: [
    ["failure_rate", 0.12, 0.05, "ratio", "Too many failures"],
    ["queue_ms", 4000, 1000, "ms", "Long queue"],
  ].map(([metric, current_value, suggested_threshold, unit, rationale]) => ({
    metric,
    current_value,
    suggested_threshold,
    unit,
    rationale,
  })),
  ...over,
});
const facts = (list: HTMLElement) =>
  Object.fromEntries(
    within(list)
      .getAllByRole("term")
      .map((term) => [term.textContent, term.nextSibling?.textContent]),
  );
const rowsOf = (name: string) =>
  within(screen.getByRole("table", { name }))
    .getAllByRole("row")
    .slice(1)
    .map((row) => row.textContent);

beforeEach(() => {
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  api.current = createFakeApi();
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.useRealTimers();
});

describe("system health overview", () => {
  const render = (role: AppRole = "admin") =>
    renderWithProviders(<AdminObservabilityPage />, {
      session: testSession(role),
    });

  it("says that all is well and shows the figures of the period", async () => {
    api.current.reply({
      [FIGURES]: figures(),
      [PROVIDERS]: {
        providers: [
          provider(),
          provider({
            provider_key: "openai",
            failure_rate: 0,
            retry_rate: null,
            avg_retry_count: null,
            p95_latency_ms: null,
            avg_latency_ms: null,
            slo_suggestions: [],
          }),
        ],
        credential_source_breakdown: { organization: 290 },
      },
    });
    render();
    expect(
      await screen.findByText("Everything works as it should."),
    ).toBeInTheDocument();
    expect(api.current.callsTo(FIGURES)[0].query).toEqual({
      from: "2026-11-26",
      to: "2026-12-25",
    });
    expect(screen.getByText("0.4%")).toBeInTheDocument();
    expect(screen.getByText("0.2 sec")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Failed processing/ }),
    ).toHaveAttribute("href", "/admin/sources/processing?tab=failed");
    expect(facts(document.querySelector("dl") as HTMLElement)).toMatchObject({
      Requests: "1,000",
      "Slowest 5% take longer than": "0.9 sec",
    });
    expect(rowsOf("Most used models")).toEqual(["gpt-x3904"]);
    await screen.findByText("anthropic");
    expect(rowsOf("AI providers")).toEqual([
      "anthropic30012%0%-9.1 sec",
      "openai3000%0%--",
    ]);
    expect(screen.getByText("Organization key")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "anthropic" }));
    const drawer = within(screen.getByRole("dialog"));
    expect(
      facts(screen.getByRole("dialog").querySelector("dl") as HTMLElement),
    ).toEqual({
      Calls: "300",
      Failed: "36 (12%)",
      "Took too long": "0 (0%)",
      "Other model used": "0",
      "Tried again": "3 (1%)",
      "Tries again per call": "0.04",
      "Time per call": "3 sec",
      "Slowest 5%": "9.1 sec",
    });
    expect(
      drawer.getByText("Failed: 12%, better at most 5%"),
    ).toBeInTheDocument();
    expect(
      drawer.getByText("queue_ms: 4 sec, better at most 1 sec"),
    ).toBeInTheDocument();
    fireEvent.click(drawer.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: "openai" }));
    expect(screen.queryByText("Worth watching")).toBeNull();
  });

  it("names what fails too often", async () => {
    api.current.reply({
      [FIGURES]: figures({
        api: { error_rate: 0.06 },
        ai: { error_rate: 0.2, top_models: [] },
        jobs: { success_rate: 0.5 },
        storage: { failed_documents: 20 },
      }),
      [PROVIDERS]: { providers: [], credential_source_breakdown: {} },
    });
    render();
    const problems = await screen.findByRole("list", { name: "Problems" });
    expect(
      within(problems)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual([
      "6% of the requests to Rudix fail.",
      "20% of the calls to AI models fail.",
      "50% of the processing jobs for documents fail.",
      "20% of all documents could not be processed.",
    ]);
    expect(screen.queryByText("Most used models")).toBeNull();
    expect(
      await screen.findByText("No calls to AI providers yet"),
    ).toBeInTheDocument();
  });

  it("does not invent figures and tries again", async () => {
    api.current.reply({
      [FIGURES]: figures({
        api: { error_rate: null, avg_latency_ms: null, p95_latency_ms: null },
        ai: { error_rate: null, avg_latency_ms: null, top_models: [] },
        jobs: { success_rate: null },
        storage: { total_documents: 0 },
      }),
      [PROVIDERS]: apiFailure(500),
    });
    render();
    expect(
      await screen.findByText("Nothing was measured in this period yet."),
    ).toBeInTheDocument();
    expect(screen.getAllByText("No data yet")).toHaveLength(4);
    api.current.reply({
      [PROVIDERS]: { providers: [provider()], credential_source_breakdown: {} },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("anthropic")).toBeInTheDocument();
    api.current.reply({ [FIGURES]: apiFailure(500) });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [FIGURES]: apiFailure(403) });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Only for owners and admins"),
    ).toBeInTheDocument();
  });
});

describe("speed and errors", () => {
  const LOG = "/admin/audit-logs";
  const USAGE = "/admin/usage";
  const FAILED = "/documents";
  const event = (id: string, action: string, metadata: object = {}) => ({
    audit_log_id: id,
    action,
    metadata,
    resource_id: null,
    created_at: `2026-12-24T0${id}:00:00Z`,
  });
  const totals = {
    avg_latency_ms: 2300,
    avg_confidence: 0.8,
    cost_usd: 12.5,
    event_count: 420,
  };
  const reply = (events: object[], documents: object[] = []) =>
    api.current.reply({
      [LOG]: { items: events, total: events.length },
      [USAGE]: { totals, series: [] },
      [FAILED]: { items: documents, total: documents.length },
    });
  const render = () =>
    renderWithProviders(<AdminMonitoringPage />, {
      session: testSession("admin"),
    });

  it("lists failed documents, tests, slow and weak answers", async () => {
    reply(
      [
        event("1", "evaluation.run.failed"),
        event("2", "evaluation.run", { http_status: "502" }),
        event("3", "evaluation.run"),
        event("4", "chat.query", { confidence: 0.4, latency_ms: 9000 }),
        event("5", "chat.query", { confidence: 0.9, latency_ms: 100 }),
        event("6", "query.low_confidence"),
        event("7", "chat.high_latency"),
        event("8", "user.login", { latency_ms: 9000 }),
      ],
      [
        ["d/1", "Plan.pdf", "Text missing", "2026-12-24T11:00:00Z"],
        ["d2", "Old.pdf", null, "2026-12-23T11:00:00Z"],
      ].map(([document_id, filename, error_message, updated_at]) => ({
        document_id,
        filename,
        error_message,
        updated_at,
      })),
    );
    render();
    await screen.findByText("Plan.pdf");
    expect(rowsOf("Latest problems")).toEqual([
      "Plan.pdfText missing23 hours ago",
      "Slow answerchat.high_latencyyesterday",
      "Weak answerquery.low_confidenceyesterday",
      "Weak answerchat.queryyesterday",
      "Slow answerchat.queryyesterday",
      "Test run failedevaluation.runyesterday",
      "Test run failedevaluation.run.failedyesterday",
      "Old.pdfDocument not processed2 days ago",
    ]);
    expect(screen.getByRole("link", { name: "Plan.pdf" })).toHaveAttribute(
      "href",
      "/documents/d%2F1",
    );
    for (const label of [
      "Failed documents",
      "Answers slower than 2 sec",
      "Answers below 65% confidence",
      "Failed test runs",
    ]) {
      expect(screen.getByText(label).parentElement?.textContent).toContain("2");
    }
    expect(screen.getAllByText(/^Not set up\./)).toHaveLength(2);
  });

  it("uses the limits, tools and alerts of the deployment", async () => {
    vi.stubEnv("NEXT_PUBLIC_MONITORING_LOW_CONFIDENCE_THRESHOLD", "0.3");
    vi.stubEnv("NEXT_PUBLIC_MONITORING_HIGH_LATENCY_MS_THRESHOLD", "10000");
    vi.stubEnv("NEXT_PUBLIC_SENTRY_URL", "https://sentry.example.com");
    vi.stubEnv("NEXT_PUBLIC_LOGS_URL", "/logs");
    vi.stubEnv("NEXT_PUBLIC_METRICS_URL", "javascript:alert(1)");
    vi.stubEnv("NEXT_PUBLIC_TOPBAR_NOTIFICATIONS_URL", "/alerts");
    reply([event("4", "chat.query", { confidence: 0.4, latency_ms: 9000 })]);
    api.current.reply({
      [USAGE]: { totals: { cost_usd: 0, event_count: 0 }, series: [] },
      "/alerts": apiFailure(500),
    });
    render();
    expect(await screen.findByText("No problems")).toBeInTheDocument();
    expect(screen.getByText("Answers slower than 10 sec")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sentry" })).toHaveAttribute(
      "target",
      "_blank",
    );
    expect(screen.getByRole("link", { name: "Logs" })).not.toHaveAttribute(
      "target",
    );
    expect(screen.queryByRole("link", { name: "Metrics" })).toBeNull();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({
      "/alerts": {
        items: [
          {
            id: "a",
            title: "Budget used",
            message: "80% spent",
            created_at: "2026-12-25T09:00:00Z",
          },
          { id: "b", title: "Job failed", message: null, created_at: null },
        ],
      },
    });
    fireEvent.click(retry);
    expect(await screen.findByText("Budget used")).toBeInTheDocument();
    expect(screen.getByText(/80% spent/)).toHaveTextContent("1 hour ago");
    api.current.reply({ "/alerts": { items: [] } });
  });

  it("says when there are no alerts", async () => {
    vi.stubEnv("NEXT_PUBLIC_TOPBAR_NOTIFICATIONS_URL", "/alerts");
    reply([]);
    api.current.reply({ "/alerts": {} });
    render();
    expect(await screen.findByText("No alerts right now.")).toBeInTheDocument();
  });

  it("offers each failed part again", async () => {
    render();
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Try again" })).toHaveLength(
        4,
      ),
    );
    reply([event("7", "chat.high_latency")]);
    for (const button of screen.getAllByRole("button", {
      name: /^(Try again|Retry)$/,
    })) {
      fireEvent.click(button);
    }
    expect(await screen.findByText("Slow answer")).toBeInTheDocument();
  });

  it("asks for nothing without access", () => {
    renderWithProviders(<AdminMonitoringPage />, {
      session: testSession("member"),
    });
    expect(screen.getByText("Only for owners and admins")).toBeInTheDocument();
    expect(api.current.calls).toHaveLength(0);
  });
});

describe("components", () => {
  const render = () =>
    renderWithProviders(<AdminSystemHealthPage />, {
      session: testSession("admin"),
    });
  const parts = (dependencies?: object, failed_dependencies?: string[]) => ({
    status: "ok",
    timestamp: "2026-12-25T09:00:00Z",
    dependencies,
    failed_dependencies,
  });

  it("puts the failing parts first and hides secrets", async () => {
    api.current.reply({
      "/health": { status: "ok" },
      "/ready": parts(
        {
          postgres: { ok: true, metadata: { dsn: "postgresql://db/rudix" } },
          redis: { ok: false, detail: "redis_unreachable" },
          openai_config: {
            ok: false,
            detail: "openai_api_key_missing",
            metadata: {
              api_key_set: "sk-123",
              nested: { a: 1 },
              llm_model: null,
              note: "x".repeat(130),
            },
          },
          other: { ok: true, metadata: {} },
        },
        ["redis", "openai_config"],
      ),
    });
    render();
    expect(
      await screen.findByText("2 components do not work."),
    ).toBeInTheDocument();
    expect(rowsOf("Components")).toEqual([
      "RedisLimits and short-term dataDoes not answer",
      `AI model settingsThe API key is missingapi_key_set: hiddennested: hiddennote: ${"x".repeat(120)}...`,
      "PostgreSQLMain databaseWorksdsn: postgresql://db/rudix",
      "otherWorks",
    ]);
    expect(screen.getByText(/^Checked/)).toHaveTextContent(
      "Checked 1 hour ago",
    );
  });

  it("names the object storage once, without its deprecated name", async () => {
    const storage = { ok: false, detail: "x", metadata: {} };
    api.current.reply({
      "/health": { status: "ok" },
      "/ready": parts({ object_storage: storage, minio: storage }, [
        "object_storage",
        "minio",
      ]),
    });
    render();
    expect(
      await screen.findByText("1 component does not work."),
    ).toBeInTheDocument();
    expect(rowsOf("Components")).toEqual([
      "SeaweedFS / S3File storageDoes not answer",
    ]);
  });

  it("explains a required part that is down", async () => {
    api.current.reply({
      "/health": { status: "ok" },
      "/ready": apiFailure(503),
    });
    render();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "A required component does not answer.",
    );
    api.current.reply({ "/ready": parts() });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(
      await screen.findByText("Rudix runs and every component answers."),
    ).toBeInTheDocument();
  });

  it("tries again when the API does not answer", async () => {
    api.current.reply({ "/health": apiFailure(500), "/ready": parts() });
    render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ "/health": { status: "ok" } });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Rudix runs and every component answers."),
    ).toBeInTheDocument();
  });

  it("checks again on its own when the deployment asks for it", async () => {
    vi.stubEnv("NEXT_PUBLIC_ADMIN_HEALTH_REFRESH_INTERVAL_MS", "30000");
    vi.resetModules();
    const { AdminSystemHealthPage: Page } =
      await import("@/components/admin/AdminSystemHealthPage");
    const { renderWithProviders: renderFresh } = await import("@/test/render");
    api.current.reply({ "/health": { status: "ok" }, "/ready": parts() });
    renderFresh(<Page />, { session: testSession("admin") });
    expect(await screen.findByText(/again every 30 sec/)).toBeInTheDocument();
  });
});
