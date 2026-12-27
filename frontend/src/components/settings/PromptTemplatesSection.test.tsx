import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { PromptTemplatesSection } from "@/components/settings/PromptTemplatesSection";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  role: "admin" as string | null,
  list: vi.fn(),
  get: vi.fn(),
  results: vi.fn(),
  draft: vi.fn(),
  update: vi.fn(),
  submit: vi.fn(),
  publish: vi.fn(),
  rollback: vi.fn(),
  preview: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { session: m.role && { role: m.role } } }),
}));
vi.mock("@/lib/api/prompt-templates", () => ({
  listPromptTemplates: () => m.list(),
  getPromptTemplate: (key: string) => m.get(key),
  listPromptTemplateEvalResults: (key: string, version: number) =>
    m.results(key, version),
  createPromptTemplateDraft: (...args: unknown[]) => m.draft(...args),
  updatePromptTemplateVersion: (...args: unknown[]) => m.update(...args),
  submitPromptTemplateVersionForReview: (...args: unknown[]) =>
    m.submit(...args),
  publishPromptTemplateVersion: (...args: unknown[]) => m.publish(...args),
  rollbackPromptTemplate: (...args: unknown[]) => m.rollback(...args),
  previewPromptTemplate: (...args: unknown[]) => m.preview(...args),
}));

const template = (over: Record<string, unknown> = {}) => ({
  prompt_template_id: "t1",
  template_key: "answer_generation",
  name: "Answer generation",
  description: "Used for every answer",
  active_version_number: 2,
  active_published_at: "2026-12-01T10:00:00Z",
  eval_run_count: 4,
  ...over,
});
const version = (number: number, over: Record<string, unknown> = {}) => ({
  version_id: `v${number}`,
  template_key: "answer_generation",
  version_number: number,
  state: "published",
  is_active: false,
  content: `Text ${number} {{question}}`,
  variables: [{ name: "question", required: true }],
  variable_schema: { type: "object" },
  preview_context: { question: "Why?" },
  change_note: null,
  published_at: "2026-12-01T10:00:00Z",
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
  ...over,
});
const active = version(2, { is_active: true });
const draft = version(3, {
  state: "draft",
  published_at: null,
  change_note: "Shorter",
});
const detail = (versions = [draft, active, version(1)]) => ({
  template: template(),
  active_version: versions.find((item) => item.is_active) ?? null,
  versions: { items: versions, total: versions.length },
  eval_results: null,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
async function open(number?: number) {
  renderWithProviders(<PromptTemplatesSection />);
  fireEvent.click(await screen.findByRole("button", { name: /^Answers/ }));
  await screen.findByLabelText("Instruction");
  if (number) type("Version", String(number));
}

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "admin";
  m.list.mockResolvedValue({ items: [template()] });
  m.get.mockResolvedValue(detail());
  m.results.mockResolvedValue({ items: [] });
});

it("is for owners and admins", () => {
  for (const role of [null, "member"]) {
    m.role = role;
    const { unmount } = renderWithProviders(<PromptTemplatesSection />);
    expect(screen.getByText("You do not have access")).toBeInTheDocument();
    unmount();
  }
  expect(m.list).not.toHaveBeenCalled();
});

it("lists the instructions and covers the failed and empty list", async () => {
  m.role = "owner";
  m.list.mockRejectedValueOnce(apiError(500)).mockResolvedValueOnce({
    items: [
      template(),
      template({
        prompt_template_id: "t2",
        template_key: "comparison",
        description: null,
        active_version_number: null,
        active_published_at: null,
        eval_run_count: 0,
      }),
    ],
  });
  const first = renderWithProviders(<PromptTemplatesSection />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  const row = (await screen.findByText("Comparing documents")).closest("tr")!;
  expect(row).toHaveTextContent("None");
  expect(row).toHaveTextContent("Never");
  expect(screen.getByText("Used for every answer")).toBeInTheDocument();
  first.unmount();
  m.list.mockResolvedValue({ items: [] });
  renderWithProviders(<PromptTemplatesSection />);
  expect(await screen.findByText("No instructions found")).toBeInTheDocument();
});

it("opens the version in use, which is locked, and goes back", async () => {
  m.get.mockRejectedValueOnce(apiError(500));
  renderWithProviders(<PromptTemplatesSection />);
  fireEvent.click(await screen.findByRole("button", { name: /^Answers/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  const text = await screen.findByLabelText("Instruction");
  expect(text).toHaveValue("Text 2 {{question}}");
  expect(text).toHaveAttribute("readonly");
  expect(screen.getByLabelText("Variables")).toHaveAttribute("readonly");
  expect(screen.getByLabelText("Test values")).not.toHaveAttribute("readonly");
  expect(screen.getByLabelText("Version")).toHaveDisplayValue(
    "Version 2, in use",
  );
  for (const name of ["Save draft", "Publish", "Use this version again"]) {
    expect(screen.queryByRole("button", { name })).toBeNull();
  }
  press("All instructions");
  expect(await screen.findByText("Used for every answer")).toBeInTheDocument();
});

it("shows the newest version when none is in use, or none at all", async () => {
  m.get.mockResolvedValueOnce(detail([draft]));
  await open();
  expect(screen.getByLabelText("Instruction")).toHaveValue(
    "Text 3 {{question}}",
  );
  expect(screen.getByText(/^Created/)).toBeInTheDocument();
  press("All instructions");
  m.get.mockResolvedValue(detail([]));
  fireEvent.click(await screen.findByRole("button", { name: /^Answers/ }));
  expect(await screen.findByText("No versions yet")).toBeInTheDocument();
});

it("starts a draft from the shown version and opens it", async () => {
  let finish!: (value: unknown) => void;
  m.draft.mockReturnValue(new Promise((resolve) => (finish = resolve)));
  await open(1);
  type("Why this change", " Try ");
  press("Start a draft");
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Start a draft" }),
    ).toBeDisabled(),
  );
  finish({ version_number: 3 });
  expect(await screen.findByText("A new draft is ready.")).toBeInTheDocument();
  expect(m.draft).toHaveBeenCalledWith("answer_generation", {
    source_version_number: 1,
    change_note: "Try",
  });
  expect(screen.getByLabelText("Version")).toHaveValue("3");
  press("Dismiss");
  expect(screen.queryByText("A new draft is ready.")).toBeNull();
});

it("saves a draft; sending and publishing wait for that", async () => {
  m.update
    .mockRejectedValueOnce(apiError(409, "Someone else changed it"))
    .mockResolvedValue({ version_number: 3 });
  await open(3);
  expect(screen.getByLabelText("Why this change")).toHaveValue("Shorter");
  expect(screen.getByRole("button", { name: "Save draft" })).toBeDisabled();
  type("Instruction", "New text");
  type("Variables", '[{"name": "topic"}]');
  type("Rules for the variables", '{"a": 1}');
  type("Test values", '{"topic": "x"}');
  type("Why this change", "");
  for (const name of ["Send for review", "Publish", "Copy as a new draft"]) {
    expect(screen.getByRole("button", { name })).toBeDisabled();
  }
  expect(screen.getByText(/Save before you send/)).toBeInTheDocument();
  press("Save draft");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Someone else changed it",
  );
  press("Save draft");
  expect(await screen.findByText("The draft is saved.")).toBeInTheDocument();
  expect(m.update).toHaveBeenLastCalledWith("answer_generation", 3, {
    content: "New text",
    variables: [{ name: "topic", required: true }],
    variable_schema: { a: 1 },
    preview_context: { topic: "x" },
    change_note: null,
  });
});

it("names what is wrong in the values and blocks saving and testing", async () => {
  await open(3);
  type("Variables", "nope");
  type("Rules for the variables", "[]");
  type("Test values", "null");
  expect(
    screen.getByText("This is not a list of variables in JSON."),
  ).toBeInTheDocument();
  expect(screen.getAllByText("This is not a JSON object.")).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Save draft" })).toBeDisabled();
  expect(
    screen.getByRole("button", { name: "Test with values" }),
  ).toBeDisabled();
  type("Variables", '[{"name": "not valid"}]');
  expect(
    screen.getByText("This is not a list of variables in JSON."),
  ).toBeInTheDocument();
});

it("sends a draft for review", async () => {
  m.submit.mockResolvedValue({ version_number: 3 });
  await open(3);
  press("Send for review");
  expect(
    await screen.findByText("The draft waits for review."),
  ).toBeInTheDocument();
  expect(m.submit).toHaveBeenCalledWith("answer_generation", 3);
  type("Version", "2");
  expect(screen.queryByText("The draft waits for review.")).toBeNull();
});

it("copies a version that waits for review", async () => {
  m.get.mockResolvedValue(
    detail([version(3, { state: "review" }), active, version(4)]),
  );
  m.draft.mockResolvedValue({ version_number: 4 });
  await open(3);
  expect(screen.queryByRole("button", { name: "Send for review" })).toBeNull();
  press("Copy as a new draft");
  await waitFor(() => expect(m.draft).toHaveBeenCalled());
});

it("publishes after a question", async () => {
  m.publish
    .mockRejectedValueOnce(apiError(500, "Not now"))
    .mockResolvedValue({ version_number: 3 });
  await open(3);
  press("Publish");
  press("Cancel");
  await closed();
  press("Publish");
  const dialog = screen.getByRole("dialog", { name: "Publish version 3?" });
  const confirm = () =>
    fireEvent.click(within(dialog).getByRole("button", { name: "Publish" }));
  confirm();
  expect(await screen.findByRole("alert")).toHaveTextContent("Not now");
  confirm();
  expect(
    await screen.findByText("Published. New answers use it."),
  ).toBeInTheDocument();
  await closed();
  expect(m.publish).toHaveBeenLastCalledWith("answer_generation", 3, {
    change_note: "Shorter",
  });
});

it("uses an earlier version again after a question", async () => {
  m.rollback.mockResolvedValue({ version_number: 1 });
  await open(1);
  press("Use this version again");
  press("Close");
  press("Use this version again");
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "Use this version again",
    }),
  );
  expect(
    await screen.findByText("This version is in use again."),
  ).toBeInTheDocument();
  expect(m.rollback).toHaveBeenCalledWith("answer_generation", {
    version_number: 1,
    change_note: "Back to version 1",
  });
});

it("shows what the model would receive", async () => {
  m.preview
    .mockRejectedValueOnce(apiError(422, "A value is missing"))
    .mockResolvedValue({ rendered_prompt: "Text for Why?" });
  await open();
  press("Test with values");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "A value is missing",
  );
  press("Test with values");
  expect(await screen.findByText("Text for Why?")).toBeInTheDocument();
  expect(m.preview).toHaveBeenLastCalledWith("answer_generation", {
    version_number: 2,
    content: "Text 2 {{question}}",
    variables: [{ name: "question", required: true }],
    variable_schema: { type: "object" },
    context: { question: "Why?" },
  });
  press("Close");
  await closed();
});

it("lists the quality tests of a version", async () => {
  const run = (id: string, over: Record<string, unknown>) => ({
    evaluation_run_id: id,
    run_name: id,
    status: "completed",
    summary: null,
    created_at: "2026-12-01T10:00:00Z",
    ...over,
  });
  m.results.mockRejectedValueOnce(apiError(500)).mockResolvedValue({
    items: [
      run("Nightly", { summary: { overall_score: 0.912 } }),
      run("Quick", { summary: { answer_relevance_score: 0.5 } }),
      run("r3", { run_name: null, status: "paused", summary: {} }),
      run("r4", {}),
    ],
  });
  await open();
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  const item = async (name: string) =>
    (await screen.findByText(name)).closest("li");
  expect(await item("Nightly")).toHaveTextContent("Finished, score 0.91");
  expect(await item("Quick")).toHaveTextContent("score 0.50");
  expect(await item("Test without a name")).toHaveTextContent(
    "paused, no score",
  );
  expect(await item("r4")).toHaveTextContent("Finished, no score");
  expect(m.results).toHaveBeenCalledWith("answer_generation", 2);
});
