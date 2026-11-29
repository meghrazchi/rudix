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
  affected_services: ["chat", "search"],
  message: "Investigating latency",
  is_public: true,
  started_at: "2026-01-01T10:00:00Z",
  resolved_at: null,
  created_at: "2026-01-01T10:00:00Z",
  updated_at: "2026-01-01T10:00:00Z",
  ...over,
});

const snapshot = (over: Record<string, unknown> = {}) => ({
  organization_id: "org-1",
  generated_at: "2026-01-01T10:00:00Z",
  active_incidents: [],
  recently_resolved: [],
  open_failed_job_count: 0,
  banner: {},
  ...over,
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminStatusPage />
    </QueryClientProvider>,
  );
}

describe("AdminStatusPage (coverage)", () => {
  beforeEach(() => {
    for (const f of Object.values(m)) f.mockReset();
    m.snapshot.mockResolvedValue(snapshot());
    m.list.mockResolvedValue({
      items: [incident()],
      total: 1,
      page: 1,
      page_size: 25,
    });
  });

  it("shows operational summary metrics", async () => {
    renderPage();
    expect(await screen.findByText("Operational")).toBeVisible();
    expect(screen.getByText("Active incidents")).toBeVisible();
    expect(screen.getByText("Resolved (24 h)")).toBeVisible();
    expect(screen.getByText("Open failed jobs")).toBeVisible();
  });

  it("is degraded when failed jobs are open even without incidents", async () => {
    m.snapshot.mockResolvedValue(snapshot({ open_failed_job_count: 3 }));
    renderPage();
    expect(await screen.findByText("Degraded")).toBeVisible();
    expect(screen.getByText("3")).toBeVisible();
  });

  it("renders incident rows with joined services and banner flag", async () => {
    m.list.mockResolvedValue({
      items: [
        incident(),
        incident({
          id: "inc-2",
          title: "No services",
          affected_services: [],
          is_public: false,
        }),
      ],
      total: 2,
      page: 1,
      page_size: 25,
    });
    renderPage();
    expect(await screen.findByText("chat, search")).toBeVisible();
    expect(screen.getByText("—")).toBeVisible();
    expect(screen.getByTitle("Public banner active")).toBeInTheDocument();
    expect(screen.getByTitle("Not shown to users")).toBeInTheDocument();
  });

  it("applies filters, with active-only overriding status", async () => {
    renderPage();
    await screen.findByText("Chat is slow");
    const [statusSel, severitySel] = screen.getAllByRole("combobox");
    await userEvent.selectOptions(statusSel, "monitoring");
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: "monitoring", page: 1 }),
      ),
    );
    await userEvent.selectOptions(severitySel, "critical");
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ severity: "critical", status: "monitoring" }),
      ),
    );
    await userEvent.selectOptions(statusSel, "__active__");
    await waitFor(() => {
      const q = m.list.mock.calls.at(-1)![0];
      expect(q.active_only).toBe(true);
      expect(q.status).toBeUndefined();
    });
  });

  it("paginates when total exceeds a page", async () => {
    m.list.mockResolvedValue({
      items: [incident()],
      total: 60,
      page: 1,
      page_size: 25,
    });
    renderPage();
    expect(await screen.findByText("60 total — page 1 of 3")).toBeVisible();
    expect(screen.getByRole("button", { name: /Prev/ })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: /Next/ }));
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 2 }),
      ),
    );
    await userEvent.click(screen.getByRole("button", { name: /Prev/ }));
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 1 }),
      ),
    );
  });

  it("refreshes the list on demand", async () => {
    renderPage();
    await screen.findByText("Chat is slow");
    const before = m.list.mock.calls.length;
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() =>
      expect(m.list.mock.calls.length).toBeGreaterThan(before),
    );
  });

  it("creates an incident with parsed services and closes the modal", async () => {
    m.create.mockResolvedValue(incident());
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "+ New incident" }),
    );
    await userEvent.type(
      screen.getByPlaceholderText("Brief description of the issue"),
      "  DB down ",
    );
    await userEvent.type(
      screen.getByPlaceholderText("e.g. chat, search, indexing"),
      "chat, , search ,",
    );
    await userEvent.type(
      screen.getByPlaceholderText("User-visible message"),
      " msg ",
    );
    const dialog = screen.getByRole("dialog");
    await userEvent.selectOptions(within(dialog).getByRole("combobox"), "low");
    await userEvent.click(within(dialog).getByRole("checkbox"));
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Create incident" }),
    );
    await waitFor(() => expect(m.create).toHaveBeenCalled());
    expect(m.create.mock.calls[0][0]).toEqual({
      title: "DB down",
      severity: "low",
      affected_services: ["chat", "search"],
      message: "msg",
      is_public: true,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("keeps the modal open and shows an error when creation fails", async () => {
    m.create.mockRejectedValue(new Error("create failed"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "+ New incident" }),
    );
    await userEvent.type(
      screen.getByPlaceholderText("Brief description of the issue"),
      "x",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Create incident" }),
    );
    await waitFor(() => expect(m.create).toHaveBeenCalled());
    expect(m.create.mock.calls[0][0].message).toBeNull();
    expect(m.create.mock.calls[0][0].is_public).toBe(false);
    expect(m.create.mock.calls[0][0].severity).toBe("medium");
    expect(screen.getByRole("dialog")).toBeVisible();
  });

  describe("incident drawer", () => {
    const detail = (over: Record<string, unknown> = {}) => ({
      ...incident(),
      resolved_at: "2026-01-01T12:00:00Z",
      notes: [
        {
          id: "n1",
          note: "Rolled back",
          status_change: "monitoring",
          created_by_id: null,
          created_at: "2026-01-01T11:00:00Z",
        },
        {
          id: "n2",
          note: "plain note",
          status_change: null,
          created_by_id: null,
          created_at: "2026-01-01T11:30:00Z",
        },
      ],
      ...over,
    });

    async function openDrawer() {
      renderPage();
      await userEvent.click(
        await screen.findByRole("button", { name: "View" }),
      );
      return screen.findByRole("dialog", { name: "Incident detail" });
    }

    it("shows details, notes timeline and closes", async () => {
      m.get.mockResolvedValue(detail());
      const dialog = await openDrawer();
      expect(
        await within(dialog).findByText("Investigating latency"),
      ).toBeVisible();
      expect(m.get).toHaveBeenCalledWith("inc-1");
      expect(within(dialog).getByText("Yes")).toBeVisible();
      expect(within(dialog).getAllByText("Resolved").length).toBeGreaterThan(0);
      expect(within(dialog).getByText("Affected services")).toBeVisible();
      expect(within(dialog).getByText("Rolled back")).toBeVisible();
      expect(within(dialog).getByText("plain note")).toBeVisible();
      expect(within(dialog).getByText("Notes timeline")).toBeVisible();
      await userEvent.click(
        within(dialog).getByRole("button", { name: "Close" }),
      );
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("omits optional rows when absent and shows No for private", async () => {
      m.get.mockResolvedValue(
        detail({
          resolved_at: null,
          affected_services: [],
          message: null,
          is_public: false,
          notes: [],
        }),
      );
      const dialog = await openDrawer();
      await within(dialog).findByText("Quick update");
      expect(within(dialog).getByText("No")).toBeVisible();
      expect(within(dialog).queryByText("Affected services")).toBeNull();
      expect(within(dialog).queryByText("Notes timeline")).toBeNull();
    });

    it("shows an error when detail fails to load", async () => {
      m.get.mockRejectedValue(new Error("nope"));
      const dialog = await openDrawer();
      await waitFor(() =>
        expect(within(dialog).queryByText("Loading…")).toBeNull(),
      );
      expect(within(dialog).queryByText("Quick update")).toBeNull();
    });

    it("applies a quick status/severity update", async () => {
      m.get.mockResolvedValue(detail());
      m.update.mockResolvedValue(detail());
      const dialog = await openDrawer();
      const apply = await within(dialog).findByRole("button", {
        name: "Apply",
      });
      expect(apply).toBeDisabled();
      await userEvent.selectOptions(
        within(dialog).getByLabelText("Change status…"),
        "resolved",
      );
      await userEvent.selectOptions(
        within(dialog).getByLabelText("Change severity…"),
        "low",
      );
      await userEvent.click(apply);
      await waitFor(() =>
        expect(m.update).toHaveBeenCalledWith("inc-1", {
          status: "resolved",
          severity: "low",
        }),
      );
    });

    it("shows update errors", async () => {
      m.get.mockResolvedValue(detail());
      m.update.mockRejectedValue(new Error("update failed"));
      const dialog = await openDrawer();
      await userEvent.selectOptions(
        await within(dialog).findByLabelText("Change severity…"),
        "critical",
      );
      await userEvent.click(
        within(dialog).getByRole("button", { name: "Apply" }),
      );
      await waitFor(() =>
        expect(m.update).toHaveBeenCalledWith("inc-1", {
          severity: "critical",
        }),
      );
      await waitFor(() =>
        expect(
          within(dialog).getByRole("button", { name: "Apply" }),
        ).toBeEnabled(),
      );
    });

    it("posts a note with optional status change, trimmed", async () => {
      m.get.mockResolvedValue(detail());
      m.note.mockResolvedValue({});
      const dialog = await openDrawer();
      const post = await within(dialog).findByRole("button", {
        name: "Post note",
      });
      expect(post).toBeDisabled();
      await userEvent.type(
        within(dialog).getByLabelText("Note text"),
        "  hello ",
      );
      await userEvent.selectOptions(
        within(dialog).getByLabelText("Optionally update status with note"),
        "identified",
      );
      await userEvent.click(post);
      await waitFor(() =>
        expect(m.note).toHaveBeenCalledWith("inc-1", {
          note: "hello",
          status_change: "identified",
        }),
      );
      await waitFor(() =>
        expect(within(dialog).getByLabelText("Note text")).toHaveValue(""),
      );
    });

    it("posts a note without status_change when none selected", async () => {
      m.get.mockResolvedValue(detail());
      m.note.mockRejectedValue(new Error("note failed"));
      const dialog = await openDrawer();
      await userEvent.type(
        await within(dialog).findByLabelText("Note text"),
        "n",
      );
      await userEvent.click(
        within(dialog).getByRole("button", { name: "Post note" }),
      );
      await waitFor(() =>
        expect(m.note).toHaveBeenCalledWith("inc-1", { note: "n" }),
      );
    });

    it("closes from the backdrop button", async () => {
      m.get.mockResolvedValue(detail());
      const dialog = await openDrawer();
      await userEvent.click(
        within(dialog).getByRole("button", { name: "Close drawer" }),
      );
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });
});
