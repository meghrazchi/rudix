import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminQueryAnalyticsPage } from "@/components/admin/AdminQueryAnalyticsPage";
import { AdminTrustAnalyticsPage } from "@/components/admin/AdminTrustAnalyticsPage";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api, replace } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
  replace: vi.fn(),
}));
vi.mock("next/navigation", async (original) => ({
  ...(await original<object>()),
  usePathname: () => "/admin/insights/quality",
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));

const TRUST = "/admin/trust-analytics";
const SUMMARY = "/admin/query-analytics/summary";
const TRENDS = "/admin/query-analytics/trends";
const GAPS = "/admin/query-analytics/gaps";
const isNow = (call: { query: { to?: string } }) =>
  call.query.to === "2026-12-25";

const trust = (over: Record<string, unknown> = {}) => ({
  total_answers: 200,
  avg_confidence_score: 0.8,
  avg_citation_support_score: 0.9,
  avg_verification_support_score: 0.7,
  unsupported_claims_removed_total: 12,
  conflict_detection_rate: 0.05,
  trust_distribution: {
    high_count: 120,
    medium_count: 30,
    low_count: 20,
    warning_count: 10,
    not_found_count: 20,
  },
  warnings: {
    stale_source_count: 2,
    conflict_count: 9,
    ocr_count: 0,
    extraction_count: 0,
    processing_count: 0,
    evidence_quality_count: 0,
    citation_validation_failed_count: 0,
  },
  daily_trends: [
    {
      date: "2026-12-23",
      answer_count: 10,
      not_found_count: 1,
      high_trust_count: 6,
      avg_confidence_score: 0.8,
      avg_citation_support_score: null,
    },
    {
      date: "2026-12-24",
      answer_count: 0,
      not_found_count: 0,
      high_trust_count: 0,
    },
    {
      date: "2026-12-25",
      answer_count: 4,
      not_found_count: 2,
      high_trust_count: 1,
      avg_citation_support_score: 0.6,
    },
  ],
  langfuse: { enabled: true, traces_linked_count: 5 },
  telemetry_missing: false,
  ...over,
});

const session = testSession("admin");

beforeEach(() => {
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  api.current = createFakeApi();
});

describe("trust in answers", () => {
  const render = () =>
    renderWithProviders(<AdminTrustAnalyticsPage />, { session });

  it("shows shares, their change, and leaves days without answers out", async () => {
    api.current.reply({
      [TRUST]: (call: never) =>
        isNow(call) ? trust() : trust({ avg_confidence_score: 0.75 }),
    });
    render();
    fireEvent.change(screen.getByRole("combobox", { name: "Period" }), {
      target: { value: "7d" },
    });
    expect(replace.mock.calls[0][0]).toBe("/admin/insights/quality?period=7d");
    expect(await screen.findByText("+5 points")).toBeInTheDocument();
    expect(
      screen.getByText("90% answered, 60% with high trust."),
    ).toBeVisible();
    expect(screen.getByText("Most common: Sources disagree.")).toBeVisible();
    expect(screen.getByText("200 answers in this period.")).toBeVisible();
    expect(screen.getByText("5 traces linked")).toBeVisible();
    const scores = screen.getByRole("region", {
      name: "Confidence and sources over time",
    });
    fireEvent.click(
      within(scores).getByRole("button", { name: "Show as table" }),
    );
    expect(
      within(scores)
        .getAllByRole("row")
        .map((row) => row.textContent),
    ).toEqual([
      "DayAverage confidenceBacked by sources",
      "Dec 2380%-",
      "Dec 25-60%",
    ]);
  });

  it("invents nothing for missing measurements", async () => {
    api.current.reply({
      [TRUST]: trust({
        avg_confidence_score: null,
        avg_citation_support_score: undefined,
        avg_verification_support_score: null,
        warnings: {},
        daily_trends: undefined,
        langfuse: { enabled: false, traces_linked_count: 0 },
      }),
    });
    render();
    expect(await screen.findByText("Not connected")).toBeInTheDocument();
    expect(screen.getAllByText("Not measured in this period.")).toHaveLength(2);
    expect(screen.getByText("No answer had a warning.")).toBeInTheDocument();
  });

  it("explains an empty period, a refusal and a failure", async () => {
    api.current.reply({ [TRUST]: trust({ total_answers: 0 }) });
    const empty = render();
    expect(await screen.findByText("No answers in this period")).toBeVisible();
    empty.unmount();
    api.current.reply({ [TRUST]: apiFailure(403) });
    const refused = render();
    await waitFor(() =>
      expect(screen.queryByRole("combobox", { name: "Period" })).toBeNull(),
    );
    refused.unmount();
    api.current.reply({ [TRUST]: apiFailure(500) });
    render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [TRUST]: trust() });
    fireEvent.click(retry);
    expect(await screen.findByText("5 traces linked")).toBeInTheDocument();
  });
});

const summary = (over: Record<string, unknown> = {}) => ({
  enabled: true,
  disabled_reason: null,
  total_queries: 120,
  low_confidence_queries: 6,
  avg_confidence: 0.8,
  negative_feedback_rate: 0.04,
  top_feedback_categories: [
    { category: "wrong_answer", count: 4 },
    { category: "too_long", count: 1 },
  ],
  ...over,
});
const gap = (over: Record<string, unknown> = {}) => ({
  gap_id: "g1",
  topic_label: "Parental leave",
  description: "Asked by several people",
  example_query: "How long is it?",
  gap_type: "no_answer",
  gap_source: "admin",
  occurrence_count: 9,
  avg_confidence: 0.4,
  status: "open",
  converted_to: null,
  reviewer_notes: null,
  ...over,
});

describe("questions without an answer", () => {
  const render = (role: "admin" | "member" = "admin") =>
    renderWithProviders(<AdminQueryAnalyticsPage />, {
      session: testSession(role),
    });

  beforeEach(() => {
    api.current.reply({
      [SUMMARY]: (call: never) =>
        isNow(call) ? summary() : summary({ total_queries: 100 }),
      [TRENDS]: {
        points: [
          {
            date: "2026-12-25",
            total_queries: 5,
            low_confidence: 2,
            negative_feedback: 1,
          },
        ],
      },
      [GAPS]: {
        items: [
          gap(),
          gap({
            gap_id: "g2",
            topic_label: "Travel budget",
            avg_confidence: null,
            converted_to: "doc_request",
            example_query: null,
            reviewer_notes: "Asked finance",
          }),
        ],
        total: 60,
      },
    });
  });

  it("shows the figures and the reasons of negative ratings", async () => {
    render();
    expect(await screen.findByText("+20%")).toBeInTheDocument();
    expect(screen.getByText("Most common: Wrong answer.")).toBeVisible();
    expect(
      await screen.findByText("3 uncertain answers and negative ratings."),
    ).toBeVisible();
    const reasons = screen.getByRole("region", {
      name: "Why answers were rated negatively",
    });
    fireEvent.click(
      within(reasons).getByRole("button", { name: "Show as table" }),
    );
    expect(within(reasons).getByText("too long")).toBeInTheDocument();
  });

  it("filters and pages the topics", async () => {
    render();
    const last = () => api.current.callsTo(GAPS).at(-1)?.query;
    expect(
      await screen.findByRole("row", { name: /Travel budget/ }),
    ).toHaveTextContent("Travel budgetNo answer9-Open");
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(last()).toEqual({ limit: "25", offset: "25" }));
    fireEvent.change(screen.getByLabelText("Status"), {
      target: { value: "in_review" },
    });
    await waitFor(() =>
      expect(last()).toEqual({
        status: "in_review",
        limit: "25",
        offset: "0",
      }),
    );
    fireEvent.change(screen.getByLabelText("Reason"), {
      target: { value: "bad_feedback" },
    });
    await waitFor(() => expect(last()?.gap_type).toBe("bad_feedback"));
    fireEvent.click(screen.getByRole("button", { name: "Columns" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Found by" }));
    expect(screen.getAllByText("A person")).toHaveLength(2);
  });

  it("saves status and notes of a topic", async () => {
    const PATCH = `PATCH ${GAPS}/g1`;
    api.current.reply({ [PATCH]: apiFailure(500, "Not saved") });
    render();
    fireEvent.click(
      await screen.findByRole("button", { name: "Parental leave" }),
    );
    const drawer = await screen.findByRole("dialog");
    expect(within(drawer).getByText("How long is it?")).toBeInTheDocument();
    fireEvent.change(within(drawer).getByLabelText("Status"), {
      target: { value: "resolved" },
    });
    const save = within(drawer).getByRole("button", { name: "Save" });
    fireEvent.click(save);
    expect(await within(drawer).findByRole("alert")).toBeInTheDocument();
    api.current.reply({ [PATCH]: gap() });
    fireEvent.change(within(drawer).getByLabelText("Notes"), {
      target: { value: " Added the policy " },
    });
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(
      api.current.callsTo(`${GAPS}/g1`, "PATCH").map((call) => call.json),
    ).toEqual([
      { status: "resolved", reviewer_notes: null },
      { status: "resolved", reviewer_notes: "Added the policy" },
    ]);
  });

  it("turns a topic into the next step, once", async () => {
    let finish: (value: unknown) => void = () => undefined;
    api.current.reply({
      [`POST ${GAPS}/g1/convert`]: () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    });
    render();
    fireEvent.click(
      await screen.findByRole("button", { name: "Travel budget" }),
    );
    expect(
      screen.getByText("A document was requested for this topic."),
    ).toBeVisible();
    expect(screen.getByLabelText("Notes")).toHaveValue("Asked finance");
    expect(
      screen.queryByRole("button", { name: "Request a document" }),
    ).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    fireEvent.click(screen.getByRole("button", { name: "Parental leave" }));
    const add = screen.getByRole("button", { name: "Add as test question" });
    fireEvent.click(add);
    await waitFor(() => expect(add).toHaveAttribute("aria-busy", "true"));
    finish({ gap_id: "g1" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.current.callsTo(`${GAPS}/g1/convert`, "POST")[0].json).toEqual({
      target: "eval_case",
    });
  });

  it("looks for new topics in the shown period", async () => {
    render();
    const look = await screen.findByRole("button", {
      name: "Look for new topics",
    });
    fireEvent.click(look);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    api.current.reply({
      [`POST ${GAPS}/detect`]: {
        detected: 3,
        created: 2,
        skipped_duplicates: 1,
      },
    });
    fireEvent.click(look);
    expect(
      await screen.findByText("2 new topics found, 1 already listed."),
    ).toBeInTheDocument();
    expect(api.current.callsTo(`${GAPS}/detect`, "POST")[1].json).toEqual({
      from_date: "2026-11-26",
      to_date: "2026-12-25",
    });
  });

  it("invents nothing without data, and says when it is turned off", async () => {
    api.current.reply({
      [SUMMARY]: summary({
        total_queries: 0,
        avg_confidence: null,
        negative_feedback_rate: null,
        top_feedback_categories: [],
      }),
      [TRENDS]: { points: [] },
      [GAPS]: { items: [], total: 0 },
    });
    const { unmount } = render();
    await waitFor(() =>
      expect(screen.getAllByText("No data yet")).toHaveLength(6),
    );
    expect(screen.getByText("No topics found")).toBeInTheDocument();
    unmount();
    api.current.reply({
      [SUMMARY]: summary({ enabled: false, disabled_reason: "Policy" }),
    });
    const off = render();
    expect(
      await screen.findByText("Question statistics are turned off"),
    ).toBeInTheDocument();
    expect(screen.getByText("Policy")).toBeInTheDocument();
    off.unmount();
    api.current.reply({ [SUMMARY]: summary({ enabled: false }) });
    render();
    expect(
      await screen.findByText("Question statistics are turned off"),
    ).toBeInTheDocument();
  });

  it("retries every part on its own", async () => {
    api.current.reply({
      [SUMMARY]: apiFailure(500),
      [TRENDS]: apiFailure(500),
      [GAPS]: apiFailure(500),
    });
    render();
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(3),
    );
    const calls = [SUMMARY, TRENDS, GAPS].map(
      (path) => [path, api.current.callsTo(path).length] as const,
    );
    screen
      .getAllByRole("button", { name: "Retry" })
      .forEach((button) => fireEvent.click(button));
    for (const [path, before] of calls) {
      await waitFor(() =>
        expect(api.current.callsTo(path).length).toBeGreaterThan(before),
      );
    }
  });

  it("is closed to other roles and after a refusal", async () => {
    const { unmount } = render("member");
    expect(screen.getByText("Only for owners and admins")).toBeInTheDocument();
    expect(api.current.calls).toHaveLength(0);
    unmount();
    api.current.reply({ [SUMMARY]: apiFailure(403) });
    render();
    expect(
      await screen.findByText("Only for owners and admins"),
    ).toBeInTheDocument();
  });

  it("downloads the period as a table", async () => {
    vi.stubGlobal(
      "URL",
      Object.assign(URL, {
        createObjectURL: () => "blob:x",
        revokeObjectURL: vi.fn(),
      }),
    );
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    api.current.reply({ "/admin/query-analytics/export": new Blob(["x"]) });
    render();
    fireEvent.click(await screen.findByRole("button", { name: "Download" }));
    fireEvent.click(screen.getByRole("button", { name: "As a table (CSV)" }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(
      api.current.callsTo("/admin/query-analytics/export")[0].query,
    ).toEqual({ from: "2026-11-26", to: "2026-12-25" });
  });
});
