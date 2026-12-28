import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSSOPage } from "@/components/admin/AdminSSOPage";
import type { SSOConfig } from "@/lib/api/sso";
import { StepUpCancelledError } from "@/lib/auth/step-up";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  role: "owner" as string | undefined,
  get: vi.fn(),
  save: vi.fn(),
  remove: vi.fn(),
  test: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { session: m.role ? { role: m.role } : null },
  }),
}));
vi.mock("@/lib/api/sso", () => ({
  getSSOConfig: () => m.get(),
  upsertSSOConfig: (payload: unknown) => m.save(payload),
  deleteSSOConfig: () => m.remove(),
  testSSOConnection: (payload: unknown) => m.test(payload),
}));

const config = (over: Partial<SSOConfig> = {}): SSOConfig => ({
  id: "cfg-1",
  organization_id: "org-1",
  sso_type: "saml",
  domain: "acme.com",
  enabled: true,
  idp_metadata_url: "https://idp.acme.com/metadata",
  sp_entity_id: "https://app.example.com/sso/metadata",
  sp_acs_url: "https://api.example.com/sso/callback",
  idp_entity_id: "https://idp.acme.com",
  idp_sso_url: "https://idp.acme.com/sso",
  attribute_mapping: {},
  last_test_at: null,
  last_test_result: null,
  created_at: "2026-06-05T00:00:00Z",
  updated_at: "2026-06-05T00:00:00Z",
  certificate_status: "configured",
  certificate_count: 1,
  signature_required: true,
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const open = async (current: SSOConfig | null) => {
  m.get.mockResolvedValue(current);
  renderWithProviders(<AdminSSOPage />);
  await screen.findByText(current ? "acme.com" : "Email domain");
};
const edit = async (current: SSOConfig) => {
  await open(current);
  press("Edit");
};

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "owner";
});

describe("AdminSSOPage", () => {
  it("is closed to members and when the server denies access", async () => {
    m.role = undefined;
    const { unmount } = renderWithProviders(<AdminSSOPage />);
    expect(screen.getByText(/Only organization owners/)).toBeInTheDocument();
    expect(m.get).not.toHaveBeenCalled();
    unmount();
    m.role = "admin";
    m.get.mockRejectedValue(apiError(403));
    renderWithProviders(<AdminSSOPage />);
    expect(
      await screen.findByText(/Only organization owners/),
    ).toBeInTheDocument();
  });

  it("shows a load error and tries again", async () => {
    m.get.mockRejectedValue(apiError(500, "Server is down"));
    renderWithProviders(<AdminSSOPage />);
    const retry = await screen.findByRole(
      "button",
      { name: "Retry" },
      { timeout: 8000 },
    );
    m.get.mockResolvedValue(config());
    fireEvent.click(retry);
    expect(await screen.findByText("acme.com")).toBeInTheDocument();
  }, 12_000);

  it("shows admins the configuration without actions", async () => {
    m.role = "admin";
    await open(config());
    expect(screen.getByText("On")).toBeInTheDocument();
    expect(screen.getByText("SAML 2.0")).toBeInTheDocument();
    expect(
      screen.getByText("https://app.example.com/sso/metadata"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("https://api.example.com/sso/callback"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
  });

  it("tells admins that only an owner can set it up", async () => {
    m.role = "admin";
    m.get.mockResolvedValue(null);
    renderWithProviders(<AdminSSOPage />);
    expect(await screen.findByText(/only an owner/i)).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("shows the last test and missing provider values", async () => {
    await open(
      config({
        enabled: false,
        sso_type: "oidc",
        idp_metadata_url: null,
        idp_sso_url: null,
        idp_entity_id: null,
        last_test_at: "2026-06-05T00:00:00Z",
        last_test_result: "failure",
      }),
    );
    expect(screen.getByText("Off")).toBeInTheDocument();
    expect(screen.getByText("OIDC")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getAllByText("-")).toHaveLength(3);
  });

  it("shows a successful last test", async () => {
    await open(
      config({
        last_test_at: "2026-06-05T00:00:00Z",
        last_test_result: "success",
      }),
    );
    expect(screen.getByText("Worked")).toBeInTheDocument();
  });

  it("says whether the signing certificate can verify sign-ins", async () => {
    const status = () => screen.getByTestId("sso-certificate-status");
    m.get.mockResolvedValue(config({ certificate_count: undefined }));
    const first = renderWithProviders(<AdminSSOPage />);
    await screen.findByText("acme.com");
    expect(status()).not.toHaveTextContent(/without/i);
    first.unmount();

    m.get.mockResolvedValue(config({ certificate_status: "invalid" }));
    const second = renderWithProviders(<AdminSSOPage />);
    await screen.findByText("acme.com");
    const withGuidance = status().querySelectorAll("p").length;
    second.unmount();

    m.get.mockResolvedValue(
      config({ certificate_status: undefined, signature_required: false }),
    );
    renderWithProviders(<AdminSSOPage />);
    await screen.findByText("acme.com");
    expect(status().querySelectorAll("p")).toHaveLength(withGuidance - 1);
  });

  it("sets it up with trimmed values and warns before turning it on", async () => {
    m.save.mockResolvedValue(config());
    await open(null);
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    type(/Email domain/, " acme.com ");
    type(/Metadata address/, " https://idp.acme.com/metadata ");
    expect(screen.queryByText(/they cannot sign in/)).toBeNull();
    fireEvent.click(screen.getByLabelText(/Turn on single sign-on/));
    expect(screen.getByText(/they cannot sign in/)).toBeInTheDocument();
    fireEvent.click(save);
    expect(await screen.findByRole("button", { name: "Edit" })).toBeVisible();
    expect(m.save).toHaveBeenCalledWith({
      domain: "acme.com",
      sso_type: "saml",
      enabled: true,
      idp_metadata_url: "https://idp.acme.com/metadata",
      idp_metadata_xml: null,
      idp_sso_url: null,
      idp_entity_id: null,
      idp_certificate: null,
      change_note: null,
    });
  });

  it("changes an XML based configuration and keeps the certificate secret", async () => {
    m.save.mockResolvedValue(config());
    await edit(config({ idp_metadata_url: null }));
    expect(screen.getByLabelText(/Signing certificate/)).toHaveValue("");
    type(/Metadata XML/, " <xml/> ");
    type(/Protocol/, "oidc");
    type(/Signing certificate/, " CERT ");
    type(/Note about/, " rotated ");
    press("Save");
    await screen.findByRole("button", { name: "Edit" });
    expect(m.save).toHaveBeenCalledWith(
      expect.objectContaining({
        sso_type: "oidc",
        idp_metadata_url: null,
        idp_metadata_xml: "<xml/>",
        idp_sso_url: "https://idp.acme.com/sso",
        idp_entity_id: "https://idp.acme.com",
        idp_certificate: "CERT",
        change_note: "rotated",
      }),
    );
  });

  it("warns about lost sign-in and cancels without saving", async () => {
    await edit(config());
    expect(screen.queryByText(/After saving/)).toBeNull();
    type(/Email domain/, "other.com");
    expect(screen.getByText(/with the old domain/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/Turn on single sign-on/));
    expect(screen.getByText(/nobody can sign in/)).toBeInTheDocument();
    press("Cancel");
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(m.save).not.toHaveBeenCalled();
  });

  it("shows a save error, but not a cancelled password check", async () => {
    await edit(config());
    m.save.mockRejectedValueOnce(apiError(422, "Domain is taken"));
    press("Save");
    expect(await screen.findByText("Domain is taken")).toBeInTheDocument();
    m.save.mockRejectedValueOnce(new StepUpCancelledError());
    press("Save");
    await waitFor(() => expect(m.save).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("tests the connection: works, does not work, error", async () => {
    await edit(config());
    m.test.mockResolvedValueOnce({ success: true, detail: "Reachable" });
    press("Test connection");
    expect(await screen.findByText("The connection works")).toBeVisible();
    expect(screen.getByText("Reachable")).toBeInTheDocument();
    expect(m.test).toHaveBeenCalledWith({
      idp_metadata_url: "https://idp.acme.com/metadata",
      idp_metadata_xml: null,
      idp_sso_url: "https://idp.acme.com/sso",
    });
    type(/How to connect/, "xml");
    type(/Metadata XML/, "<xml/>");
    m.test.mockResolvedValueOnce({ success: false, detail: "No answer" });
    press("Test connection");
    expect(
      await screen.findByText("The connection does not work"),
    ).toBeVisible();
    expect(m.test).toHaveBeenLastCalledWith(
      expect.objectContaining({ idp_metadata_xml: "<xml/>" }),
    );
    m.test.mockRejectedValueOnce(apiError(500, "Test failed to start"));
    press("Test connection");
    expect(await screen.findByText("Test failed to start")).toBeVisible();
  });

  it("removes it only after the domain is typed, and shows the error", async () => {
    await open(config());
    press("Remove");
    const dialog = within(screen.getByRole("dialog"));
    const confirm = dialog.getByRole("button", {
      name: "Remove single sign-on",
    });
    expect(confirm).toBeDisabled();
    fireEvent.change(dialog.getByRole("textbox"), {
      target: { value: "acme.com" },
    });
    m.remove.mockRejectedValueOnce(apiError(500, "Could not remove"));
    fireEvent.click(confirm);
    expect(await dialog.findByText("Could not remove")).toBeInTheDocument();
    m.remove.mockRejectedValueOnce(new StepUpCancelledError());
    fireEvent.click(confirm);
    await waitFor(() =>
      expect(dialog.queryByText("Could not remove")).toBeNull(),
    );
    fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    press("Remove");
    fireEvent.change(within(screen.getByRole("dialog")).getByRole("textbox"), {
      target: { value: "acme.com" },
    });
    m.remove.mockResolvedValue(undefined);
    press("Remove single sign-on");
    expect(await screen.findByLabelText(/Email domain/)).toHaveValue("");
  });
});
