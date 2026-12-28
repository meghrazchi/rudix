import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminGovernancePage } from "@/components/admin/AdminGovernancePage";
import { governance } from "@/components/admin/governance/testSupport";
import { queryKeys } from "@/lib/api/query";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  state: {} as unknown,
  load: vi.fn(),
  save: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/api/admin-governance", async (load) => ({
  ...(await load<object>()),
  getGovernancePolicy: () => m.load(),
  updateGovernancePolicy: (payload: unknown) => m.save(payload),
}));

const models = (over: Record<string, unknown> = {}) => ({
  local_only_mode: true,
  cloud_fallback_allowed: false,
  allowed_provider_profiles: ["local"],
  admin_only_model_selection: true,
  retention_warning_acknowledged: false,
  ...over,
});
const CHANGES = "Agents may use tools that change things";
const box = (name: string) => screen.getByRole("checkbox", { name });
const toggle = (name: string) => fireEvent.click(box(name));
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const sent = async () => {
  await waitFor(() => expect(m.save).toHaveBeenCalled());
  return m.save.mock.lastCall?.[0];
};

beforeEach(() => {
  vi.clearAllMocks();
  m.state = { status: "authenticated", session: { role: "admin" } };
  m.load.mockResolvedValue(governance());
  m.save.mockResolvedValue({
    policy: governance().policy,
    warnings: [],
    updated_at: "2026-01-01T00:00:00Z",
    updated_by_user_id: "u1",
  });
});

it("is closed for people who are not admins", () => {
  m.state = { status: "authenticated", session: { role: "viewer" } };
  renderWithProviders(<AdminGovernancePage />);
  expect(screen.getByText("You do not have access")).toBeInTheDocument();
  expect(m.load).not.toHaveBeenCalled();
});

it("shows a failed load and tries again", async () => {
  m.load.mockRejectedValueOnce(apiError(500, "down"));
  renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("down");
  press("Retry");
  expect(await screen.findByText("Allowed tools")).toBeInTheDocument();
});

it("shows warnings of the server in words, and unknown ones as they are", async () => {
  m.load.mockResolvedValue(
    governance(
      {},
      {
        warnings: [
          "No tools are allowlisted. Agent runs will not be able to call tools.",
          "Something new.",
        ],
      },
    ),
  );
  renderWithProviders(<AdminGovernancePage />);
  expect(await screen.findByText(/^No tool is allowed\./)).toBeInTheDocument();
  expect(screen.getByText("Something new.")).toBeInTheDocument();
});

it("saves a harmless change at once and leaves other settings alone", async () => {
  renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("Allowed tools");
  expect(box("documents.delete")).toBeDisabled();
  toggle("Agents may run tasks");
  toggle("documents.search");
  fireEvent.change(screen.getByLabelText("Allowed providers"), {
    target: { value: "openai, local, openai" },
  });
  press("Save changes");
  expect(await sent()).toEqual({
    agentic_mode_enabled: false,
    allow_side_effect_tools: false,
    allowed_tool_names: [],
    provider_security: {
      local_only_mode: false,
      cloud_fallback_allowed: true,
      allowed_provider_profiles: ["openai", "local"],
      admin_only_model_selection: true,
      retention_warning_acknowledged: false,
    },
    side_effect_warning_acknowledged: false,
    cloud_fallback_warning_acknowledged: false,
  });
  expect(await screen.findByText(/^Saved\./)).toBeInTheDocument();
});

it("asks before agents may change data", async () => {
  m.save.mockRejectedValueOnce(apiError(500, "try later"));
  renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("Allowed tools");
  toggle(CHANGES);
  toggle("documents.delete");
  press("Save changes");
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/create, change or delete/)).toBeInTheDocument();
  expect(m.save).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", { name: "I understand, save" }));
  expect(await dialog.findByText("try later")).toBeInTheDocument();
  fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
  press("Save changes");
  press("I understand, save");
  await waitFor(() => expect(m.save).toHaveBeenCalledTimes(2));
  expect(m.save.mock.lastCall?.[0]).toMatchObject({
    allow_side_effect_tools: true,
    allowed_tool_names: ["documents.search", "documents.delete"],
    side_effect_warning_acknowledged: true,
  });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("takes the changing tools away together with the permission", async () => {
  m.load.mockResolvedValue(
    governance({
      allow_side_effect_tools: true,
      allowed_tool_names: ["documents.search", "documents.delete"],
    }),
  );
  renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("Allowed tools");
  toggle(CHANGES);
  press("Save changes");
  expect(await sent()).toMatchObject({
    allow_side_effect_tools: false,
    allowed_tool_names: ["documents.search"],
    side_effect_warning_acknowledged: true,
  });
});

it("asks when one more changing tool is allowed", async () => {
  m.load.mockResolvedValue(governance({ allow_side_effect_tools: true }));
  renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("Allowed tools");
  toggle("documents.delete");
  press("Save changes");
  expect(
    within(screen.getByRole("dialog")).getByText(/create, change or delete/),
  ).toBeInTheDocument();
});

it.each([
  ["Use only local models", { local_only_mode: false }],
  ["A cloud model may step in", { cloud_fallback_allowed: true }],
])("asks before texts may go to the cloud: %s", async (name, change) => {
  m.load.mockResolvedValue(governance({ provider_security: models() }));
  renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("Allowed tools");
  toggle(name);
  press("Save changes");
  expect(
    screen.getByText(/can then go to an outside AI provider/),
  ).toBeInTheDocument();
  press("I understand, save");
  expect(await sent()).toMatchObject({
    provider_security: change,
    cloud_fallback_warning_acknowledged: true,
  });
});

it("keeps the confirmation that logs stay local only with local models", async () => {
  renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("Allowed tools");
  expect(
    screen.queryByLabelText("Logs and traces also stay on our servers"),
  ).toBeNull();
  toggle("Use only local models");
  expect(
    screen.getByText(/Cloud models may still step in/),
  ).toBeInTheDocument();
  toggle("Logs and traces also stay on our servers");
  toggle("Only admins choose models");
  press("Save changes");
  expect(await sent()).toMatchObject({
    provider_security: {
      local_only_mode: true,
      retention_warning_acknowledged: true,
      admin_only_model_selection: false,
    },
  });
});

it("shows a failed save and can throw the changes away", async () => {
  m.save.mockRejectedValue(apiError(422, "refused"));
  renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("Allowed tools");
  toggle("Agents may run tasks");
  press("Save changes");
  expect(await screen.findByText("refused")).toBeInTheDocument();
  press("Discard changes");
  expect(box("Agents may run tasks")).toBeChecked();
});

it("works without tools and without stored model rules", async () => {
  m.load.mockResolvedValue(
    governance({ provider_security: undefined }, { tool_catalog: [] }),
  );
  renderWithProviders(<AdminGovernancePage />);
  expect(
    await screen.findByText("This server offers no tools."),
  ).toBeInTheDocument();
  expect(box("A cloud model may step in")).toBeChecked();
});

it("leaves out a group without tools", async () => {
  const data = governance();
  m.load.mockResolvedValue({
    ...data,
    tool_catalog: data.tool_catalog.slice(0, 1),
  });
  renderWithProviders(<AdminGovernancePage />);
  expect(await screen.findByText("Tools that only read")).toBeInTheDocument();
  expect(screen.queryByText("Tools that change things")).toBeNull();
});

it("does not bring back data that was cleared during the save", async () => {
  const { queryClient } = renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("Allowed tools");
  m.save.mockImplementation(() => {
    queryClient.removeQueries({ queryKey: queryKeys.admin.governance });
    return Promise.resolve({ policy: governance().policy, warnings: [] });
  });
  toggle("Agents may run tasks");
  press("Save changes");
  await sent();
  await waitFor(() =>
    expect(
      queryClient.getQueryData(queryKeys.admin.governance),
    ).toBeUndefined(),
  );
});

it("says which rules are not applied yet, not the ones for models", async () => {
  renderWithProviders(<AdminGovernancePage />);
  await screen.findByText("Allowed tools");
  const noted = (name: string) =>
    within(screen.getByRole("region", { name })).queryByText(
      /does not apply it yet/,
    );
  expect(noted("Agents")).toBeInTheDocument();
  expect(noted("Allowed tools")).toBeInTheDocument();
  expect(noted("Where models run")).toBeNull();
});
