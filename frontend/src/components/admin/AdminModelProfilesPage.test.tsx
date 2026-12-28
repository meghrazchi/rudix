import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminModelProfilesPage } from "@/components/admin/AdminModelProfilesPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  state: {} as unknown,
  list: vi.fn(),
  effective: vi.fn(),
  upsert: vi.fn(),
  remove: vi.fn(),
  validate: vi.fn(),
  credentials: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/api/model-profiles", () => ({
  listModelProfiles: () => m.list(),
  getEffectiveModelPolicy: () => m.effective(),
  upsertModelProfile: (task: string, payload: unknown) =>
    m.upsert(task, payload),
  deleteModelProfile: (task: string) => m.remove(task),
  validateModelProfile: (payload: unknown) => m.validate(payload),
}));
vi.mock("@/lib/api/model-credentials", async (original) => ({
  ...(await original<typeof import("@/lib/api/model-credentials")>()),
  listModelCredentials: () => m.credentials(),
}));

const TASKS = [
  "chat",
  "summarization",
  "comparison",
  "embeddings",
  "evaluations",
  "agentic",
  "utility",
  "rerank",
];
const resolved = (task: string, over: Record<string, unknown> = {}) => ({
  task_type: task,
  provider_type: "openai",
  base_model: "gpt-main",
  json_mode: false,
  streaming: true,
  source: "env_default",
  version: 0,
  ...over,
});
const effective = (over: Record<string, unknown> = {}) => ({
  profiles: TASKS.map((task) => resolved(task)),
  feature_local_llm_enabled: true,
  feature_local_embeddings_enabled: false,
  feature_fallback_enabled: false,
  feature_request_override_enabled: false,
  ...over,
});
const profile = (over: Record<string, unknown> = {}) => ({
  profile_id: "p1",
  profile_name: "Careful chat",
  task_type: "chat",
  provider_type: "anthropic",
  base_model: "claude",
  context_window: 200000,
  max_tokens: 1000,
  temperature: 0.3,
  json_mode: true,
  streaming: false,
  fallback_provider_key: "openai",
  is_experimental: true,
  cost_metadata: { input: 3 },
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
const open = async (name: string) =>
  fireEvent.click(await screen.findByRole("button", { name }));

beforeEach(() => {
  vi.resetAllMocks();
  m.state = { status: "authenticated", session: { role: "admin" } };
  m.list.mockResolvedValue({ items: [] });
  m.effective.mockResolvedValue(effective());
  m.validate.mockResolvedValue({ valid: true, issues: [] });
  m.upsert.mockResolvedValue({});
  m.credentials.mockResolvedValue({
    items: [],
    own_keys_only: false,
    platform_key_fallback_enabled: true,
  });
});

it("is for owners and admins", () => {
  for (const session of [null, { role: "viewer" }]) {
    m.state = { status: "authenticated", session };
    const { unmount } = renderWithProviders(<AdminModelProfilesPage />);
    expect(screen.getByText("You do not have access")).toBeInTheDocument();
    unmount();
  }
  expect(m.list).not.toHaveBeenCalled();
});

it("lists every kind of work with its model and who chose it", async () => {
  m.list.mockResolvedValue({ items: [profile()] });
  m.effective.mockResolvedValue(
    effective({ profiles: [resolved("chat", { base_model: "claude" })] }),
  );
  renderWithProviders(<AdminModelProfilesPage />);
  expect(await screen.findByText("Ordering sources")).toBeInTheDocument();
  expect(screen.getAllByText("Default")).toHaveLength(8);
  const chat = screen.getByText("Answers in chat").closest("tr")!;
  expect(chat).toHaveTextContent("claude");
  expect(chat).toHaveTextContent("Your organization");
  const facts = screen.getByText("Models on your own servers").parentElement!;
  expect(facts).toHaveTextContent("Allowed");
  expect(screen.getAllByText("Not allowed")).toHaveLength(3);
});

it("offers a retry when either list fails", async () => {
  m.list.mockRejectedValueOnce(apiError(500));
  renderWithProviders(<AdminModelProfilesPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Answers in chat")).toBeInTheDocument();
  expect(m.effective).toHaveBeenCalledTimes(2);
});

it("starts from the model in use and saves a full choice", async () => {
  renderWithProviders(<AdminModelProfilesPage />);
  await open("Summaries");
  expect(screen.getByLabelText(/^Provider/)).toHaveValue("openai");
  type(/^Provider/, "");
  expect(screen.getByRole("button", { name: "Save model" })).toBeDisabled();
  type(/^Provider/, "gemini");
  type(/^Model/, " flash ");
  type("Longest answer, in tokens", "1.5");
  expect(
    screen.getByText("Enter a number from 1 to 1000000."),
  ).toBeInTheDocument();
  type("Longest answer, in tokens", "500");
  type(/^Temperature/, "0.7");
  type("Reserve provider", "openai");
  type("Name", "Quick");
  type("Why this change", "Faster");
  fireEvent.click(screen.getByLabelText("Answers as JSON"));
  fireEvent.click(screen.getByLabelText("Show the answer while it is written"));
  fireEvent.click(screen.getByLabelText("This model is a trial"));
  press("Save model");
  await closed();
  expect(m.validate).toHaveBeenCalledWith({
    task_type: "summarization",
    provider_type: "gemini",
    base_model: "flash",
    json_mode: true,
    is_experimental: true,
    fallback_provider_key: "openai",
  });
  expect(m.upsert).toHaveBeenCalledWith("summarization", {
    profile_name: "Quick",
    provider_type: "gemini",
    base_model: "flash",
    max_tokens: 500,
    temperature: 0.7,
    json_mode: true,
    streaming: false,
    fallback_provider_key: "openai",
    is_experimental: true,
    change_note: "Faster",
  });
});

it("keeps what the form does not show, and uses the task as name", async () => {
  m.list.mockResolvedValue({
    items: [profile({ context_window: undefined })],
  });
  renderWithProviders(<AdminModelProfilesPage />);
  await open("Answers in chat");
  expect(screen.getByLabelText("Name")).toHaveValue("Careful chat");
  type("Name", " ");
  type("Longest answer, in tokens", "");
  type(/^Temperature/, "");
  type("Reserve provider", "");
  press("Save model");
  await closed();
  expect(m.upsert).toHaveBeenCalledWith(
    "chat",
    expect.objectContaining({
      profile_name: "Answers in chat",
      max_tokens: null,
      temperature: null,
      fallback_provider_key: null,
      change_note: null,
      context_window: null,
      cost_metadata: { input: 3 },
    }),
  );
});

it("shows what is wrong with a choice and does not save it", async () => {
  m.validate.mockResolvedValue({
    valid: false,
    issues: [
      { code: "a", message: "Unknown model." },
      { code: "b", message: "No JSON." },
    ],
  });
  renderWithProviders(<AdminModelProfilesPage />);
  await open("Agents");
  press("Save model");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Unknown model. No JSON.",
  );
  expect(m.upsert).not.toHaveBeenCalled();
  type(/^Model/, "other");
  expect(screen.queryByRole("alert")).toBeNull();

  m.validate.mockResolvedValue({ valid: true, issues: [] });
  m.upsert.mockRejectedValue(apiError(422, "Reserve must differ"));
  press("Save model");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Reserve must differ",
  );
  press("Cancel");
  await closed();
});

it("explains the ordering of sources and works without a known default", async () => {
  m.effective.mockResolvedValue(effective({ profiles: [] }));
  renderWithProviders(<AdminModelProfilesPage />);
  await open("Ordering sources");
  const dialog = screen.getByRole("dialog");
  expect(dialog).toHaveTextContent(/Puts the most useful sources first/);
  expect(screen.getByLabelText(/^Method/)).toHaveValue("");
  expect(screen.getByPlaceholderText("rerank-v3.5")).toBeInTheDocument();
  expect(dialog.querySelector('option[value="llm_listwise"]')).not.toBeNull();
});

it("shows owners which key a provider uses", async () => {
  m.state = {
    status: "authenticated",
    session: { role: "owner", userId: "u", organizationId: "o" },
  };
  renderWithProviders(<AdminModelProfilesPage />);
  await open("Answers in chat");
  expect(await screen.findByText("Key: platform key")).toBeInTheDocument();
});

it("goes back to the default after a question", async () => {
  m.list.mockResolvedValue({
    items: [profile(), profile({ profile_id: "p2", task_type: "embeddings" })],
  });
  m.remove
    .mockRejectedValueOnce(apiError(500, "Not now"))
    .mockResolvedValue(undefined);
  renderWithProviders(<AdminModelProfilesPage />);
  await chooseRowAction("Change", "Answers in chat");
  press("Cancel");
  await closed();
  await chooseRowAction("Use the default", "Preparing documents for search");
  expect(screen.getByRole("dialog")).toHaveTextContent(
    /may need to be prepared for search again/,
  );
  press("Cancel");
  await closed();
  await chooseRowAction("Use the default", "Answers in chat");
  const dialog = screen.getByRole("dialog");
  expect(dialog).not.toHaveTextContent(/prepared for search/);
  const confirm = () =>
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Use the default" }),
    );
  confirm();
  expect(await screen.findByRole("alert")).toHaveTextContent("Not now");
  confirm();
  await closed();
  expect(m.remove).toHaveBeenLastCalledWith("chat");
});
