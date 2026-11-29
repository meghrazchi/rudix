import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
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

describe("AdminStatusPage quick update", () => {
  it("sends only the status when the severity is left unchanged", async () => {
    m.update.mockResolvedValue(detail({ status: "monitoring" }));
    const dialog = await openDrawer();
    await userEvent.selectOptions(
      await within(dialog).findByRole("combobox", { name: "Change status…" }),
      "monitoring",
    );
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Apply" }),
    );

    expect(m.update).toHaveBeenCalledWith("inc-1", { status: "monitoring" });
  });
});
