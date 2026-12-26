import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DefaultsPage } from "@/components/admin/console/DefaultsPage";
import { OrganizationPage } from "@/components/admin/console/OrganizationPage";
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
  usePathname: () => "/admin/organization/defaults",
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(search.current),
}));

const ORG = "/organization";
const SETTINGS = "/organization/settings";
const ONBOARDING = "/admin/onboarding/config";
const RESET = "/admin/onboarding/reset";

const profile = (over: Record<string, unknown> = {}) => ({
  id: "org-1",
  name: "Acme Tools",
  slug: "acme",
  primary_domain: "acme.com",
  domain_allowlist: ["acme.com"],
  support_email: "help@acme.com",
  description: "Garden tools",
  created_at: "2026-01-12T09:00:00Z",
  plan: "Team",
  ...over,
});
const settings = (over: Record<string, unknown> = {}) => ({
  default_member_role: "member",
  invite_only: false,
  allowed_email_domains: [],
  default_document_visibility: "private",
  default_collection: null,
  retention_days: null,
  source_download: "admins",
  evaluation_access: false,
  agentic_access: false,
  mcp_access: false,
  analytics_enabled: true,
  ...over,
});
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const openOrganization = (role: AppRole = "admin") =>
  renderWithProviders(<OrganizationPage />, { session: testSession(role) });
const openDefaults = (tab = "", role: AppRole = "admin") => {
  search.current = tab ? `tab=${tab}` : "";
  return renderWithProviders(<DefaultsPage />, { session: testSession(role) });
};

beforeEach(() => {
  search.current = "";
  api.current = createFakeApi();
  api.current.reply({ [ORG]: profile(), [SETTINGS]: settings() });
  vi.stubEnv("NEXT_PUBLIC_ORGANIZATION_PROFILE_URL", ORG);
  vi.stubEnv("NEXT_PUBLIC_ORGANIZATION_SETTINGS_URL", SETTINGS);
});

describe("organization page", () => {
  it("lets an admin change every field and sends cleared ones as null", async () => {
    openOrganization();
    expect(await screen.findByLabelText("Name")).toHaveValue("Acme Tools");
    expect(screen.getByText("org-1")).toBeVisible();
    expect(screen.getByText("AT")).toBeVisible();
    expect(screen.getByText("Jan 12, 2026")).toBeVisible();
    expect(screen.getByRole("link", { name: "View billing" })).toHaveAttribute(
      "href",
      "/admin/organization/billing",
    );
    api.current.reply({
      [`PATCH ${ORG}`]: (call: { json?: unknown }) =>
        profile(call.json as Record<string, unknown>),
    });
    type("Name", " Acme ");
    type("Main domain", "");
    type("Support email", "");
    type("Description", "");
    type("Domains that may join", "a.com, ,b.com");
    press("Save changes");
    expect(await screen.findByText("Changes saved.")).toBeVisible();
    expect(api.current.callsTo(ORG, "PATCH")[0].json).toEqual({
      name: "Acme",
      slug: "acme",
      primary_domain: null,
      domain_allowlist: ["a.com", "b.com"],
      support_email: null,
      description: null,
    });
    expect(screen.getByLabelText("Domains that may join")).toHaveValue(
      "a.com, b.com",
    );
  });

  it("names what the server did not keep", async () => {
    openOrganization();
    await screen.findByLabelText("Name");
    api.current.reply({ [`PATCH ${ORG}`]: profile({ name: "Acme" }) });
    type("Name", "Acme");
    type("Support email", "new@acme.com");
    press("Save changes");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /does not support it yet: Support email$/,
    );
    expect(screen.queryByText("Changes saved.")).toBeNull();
    expect(screen.getByLabelText("Support email")).toHaveValue("help@acme.com");
  });

  it("checks the fields before it asks the server", async () => {
    openOrganization();
    await screen.findByLabelText("Name");
    type("Name", " ");
    expect(screen.getByText("?")).toBeVisible();
    type("Short name", "Acme Org!");
    type("Main domain", "acme");
    type("Support email", "help");
    press("Save changes");
    expect(await screen.findByText("Enter a name.")).toBeVisible();
    expect(
      screen.getByText("Use lowercase letters, digits and hyphens only."),
    ).toBeVisible();
    expect(
      screen.getByText("Enter a domain such as example.com."),
    ).toBeVisible();
    expect(screen.getByText("Enter a valid email address.")).toBeVisible();
    expect(api.current.callsTo(ORG, "PATCH")).toHaveLength(0);
  });

  it("shows a failed save and forgets it on discard", async () => {
    api.current.reply({ [`PATCH ${ORG}`]: apiFailure(409, "Name is taken") });
    openOrganization();
    await screen.findByLabelText("Name");
    type("Name", "Other");
    press("Save changes");
    expect(await screen.findByText("Name is taken")).toBeVisible();
    press("Discard");
    expect(screen.getByLabelText("Name")).toHaveValue("Acme Tools");
    expect(screen.queryByText("Name is taken")).toBeNull();
  });

  it("shows members the same facts without a form", async () => {
    api.current.reply({
      [ORG]: profile({ plan: null, created_at: null, description: null }),
    });
    openOrganization("member");
    expect(await screen.findByText("help@acme.com")).toBeVisible();
    expect(screen.getByText("Acme Tools")).toBeVisible();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getAllByText(/^-/)).toHaveLength(3);
  });

  it("offers a retry after an error", async () => {
    api.current.reply({ [ORG]: apiFailure(500) });
    openOrganization();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [ORG]: profile() });
    fireEvent.click(retry);
    expect(await screen.findByLabelText("Name")).toBeVisible();
  });

  it("falls back to the session when there is no profile endpoint", () => {
    vi.stubEnv("NEXT_PUBLIC_ORGANIZATION_PROFILE_URL", "");
    const view = openOrganization();
    expect(screen.getByText("Example Org")).toBeVisible();
    expect(
      screen.getByText("Other details cannot be changed in this installation."),
    ).toBeVisible();
    view.unmount();
    renderWithProviders(<OrganizationPage />);
    expect(screen.getAllByText("-")).toHaveLength(2);
  });
});

describe("defaults", () => {
  it("saves every default", async () => {
    openDefaults();
    await screen.findByLabelText("Role after joining");
    api.current.reply({
      [`PATCH ${SETTINGS}`]: (call: { json?: unknown }) => call.json,
    });
    type("Role after joining", "viewer");
    type("Allowed email domains", "acme.com");
    type("Who can see a new document", "public");
    type("Who can download the original file", "none");
    type("Keep documents for", "90");
    type("Collection for new documents", " general ");
    for (const label of [
      "Only by invitation",
      "Quality tests",
      "Agent tasks",
      "Other AI tools (MCP)",
      "Usage statistics",
    ])
      fireEvent.click(screen.getByLabelText(label));
    press("Save changes");
    expect(await screen.findByText("Changes saved.")).toBeVisible();
    expect(api.current.callsTo(SETTINGS, "PATCH")[0].json).toEqual({
      default_member_role: "viewer",
      invite_only: true,
      allowed_email_domains: ["acme.com"],
      default_document_visibility: "public",
      default_collection: "general",
      retention_days: 90,
      source_download: "none",
      evaluation_access: true,
      agentic_access: true,
      mcp_access: true,
      analytics_enabled: false,
    });
  });

  it("does not claim to have saved a rule the server ignored", async () => {
    openDefaults();
    await screen.findByLabelText("Role after joining");
    api.current.reply({ [`PATCH ${SETTINGS}`]: settings() });
    fireEvent.click(screen.getByLabelText("Only by invitation"));
    press("Save changes");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /does not support it yet: Only by invitation$/,
    );
    expect(screen.getByLabelText("Only by invitation")).not.toBeChecked();
  });

  it("keeps an unusual number of days, and discards after a failure", async () => {
    api.current.reply({
      [SETTINGS]: settings({ retention_days: 45 }),
      [`PATCH ${SETTINGS}`]: apiFailure(500, "No luck"),
    });
    openDefaults();
    expect(await screen.findByLabelText("Keep documents for")).toHaveValue(
      "45",
    );
    type("Keep documents for", "");
    press("Save changes");
    expect(await screen.findByText("No luck")).toBeVisible();
    press("Discard");
    expect(screen.getByLabelText("Keep documents for")).toHaveValue("45");
    expect(screen.queryByText("No luck")).toBeNull();
  });

  it("offers a retry, and explains a missing endpoint or role", async () => {
    api.current.reply({ [SETTINGS]: apiFailure(500) });
    const first = openDefaults();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [SETTINGS]: settings() });
    fireEvent.click(retry);
    await screen.findByLabelText("Role after joining");
    first.unmount();
    const second = openDefaults("", "member");
    expect(
      await screen.findByText("Workspace defaults restricted"),
    ).toBeVisible();
    second.unmount();
    vi.stubEnv("NEXT_PUBLIC_ORGANIZATION_SETTINGS_URL", "");
    openDefaults();
    expect(
      await screen.findByText(
        "Defaults cannot be changed in this installation.",
      ),
    ).toBeVisible();
  });
});

describe("onboarding", () => {
  const config = (over = {}) => ({
    sample_docs_enabled: false,
    reset_at: null,
    ...over,
  });

  it("switches the sample documents, and says when that failed", async () => {
    api.current.reply({
      [ONBOARDING]: config(),
      [`PATCH ${ONBOARDING}`]: apiFailure(500, "Not now"),
    });
    openDefaults("onboarding");
    const samples = await screen.findByRole("switch", {
      name: "Offer sample documents",
    });
    fireEvent.click(samples);
    expect(await screen.findByRole("alert")).toHaveTextContent("Not now");
    api.current.reply({
      [`PATCH ${ONBOARDING}`]: config({ sample_docs_enabled: true }),
    });
    fireEvent.click(samples);
    await waitFor(() => expect(samples).toBeChecked());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows the first steps to everyone again after a question", async () => {
    api.current.reply({
      [ONBOARDING]: config(),
      [`POST ${RESET}`]: apiFailure(500, "Not now"),
    });
    openDefaults("onboarding");
    const confirm = () =>
      fireEvent.click(
        screen.getAllByRole("button", { name: "Show again to everyone" })[1],
      );
    expect(await screen.findByText("Not done yet")).toBeVisible();
    press("Show again to everyone");
    confirm();
    expect(await screen.findByText("Not now")).toBeVisible();
    press("Cancel");
    expect(screen.queryByRole("dialog")).toBeNull();
    api.current.reply({
      [`POST ${RESET}`]: config({ reset_at: new Date().toISOString() }),
    });
    press("Show again to everyone");
    expect(screen.queryByText("Not now")).toBeNull();
    confirm();
    expect(await screen.findByText(/Last time:/)).toBeVisible();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("offers a retry when the settings do not load", async () => {
    api.current.reply({ [ONBOARDING]: apiFailure(500) });
    openDefaults("onboarding");
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [ONBOARDING]: config() });
    fireEvent.click(retry);
    expect(await screen.findByText("Not done yet")).toBeVisible();
  });
});
