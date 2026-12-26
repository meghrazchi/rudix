import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminWebhooksPage } from "@/components/admin/AdminWebhooksPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  permissions: new Set<string>(),
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
  rotate: vi.fn(),
  test: vi.fn(),
  deliveries: vi.fn(),
}));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({
    hasPermission: (name: string) => m.permissions.has(name),
  }),
}));
vi.mock("@/lib/api/webhooks", async (original) => ({
  WEBHOOK_EVENT_TYPES: (await original<typeof import("@/lib/api/webhooks")>())
    .WEBHOOK_EVENT_TYPES,
  listWebhooks: () => m.list(),
  createWebhook: (request: unknown) => m.create(request),
  updateWebhook: (...args: unknown[]) => m.update(...args),
  deleteWebhook: (id: string) => m.remove(id),
  rotateWebhookSecret: (id: string) => m.rotate(id),
  testWebhook: (id: string) => m.test(id),
  listWebhookDeliveries: (id: string) => m.deliveries(id),
}));

const webhook = (over: Record<string, unknown> = {}) => ({
  id: "w1",
  name: "Ops",
  description: "For the ops team",
  url: "https://example.com/hook",
  secret_prefix: "whsec_ab",
  event_types: ["document.indexed", "moon.rise"],
  status: "active",
  retry_policy: { max_attempts: 3, backoff_seconds: 30 },
  updated_at: "2026-06-01T00:00:00Z",
  ...over,
});
const delivery = (over: Record<string, unknown> = {}) => ({
  id: "d1",
  event_type: "document.indexed",
  status: "delivered",
  http_status_code: 200,
  response_body: null,
  attempt_count: 1,
  next_retry_at: null,
  error_message: null,
  created_at: "2026-06-01T00:00:00Z",
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.permissions = new Set([
    "webhooks:list",
    "webhooks:create",
    "webhooks:delete",
  ]);
  m.list.mockResolvedValue({ items: [webhook()] });
});

describe("webhook list", () => {
  it("needs webhooks:list", () => {
    m.permissions = new Set();
    renderWithProviders(<AdminWebhooksPage />);
    expect(screen.getByText(/webhooks:list permission/)).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("says when the server denies, with the request ID", async () => {
    m.list.mockRejectedValue(apiError(403, "No", "req-5"));
    renderWithProviders(<AdminWebhooksPage />);
    expect(await screen.findByText("req-5")).toBeInTheDocument();
  });

  it("shows an error with retry, then the empty list", async () => {
    m.list.mockRejectedValueOnce(apiError(500, "Webhooks are down"));
    m.list.mockResolvedValueOnce({});
    renderWithProviders(<AdminWebhooksPage />);
    expect(await screen.findByText("Webhooks are down")).toBeInTheDocument();
    press("Retry");
    expect(await screen.findByText("No webhooks")).toBeInTheDocument();
  });

  it("lists webhooks with events in words and more on demand", async () => {
    m.list.mockResolvedValue({
      items: [
        webhook(),
        webhook({
          id: "w2",
          name: "Quiet",
          description: null,
          event_types: [],
          status: "disabled",
        }),
      ],
    });
    renderWithProviders(<AdminWebhooksPage />);
    const row = within((await screen.findByText("Ops")).closest("tr")!);
    expect(row.getByText("https://example.com/hook")).toBeInTheDocument();
    expect(row.getByText("Document ready, moon.rise")).toBeInTheDocument();
    const quiet = within(screen.getByText("Quiet").closest("tr")!);
    expect(quiet.getByText("None")).toBeInTheDocument();
    expect(quiet.getByText("Off")).toBeInTheDocument();
    for (const column of ["Name", "Status", "Changed"]) press(column);
    press("Columns");
    fireEvent.click(
      screen.getByRole("checkbox", { name: "Secret starts with" }),
    );
    fireEvent.click(screen.getByRole("checkbox", { name: "Description" }));
    expect(screen.getAllByText("whsec_ab…")).toHaveLength(2);
    expect(screen.getByText("For the ops team")).toBeInTheDocument();
    // A webhook that is off cannot be tested.
    await openRowMenu("Quiet");
    expect(screen.queryByRole("button", { name: "Send test" })).toBeNull();
  });

  it("leaves only the log to people who may not manage", async () => {
    m.permissions = new Set(["webhooks:list", "webhooks:create"]);
    m.deliveries.mockResolvedValue({ items: [] });
    renderWithProviders(<AdminWebhooksPage />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Delivery log" }),
    );
    expect(await screen.findByText("Nothing sent yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add webhook" })).toBeNull();
    press("Close");
    await closed();
  });
});

describe("webhook form", () => {
  it("adds a webhook and shows its secret once", async () => {
    m.create
      .mockRejectedValueOnce(apiError(400, "Address not allowed"))
      .mockResolvedValue({ ...webhook(), raw_secret: "whsec_full" });
    renderWithProviders(<AdminWebhooksPage />);
    press("Add webhook");
    const drawer = within(screen.getByRole("dialog"));
    const submit = drawer.getByRole("button", { name: "Add webhook" });
    type(/^Name/, " Alerts ");
    expect(submit).toBeDisabled();
    type(/^Address/, " https://example.com/a ");
    const deleted = drawer.getByRole("checkbox", { name: "Document deleted" });
    fireEvent.click(deleted);
    fireEvent.click(deleted);
    fireEvent.click(drawer.getByRole("checkbox", { name: "Limit reached" }));
    fireEvent.click(submit);
    expect(await drawer.findByRole("alert")).toHaveTextContent(
      "Address not allowed",
    );
    fireEvent.click(submit);
    expect(await screen.findByText("whsec_full")).toBeInTheDocument();
    expect(m.create).toHaveBeenLastCalledWith({
      name: "Alerts",
      description: null,
      url: "https://example.com/a",
      event_types: ["quota.reached"],
      retry_policy: { max_attempts: 5, backoff_seconds: 60 },
    });
    press("I have saved it");
    expect(screen.queryByText("whsec_full")).toBeNull();
  });

  it("changes a webhook, its state and its retries", async () => {
    renderWithProviders(<AdminWebhooksPage />);
    await chooseRowAction("Edit");
    fireEvent.click(screen.getByRole("checkbox", { name: "Send events" }));
    type(/^Description/, " new ");
    type(/^Attempts/, "7");
    type(/^Wait/, "90");
    press("Save changes");
    await closed();
    expect(m.update).toHaveBeenCalledWith("w1", {
      name: "Ops",
      description: "new",
      url: "https://example.com/hook",
      event_types: ["document.indexed", "moon.rise"],
      retry_policy: { max_attempts: 7, backoff_seconds: 90 },
      status: "disabled",
    });
  });

  it("keeps an active webhook active", async () => {
    renderWithProviders(<AdminWebhooksPage />);
    await chooseRowAction("Edit");
    press("Save changes");
    await closed();
    expect(m.update).toHaveBeenCalledWith(
      "w1",
      expect.objectContaining({ status: "active" }),
    );
  });
});

describe("webhook actions", () => {
  it("replaces the secret after a warning", async () => {
    m.rotate
      .mockRejectedValueOnce(apiError(500, "Not replaced"))
      .mockResolvedValue({ ...webhook(), raw_secret: "whsec_new" });
    renderWithProviders(<AdminWebhooksPage />);
    await chooseRowAction("Replace secret");
    expect(screen.getByText(/The receiver rejects them/)).toBeInTheDocument();
    press("Replace secret");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not replaced");
    press("Replace secret");
    expect(await screen.findByText("whsec_new")).toBeInTheDocument();
    press("I have saved it");
    await closed();
  });

  it("deletes only with the typed name", async () => {
    m.remove.mockRejectedValueOnce(apiError(500, "Not deleted"));
    renderWithProviders(<AdminWebhooksPage />);
    await chooseRowAction("Delete");
    expect(
      screen.getByRole("button", { name: "Delete webhook" }),
    ).toBeDisabled();
    type(/Type/, "Ops");
    press("Delete webhook");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not deleted");
    press("Delete webhook");
    await closed();
    expect(m.remove).toHaveBeenLastCalledWith("w1");
    expect(m.list).toHaveBeenCalledTimes(2);
  });

  it.each([
    [delivery(), "Test to Ops arrived. HTTP 200"],
    [
      delivery({ status: "failed", error_message: "Timed out" }),
      "Test to Ops did not arrive. Timed out",
    ],
    [
      delivery({ status: "failed", http_status_code: 500 }),
      "Test to Ops did not arrive. HTTP 500",
    ],
    [
      delivery({ status: "failed", http_status_code: null }),
      "Test to Ops did not arrive.",
    ],
  ])("reports the test result %#", async (result, text) => {
    m.test.mockResolvedValue({ items: [result] });
    renderWithProviders(<AdminWebhooksPage />);
    await chooseRowAction("Send test");
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(m.test).toHaveBeenCalledWith("w1");
    press("Dismiss");
    await waitFor(() => expect(screen.queryByText(text)).toBeNull());
  });

  it("says when a test could not be sent, and stays quiet without a result", async () => {
    m.test
      .mockRejectedValueOnce(apiError(500, "Not sent"))
      .mockResolvedValueOnce({ items: [] });
    renderWithProviders(<AdminWebhooksPage />);
    await chooseRowAction("Send test");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not sent");
    press("Dismiss");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    await chooseRowAction("Send test");
    await waitFor(() => expect(m.list).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/^Test to/)).toBeNull();
  });

  it("explains deliveries", async () => {
    m.deliveries
      .mockRejectedValueOnce(apiError(500, "Log is down"))
      .mockResolvedValue({
        items: [
          delivery(),
          delivery({
            id: "d2",
            status: "failed",
            http_status_code: null,
            error_message: "Timed out",
            response_body: "busy",
            attempt_count: 2,
            next_retry_at: "2026-06-02T00:00:00Z",
          }),
          delivery({ id: "d3", status: "pending" }),
        ],
      });
    renderWithProviders(<AdminWebhooksPage />);
    await chooseRowAction("Delivery log");
    expect(await screen.findByText("Log is down")).toBeInTheDocument();
    press("Retry");
    expect(await screen.findByText("Arrived")).toBeInTheDocument();
    const drawer = within(screen.getByRole("dialog"));
    for (const text of [
      "Failed",
      "Waiting",
      "Timed out",
      "busy",
      "2 attempts",
    ]) {
      expect(drawer.getByText(text)).toBeInTheDocument();
    }
    expect(drawer.getByText(/Next attempt/)).toBeInTheDocument();
    expect(drawer.getAllByText("HTTP 200")).toHaveLength(2);
  });
});
