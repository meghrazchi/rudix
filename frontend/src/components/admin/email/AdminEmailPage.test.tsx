import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminEmailPage } from "@/components/admin/email/AdminEmailPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api, search } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
  search: { current: "" },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));
vi.mock("next/navigation", async (original) => ({
  ...(await original<object>()),
  usePathname: () => "/admin/organization/email",
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(search.current),
}));

const STATUS = "/admin/email/status";
const TEMPLATES = "/admin/email/templates";
const LOG = "/admin/email/delivery-logs";
const PREVIEW = "/admin/email/preview";
const SEND = "/admin/email/test-send";

const status = (over: Record<string, unknown> = {}) => ({
  enabled: true,
  provider: "resend",
  from_address: "noreply@acme.test",
  from_name: "Acme",
  reply_to_set: false,
  provider_configured: true,
  test_send_restricted_to_self: false,
  deliveries_24h: { sent: 1200, failed: 2, queued: 1 },
  ...over,
});
const message = (over: Record<string, unknown> = {}) => ({
  id: "l1",
  event_type: "invite_received",
  recipient_email: "user1@acme.test",
  subject: "Welcome",
  status: "sent",
  attempt_count: 3,
  created_at: "2026-12-24T10:00:00Z",
  ...over,
});
const render = (tab = "", role: AppRole = "owner") => {
  search.current = tab ? `tab=${tab}` : "";
  return renderWithProviders(<AdminEmailPage />, {
    session: testSession(role),
  });
};
/** The body of the last request to a path. */
const bodyOf = (path: string): unknown => {
  const call = api.current.request.mock.calls
    .filter(([url]) => url === path)
    .at(-1);
  return JSON.parse((call?.[1] as { body: string }).body);
};
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const set = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const openTest = async () => {
  const button = await screen.findByRole("button", {
    name: "Send a test email",
  });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  return within(await screen.findByRole("dialog"));
};

beforeEach(() => {
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  api.current = createFakeApi();
  api.current.reply({
    [STATUS]: status(),
    [TEMPLATES]: {
      items: [
        { name: "invite.html" },
        { name: "security_alert.html" },
        { name: "password_changed.html" },
      ],
    },
    [LOG]: {
      items: [
        message(),
        message({
          id: "l2",
          recipient_email: "user2@acme.test",
          event_type: "new_kind",
          status: "bounced",
        }),
      ],
      total: 60,
    },
  });
});

describe("email", () => {
  it("lists sent messages in words", async () => {
    render();
    expect(
      await screen.findByText(
        "Last 24 hours: 1,200 sent, 2 failed, 1 waiting.",
      ),
    ).toBeInTheDocument();
    await screen.findByText("user1@acme.test");
    expect(
      screen
        .getAllByRole("row")
        .slice(1)
        .map((row) => row.textContent),
    ).toEqual([
      "user1@acme.testInvitationsWelcomeSentyesterday",
      "user2@acme.testnew kindWelcomeNot deliveredyesterday",
    ]);
    press("Columns");
    fireEvent.click(screen.getByRole("checkbox", { name: "Attempts" }));
    expect(screen.getAllByText("3")).toHaveLength(2);
  });

  it("filters by status, topic, address and days, and pages", async () => {
    render();
    await screen.findByText("user1@acme.test");
    const last = () => api.current.callsTo(LOG).at(-1)?.query;
    press("Next page");
    await waitFor(() => expect(last()?.offset).toBe("25"));
    set("Status", "failed");
    set("About", "security_alert");
    set("Find an email address", " ops@acme.test ");
    press("Choose dates");
    set("From", "2026-12-01");
    expect(screen.getByText("Dec 1 to ...")).toBeInTheDocument();
    set("Until", "2026-12-05");
    expect(screen.getByText("Dec 1 to Dec 5")).toBeInTheDocument();
    await waitFor(() =>
      expect(last()).toEqual({
        status: "failed",
        event_type: "security_alert",
        recipient: "ops@acme.test",
        from: new Date("2026-12-01T00:00:00").toISOString(),
        to: new Date("2026-12-05T23:59:59").toISOString(),
        limit: "25",
        offset: "0",
      }),
    );
    set("From", "");
    expect(screen.getByText("... to Dec 5")).toBeInTheDocument();
    api.current.reply({ [LOG]: { items: [], total: 0 } });
    press("Clear filters");
    set("Find an email address", "");
    expect(await screen.findByText("No messages match")).toBeInTheDocument();
  });

  it("explains an empty log and tries a failed one again", async () => {
    api.current.reply({ [LOG]: apiFailure(500) });
    render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [LOG]: { items: [], total: 0 } });
    fireEvent.click(retry);
    expect(await screen.findByText("No messages sent yet")).toBeInTheDocument();
  });

  it("sends a test message and says whether it left", async () => {
    render();
    const dialog = await openTest();
    expect(dialog.getByLabelText("Recipient")).not.toHaveAttribute("readonly");
    set("Recipient", "bad");
    set("Subject", " ");
    fireEvent.click(dialog.getByRole("button", { name: "Send" }));
    expect(
      await dialog.findByText("Enter a valid email address."),
    ).toBeInTheDocument();
    expect(dialog.getByText("Enter a subject.")).toBeInTheDocument();
    set("Recipient", "ops@acme.test");
    set("Subject", "Hello");
    set("Template", "security_alert.html");
    api.current.reply({ [`POST ${SEND}`]: { sent: true, provider: "resend" } });
    fireEvent.click(dialog.getByRole("button", { name: "Send" }));
    expect(
      await dialog.findByText("Test email sent through resend."),
    ).toBeInTheDocument();
    expect(bodyOf(SEND)).toMatchObject({
      template_name: "security_alert.html",
      language: "en",
    });
    api.current.reply({
      [`POST ${SEND}`]: { sent: false, provider: "resend" },
    });
    fireEvent.click(dialog.getByRole("button", { name: "Send" }));
    expect(
      await dialog.findByText("resend did not accept the test email."),
    ).toBeInTheDocument();
    fireEvent.click(dialog.getAllByRole("button", { name: "Close" })[1]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("allows only the own address where that is the rule", async () => {
    const refused = Object.assign(apiFailure(403), {
      code: "test_send_recipient_restricted",
    });
    api.current.reply({
      [STATUS]: status({ test_send_restricted_to_self: true }),
      [`POST ${SEND}`]: refused,
    });
    render();
    const dialog = await openTest();
    expect(dialog.getByLabelText("Recipient")).toHaveAttribute("readonly");
    fireEvent.click(dialog.getByRole("button", { name: "Send" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent(
      "In production you can only send a test email to your own address.",
    );
    api.current.reply({ [`POST ${SEND}`]: apiFailure(429, "Slow down") });
    fireEvent.click(dialog.getByRole("button", { name: "Send" }));
    await waitFor(() =>
      expect(dialog.getByRole("alert")).not.toHaveTextContent("In production"),
    );
  });

  it("starts empty for a person without an address", async () => {
    search.current = "";
    renderWithProviders(<AdminEmailPage />, {
      session: { ...testSession("owner"), email: null },
    });
    const dialog = await openTest();
    expect(dialog.getByLabelText("Recipient")).toHaveValue("");
  });

  it("shows the sender without secrets", async () => {
    api.current.reply({
      [STATUS]: status({ reply_to_set: true, from_name: "", from_address: "" }),
    });
    render("sender");
    expect(await screen.findByText("resend")).toBeInTheDocument();
    expect(screen.getAllByText("-")).toHaveLength(2);
    expect(screen.getAllByText("Yes")).toHaveLength(3);
  });

  it("previews templates in a fully sandboxed frame", async () => {
    api.current.reply({
      [`POST ${PREVIEW}`]: {
        template_name: "invite.html",
        html: "<h1>Hi</h1><script>window.x=1</script>",
      },
    });
    const { container } = render("templates");
    const frame = await screen.findByTitle("Preview of Invitations");
    expect(frame.getAttribute("sandbox")).toBe("");
    expect(frame.getAttribute("srcdoc")).toContain("<h1>Hi</h1>");
    // The rendered HTML never becomes part of this document.
    expect(container.querySelector("script")).toBeNull();
    set("Language", "fa");
    await waitFor(() =>
      expect(bodyOf(PREVIEW)).toMatchObject({
        template_name: "invite.html",
        language: "fa",
      }),
    );
    api.current.reply({ [`POST ${PREVIEW}`]: apiFailure(422) });
    set("Template", "password_changed.html");
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({
      [`POST ${PREVIEW}`]: { template_name: "password_changed.html", html: "" },
    });
    fireEvent.click(retry);
    expect(
      await screen.findByTitle("Preview of Password changed"),
    ).toBeInTheDocument();
  });

  it.each([
    [status({ enabled: false }), /^Email is turned off/],
    [status({ provider_configured: false }), /is not set up yet/],
  ])("warns when nothing can be sent", async (state, text) => {
    api.current.reply({ [STATUS]: state, [TEMPLATES]: { items: [] } });
    render("templates");
    expect(await screen.findByRole("note")).toHaveTextContent(text);
    expect(
      await screen.findByText("No templates available."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Send a test email" }),
    ).toBeDisabled();
  });

  it("tries the sender and the templates again", async () => {
    api.current.reply({
      [STATUS]: apiFailure(500),
      [TEMPLATES]: apiFailure(500),
    });
    const sender = render("sender");
    const again = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [STATUS]: status() });
    fireEvent.click(again);
    expect(await screen.findByText("Acme")).toBeInTheDocument();
    sender.unmount();
    render("templates");
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [TEMPLATES]: { items: [] } });
    fireEvent.click(retry);
    expect(
      await screen.findByText("No templates available."),
    ).toBeInTheDocument();
  });

  it("is closed to other roles and after a refusal", async () => {
    api.current.reply({ [STATUS]: apiFailure(403) });
    const refused = render();
    expect(
      await screen.findByText("Only for owners and admins"),
    ).toBeInTheDocument();
    refused.unmount();
    api.current.reset();
    render("", "member");
    expect(screen.getByText("Only for owners and admins")).toBeInTheDocument();
    expect(api.current.calls).toHaveLength(0);
  });
});
