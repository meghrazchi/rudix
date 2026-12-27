import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminModelDiagnosticsPage } from "@/components/admin/AdminModelDiagnosticsPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  state: {} as unknown,
  load: vi.fn(),
  test: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/api/model-provider-diagnostics", () => ({
  getModelProviderDiagnostics: () => m.load(),
  testModelProviderConnection: (payload: unknown) => m.test(payload),
}));

const card = (over: Record<string, unknown> = {}) => ({
  provider_key: "chat",
  provider_type: "openai",
  model_name: "gpt-main",
  is_configured: true,
  task_assignments: ["chat", "new_task"],
  capability: {
    supports_json_mode: true,
    supports_tool_calling: true,
    supports_streaming: true,
    is_embedding_model: false,
    context_window: 128000,
    embedding_dimension: null,
    cost_behavior: "x",
  },
  reindex_required: false,
  ...over,
});
const embeddings = (over: Record<string, unknown> = {}) =>
  card({
    provider_key: "embeddings",
    model_name: "embed-small",
    capability: {
      supports_json_mode: false,
      supports_tool_calling: false,
      supports_streaming: false,
      is_embedding_model: true,
      context_window: null,
      embedding_dimension: 1536,
      cost_behavior: "x",
    },
    ...over,
  });
const testButtons = () =>
  screen.findAllByRole("button", { name: "Test connection" });

beforeEach(() => {
  vi.resetAllMocks();
  m.state = { status: "authenticated", session: { role: "admin" } };
  m.load.mockResolvedValue({ providers: [card(), embeddings()] });
});

it("needs a session", () => {
  m.state = { status: "unauthenticated", session: null };
  renderWithProviders(<AdminModelDiagnosticsPage />);
  expect(screen.getByText("You do not have access")).toBeInTheDocument();
  expect(m.load).not.toHaveBeenCalled();
});

it("shows the models, their key and what they can do", async () => {
  renderWithProviders(<AdminModelDiagnosticsPage />);
  const chat = (await screen.findByText("Answers")).closest("tr")!;
  expect(chat).toHaveTextContent("gpt-main");
  expect(chat).toHaveTextContent("Streaming, JSON mode, Tools, 128k context");
  expect(chat).toHaveTextContent("Set up");
  expect(chat).toHaveTextContent("Not tested");
  const search = screen.getByText("Search").closest("tr")!;
  expect(search).toHaveTextContent("Embedding, 1536 dimensions");
  fireEvent.click(screen.getByRole("button", { name: "Columns" }));
  fireEvent.click(screen.getByLabelText("Tasks"));
  expect(screen.getAllByText("Answers in chat, new task")).toHaveLength(2);
});

it("warns about a missing key and an index that does not fit", async () => {
  m.load.mockResolvedValue({
    providers: [
      card({
        provider_key: "speech_model",
        model_name: "",
        is_configured: false,
        capability: null,
      }),
      embeddings({ reindex_required: true }),
    ],
  });
  renderWithProviders(<AdminModelDiagnosticsPage />);
  expect(await screen.findByText("Missing on this server")).toBeInTheDocument();
  expect(screen.getByText("speech model")).toBeInTheDocument();
  expect(screen.getByText(/A model has no key/)).toBeInTheDocument();
  expect(
    screen.getByText(/does not fit the current search index/),
  ).toBeInTheDocument();
});

it("tests a connection and shows the answer", async () => {
  let finish!: (value: unknown) => void;
  m.test.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
  renderWithProviders(<AdminModelDiagnosticsPage />);
  fireEvent.click((await testButtons())[0]);
  expect(await screen.findByText("Testing…")).toBeInTheDocument();
  expect((await testButtons())[1]).toBeDisabled();
  finish({ status: "ok", latency_ms: 120, error_message: null });
  expect(await screen.findByText("Works")).toBeInTheDocument();
  expect(screen.getByText("120 ms")).toBeInTheDocument();
  expect(m.test).toHaveBeenCalledWith({ provider_key: "chat" });

  m.test.mockResolvedValueOnce({
    status: "new_state",
    latency_ms: null,
    error_message: "No answer",
  });
  fireEvent.click((await testButtons())[1]);
  expect(await screen.findByText("new state")).toBeInTheDocument();
  expect(screen.getByText("No answer")).toBeInTheDocument();

  m.test.mockRejectedValueOnce(apiError(500, "Server is busy"));
  fireEvent.click((await testButtons())[0]);
  expect(await screen.findByText("Failed")).toBeInTheDocument();
  expect(screen.getByText("Server is busy")).toBeInTheDocument();
});

it("lets members look but not test", async () => {
  m.state = { status: "authenticated", session: { role: "member" } };
  renderWithProviders(<AdminModelDiagnosticsPage />);
  expect(await screen.findByText("gpt-main")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Test connection" })).toBeNull();
});

it("covers the refused, failed and empty list", async () => {
  m.load.mockRejectedValueOnce(apiError(403));
  const first = renderWithProviders(<AdminModelDiagnosticsPage />);
  expect(await screen.findByText("You do not have access")).toBeInTheDocument();
  first.unmount();
  m.load
    .mockRejectedValueOnce(apiError(500))
    .mockResolvedValue({ providers: [] });
  renderWithProviders(<AdminModelDiagnosticsPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  await waitFor(() =>
    expect(screen.getByText("No models are set up")).toBeInTheDocument(),
  );
});
