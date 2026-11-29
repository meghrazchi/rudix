import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminWebhooksPage } from "@/components/admin/AdminWebhooksPage";

const m = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  remove: vi.fn(),
  rotate: vi.fn(),
  test: vi.fn(),
  deliveries: vi.fn(),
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

vi.mock("@/lib/api/webhooks", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/webhooks")>()),
  listWebhooks: () => m.list(),
  createWebhook: (r: unknown) => m.create(r),
  updateWebhook: vi.fn(),
  deleteWebhook: (id: string) => m.remove(id),
  rotateWebhookSecret: (id: string) => m.rotate(id),
  testWebhook: (id: string) => m.test(id),
  listWebhookDeliveries: (id: string) => m.deliveries(id),
}));

const hook = (over: Record<string, unknown> = {}) => ({
  id: "wh-1",
  organization_id: "org-1",
  name: "Doc Events",
  description: null,
  url: "https://example.com/hook",
  secret_prefix: "whsec_abc",
  event_types: [],
  status: "active",
  retry_policy: { max_attempts: 5, backoff_seconds: 60 },
  created_by_id: "u",
  created_at: "2026-06-13T10:00:00Z",
  updated_at: "2026-06-13T10:00:00Z",
  ...over,
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminWebhooksPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.list.mockResolvedValue({ items: [hook()], total: 1 });
  m.deliveries.mockResolvedValue({ items: [], total: 0 });
});

describe("disabled webhook actions", () => {
  beforeEach(() => {
    m.list.mockResolvedValue({
      items: [hook({ status: "disabled" })],
      total: 1,
    });
  });

  it("opens the editor and closes it again", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    expect(screen.getByText("Edit Webhook")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByText("Edit Webhook")).toBeNull();
  });

  it("opens the delivery log and the delete confirmation", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "Delivery log" }),
    );
    expect(
      await screen.findByText("Delivery log — Doc Events"),
    ).toBeInTheDocument();
    expect(m.deliveries).toHaveBeenCalledWith("wh-1");
    await user.click(screen.getByRole("button", { name: "Close" }));

    m.remove.mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: "Delete" }));
    const dialog = screen.getByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Delete webhook" }),
    );
    expect(
      await within(dialog).findByRole("button", { name: "Deleting…" }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("button", { name: "Cancel" }),
    ).toBeDisabled();
  });

  it("rotates the secret, resets the copy label and closes the banner", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    m.rotate.mockResolvedValue({ ...hook(), raw_secret: "whsec_ROTATED" });
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "Rotate secret" }),
    );
    expect(await screen.findByText("whsec_ROTATED")).toBeInTheDocument();
    expect(m.rotate).toHaveBeenCalledWith("wh-1");

    await user.click(screen.getByRole("button", { name: "Copy secret" }));
    expect(
      await screen.findByRole("button", { name: "Copied!" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole(
        "button",
        { name: "Copy secret" },
        { timeout: 3000 },
      ),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByText("whsec_ROTATED")).toBeNull();
  });
});

describe("webhook test results", () => {
  async function sendTest(result: unknown) {
    const user = userEvent.setup();
    m.test.mockResolvedValue(result);
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Send test" }));
    await waitFor(() => expect(m.test).toHaveBeenCalledWith("wh-1"));
  }

  it("shows a dash when a delivered test has no status code", async () => {
    await sendTest({
      items: [{ status: "delivered", http_status_code: null }],
    });
    expect(
      await screen.findByText("Test delivery succeeded (HTTP —)"),
    ).toBeInTheDocument();
  });

  it("reports a bare failure without any detail", async () => {
    await sendTest({
      items: [
        { status: "failed", http_status_code: null, error_message: null },
      ],
    });
    expect(await screen.findByText("Test delivery failed")).toBeInTheDocument();
  });

  it("shows no banner when no delivery was recorded", async () => {
    await sendTest({ items: [] });
    await waitFor(() => expect(m.list).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/Test delivery/)).toBeNull();
  });
});

describe("webhook list and create edge cases", () => {
  it("treats a response without items as an empty list", async () => {
    m.list.mockResolvedValue({ total: 0 });
    renderPage();
    expect(await screen.findByText(/No active webhooks/)).toBeInTheDocument();
    expect(screen.queryByText("Disabled webhooks")).toBeNull();
  });

  it("closes the form without a secret banner when none is returned", async () => {
    const user = userEvent.setup();
    m.create.mockResolvedValue(undefined);
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "+ Add webhook" }),
    );
    await user.type(screen.getByPlaceholderText("e.g. Document events"), "A");
    await user.type(
      screen.getByPlaceholderText("https://your-server.example.com/webhook"),
      "https://x.example.com",
    );
    await user.click(screen.getByRole("button", { name: "Create webhook" }));
    await waitFor(() =>
      expect(screen.queryByText("Create Webhook")).toBeNull(),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("tells the user when rotating the secret fails", async () => {
    const user = userEvent.setup();
    m.rotate.mockRejectedValue(new Error("Rotation refused"));
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "Rotate secret" }),
    );
    await waitFor(() => expect(m.rotate).toHaveBeenCalled());
    expect(
      await screen.findByText(/Rotation refused/, {}, { timeout: 500 }),
    ).toBeInTheDocument();
  });
});
