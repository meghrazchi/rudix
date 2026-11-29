import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSSOPage } from "@/components/admin/AdminSSOPage";
import { StepUpCancelledError } from "@/lib/auth/step-up";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  role: "owner" as string,
  get: vi.fn(),
  upsert: vi.fn(),
  del: vi.fn(),
  test: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: <T,>(fn: () => Promise<T>) => fn(),
    stepUpDialog: null,
  }),
}));
vi.mock("@/lib/api/sso", () => ({
  getSSOConfig: () => m.get(),
  upsertSSOConfig: (p: unknown) => m.upsert(p),
  deleteSSOConfig: () => m.del(),
  testSSOConnection: (p: unknown) => m.test(p),
}));

function apiError(status: number) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: "m",
    details: null,
    requestId: null,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

const config = (over: Record<string, unknown> = {}) => ({
  id: "c",
  organization_id: "o",
  sso_type: "saml",
  domain: "acme.com",
  enabled: false,
  idp_metadata_url: null,
  sp_entity_id: "sp-ent",
  sp_acs_url: "sp-acs",
  idp_entity_id: null,
  idp_sso_url: null,
  attribute_mapping: {},
  last_test_at: null,
  last_test_result: null,
  created_at: "x",
  updated_at: "x",
  certificate_status: "invalid",
  certificate_count: 0,
  signature_required: true,
  ...over,
});

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminSSOPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "owner";
  m.get.mockResolvedValue(config());
});

describe("AdminSSOPage cov2", () => {
  it("restricts members and non-owner admins stay read-only", async () => {
    m.role = "member";
    const { unmount } = renderPage();
    expect(
      screen.getByText(/Only organization owners and administrators/),
    ).toBeInTheDocument();
    expect(m.get).not.toHaveBeenCalled();
    unmount();
  });

  it("shows the forbidden state when the backend denies access", async () => {
    m.get.mockRejectedValue(apiError(403));
    renderPage();
    expect(
      await screen.findByText(/Only organization owners and administrators/),
    ).toBeInTheDocument();
    expect(m.get).toHaveBeenCalledTimes(1);
  });

  it("shows a retryable error state for load failures", async () => {
    const user = userEvent.setup();
    m.get.mockRejectedValue(apiError(500));
    renderPage();
    await screen.findByRole(
      "button",
      { name: /retry|try again/i },
      { timeout: 8000 },
    );
    m.get.mockResolvedValue(config());
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await screen.findByText("acme.com");
  }, 15000);

  it("renders a disabled config with failing last test and copies values", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    m.get.mockResolvedValue(
      config({
        idp_metadata_url: "https://idp/meta",
        idp_sso_url: "https://idp/sso",
        idp_entity_id: "idp-ent",
        last_test_at: "2026-06-05T00:00:00Z",
        last_test_result: "failure",
        certificate_status: "configured",
        certificate_count: 2,
      }),
    );
    renderPage();
    await screen.findByText("Disabled");
    expect(screen.getByText("failure")).toHaveClass("text-rose-700");
    expect(screen.getByText("2 certificates configured")).toBeInTheDocument();
    expect(screen.getByText("https://idp/meta")).toBeInTheDocument();
    expect(screen.getByText("https://idp/sso")).toBeInTheDocument();
    expect(screen.getByText("idp-ent")).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Copy" })[0]);
    expect(writeText).toHaveBeenCalledWith("sp-ent");
    expect(await screen.findByText("Copied")).toBeInTheDocument();
  });

  it("shows a missing-certificate guidance and success last test", async () => {
    m.get.mockResolvedValue(
      config({
        last_test_at: "2026-06-05T00:00:00Z",
        last_test_result: "success",
        certificate_status: undefined,
        certificate_count: undefined,
        signature_required: undefined,
      }),
    );
    renderPage();
    await screen.findByText("success");
    expect(screen.getByText("success")).toHaveClass("text-emerald-700");
    expect(screen.getByText(/SSO sign-in is refused/)).toBeInTheDocument();
  });

  it("edits an existing XML-based config, switches modes, cancels", async () => {
    const user = userEvent.setup();
    m.get.mockResolvedValue(config({ enabled: true }));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    expect(screen.getAllByRole("radio")[1]).toBeChecked();
    await user.click(screen.getAllByRole("radio")[0]);
    expect(
      screen.getByPlaceholderText("https://idp.company.com/metadata"),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await screen.findByRole("button", { name: "Edit" });
  });

  it("saves a full xml draft with trimmed values and clears the form", async () => {
    const user = userEvent.setup();
    m.get.mockResolvedValue(null);
    m.upsert.mockResolvedValue(config({ domain: "new.com" }));
    renderPage();
    await user.type(
      await screen.findByPlaceholderText("company.com"),
      "new.com",
    );
    await user.selectOptions(screen.getByRole("combobox"), "oidc");
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getAllByRole("radio")[1]);
    await user.type(
      screen.getByPlaceholderText(/EntityDescriptor/),
      " <xml/> ",
    );
    await user.type(
      screen.getByPlaceholderText("https://idp.company.com/sso"),
      "https://idp/sso",
    );
    await user.type(
      screen.getByPlaceholderText("https://idp.company.com"),
      "ent",
    );
    await user.type(
      screen.getByPlaceholderText("-----BEGIN CERTIFICATE-----"),
      "CERT",
    );
    await user.type(
      screen.getByPlaceholderText("Describe what you changed"),
      "note",
    );
    await user.click(
      screen.getByRole("button", { name: "Save Configuration" }),
    );
    await waitFor(() =>
      expect(m.upsert).toHaveBeenCalledWith({
        domain: "new.com",
        sso_type: "oidc",
        enabled: true,
        idp_metadata_url: null,
        idp_metadata_xml: "<xml/>",
        idp_sso_url: "https://idp/sso",
        idp_entity_id: "ent",
        idp_certificate: "CERT",
        change_note: "note",
      }),
    );
    await screen.findByText("new.com");
  });

  it("saves with the url metadata input", async () => {
    const user = userEvent.setup();
    m.get.mockResolvedValue(null);
    m.upsert.mockRejectedValueOnce(new Error("save blew up"));
    renderPage();
    await user.type(await screen.findByPlaceholderText("company.com"), "a.com");
    await user.type(
      screen.getByPlaceholderText("https://idp.company.com/metadata"),
      "https://idp/meta",
    );
    await user.click(
      screen.getByRole("button", { name: "Save Configuration" }),
    );
    expect(await screen.findByText("save blew up")).toBeInTheDocument();
    expect(m.upsert).toHaveBeenCalledWith(
      expect.objectContaining({
        idp_metadata_url: "https://idp/meta",
        idp_metadata_xml: null,
      }),
    );
  });

  it("uses fallback messages for generic errors and ignores step-up cancel", async () => {
    const user = userEvent.setup();
    m.get.mockResolvedValue(null);
    m.upsert.mockRejectedValueOnce({});
    renderPage();
    await user.type(await screen.findByPlaceholderText("company.com"), "a.com");
    await user.click(
      screen.getByRole("button", { name: "Save Configuration" }),
    );
    expect(
      await screen.findByText("Failed to save SSO configuration."),
    ).toBeInTheDocument();
    m.upsert.mockRejectedValueOnce(new StepUpCancelledError());
    await user.click(
      screen.getByRole("button", { name: "Save Configuration" }),
    );
    await waitFor(() => expect(m.upsert).toHaveBeenCalledTimes(2));
  });

  it("tests the connection with success, failure, and error outcomes", async () => {
    const user = userEvent.setup();
    m.get.mockResolvedValue(null);
    renderPage();
    await user.type(
      await screen.findByPlaceholderText("https://idp.company.com/metadata"),
      " https://idp/meta ",
    );
    await user.type(
      screen.getByPlaceholderText("https://idp.company.com/sso"),
      "  ",
    );
    m.test.mockResolvedValueOnce({ success: true, detail: "reachable" });
    await user.click(screen.getByRole("button", { name: "Test Connection" }));
    expect(
      await screen.findByText("reachable", { exact: false }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Connection succeeded/)).toBeInTheDocument();
    expect(m.test).toHaveBeenLastCalledWith({
      idp_metadata_url: "https://idp/meta",
      idp_metadata_xml: null,
      idp_sso_url: null,
    });

    m.test.mockResolvedValueOnce({ success: false, detail: "unreachable" });
    await user.click(screen.getByRole("button", { name: "Test Connection" }));
    expect(await screen.findByText(/Connection failed/)).toBeInTheDocument();

    await user.click(screen.getAllByRole("radio")[1]);
    await user.type(screen.getByPlaceholderText(/EntityDescriptor/), "<x/>");
    m.test.mockRejectedValueOnce({});
    await user.click(screen.getByRole("button", { name: "Test Connection" }));
    expect(
      await screen.findByText("Connection test failed."),
    ).toBeInTheDocument();
    expect(m.test).toHaveBeenLastCalledWith(
      expect.objectContaining({ idp_metadata_xml: "<x/>" }),
    );
  });

  it("removes the config after confirmation and handles remove failures", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Remove" }));
    expect(screen.getByText("Remove SSO?")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Remove SSO?")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Remove" }));
    m.del.mockRejectedValueOnce(new StepUpCancelledError());
    await user.click(screen.getByRole("button", { name: "Remove SSO" }));
    await waitFor(() => expect(m.del).toHaveBeenCalledTimes(1));
    m.del.mockRejectedValueOnce({});
    await user.click(screen.getByRole("button", { name: "Remove SSO" }));
    await waitFor(() => expect(m.del).toHaveBeenCalledTimes(2));
    m.del.mockResolvedValueOnce(undefined);
    await user.click(screen.getByRole("button", { name: "Remove SSO" }));
    await screen.findByPlaceholderText("company.com");
    expect(screen.queryByText("Remove SSO?")).toBeNull();
  });

  it("shows busy labels while mutations are pending", async () => {
    const user = userEvent.setup();
    m.get.mockResolvedValue(null);
    m.test.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "Test Connection" }),
    );
    expect(m.test).toHaveBeenCalledWith({
      idp_metadata_url: null,
      idp_metadata_xml: null,
      idp_sso_url: null,
    });
    expect(screen.getByRole("button", { name: "Testing..." })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Saving..." })).toBeDisabled();
  });

  it("shows busy labels for pending save and remove", async () => {
    const user = userEvent.setup();
    m.get.mockResolvedValue(null);
    m.upsert.mockReturnValue(new Promise(() => {}));
    const first = renderPage();
    await user.type(await screen.findByPlaceholderText("company.com"), "a.com");
    await user.click(
      screen.getByRole("button", { name: "Save Configuration" }),
    );
    expect(
      await screen.findByRole("button", { name: "Saving..." }),
    ).toBeDisabled();
    first.unmount();

    m.get.mockResolvedValue(config());
    m.del.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Remove" }));
    await user.click(screen.getByRole("button", { name: "Remove SSO" }));
    expect(
      await screen.findByRole("button", { name: "Removing..." }),
    ).toBeDisabled();
  });

  it("disables inputs and hides actions for admins editing", async () => {
    m.role = "admin";
    m.get.mockResolvedValue(null);
    renderPage();
    const domain = await screen.findByPlaceholderText("company.com");
    expect(domain).toBeDisabled();
    expect(
      screen.queryByRole("button", { name: "Save Configuration" }),
    ).toBeNull();
  });
});
