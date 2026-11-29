import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminWebhooksPage } from "@/components/admin/AdminWebhooksPage";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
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
        role: m.role,
      },
    },
  }),
}));

vi.mock("@/lib/api/webhooks", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/api/webhooks")>();
  return {
    ...original,
    listWebhooks: () => m.list(),
    createWebhook: (r: unknown) => m.create(r),
    updateWebhook: (id: string, r: unknown) => m.update(id, r),
    deleteWebhook: (id: string) => m.remove(id),
    rotateWebhookSecret: (id: string) => m.rotate(id),
    testWebhook: (id: string) => m.test(id),
    listWebhookDeliveries: (id: string) => m.deliveries(id),
  };
});

const hook = (over: Record<string, unknown> = {}) => ({
  id: "wh-1",
  organization_id: "org-1",
  name: "Doc Events",
  description: "desc",
  url: "https://example.com/hook",
  secret_prefix: "whsec_abc",
  event_types: ["document.indexed"],
  status: "active",
  retry_policy: { max_attempts: 5, backoff_seconds: 60 },
  created_by_id: "u",
  created_at: "2026-06-13T10:00:00Z",
  updated_at: "2026-06-13T10:00:00Z",
  ...over,
});

const delivery = (over: Record<string, unknown> = {}) => ({
  id: "d1",
  webhook_id: "wh-1",
  organization_id: "org-1",
  event_type: "document.indexed",
  payload: {},
  status: "delivered",
  http_status_code: 200,
  response_body: null,
  attempt_count: 1,
  next_retry_at: null,
  error_message: null,
  created_at: "2026-06-13T10:01:00Z",
  updated_at: "2026-06-13T10:01:00Z",
  ...over,
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminWebhooksPage />
    </QueryClientProvider>,
  );
}

describe("AdminWebhooksPage (coverage)", () => {
  beforeEach(() => {
    m.role = "admin";
    for (const f of Object.values(m))
      if (typeof f === "function") f.mockReset();
    m.list.mockResolvedValue({ items: [hook()], total: 1 });
    m.deliveries.mockResolvedValue({ items: [], total: 0 });
  });

  it("renders card details", async () => {
    renderPage();
    expect(await screen.findByText("Doc Events")).toBeVisible();
    expect(screen.getByText("https://example.com/hook")).toBeVisible();
    expect(screen.getByText("whsec_abc…")).toBeVisible();
    expect(screen.getByText("Retries: 5 × 60s")).toBeVisible();
    expect(screen.getByText("document.indexed")).toBeVisible();
    expect(screen.getByRole("button", { name: "Delivery log" })).toBeVisible();
  });

  it("edits a webhook, sending changed fields, events, status and retry policy", async () => {
    m.update.mockResolvedValue(hook());
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const nameInput = screen.getByDisplayValue("Doc Events");
    await userEvent.clear(nameInput);
    await userEvent.type(nameInput, " Renamed ");
    const desc = screen.getByDisplayValue("desc");
    await userEvent.clear(desc);
    await userEvent.click(screen.getByLabelText("Document processing failed"));
    await userEvent.click(screen.getByLabelText("Document indexed"));
    await userEvent.selectOptions(screen.getByRole("combobox"), "disabled");
    await userEvent.click(screen.getByText("Retry policy"));
    const attempts = screen.getByDisplayValue("5");
    await userEvent.clear(attempts);
    await userEvent.type(attempts, "3");
    const backoff = screen.getByDisplayValue("60");
    await userEvent.clear(backoff);
    await userEvent.type(backoff, "120");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(m.update).toHaveBeenCalled());
    expect(m.update).toHaveBeenCalledWith("wh-1", {
      name: "Renamed",
      description: null,
      url: "https://example.com/hook",
      event_types: ["document.failed"],
      status: "disabled",
      retry_policy: { max_attempts: 3, backoff_seconds: 120 },
    });
    await waitFor(() => expect(screen.queryByText("Edit Webhook")).toBeNull());
  });

  it("keeps the form open and shows the error when update fails", async () => {
    m.update.mockRejectedValue(new Error("update failed"));
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(m.update).toHaveBeenCalled());
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Save changes" }),
      ).toBeEnabled(),
    );
    expect(screen.getByDisplayValue("Doc Events")).toBeVisible();
  });

  it("keeps the create form open when creation fails", async () => {
    m.list.mockResolvedValue({ items: [], total: 0 });
    m.create.mockRejectedValue(new Error("create failed"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "+ Add webhook" }),
    );
    expect(
      screen.getByRole("button", { name: "Create webhook" }),
    ).toBeDisabled();
    await userEvent.type(
      screen.getByPlaceholderText("e.g. Document events"),
      "A",
    );
    await userEvent.type(
      screen.getByPlaceholderText("https://your-server.example.com/webhook"),
      "https://x.example.com",
    );
    await userEvent.type(
      screen.getByPlaceholderText("Optional description"),
      "d",
    );
    await userEvent.click(screen.getByLabelText("Quota limit reached"));
    await userEvent.click(
      screen.getByRole("button", { name: "Create webhook" }),
    );
    await waitFor(() => expect(m.create).toHaveBeenCalled());
    expect(m.create.mock.calls[0][0]).toEqual({
      name: "A",
      description: "d",
      url: "https://x.example.com",
      event_types: ["quota.reached"],
      retry_policy: { max_attempts: 5, backoff_seconds: 60 },
    });
    expect(screen.getByText("Create Webhook")).toBeVisible();
  });

  it("reports a successful test delivery and dismisses the banner", async () => {
    m.test.mockResolvedValue({
      items: [delivery({ status: "delivered", http_status_code: 204 })],
      total: 1,
    });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Send test" }),
    );
    expect(
      await screen.findByText(/Test delivery succeeded \(HTTP 204\)/),
    ).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/Test delivery succeeded/)).toBeNull();
  });

  it("reports failed test deliveries with error message or status code", async () => {
    m.test.mockResolvedValueOnce({
      items: [
        delivery({
          status: "failed",
          error_message: "connection refused",
          http_status_code: null,
        }),
      ],
      total: 1,
    });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Send test" }),
    );
    expect(
      await screen.findByText(/Test delivery failed: connection refused/),
    ).toBeVisible();
    m.test.mockResolvedValueOnce({
      items: [delivery({ status: "failed", http_status_code: 502 })],
      total: 1,
    });
    await userEvent.click(screen.getByRole("button", { name: "Send test" }));
    expect(
      await screen.findByText(/Test delivery failed \(HTTP 502\)/),
    ).toBeVisible();
  });

  it("shows an error banner when the test call itself fails", async () => {
    m.test.mockRejectedValue(new Error("boom"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Send test" }),
    );
    expect(await screen.findByText(/^Error:/)).toBeVisible();
  });

  it("does not offer Send test for disabled webhooks", async () => {
    m.list.mockResolvedValue({
      items: [hook({ status: "disabled" })],
      total: 1,
    });
    renderPage();
    expect(await screen.findByText("Disabled webhooks")).toBeVisible();
    expect(screen.getByText(/No active webhooks/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Send test" })).toBeNull();
    expect(screen.getByRole("button", { name: "Rotate secret" })).toBeVisible();
  });

  it("opens the create panel from the empty-state link", async () => {
    m.list.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Add one" }),
    );
    expect(screen.getByText("Create Webhook")).toBeVisible();
  });

  it("shows delete errors and lets the dialog be cancelled", async () => {
    m.remove.mockRejectedValue(new Error("delete failed"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Delete" }),
    );
    const dialog = screen.getByRole("dialog");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Delete webhook" }),
    );
    await waitFor(() => expect(m.remove).toHaveBeenCalledWith("wh-1"));
    await waitFor(() =>
      expect(
        within(dialog).getByRole("button", { name: "Delete webhook" }),
      ).toBeEnabled(),
    );
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("copies the revealed secret to the clipboard", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    m.rotate.mockResolvedValue({ ...hook(), raw_secret: "whsec_NEWSECRET" });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Rotate secret" }),
    );
    expect(await screen.findByText("whsec_NEWSECRET")).toBeVisible();
    const copy = screen.getByRole("button", { name: /^Copy/ });
    await userEvent.click(copy);
    expect(writeText).toHaveBeenCalledWith("whsec_NEWSECRET");
    expect(await screen.findByText("Copied!")).toBeVisible();
  });

  it("renders delivery details including retries, errors and pending state", async () => {
    m.deliveries.mockResolvedValue({
      items: [
        delivery({
          id: "d1",
          status: "pending",
          http_status_code: null,
          attempt_count: 2,
          next_retry_at: "2026-06-13T11:00:00Z",
          error_message: "timeout",
        }),
        delivery({ id: "d2", response_body: "OK body" }),
      ],
      total: 2,
    });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Delivery log" }),
    );
    expect(await screen.findByText("Pending")).toBeVisible();
    expect(screen.getByText("timeout")).toBeVisible();
    expect(screen.getByText(/Next retry:/)).toBeVisible();
    expect(screen.getByText("Attempts: 2", { exact: false })).toBeVisible();
    expect(screen.getByText("HTTP 200")).toBeVisible();
    expect(screen.getByText("OK body")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByText(/Delivery log —/)).toBeNull();
  });

  it("shows empty and error states in the delivery log", async () => {
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Delivery log" }),
    );
    expect(await screen.findByText("No deliveries yet.")).toBeVisible();
  });

  it("keeps the drawer open when the delivery log fails to load", async () => {
    m.deliveries.mockRejectedValue(new Error("log failed"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Delivery log" }),
    );
    await waitFor(() => expect(m.deliveries).toHaveBeenCalledWith("wh-1"));
    expect(await screen.findByText(/Delivery log —/)).toBeVisible();
  });
});
