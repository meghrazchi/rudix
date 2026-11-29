import { onlineManager } from "@tanstack/react-query";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  apiError,
  renderWithClient,
} from "@/components/admin/bots/testSupport";
import { AdminEmailPage } from "@/components/admin/email/AdminEmailPage";
import { DeliveryLogTable } from "@/components/admin/email/DeliveryLogTable";
import { TemplatePreview } from "@/components/admin/email/TemplatePreview";
import { TestSendForm } from "@/components/admin/email/TestSendForm";

const mocks = vi.hoisted(() => ({
  previewEmailTemplate: vi.fn(),
  getEmailStatus: vi.fn(),
  listEmailTemplates: vi.fn(),
  sendTestEmail: vi.fn(),
  listEmailDeliveryLogs: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: { role: "owner", organizationId: "org-1" },
    },
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/admin-email", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/admin-email")>();
  return { ...actual, ...mocks };
});

const LOG = {
  id: "log-1",
  event_type: "invite_received",
  recipient_email: "user@acme.test",
  subject: "Hello",
  provider: "resend",
  status: "sent",
  attempt_count: 1,
  provider_message_id: null,
  created_at: null,
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.listEmailDeliveryLogs.mockResolvedValue({
    items: [LOG],
    total: 1,
    limit: 25,
    offset: 0,
  });
  mocks.previewEmailTemplate.mockResolvedValue({
    template_name: "invite.html",
    html: "<p>hi</p>",
  });
});

const STATUS = {
  enabled: true,
  provider: "resend",
  from_address: "noreply@acme.test",
  from_name: "Acme",
  reply_to_set: false,
  provider_configured: true,
  test_send_restricted_to_self: false,
  deliveries_24h: { sent: 1, failed: 0, queued: 0 },
};

describe("AdminEmailPage edge states", () => {
  it("leaves the recipient blank when the session has no email", async () => {
    mocks.getEmailStatus.mockResolvedValue(STATUS);
    mocks.listEmailTemplates.mockResolvedValue({
      items: [{ name: "invite.html" }],
    });
    renderWithClient(<AdminEmailPage />);
    // The test-send form comes first; the delivery log filter has its own field.
    const recipients = await screen.findAllByLabelText("Recipient");
    expect(recipients[0]).toHaveValue("");
  });

  it("shows only the header while the queries are paused offline", () => {
    onlineManager.setOnline(false);
    try {
      renderWithClient(<AdminEmailPage />);
      expect(
        screen.getByRole("heading", { name: "Email" }),
      ).toBeInTheDocument();
      expect(screen.queryByText("Delivery status")).toBeNull();
      expect(screen.queryByText("Loading email settings…")).toBeNull();
    } finally {
      onlineManager.setOnline(true);
    }
  });
});

describe("DeliveryLogTable", () => {
  it("shows a dash for a missing timestamp", async () => {
    renderWithClient(<DeliveryLogTable />);
    expect(await screen.findByText("user@acme.test")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
  });

  it("applies filters, then resets them back to the unfiltered list", async () => {
    mocks.listEmailDeliveryLogs.mockImplementation(
      async (filters: { recipient?: string }) =>
        filters.recipient
          ? { items: [], total: 0, limit: 25, offset: 0 }
          : { items: [LOG], total: 1, limit: 25, offset: 0 },
    );
    const user = userEvent.setup();
    renderWithClient(<DeliveryLogTable />);
    await screen.findByText("user@acme.test");
    await user.type(screen.getByLabelText("Recipient"), "zed@acme.test");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    expect(
      await screen.findByText("No deliveries match these filters"),
    ).toBeInTheDocument();
    expect(mocks.listEmailDeliveryLogs).toHaveBeenLastCalledWith(
      expect.objectContaining({ recipient: "zed@acme.test", offset: 0 }),
    );
    await user.click(screen.getByRole("button", { name: "Reset" }));
    expect(await screen.findByText("user@acme.test")).toBeInTheDocument();
    expect(screen.getByLabelText("Recipient")).toHaveValue("");
  });

  it("sends the date range as ISO timestamps when applied", async () => {
    const user = userEvent.setup();
    renderWithClient(<DeliveryLogTable />);
    await screen.findByText("user@acme.test");
    fireEvent.change(screen.getByLabelText("From"), {
      target: { value: "2026-11-01T10:00" },
    });
    fireEvent.change(screen.getByLabelText("To"), {
      target: { value: "2026-11-02T10:00" },
    });
    expect(screen.getByLabelText("From")).toHaveValue("2026-11-01T10:00");
    expect(screen.getByLabelText("To")).toHaveValue("2026-11-02T10:00");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() =>
      expect(mocks.listEmailDeliveryLogs).toHaveBeenLastCalledWith(
        expect.objectContaining({
          from: "2026-11-01T10:00",
          to: "2026-11-02T10:00",
        }),
      ),
    );
  });

  it("retries after a failed load", async () => {
    mocks.listEmailDeliveryLogs.mockRejectedValueOnce(apiError(500));
    const user = userEvent.setup();
    renderWithClient(<DeliveryLogTable />);
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("user@acme.test")).toBeInTheDocument();
    expect(mocks.listEmailDeliveryLogs).toHaveBeenCalledTimes(2);
  });
});

describe("TemplatePreview", () => {
  it("retries a failed preview", async () => {
    mocks.previewEmailTemplate.mockRejectedValueOnce(apiError(500));
    const user = userEvent.setup();
    renderWithClient(<TemplatePreview templates={["invite.html"]} />);
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(
      await screen.findByTitle("Preview of invite.html"),
    ).toBeInTheDocument();
  });

  it("renders neither an error nor a frame while the preview is paused offline", () => {
    onlineManager.setOnline(false);
    try {
      renderWithClient(<TemplatePreview templates={["invite.html"]} />);
      expect(screen.queryByTitle("Preview of invite.html")).toBeNull();
      expect(screen.queryByText("Something went wrong")).toBeNull();
      expect(screen.queryByText("No templates available.")).toBeNull();
    } finally {
      onlineManager.setOnline(true);
    }
  });
});

describe("TestSendForm", () => {
  function renderForm() {
    return renderWithClient(
      <TestSendForm
        templates={["invite.html"]}
        restrictedToSelf={false}
        defaultRecipient="me@acme.test"
      />,
    );
  }

  it("reports a rejected delivery", async () => {
    mocks.sendTestEmail.mockResolvedValue({ sent: false, provider: "resend" });
    const user = userEvent.setup();
    renderForm();
    await user.click(screen.getByRole("button", { name: "Send test" }));
    expect(
      await screen.findByText("resend did not accept the test email."),
    ).toBeInTheDocument();
    expect(mocks.sendTestEmail).toHaveBeenCalledWith(
      expect.objectContaining({
        recipient_email: "me@acme.test",
        template_name: "invite.html",
      }),
    );
  });

  it("shows a sending label while the message is in flight", async () => {
    mocks.sendTestEmail.mockImplementation(() => new Promise(() => {}));
    const user = userEvent.setup();
    renderForm();
    await user.click(screen.getByRole("button", { name: "Send test" }));
    expect(
      await screen.findByRole("button", { name: "Sending…" }),
    ).toBeDisabled();
  });

  it("clears a generic error with Retry", async () => {
    mocks.sendTestEmail.mockRejectedValueOnce(apiError(500));
    const user = userEvent.setup();
    renderForm();
    await user.click(screen.getByRole("button", { name: "Send test" }));
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(
      screen.queryByRole("button", { name: "Retry" }),
    ).not.toBeInTheDocument();
  });
});
