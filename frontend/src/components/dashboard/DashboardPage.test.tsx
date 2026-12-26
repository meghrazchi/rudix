import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DashboardPage } from "@/components/dashboard/DashboardPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi, type FakeCall } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  current: null as unknown as ReturnType<typeof createFakeApi>,
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: [string]) => api.current.request(...args),
}));

const updated = "2026-01-05T10:00:00Z";
const document = (id: string, status: string) => ({
  document_id: id,
  filename: `${id}.pdf`,
  status,
  chunk_count: 1,
  updated_at: updated,
});
const chat = (id: string, title: string | null, messages = 2) => ({
  session_id: id,
  title,
  message_count: messages,
  updated_at: updated,
});

function replyWithData() {
  api.current.reply({
    "/chat/stats": { questions_asked: 1214, total_sessions: 38 },
    "/chat/sessions": {
      items: [
        chat("a b", "Leave policy"),
        chat("c", null),
        chat("d", "Unused", 0),
      ],
      total: 3,
    },
    "/documents": (call: FakeCall) =>
      call.query.status === "indexed"
        ? { items: [], total: 7 }
        : {
            items: [
              document("ready", "indexed"),
              document("broken", "failed"),
              document("new", "processing"),
              document("odd", "something_new"),
            ],
            total: 9,
          },
  });
}

const render = (role: AppRole = "member") =>
  renderWithProviders(<DashboardPage />, {
    session: {
      userId: "u",
      email: "dana@example.com",
      role,
      organizationId: "org",
      organizationName: "Org",
      accessToken: "token",
    },
  });

beforeEach(() => {
  vi.unstubAllEnvs();
  api.current = createFakeApi();
});

describe("insights overview", () => {
  it("shows the person's figures with links", async () => {
    replyWithData();
    render();
    expect(
      await screen.findByRole("link", { name: /^Your questions 1,214/ }),
    ).toHaveAttribute("href", "/chat");
    expect(
      await screen.findByRole("link", { name: /^Documents 9/ }),
    ).toHaveAttribute("href", "/documents");
    expect(
      await screen.findByRole("link", { name: /^Ready for answers 7/ }),
    ).toBeInTheDocument();
    expect(api.current.calls).toHaveLength(4);
  });

  it("links recent chats and documents and names unusual states", async () => {
    replyWithData();
    render();
    expect(
      await screen.findByRole("link", { name: /^Leave policy/ }),
    ).toHaveAttribute("href", "/chat?session_id=a%20b");
    expect(
      screen.getByRole("link", { name: /^Untitled chat/ }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Unused")).toBeNull();
    expect(screen.getByRole("link", { name: /^broken.pdf/ })).toHaveTextContent(
      "Failed",
    );
    expect(screen.getByRole("link", { name: /^new.pdf/ })).toHaveTextContent(
      "Processing",
    );
    expect(
      screen.getByRole("link", { name: /^ready.pdf/ }),
    ).not.toHaveTextContent("Indexed");
    expect(
      screen.getByRole("link", { name: /^odd.pdf/ }),
    ).not.toHaveTextContent("something");
  });

  it("offers the upload only to people who may upload", async () => {
    replyWithData();
    const view = render("member");
    expect(
      screen.getByRole("link", { name: "Upload document" }),
    ).toHaveAttribute("href", "/documents");
    view.unmount();
    render("viewer");
    expect(screen.queryByRole("link", { name: "Upload document" })).toBeNull();
  });

  it("tells a new person how to start", async () => {
    api.current.reply({
      "/chat/stats": { questions_asked: 0, total_sessions: 0 },
      "/chat/sessions": { items: [], total: 0 },
      "/documents": { items: [], total: 0 },
    });
    render();
    expect(
      await screen.findAllByText("Ask your first question in chat."),
    ).toHaveLength(3);
    expect(screen.getAllByText("No data yet")).toHaveLength(4);
    expect(
      screen.getAllByText("Documents appear here after an upload or a sync."),
    ).toHaveLength(3);
  });

  it("loads each failed part again on its own", async () => {
    api.current.reply({
      "/chat/stats": apiFailure(503),
      "/chat/sessions": apiFailure(503),
      "/documents": apiFailure(503),
    });
    render();
    expect(await screen.findAllByText("Could not be loaded")).toHaveLength(4);
    replyWithData();
    const tile = (name: string) =>
      screen
        .getAllByText(name)
        .map((element) => element.parentElement!)
        .find((element) => element.getAttribute("role") === "alert")!;
    await userEvent.click(within(tile("Your questions")).getByRole("button"));
    expect(await screen.findByText("38")).toBeInTheDocument();
    await userEvent.click(within(tile("Documents")).getByRole("button"));
    expect(await screen.findByText("ready.pdf")).toBeInTheDocument();
    await userEvent.click(
      within(tile("Ready for answers")).getByRole("button"),
    );
    expect(await screen.findByText("7")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Leave policy")).toBeInTheDocument();
  });

  it("can retry the figures and lists that share a request", async () => {
    api.current.reply({
      "/chat/stats": apiFailure(503),
      "/chat/sessions": { items: [], total: 0 },
      "/documents": apiFailure(503),
    });
    render();
    await screen.findAllByText("Could not be loaded");
    replyWithData();
    await userEvent.click(
      within(screen.getByText("Your chats").parentElement!).getByRole("button"),
    );
    expect(await screen.findByText("1,214")).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("ready.pdf")).toBeInTheDocument();
  });
});

describe("billing notice", () => {
  const plan = (status: string, trialEnd: string | null = null) => {
    vi.stubEnv("NEXT_PUBLIC_BILLING_PLAN_URL", "/billing/plan");
    replyWithData();
    api.current.reply({
      "/billing/plan": { plan_name: "Pro", status, trial_end_date: trialEnd },
    });
  };

  it("warns about an overdue payment and leads to billing", async () => {
    plan("past_due");
    render("billing_admin");
    expect(
      await screen.findByText("Payment attention required"),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open billing" })).toHaveAttribute(
      "href",
      "/admin/organization/billing",
    );
  });

  it("names the end of a trial when it is known", async () => {
    plan("trialing", "2026-12-31T00:00:00Z");
    const view = render("billing_admin");
    expect(
      await screen.findByText(/Your trial ends on .*2026/),
    ).toBeInTheDocument();
    view.unmount();
    plan("trialing");
    render("billing_admin");
    expect(await screen.findByText(/currently in a trial/)).toBeInTheDocument();
  });

  it("stays silent for a healthy plan and for people without billing", async () => {
    plan("active");
    const view = render("billing_admin");
    await screen.findByText("Leave policy");
    expect(screen.queryByRole("link", { name: "Open billing" })).toBeNull();
    view.unmount();
    api.current.calls.length = 0;
    render("member");
    await screen.findByText("Leave policy");
    expect(api.current.callsTo("/billing/plan")).toEqual([]);
  });
});
