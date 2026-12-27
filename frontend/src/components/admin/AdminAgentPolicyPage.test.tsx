import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminAgentPolicyPage } from "@/components/admin/AdminAgentPolicyPage";
import { governance } from "@/components/admin/governance/testSupport";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  state: {} as unknown,
  policy: vi.fn(),
  upsert: vi.fn(),
  remove: vi.fn(),
  governance: vi.fn(),
  save: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/api/admin-agent-policy", () => ({
  getAgentPolicy: () => m.policy(),
  upsertToolPolicy: (name: string, payload: unknown) => m.upsert(name, payload),
  deleteToolPolicy: (name: string) => m.remove(name),
}));
vi.mock("@/lib/api/admin-governance", async (load) => ({
  ...(await load<object>()),
  getGovernancePolicy: () => m.governance(),
  updateGovernancePolicy: (payload: unknown) => m.save(payload),
}));

const tool = (over: Record<string, unknown> = {}) => ({
  tool_name: "documents.search",
  enabled: true,
  approval_required: false,
  required_roles: ["owner", "security_admin"],
  max_calls_per_run: 5,
  max_input_bytes: 1024,
  max_output_bytes: 2048,
  timeout_ms: 3000,
  max_retry_attempts: 2,
  is_overridden: false,
  spec_tokens: 90,
  within_spec_budget: true,
  ...over,
});
const own = (over: Record<string, unknown> = {}) => ({
  tool_name: "documents.delete",
  enabled: false,
  approval_required: true,
  required_roles: ["owner"],
  max_calls_per_run: 1,
  max_input_bytes: null,
  max_output_bytes: null,
  timeout_ms: null,
  max_retry_attempts: null,
  ...over,
});
const answer = (over: Record<string, unknown> = {}) => ({
  organization_id: "o1",
  org_budget: {},
  tool_overrides: [own()],
  resolved_tools: [
    tool(),
    tool({
      tool_name: "documents.delete",
      enabled: false,
      approval_required: true,
      is_overridden: true,
      spec_tokens: null,
      within_spec_budget: null,
    }),
    tool({ tool_name: "graph.walk", within_spec_budget: false }),
  ],
  default_run_budget: {
    runtime_mode: "tool_loop",
    max_steps: 6,
    max_tool_calls_per_run: 10,
    max_total_tokens: 20000,
    max_total_cost_usd: 0.5,
    tool_spec_max_tokens: 400,
  },
  ...over,
});
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  vi.clearAllMocks();
  m.state = { status: "authenticated", session: { role: "admin" } };
  m.policy.mockResolvedValue(answer());
  m.governance.mockResolvedValue(governance());
  m.upsert.mockResolvedValue({});
  m.remove.mockResolvedValue(undefined);
  m.save.mockResolvedValue({
    policy: governance().policy,
    warnings: [],
    updated_at: "2026-01-01T00:00:00Z",
    updated_by_user_id: "u1",
  });
});

it("is closed for people who are not admins", () => {
  m.state = { status: "authenticated", session: { role: "member" } };
  renderWithProviders(<AdminAgentPolicyPage />);
  expect(screen.getByText("You do not have access")).toBeInTheDocument();
  expect(m.policy).not.toHaveBeenCalled();
});

it("changes the limits of a run and sends nothing else", async () => {
  renderWithProviders(<AdminAgentPolicyPage />);
  expect(await screen.findByLabelText("Cost (USD)")).toHaveValue(2.5);
  type("Steps", "500");
  expect(screen.getByText("Enter a number from 1 to 200.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  press("Discard changes");
  expect(screen.getByLabelText("Steps")).toHaveValue(8);

  type("Steps", "20");
  type("Cost (USD)", "");
  press("Save changes");
  await waitFor(() =>
    expect(m.save).toHaveBeenCalledWith({
      side_effect_warning_acknowledged: false,
      cloud_fallback_warning_acknowledged: false,
      budgets: {
        max_steps: 20,
        max_tool_calls_per_run: 12,
        max_total_cost_usd: null,
        max_total_tokens: null,
        max_tool_timeout_ms: 5000,
        max_tool_retry_attempts: 1,
        max_tool_input_bytes: 4096,
        max_tool_output_bytes: 8192,
      },
    }),
  );
  expect(await screen.findByText(/^Saved\./)).toBeInTheDocument();
});

it("needs a value for the limits the server always applies", async () => {
  renderWithProviders(<AdminAgentPolicyPage />);
  await screen.findByLabelText("Steps");
  type("Tool uses", "");
  expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
});

it("shows each part that did not load, and tries again", async () => {
  m.policy.mockRejectedValue(apiError(500, "tools down"));
  m.governance.mockRejectedValue(apiError(500, "limits down"));
  renderWithProviders(<AdminAgentPolicyPage />);
  await screen.findByText("tools down");
  await screen.findByText("limits down");
  for (const button of screen.getAllByRole("button", { name: "Retry" })) {
    fireEvent.click(button);
  }
  await waitFor(() => expect(m.policy).toHaveBeenCalledTimes(2));
  expect(m.governance).toHaveBeenCalledTimes(2);
});

it("lists the tools, finds one and shows the defaults of the server", async () => {
  renderWithProviders(<AdminAgentPolicyPage />);
  const table = await screen.findByRole("table");
  const row = (name: string) =>
    within(within(table).getByText(name).closest("tr") as HTMLElement);
  expect(row("documents.search").getByText("On")).toBeInTheDocument();
  expect(
    row("documents.search").getByText("Owner, Security Admin"),
  ).toBeInTheDocument();
  expect(row("documents.delete").getByText("Off")).toBeInTheDocument();
  expect(row("documents.delete").getByText("Own rule")).toBeInTheDocument();
  expect(
    row("graph.walk").getByText("Not offered: description too long"),
  ).toBeInTheDocument();
  expect(screen.getByText("Step by step")).toBeInTheDocument();
  expect(screen.getByText("20,000")).toBeInTheDocument();

  press("Columns");
  fireEvent.click(
    screen.getByRole("checkbox", { name: "Description size (tokens)" }),
  );
  expect(row("documents.delete").getByText("Not offered")).toBeInTheDocument();
  fireEvent.change(screen.getByRole("searchbox"), {
    target: { value: "GRAPH" },
  });
  expect(screen.queryByText("documents.search")).not.toBeInTheDocument();
});

it("leaves out defaults the server does not report", async () => {
  m.policy.mockResolvedValue(answer({ default_run_budget: null }));
  renderWithProviders(<AdminAgentPolicyPage />);
  await screen.findByRole("table");
  expect(screen.queryByText("Defaults of this server")).toBeNull();
});

it("gives a tool its own rule", async () => {
  renderWithProviders(<AdminAgentPolicyPage />);
  // A tool without an own rule has one action, so there is no menu.
  fireEvent.click((await screen.findAllByRole("button", { name: /^Edit/ }))[0]);
  fireEvent.click(screen.getByLabelText("Agents may use this tool"));
  type("Ask a person first", "no");
  expect(screen.getByText(/run without anybody checking/)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Choose the roles myself"));
  fireEvent.click(screen.getByLabelText("Owner"));
  fireEvent.click(screen.getByLabelText("Security Admin"));
  expect(screen.getByText("Choose at least one role.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save rule" })).toBeDisabled();
  fireEvent.click(screen.getByLabelText("Member"));
  type("Uses per run", "3");
  press("Save rule");
  await waitFor(() =>
    expect(m.upsert).toHaveBeenCalledWith("documents.search", {
      enabled: false,
      approval_required: false,
      required_roles: ["member"],
      max_calls_per_run: 3,
      timeout_ms: null,
      max_retry_attempts: null,
      max_input_bytes: null,
      max_output_bytes: null,
    }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("starts from the saved rule and keeps the form open after an error", async () => {
  m.upsert.mockRejectedValue(apiError(422, "not possible"));
  renderWithProviders(<AdminAgentPolicyPage />);
  await chooseRowAction("Edit", "documents.delete");
  expect(screen.getByLabelText("Agents may use this tool")).not.toBeChecked();
  expect(screen.getByLabelText("Ask a person first")).toHaveValue("yes");
  expect(screen.getByLabelText("Uses per run")).toHaveValue(1);
  fireEvent.click(screen.getByLabelText("Choose the roles myself"));
  press("Save rule");
  expect(await screen.findByText("not possible")).toBeInTheDocument();
  expect(m.upsert.mock.calls[0][1]).toMatchObject({ required_roles: null });
  press("Cancel");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("reads a saved rule that never asks", async () => {
  m.policy.mockResolvedValue(
    answer({ tool_overrides: [own({ approval_required: false })] }),
  );
  renderWithProviders(<AdminAgentPolicyPage />);
  await chooseRowAction("Edit", "documents.delete");
  expect(screen.getByLabelText("Ask a person first")).toHaveValue("no");
});

it("goes back to the default after a question", async () => {
  m.remove.mockRejectedValueOnce(apiError(500, "try later"));
  renderWithProviders(<AdminAgentPolicyPage />);
  await screen.findByRole("button", { name: "Actions for documents.delete" });
  expect(
    screen.queryByRole("button", { name: "Actions for documents.search" }),
  ).toBeNull();
  await chooseRowAction("Use the default", "documents.delete");
  press("Cancel");
  await chooseRowAction("Use the default", "documents.delete");
  const dialog = within(screen.getByRole("dialog"));
  fireEvent.click(dialog.getByRole("button", { name: "Use the default" }));
  expect(await dialog.findByText("try later")).toBeInTheDocument();
  fireEvent.click(dialog.getByRole("button", { name: "Use the default" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(m.remove).toHaveBeenLastCalledWith("documents.delete");
});

it("says that the limits are not applied yet, next to the limits only", async () => {
  renderWithProviders(<AdminAgentPolicyPage />);
  await screen.findByLabelText("Steps");
  expect(screen.getAllByText(/does not apply it yet/)).toHaveLength(1);
});
