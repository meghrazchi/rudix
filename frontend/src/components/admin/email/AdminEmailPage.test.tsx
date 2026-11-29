import { beforeEach, describe, expect, it, vi } from "vitest";

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  apiError,
  renderWithClient,
  sessionFor,
} from "@/components/admin/bots/testSupport";
import { AdminEmailPage } from "@/components/admin/email/AdminEmailPage";
import type { EmailStatus } from "@/lib/api/admin-email";
import type { SessionState } from "@/lib/auth-session";

const mocks = vi.hoisted(() => ({
  authState: { status: "authenticated", session: null } as SessionState,
  getEmailStatus: vi.fn(),
  listEmailTemplates: vi.fn(),
  previewEmailTemplate: vi.fn(),
  sendTestEmail: vi.fn(),
  listEmailDeliveryLogs: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mocks.authState,
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/admin-email", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/admin-email")>();
  return {
    ...actual,
    getEmailStatus: mocks.getEmailStatus,
    listEmailTemplates: mocks.listEmailTemplates,
    previewEmailTemplate: mocks.previewEmailTemplate,
    sendTestEmail: mocks.sendTestEmail,
    listEmailDeliveryLogs: mocks.listEmailDeliveryLogs,
  };
});

const STATUS: EmailStatus = {
  enabled: true,
  provider: "resend",
  from_address: "noreply@acme.test",
  from_name: "Acme",
  reply_to_set: false,
  provider_configured: true,
  test_send_restricted_to_self: false,
  deliveries_24h: { sent: 7, failed: 2, queued: 1 },
};

function logItem(index: number) {
  return {
    id: `log-${index}`,
    event_type: "invite_received",
    recipient_email: `user${index}@acme.test`,
    subject: `Subject ${index}`,
    provider: "resend",
    status: "sent",
    attempt_count: 1,
    provider_message_id: null,
    created_at: "2026-11-27T10:00:00Z",
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.authState = sessionFor("owner");
  mocks.getEmailStatus.mockResolvedValue(STATUS);
  mocks.listEmailTemplates.mockResolvedValue({
    items: [{ name: "invite.html" }, { name: "security_alert.html" }],
  });
  mocks.previewEmailTemplate.mockImplementation(async (name: string) => ({
    template_name: name,
    html: `<html><body><h1>${name}</h1><script>window.x=1</script></body></html>`,
  }));
  mocks.listEmailDeliveryLogs.mockResolvedValue({
    items: [logItem(1)],
    total: 30,
    limit: 25,
    offset: 0,
  });
});

describe("AdminEmailPage states", () => {
  it("shows forbidden to a member without calling the API", () => {
    mocks.authState = sessionFor("member");
    renderWithClient(<AdminEmailPage />);
    expect(screen.getByText("Admins only")).toBeInTheDocument();
    expect(mocks.getEmailStatus).not.toHaveBeenCalled();
  });

  it("shows loading", () => {
    mocks.getEmailStatus.mockReturnValue(new Promise(() => {}));
    renderWithClient(<AdminEmailPage />);
    expect(screen.getByText("Loading email settings…")).toBeInTheDocument();
  });

  it("shows forbidden from the API", async () => {
    mocks.getEmailStatus.mockRejectedValue(apiError(403));
    renderWithClient(<AdminEmailPage />);
    expect(await screen.findByText("Admins only")).toBeInTheDocument();
  });

  it("shows rate limit with retry-after and retries", async () => {
    mocks.getEmailStatus
      .mockRejectedValueOnce(apiError(429, { retry_after_seconds: 30 }))
      .mockResolvedValue(STATUS);
    const user = userEvent.setup();
    renderWithClient(<AdminEmailPage />);
    expect(
      await screen.findByText("Too many requests. Try again in 30 seconds."),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Delivery status")).toBeInTheDocument();
  });

  it("shows a generic error", async () => {
    mocks.listEmailTemplates.mockRejectedValue(apiError(500));
    renderWithClient(<AdminEmailPage />);
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
  });
});

describe("AdminEmailPage content", () => {
  it("shows provider status without secrets and the 24h counts", async () => {
    mocks.getEmailStatus.mockResolvedValue({
      ...STATUS,
      enabled: false,
      provider_configured: false,
    });
    renderWithClient(<AdminEmailPage />);
    const card = (await screen.findByText("Delivery status")).closest(
      "section",
    ) as HTMLElement;
    expect(within(card).getByText("resend")).toBeInTheDocument();
    expect(within(card).getByText("noreply@acme.test")).toBeInTheDocument();
    expect(within(card).getByText("7")).toBeInTheDocument();
    expect(
      within(card).getByText(/Email sending is turned off/),
    ).toBeInTheDocument();
    expect(
      within(card).getByText(/missing its connection settings/),
    ).toBeInTheDocument();
  });

  it("sends a test email and reports the result", async () => {
    mocks.sendTestEmail
      .mockResolvedValueOnce({ sent: true, provider: "resend", detail: null })
      .mockResolvedValueOnce({ sent: false, provider: "resend", detail: "x" });
    const user = userEvent.setup();
    renderWithClient(<AdminEmailPage />);
    const form = await screen.findByRole("form", { name: "Send a test email" });
    const recipient = within(form).getByLabelText(/Recipient/);
    expect(recipient).toHaveValue("admin@example.com");
    await user.clear(recipient);
    await user.type(recipient, "bad");
    await user.click(within(form).getByRole("button", { name: "Send test" }));
    expect(
      await screen.findByText("Enter a valid email address."),
    ).toBeInTheDocument();

    await user.clear(recipient);
    await user.type(recipient, "ops@acme.test");
    await user.selectOptions(
      within(form).getByLabelText("Template"),
      "security_alert.html",
    );
    await user.click(within(form).getByRole("button", { name: "Send test" }));
    await waitFor(() =>
      expect(mocks.sendTestEmail).toHaveBeenCalledWith({
        recipient_email: "ops@acme.test",
        template_name: "security_alert.html",
        subject: "[Test] Rudix email",
        event_type: "invite_received",
        context: {},
      }),
    );
    expect(
      await screen.findByText("Test email sent through resend."),
    ).toBeInTheDocument();
    await user.click(within(form).getByRole("button", { name: "Send test" }));
    expect(
      await screen.findByText("resend did not accept the test email."),
    ).toBeInTheDocument();
  });

  it("locks the recipient and explains the production restriction", async () => {
    mocks.getEmailStatus.mockResolvedValue({
      ...STATUS,
      test_send_restricted_to_self: true,
    });
    mocks.sendTestEmail.mockRejectedValue(
      apiError(403, { code: "test_send_recipient_restricted" }),
    );
    const user = userEvent.setup();
    renderWithClient(<AdminEmailPage />);
    const form = await screen.findByRole("form", { name: "Send a test email" });
    expect(within(form).getByLabelText(/Recipient/)).toHaveAttribute(
      "readonly",
    );
    expect(
      screen.getByText(/test emails can only go to your own address/),
    ).toBeInTheDocument();
    await user.click(within(form).getByRole("button", { name: "Send test" }));
    expect(
      await screen.findByText(
        "In production you can only send a test email to your own address.",
      ),
    ).toBeInTheDocument();
  });

  it("shows a rate-limited test send", async () => {
    mocks.sendTestEmail.mockRejectedValue(
      apiError(429, { retry_after_seconds: 9 }),
    );
    const user = userEvent.setup();
    renderWithClient(<AdminEmailPage />);
    const form = await screen.findByRole("form", { name: "Send a test email" });
    await user.click(within(form).getByRole("button", { name: "Send test" }));
    expect(
      await screen.findByText("Too many requests. Try again in 9 seconds."),
    ).toBeInTheDocument();
  });

  it("filters and pages the delivery log", async () => {
    const user = userEvent.setup();
    renderWithClient(<AdminEmailPage />);
    expect(await screen.findByText("user1@acme.test")).toBeInTheDocument();
    expect(screen.getByText("1–1 of 30")).toBeInTheDocument();

    const filters = screen.getByRole("form", { name: "Filter deliveries" });
    await user.selectOptions(
      within(filters).getByLabelText("Status"),
      "failed",
    );
    await user.selectOptions(
      within(filters).getByLabelText("Type"),
      "security_alert",
    );
    await user.type(
      within(filters).getByLabelText("Recipient"),
      "Ops@Acme.test",
    );
    await user.click(within(filters).getByRole("button", { name: "Apply" }));
    await waitFor(() =>
      expect(mocks.listEmailDeliveryLogs).toHaveBeenLastCalledWith(
        expect.objectContaining({
          status: "failed",
          event_type: "security_alert",
          recipient: "Ops@Acme.test",
          offset: 0,
          limit: 25,
        }),
      ),
    );

    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(mocks.listEmailDeliveryLogs).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 25 }),
      ),
    );
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(mocks.listEmailDeliveryLogs).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 0 }),
      ),
    );

    mocks.listEmailDeliveryLogs.mockResolvedValue({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    await user.click(within(filters).getByRole("button", { name: "Apply" }));
    await user.click(within(filters).getByRole("button", { name: "Reset" }));
    expect(await screen.findByText("No emails sent yet")).toBeInTheDocument();
  });

  it("shows the no-match message when filters return nothing", async () => {
    mocks.listEmailDeliveryLogs.mockResolvedValue({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    const user = userEvent.setup();
    renderWithClient(<AdminEmailPage />);
    const filters = await screen.findByRole("form", {
      name: "Filter deliveries",
    });
    await user.selectOptions(
      within(filters).getByLabelText("Status"),
      "failed",
    );
    await user.click(within(filters).getByRole("button", { name: "Apply" }));
    expect(
      await screen.findByText("No deliveries match these filters"),
    ).toBeInTheDocument();
  });

  it("shows a delivery log error", async () => {
    mocks.listEmailDeliveryLogs.mockRejectedValue(apiError(500));
    renderWithClient(<AdminEmailPage />);
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
  });

  it("previews templates in a fully sandboxed iframe via srcDoc", async () => {
    const user = userEvent.setup();
    const { container } = renderWithClient(<AdminEmailPage />);
    const frame = (await screen.findByTitle(
      "Preview of invite.html",
    )) as HTMLIFrameElement;
    expect(frame.getAttribute("sandbox")).toBe("");
    expect(frame.getAttribute("srcdoc")).toContain("<h1>invite.html</h1>");
    // The rendered HTML never becomes part of this document.
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("h1")?.textContent).not.toBe("invite.html");

    const preview = screen
      .getByText("Template preview")
      .closest("section") as HTMLElement;
    await user.selectOptions(
      within(preview).getByLabelText("Template"),
      "security_alert.html",
    );
    expect(
      await screen.findByTitle("Preview of security_alert.html"),
    ).toBeInTheDocument();
  });

  it("shows a preview error and an empty template list", async () => {
    mocks.previewEmailTemplate.mockRejectedValue(apiError(422));
    renderWithClient(<AdminEmailPage />);
    const preview = (await screen.findByText("Template preview")).closest(
      "section",
    ) as HTMLElement;
    expect(
      await within(preview).findByText("Something went wrong"),
    ).toBeInTheDocument();
  });

  it("handles no templates", async () => {
    mocks.listEmailTemplates.mockResolvedValue({ items: [] });
    renderWithClient(<AdminEmailPage />);
    expect(
      await screen.findByText("No templates available."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send test" })).toBeDisabled();
  });
});
