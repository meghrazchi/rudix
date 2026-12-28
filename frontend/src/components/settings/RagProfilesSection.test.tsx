import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { RagProfilesSection } from "@/components/settings/RagProfilesSection";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  role: "admin" as string | null,
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  archive: vi.fn(),
  unarchive: vi.fn(),
  makeDefault: vi.fn(),
  versions: vi.fn(),
  rollback: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { session: m.role && { role: m.role } } }),
}));
vi.mock("@/lib/api/rag-profiles", () => ({
  listRagProfiles: (params: unknown) => m.list(params),
  createRagProfile: (payload: unknown) => m.create(payload),
  updateRagProfile: (id: string, payload: unknown) => m.update(id, payload),
  archiveRagProfile: (id: string) => m.archive(id),
  unarchiveRagProfile: (id: string) => m.unarchive(id),
  setDefaultRagProfile: (id: string) => m.makeDefault(id),
  listRagProfileVersions: (id: string) => m.versions(id),
  rollbackRagProfile: (id: string, payload: unknown) => m.rollback(id, payload),
}));

const profile = (over: Record<string, unknown> = {}) => ({
  profile_id: "p1",
  name: "Careful",
  description: "Reads more",
  config: {
    top_k: 20,
    citation_strictness: "strict",
    safety_mode: "permissive",
    rerank_enabled: true,
    hybrid_retrieval_enabled: true,
  },
  is_default: false,
  is_archived: false,
  version: 3,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-02T10:00:00Z",
  ...over,
});
const version = (number: number, over: Record<string, unknown> = {}) => ({
  version_id: `v${number}`,
  version_number: number,
  config_snapshot: {},
  change_note: null,
  created_at: "2026-12-01T10:00:00Z",
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "admin";
  m.list.mockResolvedValue({ items: [profile()] });
  for (const call of [
    m.create,
    m.update,
    m.archive,
    m.unarchive,
    m.makeDefault,
    m.rollback,
  ]) {
    call.mockResolvedValue({});
  }
});

it("is for owners and admins", () => {
  for (const role of [null, "member"]) {
    m.role = role;
    const { unmount } = renderWithProviders(<RagProfilesSection />);
    expect(screen.getByText("You do not have access")).toBeInTheDocument();
    unmount();
  }
  expect(m.list).not.toHaveBeenCalled();
});

it("lists setups with their use; the actions follow the state", async () => {
  m.role = "owner";
  m.list.mockResolvedValue({
    items: [
      profile(),
      profile({
        profile_id: "p2",
        name: "Plain",
        description: null,
        is_default: true,
        config: {},
      }),
      profile({ profile_id: "p3", name: "Old", is_archived: true }),
    ],
  });
  renderWithProviders(<RagProfilesSection />);
  const careful = (await screen.findByText("Careful")).closest("tr")!;
  expect(careful).toHaveTextContent("Can be chosen");
  expect(careful).toHaveTextContent("20");
  expect(careful).toHaveTextContent("Strict");
  const plain = screen.getByText("Plain").closest("tr")!;
  expect(plain).toHaveTextContent("Default for everyone");
  expect(plain).toHaveTextContent("10");
  expect(plain).toHaveTextContent("Balanced");
  press("Columns");
  for (const column of ["Safety", "Orders sources again", "Version"]) {
    fireEvent.click(screen.getByLabelText(column));
  }
  expect(careful).toHaveTextContent("Yes");
  expect(careful).toHaveTextContent("Relaxed");
  expect(plain).toHaveTextContent("Standard");
  press("Columns");

  await openRowMenu("Plain");
  expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
  await openRowMenu("Plain");
  await openRowMenu("Old");
  expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
});

it("shows archived setups when asked", async () => {
  renderWithProviders(<RagProfilesSection />);
  await screen.findByText("Careful");
  expect(m.list).toHaveBeenLastCalledWith({ include_archived: false });
  m.list.mockResolvedValue({
    items: [
      profile(),
      profile({ profile_id: "p3", name: "Old", is_archived: true }),
    ],
  });
  type("Use", "all");
  expect(await screen.findByText("Old")).toBeInTheDocument();
  expect(m.list).toHaveBeenLastCalledWith({ include_archived: true });
  expect(screen.getByText("Careful")).toBeInTheDocument();
  type("Use", "archived");
  await waitFor(() => expect(screen.queryByText("Careful")).toBeNull());
  await chooseRowAction("Take out of the archive", "Old");
  await waitFor(() => expect(m.unarchive).toHaveBeenCalledWith("p3"));
});

it("covers the failed and the empty list", async () => {
  m.list.mockRejectedValueOnce(apiError(500)).mockResolvedValue({ items: [] });
  renderWithProviders(<RagProfilesSection />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  expect(await screen.findByText("No search setups yet")).toBeInTheDocument();
});

it("archives, and says when that fails", async () => {
  m.archive.mockRejectedValueOnce(apiError(409, "Still used"));
  renderWithProviders(<RagProfilesSection />);
  await chooseRowAction("Archive", "Careful");
  expect(await screen.findByRole("alert")).toHaveTextContent("Still used");
  press("Dismiss");
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  expect(m.archive).toHaveBeenCalledWith("p1");
});

it("makes a setup the default for everyone after a question", async () => {
  m.makeDefault.mockRejectedValueOnce(apiError(500, "Not now"));
  renderWithProviders(<RagProfilesSection />);
  await chooseRowAction("Use for everyone", "Careful");
  press("Cancel");
  await closed();
  await chooseRowAction("Use for everyone", "Careful");
  const dialog = screen.getByRole("dialog", {
    name: "Use Careful for everyone?",
  });
  const confirm = () =>
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Use for everyone" }),
    );
  confirm();
  expect(await screen.findByRole("alert")).toHaveTextContent("Not now");
  confirm();
  await closed();
  expect(m.makeDefault).toHaveBeenCalledWith("p1");
});

it("adds a setup with every option", async () => {
  renderWithProviders(<RagProfilesSection />);
  await screen.findByText("Careful");
  press("Add search setup");
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await closed();
  press("Add search setup");
  const save = within(screen.getByRole("dialog")).getByRole("button", {
    name: "Add search setup",
  });
  expect(save).toBeDisabled();
  type(/^Name/, " Quick ");
  type("Description", " Fast ");
  type("Passages to read", "");
  expect(screen.getByText("Enter a number from 1 to 100.")).toBeInTheDocument();
  expect(save).toBeDisabled();
  type("Passages to read", "5");
  type("Lowest confidence", "0.4");
  type("How strictly sources are checked", "lenient");
  type("Safety", "strict");
  expect(screen.queryByLabelText("Passages per request")).toBeNull();
  fireEvent.click(
    screen.getByLabelText("Order the sources again before answering"),
  );
  fireEvent.click(screen.getByLabelText("Use for everyone"));
  type("Provider", "cohere");
  type("Model", "rerank-v3");
  type("Wait at most, in seconds", "2.5");
  type("Passages per request", "10");
  type("Passages to compare", "30");
  type("Characters per passage", "500");
  type("If ordering fails", "disabled");
  type("Provider of the answer model", "openai");
  type("Answer model", "gpt-main");
  type("Most text to read, in tokens", "4000");
  type("Own instruction for the model", " Be brief ");
  type("Why this change", "Trial");
  fireEvent.click(save);
  await closed();
  expect(m.create).toHaveBeenCalledWith({
    name: "Quick",
    description: "Fast",
    set_as_default: true,
    change_note: "Trial",
    config: {
      top_k: 5,
      confidence_threshold: 0.4,
      max_context_tokens: 4000,
      rerank_timeout_seconds: 2.5,
      rerank_batch_size: 10,
      rerank_input_max_candidates: 30,
      rerank_max_candidate_chars: 500,
      rerank_provider: "cohere",
      rerank_model: "rerank-v3",
      model_provider: "openai",
      model_name: "gpt-main",
      prompt_template: "Be brief",
      rerank_enabled: true,
      rerank_fallback_behavior: "disabled",
      citation_strictness: "lenient",
      safety_mode: "strict",
    },
  });
});

it("changes a setup and keeps what the form does not show", async () => {
  m.update.mockRejectedValueOnce(apiError(422, "Not possible"));
  m.list.mockResolvedValue({ items: [profile({ is_default: true })] });
  renderWithProviders(<RagProfilesSection />);
  await chooseRowAction("Edit", "Careful");
  expect(screen.getByLabelText("Passages to read")).toHaveValue(20);
  expect(screen.queryByLabelText("Use for everyone")).toBeNull();
  type("Description", "");
  press("Save changes");
  expect(await screen.findByRole("alert")).toHaveTextContent("Not possible");
  press("Save changes");
  await closed();
  expect(m.update).toHaveBeenLastCalledWith("p1", {
    name: "Careful",
    description: null,
    set_as_default: true,
    change_note: null,
    config: expect.objectContaining({
      top_k: 20,
      hybrid_retrieval_enabled: true,
      model_name: null,
      max_context_tokens: null,
    }),
  });
  await chooseRowAction("Edit", "Careful");
  press("Cancel");
  await closed();
});

it("brings back an earlier version after a question", async () => {
  m.versions.mockRejectedValueOnce(apiError(500)).mockResolvedValue({
    items: [version(3), version(2, { change_note: "Less text" })],
  });
  m.rollback.mockRejectedValueOnce(apiError(500, "Not now"));
  renderWithProviders(<RagProfilesSection />);
  await chooseRowAction("Earlier versions", "Careful");
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Version 3 (in use)")).toBeInTheDocument();
  expect(screen.getByText(/Less text/)).toBeInTheDocument();
  press("Bring back");
  let dialog = screen.getByRole("dialog", { name: "Bring back version 2?" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  press("Bring back");
  dialog = screen.getByRole("dialog", { name: "Bring back version 2?" });
  const confirm = () =>
    fireEvent.click(within(dialog).getByRole("button", { name: "Bring back" }));
  confirm();
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Not now");
  confirm();
  await closed();
  expect(m.rollback).toHaveBeenLastCalledWith("p1", {
    version_number: 2,
    change_note: "Back to version 2",
  });
});

it("cannot bring back versions of an archived setup", async () => {
  m.list.mockResolvedValue({ items: [profile({ is_archived: true })] });
  m.versions
    .mockResolvedValueOnce({ items: [version(3), version(2)] })
    .mockResolvedValue({ items: [] });
  renderWithProviders(<RagProfilesSection />);
  await chooseRowAction("Earlier versions", "Careful");
  expect(
    await screen.findByRole("button", { name: "Bring back" }),
  ).toBeDisabled();
  expect(screen.getByText(/out of the archive to bring back/)).toBeVisible();
  press("Close");
  await closed();
  await chooseRowAction("Earlier versions", "Careful");
  expect(await screen.findByText("No earlier versions")).toBeInTheDocument();
});
