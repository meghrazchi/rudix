import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSCIMPage } from "@/components/admin/AdminSCIMPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  role: "owner" as string | undefined,
  config: vi.fn(),
  enable: vi.fn(),
  rotate: vi.fn(),
  disable: vi.fn(),
  domains: vi.fn(),
  add: vi.fn(),
  check: vi.fn(),
  remove: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { session: m.role ? { role: m.role } : null },
  }),
}));
vi.mock("@/lib/api/scim", () => ({
  getSCIMConfig: () => m.config(),
  enableSCIM: () => m.enable(),
  rotateSCIMToken: () => m.rotate(),
  disableSCIM: () => m.disable(),
  listDomainVerifications: () => m.domains(),
  initiateDomainVerification: (payload: unknown) => m.add(payload),
  checkDomainVerification: (id: string) => m.check(id),
  deleteDomainVerification: (id: string) => m.remove(id),
}));

const config = (over: Record<string, unknown> = {}) => ({
  id: "s1",
  scim_base_url: "https://api.example.com/scim/v2",
  token_hint: "ab12",
  provisioned_count: 7,
  deprovisioned_count: 2,
  last_sync_at: null,
  last_sync_error: null,
  ...over,
});
const domain = (over: Record<string, unknown> = {}) => ({
  id: "d1",
  domain: "acme.com",
  status: "pending",
  txt_record_name: "_rudix.acme.com",
  txt_record_value: "verify=123",
  last_checked_at: null,
  failure_reason: null,
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const dialog = () => within(screen.getByRole("dialog"));
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "owner";
  m.config.mockResolvedValue(config());
  m.domains.mockResolvedValue([]);
});

describe("automatic accounts", () => {
  it("is closed to members and when the server denies access", async () => {
    m.role = undefined;
    const { unmount } = renderWithProviders(<AdminSCIMPage />);
    expect(screen.getByText(/Only organization owners/)).toBeInTheDocument();
    expect(m.config).not.toHaveBeenCalled();
    unmount();
    m.role = "admin";
    m.config.mockRejectedValue(apiError(403));
    renderWithProviders(<AdminSCIMPage />);
    expect(
      await screen.findByText(/Only organization owners/),
    ).toBeInTheDocument();
  });

  it("shows load errors of both parts and tries again", async () => {
    m.config.mockRejectedValue(apiError(500, "No settings"));
    m.domains.mockRejectedValue(apiError(500, "No list"));
    renderWithProviders(<AdminSCIMPage />);
    await waitFor(
      () =>
        expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(
          2,
        ),
      { timeout: 8000 },
    );
    m.config.mockResolvedValue(config());
    m.domains.mockResolvedValue([domain()]);
    screen
      .getAllByRole("button", { name: "Retry" })
      .forEach((button) => fireEvent.click(button));
    expect(await screen.findByText("…ab12")).toBeInTheDocument();
    expect(await screen.findByText("acme.com")).toBeInTheDocument();
  }, 12_000);

  it("shows the numbers, the last sync and its error", async () => {
    m.config.mockResolvedValue(
      config({
        last_sync_at: "2026-06-05T00:00:00Z",
        last_sync_error: "Token refused",
      }),
    );
    renderWithProviders(<AdminSCIMPage />);
    expect(await screen.findByText("7")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Token refused");
    expect(screen.getByTestId("scim-support-note")).toHaveTextContent(
      /not for groups/,
    );
  });

  it("gives admins no actions", async () => {
    m.role = "admin";
    m.domains.mockResolvedValue([domain()]);
    renderWithProviders(<AdminSCIMPage />);
    expect(await screen.findByText("Not yet")).toBeInTheDocument();
    await screen.findByText("acme.com");
    expect(screen.queryByRole("button", { name: "Turn off" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Actions/ })).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("tells admins that an owner has to turn it on", async () => {
    m.role = "admin";
    m.config.mockResolvedValue(null);
    renderWithProviders(<AdminSCIMPage />);
    expect(await screen.findByText(/owner/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Turn on" })).toBeNull();
  });

  it("turns it on, shows the token once and drops it", async () => {
    m.config.mockResolvedValue(null);
    renderWithProviders(<AdminSCIMPage />);
    await screen.findByRole("button", { name: "Turn on" });
    m.enable.mockRejectedValueOnce(apiError(500, "Could not turn on"));
    press("Turn on");
    expect(await screen.findByText("Could not turn on")).toBeInTheDocument();
    m.enable.mockResolvedValue({
      config: config(),
      bearer_token: "secret-token",
    });
    press("Turn on");
    expect(await screen.findByText("secret-token")).toBeInTheDocument();
    press("I have saved it");
    await closed();
    expect(screen.queryByText("secret-token")).toBeNull();
    expect(screen.getByText("…ab12")).toBeInTheDocument();
  });

  it("asks before replacing the token and shows the error there", async () => {
    m.rotate.mockRejectedValueOnce(apiError(500, "Could not replace"));
    renderWithProviders(<AdminSCIMPage />);
    await screen.findByText("…ab12");
    press("Replace token");
    expect(m.rotate).not.toHaveBeenCalled();
    fireEvent.click(dialog().getByRole("button", { name: "Replace token" }));
    expect(await dialog().findByText("Could not replace")).toBeInTheDocument();
    m.rotate.mockResolvedValue({
      config: config({ token_hint: "cd34" }),
      bearer_token: "next-token",
    });
    fireEvent.click(dialog().getByRole("button", { name: "Replace token" }));
    expect(await screen.findByText("next-token")).toBeInTheDocument();
  });

  it("turns it off only after a warning about access", async () => {
    m.disable.mockResolvedValue(undefined);
    renderWithProviders(<AdminSCIMPage />);
    await screen.findByText("…ab12");
    press("Turn off");
    expect(dialog().getByText(/keep their access/)).toBeInTheDocument();
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    await closed();
    expect(m.disable).not.toHaveBeenCalled();
    press("Turn off");
    fireEvent.click(dialog().getByRole("button", { name: "Turn off" }));
    expect(
      await screen.findByRole("button", { name: "Turn on" }),
    ).toBeInTheDocument();
    await closed();
  });
});

describe("domains", () => {
  it("adds a domain and shows its DNS record", async () => {
    renderWithProviders(<AdminSCIMPage />);
    expect(await screen.findByText("No domains")).toBeInTheDocument();
    const add = screen.getByRole("button", { name: "Add domain" });
    expect(add).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Domain"), {
      target: { value: " acme.com " },
    });
    m.add.mockRejectedValueOnce(apiError(422, "Not a domain"));
    fireEvent.click(add);
    expect(await screen.findByText("Not a domain")).toBeInTheDocument();
    press("Dismiss");
    await waitFor(() => expect(screen.queryByText("Not a domain")).toBeNull());
    m.add.mockResolvedValue(domain());
    fireEvent.click(add);
    expect(await screen.findByText("verify=123")).toBeInTheDocument();
    expect(m.add).toHaveBeenCalledWith({ domain: "acme.com" });
    press("Done");
    await closed();
    expect(screen.getByLabelText("Domain")).toHaveValue("");
    expect(screen.getByText("Waiting for the DNS record")).toBeInTheDocument();
  });

  it("replaces an entry that is started again", async () => {
    m.domains.mockResolvedValue([domain({ status: "failed" })]);
    m.add.mockResolvedValue(domain());
    renderWithProviders(<AdminSCIMPage />);
    await screen.findByText("Not verified");
    fireEvent.change(screen.getByLabelText("Domain"), {
      target: { value: "acme.com" },
    });
    press("Add domain");
    await screen.findByRole("dialog");
    expect(screen.queryByText("Not verified")).toBeNull();
  });

  it("adds to a list that could not be loaded", async () => {
    m.domains.mockRejectedValue(apiError(403, "Denied"));
    m.add.mockResolvedValue(domain());
    renderWithProviders(<AdminSCIMPage />);
    await screen.findByText("…ab12");
    fireEvent.change(screen.getByLabelText("Domain"), {
      target: { value: "acme.com" },
    });
    press("Add domain");
    expect(await screen.findByText("acme.com")).toBeInTheDocument();
  });

  it("checks one domain, shows the answer and a failed check", async () => {
    m.domains.mockResolvedValue([
      domain(),
      domain({ id: "d2", domain: "beta.com", status: "verified" }),
    ]);
    m.check.mockRejectedValueOnce(apiError(500, "DNS is slow"));
    renderWithProviders(<AdminSCIMPage />);
    await screen.findByText("beta.com");
    await openRowMenu("beta.com");
    expect(screen.queryByRole("button", { name: "Check now" })).toBeNull();
    await chooseRowAction("Check now", "acme.com");
    expect(await screen.findByText("DNS is slow")).toBeInTheDocument();
    m.check.mockResolvedValue({
      id: "d1",
      status: "failed",
      failure_reason: "Record not found",
      last_checked_at: "2026-06-05T00:00:00Z",
    });
    await chooseRowAction("Check now", "acme.com");
    expect(await screen.findByText("Record not found")).toBeInTheDocument();
    expect(screen.getByText(/^Checked/)).toBeInTheDocument();
    expect(screen.getByText("Verified")).toBeInTheDocument();
  });

  it("shows the record again and removes a domain after asking", async () => {
    m.domains.mockResolvedValue([domain()]);
    renderWithProviders(<AdminSCIMPage />);
    await chooseRowAction("Show DNS record", "acme.com");
    expect(screen.getByText("_rudix.acme.com")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    await closed();
    m.remove.mockRejectedValueOnce(apiError(500, "Could not remove"));
    await chooseRowAction("Remove", "acme.com");
    fireEvent.click(dialog().getByRole("button", { name: "Remove" }));
    expect(await dialog().findByText("Could not remove")).toBeInTheDocument();
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    await closed();
    m.remove.mockResolvedValue(undefined);
    await chooseRowAction("Remove", "acme.com");
    fireEvent.click(dialog().getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("No domains")).toBeInTheDocument();
    expect(m.remove).toHaveBeenCalledWith("d1");
  });
});
