import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminStatusPage } from "@/components/admin/AdminStatusPage";

const m = vi.hoisted(() => ({
  snapshot: vi.fn(),
  list: vi.fn(),
  get: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  note: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u",
        email: "a@example.com",
        organizationId: "org-1",
        organizationName: "Org",
        role: "admin",
      },
    },
  }),
}));

vi.mock("@/lib/api/incidents", () => ({
  getStatusSnapshot: () => m.snapshot(),
  listIncidents: (q: unknown) => m.list(q),
  getIncident: (id: string) => m.get(id),
  createIncident: (b: unknown) => m.create(b),
  updateIncident: (id: string, b: unknown) => m.update(id, b),
  addIncidentNote: (id: string, b: unknown) => m.note(id, b),
}));

const incident = (over: Record<string, unknown> = {}) => ({
  id: "inc-1",
  organization_id: "org-1",
  title: "Chat is slow",
  status: "investigating",
  severity: "high",
  affected_services: ["chat"],
  message: null,
  is_public: true,
  started_at: "2026-01-01T10:00:00Z",
  resolved_at: null,
  created_at: "2026-01-01T10:00:00Z",
  updated_at: "2026-01-01T10:00:00Z",
  ...over,
});

const detail = (over: Record<string, unknown> = {}) => ({
  ...incident(),
  notes: [],
  ...over,
});

const listOf = (items: unknown[]) => ({
  items,
  total: items.length,
  page: 1,
  page_size: 25,
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminStatusPage />
    </QueryClientProvider>,
  );
}

async function openDrawer() {
  renderPage();
  await userEvent.click(await screen.findByRole("button", { name: "View" }));
  return screen.findByRole("dialog", { name: "Incident detail" });
}

beforeEach(() => {
  vi.clearAllMocks();
  m.snapshot.mockResolvedValue({
    active_incidents: [],
    recently_resolved: [],
    open_failed_job_count: 0,
  });
  m.list.mockResolvedValue(listOf([incident()]));
  m.get.mockResolvedValue(detail());
});

describe("AdminStatusPage list and summary failures", () => {
  it("retries a failed incident list", async () => {
    m.list.mockRejectedValueOnce(new Error("list failed"));
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Chat is slow")).toBeInTheDocument();
    expect(m.list).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["fails", () => m.snapshot.mockRejectedValue(new Error("no snapshot"))],
    ["is empty", () => m.snapshot.mockResolvedValue(null)],
  ])("hides the summary when the snapshot %s", async (_label, arrange) => {
    arrange();
    renderPage();
    expect(await screen.findByText("Chat is slow")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByText("Loading status…")).toBeNull(),
    );
    expect(screen.queryByText("Open failed jobs")).toBeNull();
  });

  it("styles unknown values neutrally and shows unparsable dates as sent", async () => {
    m.list.mockResolvedValue(
      listOf([
        incident({
          status: "paused",
          severity: "unheard",
          started_at: "not-a-date",
        }),
        incident({ id: "inc-2", title: "No start", started_at: null }),
      ]),
    );
    renderPage();
    expect(
      (await screen.findByText("adminStatus.statuses.paused")).className,
    ).toContain("bg-slate-100");
    expect(
      screen.getByText("adminStatus.severities.unheard").className,
    ).toContain("bg-slate-100");
    expect(screen.getByText("not-a-date")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
  });
});

describe("AdminStatusPage drawer", () => {
  it("retries a failed detail request", async () => {
    m.get.mockRejectedValueOnce(new Error("detail failed"));
    const dialog = await openDrawer();
    await userEvent.click(
      await within(dialog).findByRole("button", { name: "Retry" }),
    );
    expect(await within(dialog).findByText("Chat is slow")).toBeInTheDocument();
    expect(m.get).toHaveBeenCalledTimes(2);
  });

  it("renders nothing below the header without incident data", async () => {
    m.get.mockResolvedValue(null);
    const dialog = await openDrawer();
    await waitFor(() =>
      expect(within(dialog).queryByText("Loading…")).toBeNull(),
    );
    expect(within(dialog).queryByText("Quick update")).toBeNull();
  });

  it("falls back to neutral badges for unknown detail values", async () => {
    m.get.mockResolvedValue(
      detail({
        status: "paused",
        severity: "unheard",
        notes: [
          {
            id: "n1",
            note: "odd change",
            status_change: "archived",
            created_at: "2026-01-01T11:00:00Z",
          },
        ],
      }),
    );
    const dialog = await openDrawer();
    await within(dialog).findByText("odd change");
    for (const label of [
      "adminStatus.statuses.paused",
      "adminStatus.severities.unheard",
      "adminStatus.statuses.archived",
    ]) {
      expect(within(dialog).getByText(label).className).toContain(
        "bg-slate-100",
      );
    }
  });

  it("applies a severity-only change and shows progress", async () => {
    m.update.mockReturnValue(new Promise(() => {}));
    const dialog = await openDrawer();
    await userEvent.selectOptions(
      await within(dialog).findByRole("combobox", { name: "Change severity…" }),
      "low",
    );
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Apply" }),
    );
    expect(m.update).toHaveBeenCalledWith("inc-1", { severity: "low" });
    expect(
      await within(dialog).findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("shows progress while posting a note", async () => {
    m.note.mockReturnValue(new Promise(() => {}));
    const dialog = await openDrawer();
    await userEvent.type(
      await within(dialog).findByRole("textbox", { name: "Note text" }),
      " mitigated ",
    );
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Post note" }),
    );
    expect(m.note).toHaveBeenCalledWith("inc-1", { note: "mitigated" });
    expect(
      await within(dialog).findByRole("button", { name: "Posting…" }),
    ).toBeDisabled();
  });
});

describe("AdminStatusPage create", () => {
  it("shows progress while creating", async () => {
    m.create.mockReturnValue(new Promise(() => {}));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "+ New incident" }),
    );
    await userEvent.type(
      screen.getByPlaceholderText("Brief description of the issue"),
      "Outage",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Create incident" }),
    );
    expect(
      await screen.findByRole("button", { name: "Creating…" }),
    ).toBeDisabled();
  });
});
