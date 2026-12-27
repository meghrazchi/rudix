import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminModelProviderPage } from "@/components/admin/AdminModelProviderPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  state: {} as unknown,
  policy: vi.fn(),
  settings: vi.fn(),
  update: vi.fn(),
  reset: vi.fn(),
  log: vi.fn(),
  credentials: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/api/model-provider-settings", () => ({
  getEffectiveModelProviderPolicy: () => m.policy(),
  getModelProviderSettings: () => m.settings(),
  updateModelProviderSettings: (payload: unknown) => m.update(payload),
  resetModelProviderSettings: (note: unknown) => m.reset(note),
  listModelProviderChangeLog: (params: unknown) => m.log(params),
}));
vi.mock("@/lib/api/model-credentials", async (original) => ({
  ...(await original<typeof import("@/lib/api/model-credentials")>()),
  listModelCredentials: () => m.credentials(),
}));

const policy = (over: Record<string, unknown> = {}) => ({
  provider: "openai",
  llm_model: "gpt-main",
  embedding_model: "embed-small",
  max_tokens: null,
  timeout_seconds: 30,
  max_retries: 2,
  fallback_model: null,
  disabled_models: [],
  llm_key_configured: true,
  source: "system_default",
  version: 0,
  ...over,
});
const settings = (over: Record<string, unknown> = {}) => ({
  provider: "openai",
  llm_model: "gpt-main",
  embedding_model: null,
  max_tokens: 4096,
  timeout_seconds: null,
  max_retries: 0,
  fallback_model: "gpt-small",
  disabled_models: ["old-one", "old-two"],
  ...over,
});
const entry = (over: Record<string, unknown> = {}) => ({
  entry_id: "e1",
  version_number: 3,
  settings_snapshot: { llm_model: "gpt-before" },
  change_note: "Cheaper model",
  changed_by_id: "u-7",
  created_at: "2026-12-01T10:00:00Z",
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
const signIn = (role: string) => {
  m.state = {
    status: "authenticated",
    session: { role, userId: "u", organizationId: "o" },
  };
};

beforeEach(() => {
  vi.resetAllMocks();
  signIn("admin");
  m.policy.mockResolvedValue(policy());
  m.settings.mockRejectedValue(apiError(404));
  m.log.mockResolvedValue({ items: [], total: 0 });
  m.credentials.mockResolvedValue({
    items: [{ provider: "openai", last4: "ab12", status: "active" }],
    own_keys_only: false,
    platform_key_fallback_enabled: true,
  });
});

it("is for owners and admins", () => {
  signIn("member");
  renderWithProviders(<AdminModelProviderPage />);
  expect(screen.getByText("You do not have access")).toBeInTheDocument();
  expect(m.policy).not.toHaveBeenCalled();
});

it("shows the models in use and says that they are the defaults", async () => {
  renderWithProviders(<AdminModelProviderPage />);
  const inUse = await screen.findByRole("region", { name: "In use now" });
  expect(inUse).toHaveTextContent("The defaults of this server.");
  expect(inUse).toHaveTextContent("gpt-main");
  expect(inUse).toHaveTextContent("30 seconds");
  expect(inUse).toHaveTextContent("No own limit");
  expect(within(inUse).getAllByText("None")).toHaveLength(2);
  expect(await screen.findByText("No changes yet")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Use the defaults" })).toBeNull();
  // Only owners may look at keys.
  expect(m.credentials).not.toHaveBeenCalled();
});

it("shows own choices, the key in use for owners, and a missing key", async () => {
  signIn("owner");
  m.policy.mockResolvedValue(
    policy({
      source: "org_override",
      llm_key_configured: false,
      max_tokens: 900,
      fallback_model: "gpt-small",
      disabled_models: ["a", "b"],
    }),
  );
  m.settings.mockResolvedValue(settings());
  renderWithProviders(<AdminModelProviderPage />);
  const inUse = await screen.findByRole("region", { name: "In use now" });
  expect(inUse).toHaveTextContent("Chosen by your organization.");
  expect(inUse).toHaveTextContent("a, b");
  expect(inUse).toHaveTextContent(/No key for answers is set up/);
  expect(await screen.findByText(/organization key ••••ab12/)).toBeVisible();
});

it("asks again after an error of either request, and shows a refusal", async () => {
  m.policy.mockRejectedValueOnce(apiError(500));
  const first = renderWithProviders(<AdminModelProviderPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  expect(await screen.findByText("gpt-main")).toBeInTheDocument();
  first.unmount();

  // Editing on top of choices nobody could load would overwrite them.
  m.settings.mockRejectedValue(apiError(403));
  const second = renderWithProviders(<AdminModelProviderPage />);
  expect(
    await screen.findByText("You do not have access", undefined, {
      timeout: 5000,
    }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Change models" })).toBeNull();
  second.unmount();
});

it("saves only what was filled in", async () => {
  m.update.mockResolvedValue({});
  renderWithProviders(<AdminModelProviderPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Change models" }));
  type("Provider", " anthropic ");
  type("Model for answers", "claude");
  type("Wait at most, in seconds", "0");
  expect(screen.getByText("Enter a number from 1 to 600.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save models" })).toBeDisabled();
  type("Wait at most, in seconds", "45");
  type("Blocked models", "x, , y ");
  type("Why this change", " trial ");
  press("Save models");
  await closed();
  expect(m.update).toHaveBeenCalledWith({
    provider: "anthropic",
    llm_model: "claude",
    timeout_seconds: 45,
    disabled_models: ["x", "y"],
    change_note: "trial",
  });
  press("Dismiss");
  expect(screen.queryByText(/New questions use these models/)).toBeNull();
});

it("starts from the saved choices and says that they cannot be emptied", async () => {
  m.settings.mockResolvedValue(settings());
  m.update.mockRejectedValue(apiError(422, "Not possible"));
  renderWithProviders(<AdminModelProviderPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Change models" }));
  expect(screen.getByLabelText("Reserve model")).toHaveValue("gpt-small");
  expect(screen.getByLabelText("Blocked models")).toHaveValue(
    "old-one, old-two",
  );
  expect(screen.getByLabelText("Tries again")).toHaveValue(0);
  type("Reserve model", " ");
  type("Longest answer, in tokens", "");
  expect(
    screen.getAllByText(/A saved value cannot be emptied here/),
  ).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Save models" })).toBeDisabled();
  type("Reserve model", "gpt-tiny");
  type("Longest answer, in tokens", "10");
  press("Save models");
  expect(await screen.findByRole("alert")).toHaveTextContent("Not possible");
  press("Cancel");
  await closed();
});

it("goes back to the defaults after a question", async () => {
  m.settings.mockResolvedValueOnce(settings()).mockRejectedValue(apiError(404));
  m.reset
    .mockRejectedValueOnce(apiError(500, "Not now"))
    .mockResolvedValue(undefined);
  renderWithProviders(<AdminModelProviderPage />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Use the defaults" }),
  );
  press("Cancel");
  await closed();
  press("Use the defaults");
  const dialog = screen.getByRole("dialog");
  const confirm = () =>
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Use the defaults" }),
    );
  confirm();
  expect(await screen.findByRole("alert")).toHaveTextContent("Not now");
  expect(m.reset).toHaveBeenLastCalledWith(undefined);
  type("Why this change", "Too slow");
  confirm();
  await closed();
  expect(m.reset).toHaveBeenLastCalledWith("Too slow");
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "Use the defaults" }),
    ).toBeNull(),
  );
});

it("lists earlier changes page by page", async () => {
  m.log.mockResolvedValue({
    items: [
      entry(),
      entry({
        entry_id: "e2",
        change_note: null,
        changed_by_id: null,
        settings_snapshot: {},
      }),
    ],
    total: 25,
  });
  renderWithProviders(<AdminModelProviderPage />);
  expect(await screen.findByText("Cheaper model")).toBeInTheDocument();
  expect(screen.getByText("Settings changed")).toBeInTheDocument();
  expect(screen.getByText("gpt-before")).toBeInTheDocument();
  press("Columns");
  fireEvent.click(screen.getByLabelText("Person ID"));
  expect(screen.getByText("u-7")).toBeInTheDocument();
  press("Next page");
  await waitFor(() =>
    expect(m.log).toHaveBeenCalledWith({ limit: 10, offset: 10 }),
  );
});

it("retries a failed list of changes", async () => {
  m.log.mockRejectedValueOnce(apiError(500));
  renderWithProviders(<AdminModelProviderPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  expect(await screen.findByText("No changes yet")).toBeInTheDocument();
});
