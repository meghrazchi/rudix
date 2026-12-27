import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RagPipelinePage } from "@/components/pipeline/RagPipelinePage";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const RESOLVE = "/pipeline/runs/resolve";
const RUN = "/pipeline/runs/run-1";
const step = (id: string, over: Record<string, unknown> = {}) => ({
  id,
  label: `Server ${id}`,
  section: "ingestion",
  description: null,
  status: "completed",
  started_at: "2026-12-25T08:00:00Z",
  completed_at: "2026-12-25T08:00:02Z",
  duration_ms: 2000,
  metrics: {},
  ...over,
});
const graph = (over: Record<string, unknown> = {}) => ({
  pipeline_run_id: "run-1",
  pipeline_type: "document.process",
  status: "completed",
  nodes: [
    step("extract", { duration_ms: 420 }),
    step("chunk", { completed_at: "2026-12-25T08:01:10Z" }),
  ],
  edges: [],
  ...over,
});
const detail = (over: Record<string, unknown> = {}) => ({
  node_id: "chunk",
  title: "Chunk",
  description: "Split",
  status: "completed",
  inputs: {},
  outputs: {},
  config: {},
  metrics: {},
  logs: [],
  error_message: null,
  error_details: {},
  started_at: null,
  completed_at: null,
  duration_ms: null,
  ...over,
});
const open = (address: string) => {
  setAddress(address);
  return renderWithProviders(<RagPipelinePage />, {
    session: testSession("member"),
  });
};
const rows = () =>
  within(screen.getByRole("table"))
    .getAllByRole("row")
    .slice(1)
    .map((row) => row.textContent);

beforeEach(() => {
  api.current = createFakeApi();
  api.current.reply({
    [RESOLVE]: {
      pipeline_run_id: "run-1",
      pipeline_type: "document.process",
      status: "completed",
    },
    [RUN]: graph(),
    "/documents/d1": { document_id: "d1", filename: "Plan.pdf" },
  });
});

describe("choosing what to follow", () => {
  const documents = (items: object[]) => ({ items, total: items.length });

  it("finds a document and opens its steps", async () => {
    api.current.reply({
      "/documents": documents([
        {
          document_id: "d1",
          filename: "Plan.pdf",
          status: "failed",
          updated_at: "2026-12-25T08:00:00Z",
        },
      ]),
    });
    open("/rag-pipeline");
    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: "plan" },
    });
    await waitFor(() =>
      expect(api.current.callsTo("/documents").at(-1)?.query).toMatchObject({
        search: "plan",
        offset: "0",
      }),
    );
    expect(screen.queryByText(/run id/i)).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "Plan.pdf" }));
    expect(currentAddress()).toBe(
      "/rag-pipeline?run_type=document.process&document_id=d1",
    );
    expect(
      await screen.findByRole("heading", { level: 1, name: "Plan.pdf" }),
    ).toBeInTheDocument();
  });

  it("explains an empty list and offers a failed one again", async () => {
    api.current.reply({ "/documents": apiFailure(500) });
    open("/rag-pipeline");
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ "/documents": documents([]) });
    fireEvent.click(retry);
    expect(await screen.findByText("No documents yet")).toBeInTheDocument();
  });

  it("lists the last questions of the person, newest first", async () => {
    const message = (
      id: string,
      role: string,
      content: string,
      at: string,
    ) => ({
      message_id: id,
      role,
      content,
      created_at: at,
    });
    api.current.reply({
      "/chat/sessions": { items: [{ session_id: "s1" }, { session_id: "s2" }] },
      "/chat/sessions/s1/messages": {
        items: [
          message("a1", "assistant", "Ten days", "2026-12-20T10:00:01Z"),
          message("q1", "user", "How long is leave?", "2026-12-20T10:00:00Z"),
          message("a0", "assistant", "Cut off", "2026-12-19T10:00:00Z"),
        ],
      },
      "/chat/sessions/s2/messages": {
        items: [
          message("q3", "user", "Not answered yet", "2026-12-24T10:00:00Z"),
          message("a2", "assistant", "Yes", "2026-12-23T10:00:01Z"),
          message("q2", "user", "Is VPN allowed?", "2026-12-23T10:00:00Z"),
        ],
      },
    });
    open("/rag-pipeline?tab=questions");
    await screen.findByText("Is VPN allowed?");
    expect(rows().map((row) => row?.split("?")[0])).toEqual([
      "Is VPN allowed",
      "How long is leave",
    ]);
    fireEvent.click(screen.getByRole("button", { name: "Is VPN allowed?" }));
    expect(currentAddress()).toBe(
      "/rag-pipeline?run_type=chat.answer&chat_message_id=a2",
    );
  });

  it("says when there is no question, also after a failure", async () => {
    api.current.reply({ "/chat/sessions": apiFailure(500) });
    open("/rag-pipeline?tab=questions");
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ "/chat/sessions": { items: [] } });
    fireEvent.click(retry);
    expect(
      await screen.findByText("No questions in your recent chats"),
    ).toBeInTheDocument();
  });
});

describe("steps of one run", () => {
  it("shows each step with its state and duration", async () => {
    open("/rag-pipeline?document_id=d1");
    await screen.findByRole("button", { name: "Read the text" });
    expect(rows()).toEqual([
      "Read the textDone420 ms",
      "Split into passagesDone2 sec",
    ]);
    expect(api.current.callsTo(RESOLVE)[0].query).toEqual({
      run_type: "document.process",
      document_id: "d1",
    });
    expect(screen.getByText("Total time").nextSibling).toHaveTextContent(
      "70 sec",
    );
    expect(
      await screen.findByRole("link", { name: "Open document" }),
    ).toHaveAttribute("href", "/documents/d1");
    expect(
      screen.getByRole("link", { name: "All documents and questions" }),
    ).toHaveAttribute("href", "/rag-pipeline");
  });

  it.each([
    [
      "chat_message_id=m1&document_id=d1",
      { run_type: "chat.answer", chat_message_id: "m1" },
    ],
    [
      "evaluation_run_id=e1&chat_message_id=m1",
      { run_type: "evaluation.run", evaluation_run_id: "e1" },
    ],
    [
      "run_type=chat.answer&evaluation_run_id=e1",
      { run_type: "chat.answer", evaluation_run_id: "e1" },
    ],
    [
      "run_type=chat.answer&chat_message_id=m1",
      { run_type: "chat.answer", chat_message_id: "m1" },
    ],
    [
      "run_type=chat.answer&document_id=d1",
      { run_type: "chat.answer", document_id: "d1" },
    ],
  ])("asks with one id for %s", async (search, query) => {
    open(`/rag-pipeline?${search}`);
    await screen.findByRole("button", { name: "Read the text" });
    expect(api.current.callsTo(RESOLVE)[0].query).toEqual(query);
  });

  it("opens a run directly and shows words of a newer server", async () => {
    api.current.reply({
      [RUN]: graph({
        pipeline_type: "other",
        status: "paused",
        nodes: [
          step("polish", {
            status: "running",
            started_at: null,
            completed_at: null,
            duration_ms: null,
          }),
        ],
      }),
    });
    open("/rag-pipeline?run_id=run-1");
    await screen.findByText("Server polish");
    expect(rows()).toEqual(["Server polishRunning-"]);
    expect(screen.getByText("paused")).toBeInTheDocument();
    expect(screen.queryByText("Kind")).toBeNull();
    expect(screen.queryByText("Total time")).toBeNull();
    expect(api.current.callsTo(RESOLVE)).toHaveLength(0);
    expect(
      screen.getByRole("heading", { level: 1, name: "Processing steps" }),
    ).toBeInTheDocument();
  });

  it("follows a run until it is done", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.current.reply({ [RUN]: graph({ status: "running", nodes: [] }) });
    open("/rag-pipeline?run_id=run-1");
    expect(
      await screen.findByText("No step has started yet"),
    ).toBeInTheDocument();
    api.current.reply({ [RUN]: graph() });
    await vi.advanceTimersByTimeAsync(5100);
    expect(await screen.findByText("Read the text")).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(20000);
    expect(api.current.callsTo(RUN)).toHaveLength(2);
    vi.useRealTimers();
  });

  it("leads back when nothing was recorded, and never shows sample steps", async () => {
    api.current.reply({ [RESOLVE]: apiFailure(404) });
    open("/rag-pipeline?document_id=d1");
    expect(
      await screen.findByText("No steps were recorded"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("offers a failed request again, for the search and for the run", async () => {
    api.current.reply({ [RESOLVE]: apiFailure(500) });
    open("/rag-pipeline?document_id=d1");
    let retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({
      [RESOLVE]: { pipeline_run_id: "run-1" },
      [RUN]: apiFailure(500),
    });
    fireEvent.click(retry);
    await waitFor(() => expect(api.current.callsTo(RUN)).toHaveLength(1));
    retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [RUN]: graph() });
    fireEvent.click(retry);
    expect(await screen.findByText("Read the text")).toBeInTheDocument();
  });
});

describe("one step", () => {
  const NODE = `${RUN}/nodes/chunk`;

  it("leads from the failure to its reason and details", async () => {
    api.current.reply({
      [RUN]: graph({
        status: "failed",
        nodes: [step("extract"), step("chunk", { status: "failed" })],
      }),
      [NODE]: detail({
        status: "failed",
        error_message: "The file has no text",
        outputs: {
          metrics: { chunks: 0 },
          reason_codes: ["empty"],
          note: null,
        },
        metrics: { chunks: 0 },
        logs: ["started", "stopped"],
      }),
    });
    open("/rag-pipeline?run_id=run-1");
    fireEvent.click(await screen.findByRole("button", { name: "See why" }));
    const drawer = await screen.findByRole("dialog", {
      name: "Split into passages",
    });
    expect(await within(drawer).findByRole("alert")).toHaveTextContent(
      "The file has no text",
    );
    expect(within(drawer).getByText("reason codes")).toBeInTheDocument();
    expect(within(drawer).getByText('["empty"]')).toBeInTheDocument();
    expect(within(drawer).getAllByText("chunks")).toHaveLength(1);
    expect(within(drawer).getByText("stopped")).toBeInTheDocument();
    expect(within(drawer).queryByText("Settings used")).toBeNull();
    fireEvent.click(within(drawer).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says when nothing more was recorded, and tries a failure again", async () => {
    api.current.reply({
      [RUN]: graph({
        nodes: [step("chunk", { started_at: null, completed_at: null })],
      }),
      [NODE]: apiFailure(500),
    });
    open("/rag-pipeline?run_id=run-1");
    fireEvent.click(
      await screen.findByRole("button", { name: "Split into passages" }),
    );
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [NODE]: detail() });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Nothing more was recorded for this step."),
    ).toBeInTheDocument();
  });
});
