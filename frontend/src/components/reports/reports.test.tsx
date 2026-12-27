import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ReportSectionPage } from "@/components/reports/ReportSectionPage";
import { ReportsShell } from "@/components/reports/ReportsShell";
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

const nav = vi.hoisted(() => ({ search: "", path: "/reports" }));
vi.mock("next/navigation", () => ({
  usePathname: () => nav.path,
  useSearchParams: () => new URLSearchParams(nav.search),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

const TRUST = "/admin/trust-analytics";
const TRENDS = "/admin/query-analytics/trends";
const GAPS = "/admin/query-analytics/gaps";
const USAGE = "/admin/usage/dashboard";
const JOBS = "/admin/failed-jobs";
const CONFLICTS = "/admin/permissions/conflicts";
const QUALITY = "/reports/answer-quality";
const ITEMS = "/feedback-review";
const METRICS = "/feedback-review/metrics";
const CONNECTORS = "/connectors/connections";

const warnings = (over: object = {}) => ({
  stale_source_count: 0,
  ocr_count: 0,
  extraction_count: 0,
  processing_count: 0,
  citation_validation_failed_count: 0,
  ...over,
});
const trust = (over: object = {}) => ({
  total_answers: 200,
  trust_distribution: {
    high_count: 150,
    medium_count: 30,
    low_count: 10,
    warning_count: 5,
    not_found_count: 5,
  },
  warnings: warnings({ stale_source_count: 4, ocr_count: 1 }),
  ...over,
});
const trends = {
  points: [
    ["2026-12-23", 10, 2, 1],
    ["2026-12-24", 30, 1, 3],
    ["2026-12-25", 5, 0, 0],
  ].map(([date, total_queries, unanswered, low_confidence]) => ({
    date,
    total_queries,
    unanswered,
    low_confidence,
  })),
};
const none = { points: [] };
const usage = (over: object = {}) => ({
  totals: { active_users: 9, agent_runs: 3 },
  feature_area_breakdown: { chat: 75, custom: 25, api: 0 },
  top_users: [{ user_id: "u1", questions: 40 }],
  ...over,
});
const page = (items: object[], total = items.length) => ({ items, total });
const conflict = (id: string, severity: string, over: object = {}) => ({
  id,
  severity,
  conflict_type: "grant_deny",
  conflict_summary: null,
  resource_type: "document",
  detected_at: "2026-12-24T10:00:00Z",
  ...over,
});

const open = (slug?: string, role: AppRole = "admin") =>
  renderWithProviders(<ReportSectionPage slug={slug} />, {
    session: testSession(role),
  });
const rowsOf = (name: string) =>
  within(screen.getByRole("table", { name }))
    .getAllByRole("row")
    .slice(1)
    .map((row) => row.textContent);
const tile = (label: string) =>
  screen.getAllByText(label)[0].parentElement?.textContent;

beforeEach(() => {
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  vi.stubEnv("NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL", "/team/members");
  api.current = createFakeApi();
  api.current.reply({
    [TRUST]: trust(),
    [TRENDS]: trends,
    [USAGE]: usage(),
    [JOBS]: page([], 2),
    [CONFLICTS]: page([], 1),
    "/team/members": { items: [{ user_id: "u1", name: "Dana Ortiz" }] },
  });
  nav.search = "";
  nav.path = "/reports";
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.useRealTimers();
});

describe("reports frame", () => {
  const frame = (role: AppRole) =>
    renderWithProviders(<ReportsShell>Content</ReportsShell>, {
      session: testSession(role),
    });

  it("links the reports of an admin and keeps the period", () => {
    nav.search = "period=7d";
    nav.path = "/reports/source-health";
    frame("admin");
    const links = within(
      screen.getByRole("navigation", { name: "Reports" }),
    ).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual([
      "Overview",
      "Answer quality",
      "Sources",
      "Usage",
      "Access",
      "Feedback",
      "Knowledge gaps",
    ]);
    expect(links[2]).toHaveAttribute("aria-current", "page");
    expect(links[1]).toHaveAttribute(
      "href",
      "/reports/answer-quality?period=7d",
    );
    expect(screen.getByLabelText("Period")).toHaveValue("7d");
  });

  it("uses plain addresses for the usual period", () => {
    frame("reviewer");
    expect(
      screen.getByRole("link", { name: "Answer quality" }),
    ).toHaveAttribute("href", "/reports/answer-quality");
  });

  it("shows neither tabs nor period to a member, and waits for the session", () => {
    const { unmount } = frame("member");
    expect(screen.queryByRole("navigation")).toBeNull();
    expect(screen.queryByLabelText("Period")).toBeNull();
    expect(screen.getByText("Content")).toBeInTheDocument();
    unmount();
    renderWithProviders(<ReportsShell>Content</ReportsShell>, {
      session: null,
    });
    expect(screen.getByText("Loading reports")).toBeInTheDocument();
  });
});

describe("report access", () => {
  it("leads people to what they may open", () => {
    const member = open(undefined, "member");
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
      "href",
      "/insights",
    );
    expect(screen.queryByRole("list")).toBeNull();
    member.unmount();
    open(undefined, "reviewer");
    expect(
      screen.getAllByRole("listitem").map((item) => item.textContent),
    ).toEqual([
      "Answer qualityHow sure answers are, and which ones need a look.",
      "FeedbackWhat people say about answers.",
    ]);
    expect(api.current.calls).toHaveLength(0);
  });

  it("refuses a report of another role and an unknown one", () => {
    const refused = open("usage-adoption", "member");
    expect(screen.getByText("You cannot open this report")).toBeInTheDocument();
    refused.unmount();
    open("nothing");
    expect(screen.getByText("Report not found")).toBeInTheDocument();
  });
});

describe("report without a session", () => {
  it("decides nothing until the session is known", () => {
    renderWithProviders(<ReportSectionPage />, { session: null });
    expect(screen.queryByText("You cannot open this report")).toBeNull();
    expect(screen.queryByText("Report not found")).toBeNull();
    expect(api.current.calls).toHaveLength(0);
  });
});

describe("overview report", () => {
  it("shows the figures and what is worth a look", async () => {
    open();
    expect(
      await screen.findByText("1 access rule contradicts another"),
    ).toBeInTheDocument();
    expect(screen.getByText("2 document jobs failed")).toHaveAttribute(
      "href",
      "/reports/source-health",
    );
    expect(
      screen.getByText("5 answers used outdated or poorly read sources"),
    ).toBeInTheDocument();
    expect(screen.queryByText(/could not be confirmed/)).toBeNull();
    expect(tile("Questions")).toBe("Questions45");
    expect(tile("High trust")).toBe("High trust75%");
    expect(tile("Active people")).toBe("Active people9");
    expect(
      screen.getByText("Most on Dec 24: 30 questions."),
    ).toBeInTheDocument();
    expect(screen.getByText("200 answers in this period.")).toBeInTheDocument();
    expect(api.current.callsTo(TRUST)[0].query).toEqual({
      from: "2026-11-26",
      to: "2026-12-25",
    });
  });

  it("stays calm without data", async () => {
    api.current.reply({
      [TRUST]: trust({ total_answers: 0, warnings: warnings() }),
      [TRENDS]: none,
      [JOBS]: page([]),
      [CONFLICTS]: page([]),
    });
    open();
    expect(
      await screen.findByText("Nothing needs your attention in this period."),
    ).toBeInTheDocument();
    expect(screen.getAllByText("No data yet")).toHaveLength(4);
  });

  it("tries the failed parts again", async () => {
    api.current.reply({ [JOBS]: apiFailure(500) });
    open();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [JOBS]: page([], 3) });
    fireEvent.click(retry);
    expect(
      await screen.findByText("3 document jobs failed"),
    ).toBeInTheDocument();
  });
});

describe("usage report", () => {
  it("shows who asks and what is used", async () => {
    open("usage-adoption");
    expect(await screen.findByText("Dana Ortiz")).toBeInTheDocument();
    expect(rowsOf("Most active people")).toEqual(["Dana Ortiz40"]);
    expect(tile("Questions per person")).toBe("Questions per person5");
    expect(tile("Agent runs")).toBe("Agent runs3");
    expect(
      screen.getByText("Chat makes up 75% of the activity."),
    ).toBeInTheDocument();
  });

  it("shows an empty period and a failure", async () => {
    api.current.reply({
      [TRENDS]: none,
      [USAGE]: usage({
        totals: { active_users: 0, agent_runs: 0 },
        feature_area_breakdown: undefined,
        top_users: [],
      }),
    });
    const empty = open("usage-adoption");
    expect(
      await screen.findByText("Nobody was active in this period"),
    ).toBeInTheDocument();
    empty.unmount();
    api.current.reply({ [USAGE]: apiFailure(500), [TRENDS]: apiFailure(500) });
    open("usage-adoption");
    expect(
      await screen.findAllByRole("button", { name: "Try again" }),
    ).toHaveLength(4);
  });
});

describe("sources report", () => {
  it("shows warnings, connections and failed jobs", async () => {
    api.current.reply({
      [CONNECTORS]: page([
        { id: "a", status: "active", error_message: null },
        { id: "b", status: "active", error_message: "Sign in again" },
      ]),
      [JOBS]: page([
        {
          id: "j1",
          task_name: "index_document",
          job_type: "document_index",
          queue_name: null,
          attempt_count: 3,
          is_retryable: true,
          last_attempted_at: "2026-12-25T08:00:00Z",
          created_at: "2026-12-24T08:00:00Z",
        },
        {
          id: "j2",
          task_name: "sync",
          job_type: "sync",
          queue_name: "slow",
          attempt_count: 1,
          is_retryable: false,
          last_attempted_at: null,
          created_at: "2026-12-24T08:00:00Z",
        },
      ]),
    });
    open("source-health");
    expect(await screen.findByText("1 of 2")).toBeInTheDocument();
    expect(
      await screen.findByText("Most common: Outdated source."),
    ).toBeInTheDocument();
    expect(rowsOf("Latest failed jobs")).toEqual([
      "index_documentdocument index-3Yes2 hours ago",
      "syncsyncslow1Noyesterday",
    ]);
  });

  it("says when nothing failed", async () => {
    api.current.reply({
      [CONNECTORS]: page([]),
      [JOBS]: page([]),
      [TRUST]: trust({ warnings: warnings() }),
    });
    open("source-health");
    expect(await screen.findByText("No failed jobs")).toBeInTheDocument();
    expect(
      await screen.findByText("No source is connected yet"),
    ).toBeInTheDocument();
    expect(
      await screen.findByText("No answer had a warning."),
    ).toBeInTheDocument();
  });

  it("offers each part again", async () => {
    api.current.reply({ [JOBS]: apiFailure(500), [TRUST]: apiFailure(500) });
    open("source-health");
    expect(
      await screen.findAllByRole("button", { name: "Try again" }),
    ).toHaveLength(4);
  });
});

describe("access report", () => {
  it("puts dangerous conflicts first", async () => {
    api.current.reply({
      [CONFLICTS]: page(
        [
          conflict("1", "info"),
          conflict("2", "security_risk", {
            conflict_summary: "Guests can open HR",
          }),
        ],
        120,
      ),
    });
    open("permissions-access");
    expect(await screen.findByText("2 of 120 open conflicts")).toBeVisible();
    expect(rowsOf("Contradicting access rules")).toEqual([
      "Guests can open HRSecurity riskdocumentyesterday",
      "grant denyNotedocumentyesterday",
    ]);
    expect(
      screen.getByRole("link", { name: "Solve conflicts" }),
    ).toHaveAttribute("href", "/admin/people/roles?tab=access");
  });

  it("says when there are none, also after a failure", async () => {
    api.current.reply({ [CONFLICTS]: apiFailure(500) });
    open("permissions-access");
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [CONFLICTS]: page([]) });
    fireEvent.click(retry);
    expect(
      await screen.findByText("No contradicting access rules"),
    ).toBeInTheDocument();
  });
});

describe("feedback report", () => {
  const item = (id: string, over: object) => ({
    review_id: id,
    status: "new",
    created_at: "2026-12-24T10:00:00Z",
    message: null,
    feedback: null,
    ...over,
  });

  it("shows reasons and the latest feedback", async () => {
    api.current.reply({
      [METRICS]: {
        total_feedback: 12,
        categories: [
          { category: "stale_source", count: 2 },
          { category: "wrong_answer", count: 10 },
        ],
      },
      [ITEMS]: page([
        item("1", {
          message: { content_preview: "You get 30 days." },
          feedback: { category: "wrong_answer" },
        }),
        item("2", { status: "fixed", feedback: { comment: "Old price" } }),
        item("3", {}),
      ]),
    });
    open("feedback-issues");
    expect(await screen.findByText("Reasons for 12 ratings")).toBeVisible();
    expect(screen.getByText("Most common: Wrong answer.")).toBeInTheDocument();
    expect(api.current.callsTo(METRICS)[0].query).toEqual({ days: "30" });
    await screen.findByText("Old price");
    expect(rowsOf("Latest feedback")).toEqual([
      "You get 30 days.Wrong answerNewyesterday",
      "Old price-Solvedyesterday",
      "Text not available-Newyesterday",
    ]);
  });

  it("does not ask for counts that a reviewer may not see", async () => {
    api.current.reply({ [ITEMS]: page([]) });
    open("feedback-issues", "reviewer");
    expect(await screen.findByText("No feedback yet")).toBeInTheDocument();
    expect(api.current.callsTo(METRICS)).toHaveLength(0);
  });

  it("offers each part again", async () => {
    open("feedback-issues");
    const retries = await screen.findAllByRole("button", { name: "Retry" });
    api.current.reply({
      [METRICS]: { total_feedback: 0, categories: [] },
      [ITEMS]: page([]),
    });
    retries.forEach((button) => fireEvent.click(button));
    expect(await screen.findByText("No feedback yet")).toBeInTheDocument();
  });
});

describe("knowledge gaps report", () => {
  it("lists the topics by how often they were asked", async () => {
    api.current.reply({
      [GAPS]: page(
        [
          ["g1", "VPN", "no_answer", 2, null],
          ["g2", "Leave", "other", 8, "How long is leave?"],
        ].map(
          ([
            gap_id,
            topic_label,
            gap_type,
            occurrence_count,
            example_query,
          ]) => ({
            gap_id,
            topic_label,
            gap_type,
            occurrence_count,
            example_query,
          }),
        ),
        14,
      ),
    });
    open("knowledge-gaps");
    expect(
      await screen.findByText(/^People ask about “Leave” most\./),
    ).toBeInTheDocument();
    expect(rowsOf("Topics without a good answer")).toEqual([
      "LeaveHow long is leave?other8",
      "VPN-No answer2",
    ]);
    expect(tile("Open topics")).toBe("Open topics14");
    await waitFor(() =>
      expect(tile("Questions without an answer")).toBe(
        "Questions without an answer3",
      ),
    );
    expect(tile("Uncertain answers")).toBe("Uncertain answers4");
  });

  it("says when there are no topics", async () => {
    api.current.reply({ [GAPS]: page([]) });
    open("knowledge-gaps");
    expect(await screen.findByText("No topics found")).toBeInTheDocument();
  });
});

describe("answer quality report", () => {
  const report = (over: object = {}) => ({
    metrics: {
      total_questions: 1204,
      average_confidence: 0.81,
      average_citation_support: null,
      not_found_count: 64,
      missing_citations_count: 12,
      stale_source_warning_count: 31,
      source_conflict_count: 9,
      unsupported_claims_removed: 22,
    },
    trends: [
      ["2026-12-23", 0.8, null],
      ["2026-12-24", null, 0.7],
      ["2026-12-25", null, null],
    ].map(([date, average_confidence, average_citation_support]) => ({
      date,
      average_confidence,
      average_citation_support,
    })),
    low_confidence_by_collection: [
      { collection_id: "c", collection_name: "HR", low_confidence_count: 3 },
      {
        collection_id: null,
        collection_name: "None",
        low_confidence_count: 1,
      },
    ],
    bad_feedback_categories: [{ category: "wrong_answer", count: 5 }],
    items: [
      {
        message_id: "m1",
        question: "How many days off?",
        user_name: "Dana",
        source_name: "Leave.pdf",
        confidence: 0.92,
        warnings: [],
        created_at: "2026-12-24T10:00:00Z",
      },
      {
        message_id: "m2",
        question: "Which price?",
        user_name: "Lena",
        source_name: null,
        confidence: null,
        warnings: ["stale_source", "new_warning"],
        created_at: "2026-12-24T10:00:00Z",
      },
    ],
    pagination: { page: 1, page_size: 25, total: 60 },
    ...over,
  });
  const detail = (over: object = {}) => ({
    question: "Which price?",
    final_answer: "29 EUR",
    user_name: "Lena",
    confidence: 0.4,
    citation_support_score: null,
    confidence_reasons: [],
    warnings: [],
    sources: [],
    feedback_category: null,
    feedback_comment: null,
    review_item_id: null,
    related_evaluation_case_id: null,
    ...over,
  });

  it("shows figures and answers, filtered by the backend", async () => {
    api.current.reply({ [QUALITY]: report() });
    open("answer-quality", "reviewer");
    await screen.findByText("Which price?");
    expect(tile("Average confidence")).toBe("Average confidence81%");
    expect(tile("Backed by sources")).toContain("No data yet");
    expect(rowsOf("Collections with uncertain answers")).toEqual([
      "HR3",
      "None1",
    ]);
    expect(rowsOf("Reasons for negative ratings")).toEqual(["Wrong answer5"]);
    expect(rowsOf("Answers")).toEqual([
      "How many days off?DanaLeave.pdf92%-yesterday",
      "Which price?Lena--Outdated source, new warningyesterday",
    ]);
    const last = () => api.current.callsTo(QUALITY).at(-1)?.query;
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(last()?.page).toBe("2"));
    fireEvent.change(screen.getByLabelText("Confidence"), {
      target: { value: "low" },
    });
    fireEvent.change(screen.getByLabelText("Problems"), {
      target: { value: "stale_source" },
    });
    await waitFor(() =>
      expect(last()).toEqual({
        from: "2026-11-26",
        to: "2026-12-25",
        confidence: "low",
        warning: "stale_source",
        page: "1",
        page_size: "25",
      }),
    );
  });

  it("shows an empty period and a failure", async () => {
    api.current.reply({ [QUALITY]: apiFailure(500) });
    open("answer-quality");
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(screen.queryByLabelText("Confidence")).toBeNull();
    api.current.reply({
      [QUALITY]: report({
        items: [],
        low_confidence_by_collection: [],
        bad_feedback_categories: [],
        pagination: { page: 1, page_size: 25, total: 0 },
      }),
    });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Nothing recorded in this period"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Reasons for negative ratings")).toBeNull();
  });

  it("shows only the table that has rows", async () => {
    api.current.reply({ [QUALITY]: report({ bad_feedback_categories: [] }) });
    const first = open("answer-quality");
    await screen.findByText("Which price?");
    expect(screen.queryByText("Reasons for negative ratings")).toBeNull();
    first.unmount();
    api.current.reply({
      [QUALITY]: report({ low_confidence_by_collection: [] }),
    });
    open("answer-quality");
    await screen.findByText("Which price?");
    expect(screen.queryByText("Collections with uncertain answers")).toBeNull();
  });

  it("opens an answer with its sources and feedback", async () => {
    api.current.reply({
      [QUALITY]: report(),
      [`${QUALITY}/m2`]: detail({
        citation_support_score: 0.55,
        confidence_reasons: ["stale_source"],
        warnings: ["source_conflict"],
        sources: [
          {
            document_id: "d1",
            document_name: "Pricing.pdf",
            page_number: 3,
            collection_name: "Sales",
          },
          {
            document_id: "d2",
            document_name: "Old.pdf",
            page_number: null,
            collection_name: null,
          },
        ],
        feedback_category: "wrong_answer",
        feedback_comment: "Old price",
        review_item_id: "r1",
        related_evaluation_case_id: "e1",
      }),
      [`${QUALITY}/m1`]: detail({ confidence: null, review_item_id: "r2" }),
    });
    open("answer-quality");
    fireEvent.click(
      await screen.findByRole("button", { name: "Which price?" }),
    );
    const drawer = within(screen.getByRole("dialog"));
    expect(await drawer.findByText("29 EUR")).toBeInTheDocument();
    expect(drawer.getByText("Pricing.pdf, page 3, Sales")).toBeInTheDocument();
    expect(drawer.getByText("Old.pdf")).toBeInTheDocument();
    expect(drawer.getByText("Sources disagree")).toBeInTheDocument();
    expect(drawer.getByText("Wrong answer: Old price")).toBeInTheDocument();
    expect(drawer.getByText("Open the feedback")).toHaveAttribute(
      "href",
      "/admin/insights/feedback",
    );
    expect(drawer.getByText("Open evaluations")).toBeInTheDocument();
    fireEvent.click(drawer.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: "How many days off?" }));
    const second = within(screen.getByRole("dialog"));
    expect(await second.findByText("Open the feedback")).toBeInTheDocument();
    expect(second.queryByText("Open evaluations")).toBeNull();
    expect(second.getAllByText("None")).toHaveLength(4);
  });

  it("has no links for an answer without follow-up", async () => {
    api.current.reply({
      [QUALITY]: report(),
      [`${QUALITY}/m1`]: detail(),
    });
    open("answer-quality");
    fireEvent.click(
      await screen.findByRole("button", { name: "How many days off?" }),
    );
    expect(await screen.findByText("29 EUR")).toBeInTheDocument();
    expect(within(screen.getByRole("dialog")).queryByRole("link")).toBeNull();
  });

  it("tries an answer again that did not load", async () => {
    api.current.reply({ [QUALITY]: report() });
    open("answer-quality");
    fireEvent.click(
      await screen.findByRole("button", { name: "Which price?" }),
    );
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({
      [`${QUALITY}/m2`]: detail({ related_evaluation_case_id: "e1" }),
    });
    fireEvent.click(retry);
    expect(await screen.findByText("Open evaluations")).toBeInTheDocument();
    expect(screen.queryByText("Open the feedback")).toBeNull();
  });
});
