import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { KnowledgeCardList } from "@/components/verified-answers/KnowledgeCardList";
import { KnowledgePage } from "@/components/verified-answers/KnowledgePage";
import type { VerifiedAnswerResponse } from "@/lib/api/verified-answers";

const mocks = vi.hoisted(() => ({
  listVerifiedAnswers: vi.fn(),
  role: "member",
}));

vi.mock("@/lib/api/verified-answers", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/verified-answers")>();
  return { ...actual, listVerifiedAnswers: mocks.listVerifiedAnswers };
});
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ role: mocks.role }),
}));
vi.mock("@/components/verified-answers/KnowledgeCard", () => ({
  KnowledgeCard: ({ answer }: { answer: VerifiedAnswerResponse }) => (
    <article>{answer.title}</article>
  ),
}));
vi.mock("@/components/verified-answers/CreateVerifiedAnswerModal", () => ({
  CreateVerifiedAnswerModal: ({
    mode,
    onClose,
  }: {
    mode: { kind: string };
    onClose: () => void;
  }) => (
    <div role="dialog" aria-label="create card">
      mode:{mode.kind}
      <button type="button" onClick={onClose}>
        close create
      </button>
    </div>
  ),
}));

function card(n: number) {
  return { answer_id: `a${n}`, title: `Card ${n}` } as VerifiedAnswerResponse;
}

function list(items: VerifiedAnswerResponse[], total = items.length) {
  return { items, total, limit: 20, offset: 0 };
}

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.role = "member";
  mocks.listVerifiedAnswers.mockResolvedValue(list([card(1)]));
});

describe("KnowledgeCardList", () => {
  it("shows the loading state, then the cards", async () => {
    wrap(<KnowledgeCardList />);
    expect(screen.queryByRole("list", { name: "Answers" })).toBeNull();
    expect(await screen.findByText("Card 1")).toBeInTheDocument();
    expect(mocks.listVerifiedAnswers).toHaveBeenCalledWith({
      status: undefined,
      collection_id: undefined,
      query: undefined,
      limit: 20,
      offset: 0,
    });
  });

  it("passes the default status and collection to the query", async () => {
    wrap(<KnowledgeCardList collectionId="col-1" defaultStatus="published" />);
    await screen.findByText("Card 1");
    expect(mocks.listVerifiedAnswers).toHaveBeenCalledWith(
      expect.objectContaining({ status: "published", collection_id: "col-1" }),
    );
  });

  it("filters by status and resets the page", async () => {
    const user = userEvent.setup();
    wrap(<KnowledgeCardList />);
    await screen.findByText("Card 1");
    await user.selectOptions(screen.getByLabelText("Status"), "deprecated");
    await waitFor(() =>
      expect(mocks.listVerifiedAnswers).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: "deprecated", offset: 0 }),
      ),
    );
  });

  it("hides the status filter when asked to", async () => {
    wrap(<KnowledgeCardList showStatusFilter={false} />);
    await screen.findByText("Card 1");
    expect(screen.queryByLabelText("Status")).toBeNull();
  });

  it("searches, shows an empty state and clears the search", async () => {
    mocks.listVerifiedAnswers.mockImplementation(
      async (params: { query?: string }) =>
        params.query ? list([]) : list([card(1)]),
    );
    const user = userEvent.setup();
    wrap(<KnowledgeCardList />);
    await screen.findByText("Card 1");
    await user.type(screen.getByLabelText("Search answers"), "zzz");
    expect(
      await screen.findByText("No answers match your search"),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear search" }));
    expect(await screen.findByText("Card 1")).toBeInTheDocument();
    expect(screen.getByLabelText("Search answers")).toHaveValue("");
  });

  it("shows the empty state without a clear button when nothing was searched", async () => {
    mocks.listVerifiedAnswers.mockResolvedValue(list([]));
    wrap(<KnowledgeCardList />);
    expect(await screen.findByText("No answers yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();
  });

  it("paginates with a plural card count", async () => {
    mocks.listVerifiedAnswers.mockResolvedValue(list([card(1)], 45));
    const user = userEvent.setup();
    wrap(<KnowledgeCardList />);
    expect(await screen.findByText("45 answers")).toBeInTheDocument();
    expect(screen.getByText("Page 1 of 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(mocks.listVerifiedAnswers).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20 }),
      ),
    );
    await user.click(await screen.findByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(mocks.listVerifiedAnswers).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 0 }),
      ),
    );
  });

  it("disables Next on the last page", async () => {
    mocks.listVerifiedAnswers.mockResolvedValue(list([card(1)], 21));
    const user = userEvent.setup();
    wrap(<KnowledgeCardList />);
    await user.click(await screen.findByRole("button", { name: "Next" }));
    expect(await screen.findByText("Page 2 of 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
  });

  it("shows the network error state when loading fails", async () => {
    mocks.listVerifiedAnswers.mockRejectedValue(new Error("down"));
    wrap(<KnowledgeCardList />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Answers could not be loaded",
    );
    mocks.listVerifiedAnswers.mockResolvedValue(list([card(1)]));
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Card 1")).toBeInTheDocument();
  });
});

describe("KnowledgePage", () => {
  it("lists published cards and opens the create modal for people who may create", async () => {
    const user = userEvent.setup();
    wrap(<KnowledgePage />);
    expect(
      screen.getByRole("heading", { name: "Saved answers" }),
    ).toBeInTheDocument();
    await screen.findByText("Card 1");
    expect(mocks.listVerifiedAnswers).toHaveBeenCalledWith(
      expect.objectContaining({ status: "published" }),
    );
    expect(screen.queryByLabelText("Status")).toBeNull();
    await user.click(screen.getByRole("button", { name: "New answer" }));
    expect(
      screen.getByRole("dialog", { name: "create card" }),
    ).toHaveTextContent("mode:manual");
    await user.click(screen.getByRole("button", { name: "close create" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("hides the create button from viewers", async () => {
    mocks.role = "viewer";
    wrap(<KnowledgePage />);
    await screen.findByText("Card 1");
    expect(screen.queryByRole("button", { name: "New answer" })).toBeNull();
  });
});
