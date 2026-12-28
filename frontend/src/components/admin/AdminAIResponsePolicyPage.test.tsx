import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminAIResponsePolicyPage } from "@/components/admin/AdminAIResponsePolicyPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  state: {} as unknown,
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  activate: vi.fn(),
  deactivate: vi.fn(),
  remove: vi.fn(),
  preview: vi.fn(),
  logs: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/api/ai-response-policy", () => ({
  listAiResponsePolicies: (params: unknown) => m.list(params),
  createAiResponsePolicy: (payload: unknown) => m.create(payload),
  updateAiResponsePolicy: (id: string, payload: unknown) =>
    m.update(id, payload),
  activateAiResponsePolicy: (id: string) => m.activate(id),
  deactivateAiResponsePolicy: (id: string) => m.deactivate(id),
  deleteAiResponsePolicy: (id: string) => m.remove(id),
  previewAiResponsePolicy: (payload: unknown) => m.preview(payload),
  listPolicyEvaluationLogs: (params: unknown) => m.logs(params),
}));

const policy = (over: Record<string, unknown> = {}) => ({
  policy_id: "p1",
  policy_name: "Careful",
  description: "For everyone",
  is_active: false,
  citation_mode: "required",
  min_confidence_threshold: 0.4,
  no_answer_behavior: "refuse",
  stale_source_behavior: "refuse",
  blocked_topics: ["politics", "gambling"],
  allowed_topics: ["support"],
  min_sources_required: 2,
  disclaimer_text: "Check it",
  disclaimer_position: "append",
  refusal_message: "Sorry",
  ...over,
});
const inUse = policy({
  policy_id: "p2",
  policy_name: "Current",
  description: null,
  is_active: true,
  citation_mode: "recommended",
  min_confidence_threshold: 0,
  blocked_topics: [],
  allowed_topics: null,
  min_sources_required: null,
  disclaimer_text: null,
  refusal_message: null,
});
const log = (id: string, over: Record<string, unknown> = {}) => ({
  log_id: id,
  outcome: "allowed",
  question_preview: `Question ${id}`,
  violated_rules: [],
  warning_flags: [],
  confidence_score: 0.876,
  citation_count: 3,
  created_at: "2026-12-01T10:00:00Z",
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
const confirm = (name: string) =>
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name }),
  );
const rowOf = async (name: string) =>
  (await screen.findByText(name)).closest("tr")!;

beforeEach(() => {
  vi.resetAllMocks();
  m.state = { status: "authenticated", session: { role: "admin" } };
  m.list.mockResolvedValue({ items: [policy(), inUse], total: 2 });
  m.logs.mockResolvedValue({ items: [], total: 0 });
  for (const call of [m.create, m.update, m.activate, m.deactivate, m.remove]) {
    call.mockResolvedValue({});
  }
});

it("is for signed-in owners and admins", () => {
  for (const state of [
    { status: "unauthenticated", session: { role: "admin" } },
    { status: "authenticated", session: null },
    { status: "authenticated", session: { role: "member" } },
  ]) {
    m.state = state;
    const { unmount } = renderWithProviders(<AdminAIResponsePolicyPage />);
    expect(screen.getByText("You do not have access")).toBeInTheDocument();
    unmount();
  }
  expect(m.list).not.toHaveBeenCalled();
});

it("lists the rules, their state and what they ask for", async () => {
  m.state = { status: "authenticated", session: { role: "owner" } };
  renderWithProviders(<AdminAIResponsePolicyPage />);
  const careful = await rowOf("Careful");
  expect(careful).toHaveTextContent("Not in use");
  expect(careful).toHaveTextContent("Required");
  expect(careful).toHaveTextContent("0.4");
  expect(careful).toHaveTextContent("politics, gambling");
  const current = await rowOf("Current");
  expect(current).toHaveTextContent("In use");
  expect(within(current).getAllByText("None")).toHaveLength(2);
  // Rules in use cannot be deleted.
  await openRowMenu("Current");
  expect(screen.getByRole("button", { name: "Stop using" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
});

it("covers the refused, failed and empty list", async () => {
  m.list.mockRejectedValueOnce(apiError(403));
  const first = renderWithProviders(<AdminAIResponsePolicyPage />);
  expect(await screen.findByText("You do not have access")).toBeInTheDocument();
  first.unmount();
  m.list
    .mockRejectedValueOnce(apiError(500))
    .mockResolvedValue({ items: [], total: 0 });
  renderWithProviders(<AdminAIResponsePolicyPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  expect(await screen.findByText("No answer rules yet")).toBeInTheDocument();
});

it("adds rules; empty limits stay off", async () => {
  m.create.mockRejectedValueOnce(apiError(422, "Name is taken"));
  renderWithProviders(<AdminAIResponsePolicyPage />);
  await screen.findByText("Careful");
  press("Add answer rules");
  confirm("Cancel");
  await closed();
  press("Add answer rules");
  type(/^Name/, " Short ");
  type("Lowest confidence", "2");
  expect(screen.getByText("Enter a number from 0 to 1.")).toBeInTheDocument();
  type("Lowest confidence", "");
  confirm("Add answer rules");
  expect(await screen.findByRole("alert")).toHaveTextContent("Name is taken");
  confirm("Add answer rules");
  await closed();
  expect(m.create).toHaveBeenLastCalledWith({
    policy_name: "Short",
    description: null,
    citation_mode: "recommended",
    min_confidence_threshold: null,
    no_answer_behavior: "warn",
    stale_source_behavior: "warn",
    blocked_topics: [],
    allowed_topics: null,
    min_sources_required: null,
    disclaimer_text: null,
    disclaimer_position: "prepend",
    refusal_message: null,
  });
});

it("adds rules with every option", async () => {
  renderWithProviders(<AdminAIResponsePolicyPage />);
  await screen.findByText("Careful");
  press("Add answer rules");
  type(/^Name/, "Full");
  type("Description", "All");
  type("Sources in answers", "required");
  type("Lowest confidence", "0.55");
  type("When Rudix is not sure enough", "allow");
  type("Blocked topics", " a, ,b ");
  type("Only these topics", "c");
  type("Fewest sources", "3");
  type("When a source is outdated", "ignore");
  type("Note on every answer", "Note");
  type("Place of the note", "append");
  type("Text when an answer is refused", "No");
  confirm("Add answer rules");
  await closed();
  expect(m.create).toHaveBeenCalledWith({
    policy_name: "Full",
    description: "All",
    citation_mode: "required",
    min_confidence_threshold: 0.55,
    no_answer_behavior: "allow",
    stale_source_behavior: "ignore",
    blocked_topics: ["a", "b"],
    allowed_topics: ["c"],
    min_sources_required: 3,
    disclaimer_text: "Note",
    disclaimer_position: "append",
    refusal_message: "No",
  });
});

it("really empties fields on change, except the allowed topics", async () => {
  renderWithProviders(<AdminAIResponsePolicyPage />);
  await chooseRowAction("Edit", "Careful");
  expect(screen.queryByText(/These rules are in use/)).toBeNull();
  type("Description", "");
  type("Lowest confidence", "");
  type("Fewest sources", "");
  type("Note on every answer", "");
  type("Text when an answer is refused", "");
  type("Blocked topics", "");
  type("Only these topics", " , ");
  expect(
    screen.getByText(/The list cannot be emptied here/),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  type("Only these topics", "support");
  press("Save changes");
  await closed();
  expect(m.update).toHaveBeenCalledWith(
    "p1",
    expect.objectContaining({
      description: "",
      min_confidence_threshold: 0,
      min_sources_required: 0,
      disclaimer_text: "",
      refusal_message: "",
      blocked_topics: [],
      allowed_topics: ["support"],
    }),
  );
});

it("warns when the rules being changed are in use", async () => {
  renderWithProviders(<AdminAIResponsePolicyPage />);
  await chooseRowAction("Edit", "Current");
  expect(screen.getByText(/These rules are in use/)).toBeInTheDocument();
  expect(screen.getByLabelText("Lowest confidence")).toHaveValue(null);
});

it("puts rules in use, naming the ones they replace", async () => {
  m.activate.mockRejectedValueOnce(apiError(500, "Not now"));
  renderWithProviders(<AdminAIResponsePolicyPage />);
  await chooseRowAction("Use these rules", "Careful");
  expect(screen.getByRole("dialog")).toHaveTextContent("They replace Current.");
  confirm("Use these rules");
  expect(await screen.findByRole("alert")).toHaveTextContent("Not now");
  confirm("Cancel");
  await closed();
  await chooseRowAction("Use these rules", "Careful");
  confirm("Use these rules");
  await closed();
  expect(m.activate).toHaveBeenCalledWith("p1");
});

it("stops using rules and deletes rules after a question", async () => {
  renderWithProviders(<AdminAIResponsePolicyPage />);
  await chooseRowAction("Stop using", "Current");
  expect(screen.getByRole("dialog")).toHaveTextContent(
    /Blocked topics are answered again/,
  );
  confirm("Stop using");
  await closed();
  expect(m.deactivate).toHaveBeenCalledWith("p2");
  m.list.mockResolvedValue({ items: [policy()], total: 1 });
  await chooseRowAction("Delete", "Careful");
  confirm("Delete");
  await closed();
  expect(m.remove).toHaveBeenCalledWith("p1");
  await waitFor(() => expect(screen.queryByText("Current")).toBeNull());
  await chooseRowAction("Use these rules", "Careful");
  expect(screen.getByRole("dialog")).not.toHaveTextContent(/They replace/);
});

it("tests rules with a made-up question", async () => {
  m.preview
    .mockRejectedValueOnce(apiError(500, "Not now"))
    .mockResolvedValueOnce({
      outcome: "blocked",
      violated_rules: ["blocked_topic:politics", "min_sources_required:2"],
      warning_flags: ["new_rule"],
      refusal_message: "Sorry",
      disclaimer_text: "Check it",
    })
    .mockResolvedValue({
      outcome: "allowed",
      violated_rules: [],
      warning_flags: [],
      refusal_message: null,
      disclaimer_text: null,
    });
  renderWithProviders(<AdminAIResponsePolicyPage />);
  await chooseRowAction("Test", "Careful");
  expect(screen.getByRole("button", { name: "Test the rules" })).toBeDisabled();
  type(/^Question/, " Who won? ");
  type("Sources found", "");
  expect(screen.getByText("Enter a number from 0 to 100.")).toBeInTheDocument();
  type("Sources found", "1");
  type("Confidence of the answer", "0.3");
  type("Of these outdated", "1");
  press("Test the rules");
  expect(await screen.findByRole("alert")).toHaveTextContent("Not now");
  press("Test the rules");
  const result = await screen.findByRole("status");
  expect(result).toHaveTextContent("Refused");
  expect(result).toHaveTextContent(
    "Blocked topic: politics. Fewer than 2 sources. new rule",
  );
  expect(result).toHaveTextContent("Sorry");
  expect(result).toHaveTextContent("Check it");
  expect(m.preview).toHaveBeenLastCalledWith({
    question: "Who won?",
    confidence_score: 0.3,
    citation_count: 1,
    stale_source_count: 1,
    policy_id: "p1",
  });
  press("Test the rules");
  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent("Answered"),
  );
  expect(screen.getByRole("status")).not.toHaveTextContent("Why");
  press("Cancel");
  await closed();
});

it("shows recent decisions with a filter and pages", async () => {
  m.logs.mockResolvedValue({
    items: [
      log("1"),
      log("2", {
        outcome: "warned",
        question_preview: null,
        warning_flags: ["stale_sources_warning:4"],
        confidence_score: null,
        citation_count: null,
      }),
    ],
    total: 60,
  });
  renderWithProviders(<AdminAIResponsePolicyPage />);
  const second = await rowOf("Not recorded");
  expect(second).toHaveTextContent("Answered with a warning");
  expect(second).toHaveTextContent("Outdated sources: 4.");
  const table = screen.getByRole("region", { name: "Recent decisions" });
  fireEvent.click(within(table).getByRole("button", { name: "Columns" }));
  fireEvent.click(screen.getByLabelText("Confidence of the answer"));
  fireEvent.click(screen.getByLabelText("Sources found"));
  expect(await rowOf("Question 1")).toHaveTextContent("0.88");
  fireEvent.click(within(table).getByRole("button", { name: "Next page" }));
  await waitFor(() =>
    expect(m.logs).toHaveBeenLastCalledWith({ limit: 25, offset: 25 }),
  );
  fireEvent.change(screen.getByRole("combobox", { name: "Result" }), {
    target: { value: "blocked" },
  });
  await waitFor(() =>
    expect(m.logs).toHaveBeenLastCalledWith({
      outcome: "blocked",
      limit: 25,
      offset: 0,
    }),
  );
});

it("retries failed decisions on their own", async () => {
  m.logs.mockRejectedValueOnce(apiError(500));
  renderWithProviders(<AdminAIResponsePolicyPage />);
  expect(await screen.findByText("Careful")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  expect(await screen.findByText("No decisions yet")).toBeInTheDocument();
});
