import { onlineManager } from "@tanstack/react-query";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { IssuesPage } from "@/components/protect/IssuesPage";
import { IssueTriage } from "@/components/protect/IssueTriage";
import type { AiIssueDetail } from "@/lib/schemas/ai-security";
import {
  answer,
  apiError,
  findDialog,
  granted,
  renderProtect,
  sent,
  setUpProtectBackend,
} from "@/test/protect";

vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (await import("@/test/protect")).serve,
}));
vi.mock("@/lib/use-permissions", async () => {
  const { granted: names } = await import("@/test/protect");
  return {
    useEffectivePermissions: () => ({
      hasPermission: (name: string) => names.has(name),
    }),
  };
});
vi.mock("@/lib/api/team", async () => {
  const { serve } = await import("@/test/protect");
  return { listTeamMembers: () => serve("/team/members") };
});

setUpProtectBackend();

const issue = (id: string, extra: object = {}) => ({
  id,
  title: `Issue ${id}`,
  detector: "broad_sharing",
  threat_type: "broad_sharing",
  severity: "high",
  status: "open",
  source: "agent",
  policy_id: "p1",
  actor_label: `U-${id}`,
  assignee: null,
  first_seen_at: "2026-12-01T10:00:00Z",
  last_seen_at: "2026-12-02T10:00:00Z",
  event_count: 4,
  resource_count: 2,
  out_of_scope_resource_count: 1,
  ...extra,
});
const detail = (id: string, extra: object = {}) => ({
  ...issue(id),
  actor: { user_id: "user-2", display_name: "Ana" },
  agent_run_id: null,
  chat_session_id: null,
  resolution_note: null,
  resolved_at: null,
  resources: [
    { document_id: "d1", title: "Prices.pdf", out_of_scope: true },
    { document_id: "d2", title: "Notes.txt", out_of_scope: false },
  ],
  hidden_resource_count: 3,
  notes: [],
  ...extra,
});
const step = (id: string, extra: object = {}) => ({
  event_id: id,
  sequence: 1,
  occurred_at: "2026-12-01T10:00:00Z",
  tag: null,
  available: true,
  kind: "prompt",
  surface: "web",
  outcome: "succeeded",
  tool_name: null,
  destination_type: null,
  audience_kind: null,
  audience_size: null,
  document_count: 0,
  sensitive_finding_count: 0,
  documents: [],
  content: null,
  ...extra,
});
const policy = { id: "p1", name: "Sharing rule" };

function backend(items = [issue("a"), issue("b"), issue("c")]) {
  answer("GET /ai-security/policies", {
    items: [
      {
        ...policy,
        detector: "broad_sharing",
        is_builtin: true,
        enabled: true,
        severity: "high",
        thresholds: {},
        applies_to: "all",
        action: "record",
        version: 1,
      },
    ],
    detectors: [],
    inline_guard_enabled: false,
  });
  answer("GET /ai-security/issues", { items, next_cursor: null });
  answer("GET /team/members", {
    items: [
      { user_id: "user-me", name: "Me", email: "me@example.com" },
      { user_id: "user-2", name: "Ana", email: "ana@example.com" },
      { user_id: "user-3", name: "", email: "bo@example.com" },
      { user_id: null, name: "Invited", email: "new@example.com" },
    ],
  });
  for (const id of ["a", "b", "c"]) {
    answer(`GET /ai-security/issues/${id}`, detail(id));
    answer(`GET /ai-security/issues/${id}/timeline`, {
      steps: [step("e1")],
      next_cursor: null,
    });
  }
}

describe("issue list", () => {
  it("shows open issues, filters them, and clears the filters", async () => {
    backend([issue("a"), issue("b", { actor_label: null })]);
    const user = userEvent.setup();
    renderProtect(<IssuesPage />);

    expect(await screen.findByText("Issue a")).toBeInTheDocument();
    expect(screen.getByText("U-a")).toBeInTheDocument();
    expect(screen.getAllByText("Unknown")).toHaveLength(1);
    // The source is a column on request.
    const source = { name: "Source" };
    expect(screen.queryByRole("columnheader", source)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Columns" }));
    await user.click(screen.getByRole("checkbox", source));
    expect(screen.getByRole("columnheader", source)).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(sent("GET /ai-security/issues")[0].query).toMatchObject({
      status: "open",
      limit: 50,
    });

    answer("GET /ai-security/issues", { items: [], next_cursor: null });
    await screen.findByRole("option", { name: "Policy: Sharing rule" });
    await user.selectOptions(screen.getByLabelText("Status"), "resolved");
    await user.selectOptions(screen.getByLabelText("Severity"), "low");
    await user.selectOptions(screen.getByLabelText("Type"), "restricted_topic");
    await user.selectOptions(screen.getByLabelText("Source"), "mcp");
    await user.selectOptions(screen.getByLabelText("Policy"), "p1");
    await user.selectOptions(screen.getByLabelText("Last seen"), "7");
    expect(await screen.findByText("Nothing matches")).toBeInTheDocument();
    await waitFor(() =>
      expect(sent("GET /ai-security/issues").at(-1)?.query).toMatchObject({
        status: "resolved",
        severity: "low",
        threat_type: "restricted_topic",
        source: "mcp",
        policy_id: "p1",
        seen_from: expect.stringMatching(/^\d{4}-/),
      }),
    );

    // Choosing "all" takes the filter away again.
    await user.selectOptions(screen.getByLabelText("Last seen"), "");
    await waitFor(() =>
      expect(
        sent("GET /ai-security/issues").at(-1)?.query?.seen_from,
      ).toBeUndefined(),
    );
    await user.click(
      await screen.findByRole("button", { name: "Clear filters" }),
    );
    await waitFor(() =>
      expect(
        sent("GET /ai-security/issues").at(-1)?.query?.status,
      ).toBeUndefined(),
    );
  });

  it("loads the next page", async () => {
    backend();
    answer(
      "GET /ai-security/issues",
      (call: { query?: { cursor?: string } }) =>
        call.query?.cursor
          ? { items: [issue("z")], next_cursor: null }
          : { items: [issue("a")], next_cursor: "more" },
    );
    renderProtect(<IssuesPage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Load more" }),
    );
    expect(await screen.findByText("Issue z")).toBeInTheDocument();
  });

  it("shows a safe error with a retry, and the forbidden state", async () => {
    backend();
    answer("GET /ai-security/issues", apiError(500));
    const { unmount } = renderProtect(<IssuesPage />);
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    expect(screen.queryByText(/raw backend text/)).not.toBeInTheDocument();
    answer("GET /ai-security/issues", {
      items: [issue("a")],
      next_cursor: null,
    });
    await userEvent.click(retry);
    expect(await screen.findByText("Issue a")).toBeInTheDocument();
    unmount();

    answer("GET /ai-security/issues", apiError(403));
    renderProtect(<IssuesPage />);
    expect(await screen.findByText(/req-1/)).toBeInTheDocument();
  });
});

describe("issue drawer", () => {
  it("steps through the list from where it was opened", async () => {
    backend();
    const user = userEvent.setup();
    renderProtect(<IssuesPage />);
    await user.click(await screen.findByRole("button", { name: "Issue b" }));
    const dialog = await findDialog();
    expect(
      await within(dialog).findByRole("heading", { name: "Issue b" }),
    ).toBeInTheDocument();
    expect(within(dialog).getAllByText("Ana").length).toBeGreaterThan(0);
    expect(within(dialog).getByText("Prices.pdf")).toHaveAttribute(
      "href",
      "/documents/d1",
    );
    expect(
      within(dialog).getByText("Documents you may not open: 3"),
    ).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Next" }));
    const last = await screen.findByRole("heading", { name: "Issue c" });
    const lastDialog = last.closest('[role="dialog"]') as HTMLElement;
    expect(
      within(lastDialog).getByRole("button", { name: "Next" }),
    ).toBeDisabled();
    await user.click(
      within(lastDialog).getByRole("button", { name: "Previous" }),
    );
    await screen.findByRole("heading", { name: "Issue b" });
    // The issue is read from the cache: one audit entry per opened issue.
    expect(sent("GET /ai-security/issues/b")).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("opens the issue of a link at once, with sparse data", async () => {
    backend();
    answer(
      "GET /ai-security/issues/a",
      detail("a", {
        actor: null,
        resource_count: 0,
        resources: [],
        hidden_resource_count: 0,
      }),
    );
    renderProtect(<IssuesPage initialIssueId="a" />);
    const dialog = await findDialog();
    expect(await within(dialog).findByText("Unknown")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Next" })).toBeDisabled();
    expect(within(dialog).queryByText("Prices.pdf")).not.toBeInTheDocument();
    expect(sent("GET /ai-security/issues")[0].query?.status).toBeUndefined();
  });

  it("hides the hint about documents when none is hidden", async () => {
    backend();
    answer(
      "GET /ai-security/issues/a",
      detail("a", { hidden_resource_count: 0 }),
    );
    renderProtect(<IssuesPage initialIssueId="a" />);
    expect(await screen.findByText("Notes.txt")).toBeInTheDocument();
    expect(screen.queryByText(/may not open/)).not.toBeInTheDocument();
  });
});

describe("triage", () => {
  const PATCH = "PATCH /ai-security/issues/a";

  it("changes status, severity, and assignee, and keeps the reason", async () => {
    backend();
    const user = userEvent.setup();
    let current = detail("a");
    answer(PATCH, (call: { json: object }) => {
      current = { ...current, ...call.json };
      return current;
    });
    renderProtect(<IssuesPage initialIssueId="a" />);
    const dialog = await findDialog();
    const status = await within(dialog).findByLabelText("Status");
    await within(dialog).findByRole("option", { name: "bo@example.com" });
    expect(within(dialog).getByRole("option", { name: "Me" })).toHaveValue(
      "user-me",
    );
    expect(
      within(dialog).queryByRole("option", { name: "Invited" }),
    ).not.toBeInTheDocument();

    await user.selectOptions(within(dialog).getByLabelText("Severity"), "low");
    await waitFor(() =>
      expect(sent(PATCH).at(-1)?.json).toEqual({ severity: "low" }),
    );
    await waitFor(() => expect(status).toBeEnabled());
    await user.selectOptions(status, "resolved");
    const reason = await within(dialog).findByLabelText("Reason for closing");
    const save = within(dialog).getByRole("button", { name: "Save reason" });
    expect(save).toBeDisabled();
    await user.type(reason, " Expected export ");
    await user.click(save);
    await waitFor(() =>
      expect(sent(PATCH).at(-1)?.json).toEqual({
        resolution_note: "Expected export",
      }),
    );
  });

  it("sets and removes the assignee", async () => {
    backend();
    const user = userEvent.setup();
    answer(PATCH, (call: { json: { assignee_user_id: string | null } }) =>
      detail("a", {
        assignee: call.json.assignee_user_id
          ? { user_id: "user-gone", display_name: null }
          : null,
      }),
    );
    renderProtect(<IssuesPage initialIssueId="a" />);
    const field = await screen.findByLabelText("Assignee");
    await user.selectOptions(field, "user-me");
    // An assignee who is not in the member list is still shown.
    await waitFor(() => expect(field).toHaveValue("user-gone"));
    await user.selectOptions(field, "");
    await waitFor(() =>
      expect(sent(PATCH).at(-1)?.json).toEqual({ assignee_user_id: null }),
    );
  });

  it("tells about a failed change and adds a note", async () => {
    backend();
    const user = userEvent.setup();
    answer(PATCH, apiError(409, "issue_superseded"));
    renderProtect(<IssuesPage initialIssueId="a" />);
    await user.selectOptions(
      await screen.findByLabelText("Severity", {
        selector: '[role="dialog"] select',
      }),
      "low",
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "There is a newer open issue",
    );

    answer("POST /ai-security/issues/a/notes", {
      id: "n1",
      author: null,
      body: "Asked Ana",
      created_at: "2026-12-03T10:00:00Z",
    });
    answer(
      "GET /ai-security/issues/a",
      detail("a", {
        notes: [
          {
            id: "n1",
            author: null,
            body: "Asked Ana",
            created_at: "2026-12-03T10:00:00Z",
          },
          {
            id: "n2",
            author: { user_id: "user-2", display_name: "Ana B" },
            body: "It was me",
            created_at: "2026-12-03T11:00:00Z",
          },
        ],
      }),
    );
    expect(screen.getByRole("button", { name: "Add note" })).toBeDisabled();
    await user.type(screen.getByLabelText("New note"), "Asked Ana ");
    await user.click(screen.getByRole("button", { name: "Add note" }));
    expect(await screen.findByText("It was me")).toBeInTheDocument();
    expect(sent("POST /ai-security/issues/a/notes")[0].json).toEqual({
      body: "Asked Ana",
    });
    expect(screen.getByLabelText("New note")).toHaveValue("");
  });

  it("is read-only without the permission to manage", async () => {
    granted.delete("ai_security:manage");
    granted.delete("ai_security:view_content");
    backend();
    answer(
      "GET /ai-security/issues/a",
      detail("a", {
        status: "false_positive",
        resolution_note: "Test data",
        assignee: { user_id: "user-2", display_name: "Carla" },
      }),
    );
    renderProtect(<IssuesPage initialIssueId="a" />);
    expect(await screen.findByText(/Carla/)).toBeInTheDocument();
    expect(screen.getByText(/Test data/)).toBeInTheDocument();
    expect(screen.queryByLabelText("New note")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Show text" }),
    ).not.toBeInTheDocument();
    expect(sent("GET /team/members")).toHaveLength(0);
  });

  it("keeps the current assignee when nobody else is known", async () => {
    backend();
    answer("GET /team/members", apiError(403));
    renderProtect(
      <IssueTriage
        issue={
          detail("a", {
            assignee: { user_id: "user-2", display_name: "Ana" },
          }) as unknown as AiIssueDetail
        }
        canManage
      />,
      null,
    );
    const field = await screen.findByLabelText("Assignee");
    expect(field).toHaveValue("user-2");
    expect(within(field).getAllByRole("option")).toHaveLength(2);
  });

  it("names nobody when a reader sees an issue without assignee", async () => {
    granted.delete("ai_security:manage");
    backend();
    renderProtect(<IssuesPage initialIssueId="a" />);
    expect(await screen.findByText(/Nobody/)).toBeInTheDocument();
  });
});

describe("timeline", () => {
  const TIMELINE = "GET /ai-security/issues/a/timeline";

  it("describes every kind of step in words", async () => {
    backend();
    answer(TIMELINE, {
      steps: [
        step("e1", {
          kind: "share",
          tag: "broad_sharing",
          outcome: "denied",
          destination_type: "answer_share",
          audience_kind: "public",
          document_count: 2,
          sensitive_finding_count: 5,
          documents: [{ document_id: "d1", title: "Prices.pdf" }],
        }),
        step("e2", {
          kind: "send",
          tool_name: "slack.post",
          audience_kind: "channel",
          audience_size: 40,
        }),
        step("e3", {
          available: false,
          kind: null,
          outcome: null,
          surface: null,
        }),
        step("e4", { kind: "teleport" }),
      ],
      next_cursor: null,
    });
    renderProtect(<IssuesPage initialIssueId="a" />);
    expect(
      await screen.findByText(
        "In the app, link to an answer, anyone with the link, Documents: 2, Findings: 5",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Stopped")).toBeInTheDocument();
    expect(
      screen.getByText("In the app, slack.post, People: 40"),
    ).toBeInTheDocument();
    expect(screen.getByText(/deleted after the retention/)).toBeInTheDocument();
    expect(screen.getByText("teleport")).toBeInTheDocument();
  });

  it("loads the text only when asked, and forgets it on closing", async () => {
    backend();
    const user = userEvent.setup();
    answer(TIMELINE, (call: { query: { include_content: boolean } }) => ({
      steps: [
        step("e1", {
          content: call.query.include_content
            ? {
                prompt: "What do we charge?",
                answer: null,
                tool_arguments: null,
                tool_output: null,
                truncated: true,
              }
            : null,
        }),
        step("e2", {
          content: call.query.include_content
            ? {
                prompt: null,
                answer: "We charge 10.",
                tool_arguments: null,
                tool_output: null,
                truncated: false,
              }
            : null,
        }),
      ],
      next_cursor: null,
    }));
    const { queryClient } = renderProtect(<IssuesPage initialIssueId="a" />);
    await screen.findAllByText("Asked a question");
    expect(screen.queryByText("What do we charge?")).not.toBeInTheDocument();
    expect(sent(TIMELINE).every((c) => !c.query?.include_content)).toBe(true);

    await user.click(screen.getByRole("button", { name: "Show text" }));
    expect(await screen.findByText("What do we charge?")).toBeInTheDocument();
    expect(screen.getByText("We charge 10.")).toBeInTheDocument();
    // A new connection is not a person who reads the text: no second audit row.
    const loads = sent(TIMELINE).length;
    await act(async () => {
      onlineManager.setOnline(false);
      onlineManager.setOnline(true);
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(sent(TIMELINE)).toHaveLength(loads);
    expect(screen.getAllByText("The text is shortened.")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Hide text" }));
    expect(screen.queryByText("What do we charge?")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(
      JSON.stringify(
        queryClient
          .getQueryCache()
          .getAll()
          .map((q) => q.state.data),
      ),
    ).not.toContain("What do we charge?");
  });
});
