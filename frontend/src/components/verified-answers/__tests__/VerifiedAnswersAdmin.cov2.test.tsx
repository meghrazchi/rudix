import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminVerifiedAnswersPage } from "@/components/verified-answers/AdminVerifiedAnswersPage";
import { SuggestedKnowledgeCard } from "@/components/verified-answers/SuggestedKnowledgeCard";
import type { VerifiedAnswerResponse } from "@/lib/api/verified-answers";

const mocks = vi.hoisted(() => ({
  role: "admin",
  listVerifiedAnswers: vi.fn(),
  searchVerifiedAnswers: vi.fn(),
}));

vi.mock("next/navigation", async () =>
  (await import("@/test/navigation")).buildLiveNavigationMock(),
);

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ role: mocks.role }),
}));
vi.mock("@/lib/api/verified-answers", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/verified-answers")>();
  return {
    ...actual,
    listVerifiedAnswers: mocks.listVerifiedAnswers,
    searchVerifiedAnswers: mocks.searchVerifiedAnswers,
  };
});
vi.mock("@/components/verified-answers/KnowledgeCardList", () => ({
  KnowledgeCardList: ({
    defaultStatus,
    showStatusFilter,
  }: {
    defaultStatus?: string;
    showStatusFilter?: boolean;
  }) => (
    <div data-testid="card-list">
      {defaultStatus ?? "none"}:{String(showStatusFilter)}
    </div>
  ),
}));
vi.mock("@/components/verified-answers/CreateVerifiedAnswerModal", () => ({
  CreateVerifiedAnswerModal: ({ onClose }: { onClose: () => void }) => (
    <div role="dialog" aria-label="create card">
      <button type="button" onClick={onClose}>
        close create
      </button>
    </div>
  ),
}));

function card(over: Partial<VerifiedAnswerResponse> = {}) {
  return {
    answer_id: "a1",
    title: "Refund Policy",
    question: "How do I get a refund?",
    answer_text: "Line one\nLine two",
    status: "published",
    tags: null,
    is_stale: false,
    expiry_date: null,
    review_date: null,
    citations: [],
    ...over,
  } as unknown as VerifiedAnswerResponse;
}

function wrap(ui: React.ReactElement, retryDelay = 1000) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, retryDelay } },
  });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  window.history.replaceState(null, "", "/admin/sources/verified-answers");
  vi.clearAllMocks();
  mocks.role = "admin";
  mocks.listVerifiedAnswers.mockImplementation(
    async (params: { status?: string }) => {
      if (params.status === "pending_review") {
        return { items: [], total: 3, limit: 100, offset: 0 };
      }
      if (params.status === "deprecated") {
        return { items: [], total: 2, limit: 100, offset: 0 };
      }
      return { items: [], total: 0, limit: 50, offset: 0 };
    },
  );
});

describe("AdminVerifiedAnswersPage", () => {
  it("shows the forbidden state to people who do not review", () => {
    mocks.role = "member";
    wrap(<AdminVerifiedAnswersPage />);
    expect(
      screen.queryByRole("heading", { name: "Verified answers" }),
    ).toBeNull();
    expect(screen.queryByRole("tab")).toBeNull();
  });

  it("badges the pending and deprecated counts and switches tabs", async () => {
    const user = userEvent.setup();
    wrap(<AdminVerifiedAnswersPage />);
    expect(await screen.findByText("3")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByTestId("card-list")).toHaveTextContent(
      "pending_review:false",
    );
    await user.click(screen.getByRole("tab", { name: /All answers/ }));
    expect(screen.getByTestId("card-list")).toHaveTextContent("none:true");
    await user.click(screen.getByRole("tab", { name: /Deprecated/ }));
    expect(screen.getByTestId("card-list")).toHaveTextContent(
      "deprecated:false",
    );
    expect(screen.getByRole("tab", { name: /Deprecated/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("omits the deprecated badge when there are none", async () => {
    mocks.listVerifiedAnswers.mockResolvedValue({
      items: [],
      total: 0,
      limit: 100,
      offset: 0,
    });
    wrap(<AdminVerifiedAnswersPage />);
    await waitFor(() =>
      expect(mocks.listVerifiedAnswers).toHaveBeenCalledTimes(2),
    );
    expect(screen.getByRole("tab", { name: "Deprecated" })).toBeInTheDocument();
    expect(
      screen.getByRole("tab", { name: "Needs review" }),
    ).toBeInTheDocument();
  });

  it("opens and closes the create modal", async () => {
    const user = userEvent.setup();
    wrap(<AdminVerifiedAnswersPage />);
    await user.click(screen.getByRole("button", { name: "New answer" }));
    expect(
      screen.getByRole("dialog", { name: "create card" }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "close create" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says when no published card is stale", async () => {
    const user = userEvent.setup();
    mocks.listVerifiedAnswers.mockImplementation(
      async (params: { status?: string }) => ({
        items: params.status === "published" ? [card()] : [],
        total: params.status === "published" ? 1 : 0,
        limit: 50,
        offset: 0,
      }),
    );
    wrap(<AdminVerifiedAnswersPage />);
    await user.click(screen.getByRole("tab", { name: /Outdated/ }));
    expect(
      await screen.findByText("No verified answer is past its date."),
    ).toBeInTheDocument();
  });

  it("lists one stale card in the singular with its dates", async () => {
    const user = userEvent.setup();
    mocks.listVerifiedAnswers.mockImplementation(
      async (params: { status?: string }) => ({
        items:
          params.status === "published"
            ? [
                card({
                  is_stale: true,
                  expiry_date: "2026-01-01",
                  review_date: "2025-12-01",
                }),
                card({ answer_id: "a2", title: "Fresh", is_stale: false }),
              ]
            : [],
        total: params.status === "published" ? 2 : 0,
        limit: 50,
        offset: 0,
      }),
    );
    wrap(<AdminVerifiedAnswersPage />);
    await user.click(screen.getByRole("tab", { name: /Outdated/ }));
    expect(
      await screen.findByText(/1 verified answer is past its review/),
    ).toBeInTheDocument();
    expect(screen.getByText("Refund Policy")).toBeInTheDocument();
    expect(screen.queryByText("Fresh")).toBeNull();
    // The answer opens in place, with its actions.
    await user.click(screen.getByRole("button", { name: /Refund Policy/ }));
    expect(screen.getByText(/Expires 2026-01-01/)).toBeInTheDocument();
    expect(screen.getByText(/Review due 2025-12-01/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "More actions for Refund Policy" }),
    ).toBeInTheDocument();
  });

  it("lists several stale cards in the plural without dates", async () => {
    const user = userEvent.setup();
    mocks.listVerifiedAnswers.mockImplementation(
      async (params: { status?: string }) => ({
        items:
          params.status === "published"
            ? [
                card({ is_stale: true }),
                card({ answer_id: "a2", title: "Second", is_stale: true }),
              ]
            : [],
        total: params.status === "published" ? 2 : 0,
        limit: 50,
        offset: 0,
      }),
    );
    wrap(<AdminVerifiedAnswersPage />);
    await user.click(screen.getByRole("tab", { name: /Outdated/ }));
    expect(
      await screen.findByText(/2 verified answers are past their review/),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Refund Policy/ }));
    expect(screen.queryByText(/Expires/)).toBeNull();
    expect(screen.queryByText(/Review due/)).toBeNull();
  });

  it("shows a failed list of outdated answers with a retry", async () => {
    window.history.replaceState(null, "", "/admin?tab=stale");
    mocks.listVerifiedAnswers.mockRejectedValue(new Error("offline"));
    // useInfiniteList retries twice by itself; no delay keeps the test short.
    wrap(<AdminVerifiedAnswersPage />, 0);
    expect(
      await screen.findByText("Answers could not be loaded"),
    ).toBeInTheDocument();
    mocks.listVerifiedAnswers.mockResolvedValue({ items: [], total: 0 });
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText("No verified answer is past its date."),
    ).toBeInTheDocument();
  });
});

describe("SuggestedKnowledgeCard", () => {
  it("does not query for a blank question and renders nothing", () => {
    wrap(<SuggestedKnowledgeCard query="   " />);
    expect(mocks.searchVerifiedAnswers).not.toHaveBeenCalled();
    expect(screen.queryByText("Verified answers")).toBeNull();
  });

  it("shows an untagged card without sources when expanded", async () => {
    mocks.searchVerifiedAnswers.mockResolvedValue({
      items: [card()],
      total: 1,
    });
    const user = userEvent.setup();
    wrap(<SuggestedKnowledgeCard query="refund" collectionId="col-1" />);
    expect(await screen.findByText("Refund Policy")).toBeInTheDocument();
    expect(mocks.searchVerifiedAnswers).toHaveBeenCalledWith("refund", {
      collection_id: "col-1",
      limit: 3,
    });
    await user.click(screen.getByRole("button", { name: "Expand" }));
    expect(screen.getByText("How do I get a refund?")).toBeInTheDocument();
    expect(screen.queryByText(/source/)).toBeNull();
  });

  it("shows a plural source count when expanded", async () => {
    mocks.searchVerifiedAnswers.mockResolvedValue({
      items: [
        card({
          citations: [{ citation_id: "c1" }, { citation_id: "c2" }] as never,
        }),
      ],
      total: 1,
    });
    const user = userEvent.setup();
    wrap(<SuggestedKnowledgeCard query="refund" />);
    await user.click(await screen.findByRole("button", { name: "Expand" }));
    expect(screen.getByText("2 sources")).toBeInTheDocument();
  });

  it("shows a singular source count when expanded", async () => {
    mocks.searchVerifiedAnswers.mockResolvedValue({
      items: [card({ citations: [{ citation_id: "c1" } as never] })],
      total: 1,
    });
    const user = userEvent.setup();
    wrap(<SuggestedKnowledgeCard query="refund" />);
    await user.click(await screen.findByRole("button", { name: "Expand" }));
    expect(screen.getByText("1 source")).toBeInTheDocument();
    expect(mocks.searchVerifiedAnswers).toHaveBeenCalledWith("refund", {
      collection_id: undefined,
      limit: 3,
    });
  });
});
