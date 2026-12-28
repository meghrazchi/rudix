import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SharedAnswerPage } from "@/components/chat/SharedAnswerPage";
import {
  getSharedAnswer,
  type SharedAnswerCitationResponse,
  type SharedAnswerResponse,
} from "@/lib/api/answer-shares";
import { normalizeApiError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/answer-shares", () => ({
  getSharedAnswer: vi.fn(),
}));

vi.mock("@/components/chat/DocumentPreviewModal", () => ({
  CitationPreviewDrawer: ({
    citations,
    initialIndex,
    onClose,
  }: {
    citations: Array<{ chunk_id: string }>;
    initialIndex: number;
    onClose: () => void;
  }) => (
    <div role="dialog" aria-label="preview stub">
      <p>
        {citations.map((item) => item.chunk_id).join(",")}@{initialIndex}
      </p>
      <button type="button" onClick={onClose}>
        close preview
      </button>
    </div>
  ),
}));

const mockedGetSharedAnswer = vi.mocked(getSharedAnswer);

function citation(
  overrides: Partial<SharedAnswerCitationResponse> = {},
): SharedAnswerCitationResponse {
  return {
    document_id: "doc-1",
    chunk_id: "chunk-1",
    filename: null,
    page_number: null,
    text_snippet: null,
    start_offset: null,
    end_offset: null,
    source_provider_label: null,
    source_title: null,
    source_section: null,
    source_key: null,
    source_trust_status: null,
    source_freshness_warning: false,
    source_freshness_warning_reason: null,
    ...overrides,
  };
}

function answer(
  overrides: Partial<SharedAnswerResponse> = {},
): SharedAnswerResponse {
  return {
    question: "What is the policy?",
    answer: "Twenty days.",
    citations: [],
    confidence_score: null,
    confidence_category: null,
    shared_at: "2026-06-23T10:00:00Z",
    expires_at: null,
    access_mode: "org_only",
    ...overrides,
  };
}

function apiError(status: number, message?: string) {
  return normalizeApiError({
    status,
    payload: message ? { error: { message } } : {},
  });
}

const PASSWORD_MESSAGE =
  "A valid password is required to access this share link.";

const FIXED_REASON =
  "Citation comes from a stale, draft, unreviewed, expired, or archived source.";

function renderPage() {
  return renderWithProviders(<SharedAnswerPage token="tok" />);
}

beforeEach(() => {
  mockedGetSharedAnswer.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("SharedAnswerPage states", () => {
  it("shows the loading state while the answer is fetched", () => {
    mockedGetSharedAnswer.mockImplementation(
      () => new Promise<SharedAnswerResponse>(() => {}),
    );
    renderPage();

    expect(screen.getByText("Loading shared answer...")).toBeInTheDocument();
  });

  it("shows access denied for a forbidden link", async () => {
    mockedGetSharedAnswer.mockRejectedValue(apiError(403));
    renderPage();

    expect(await screen.findByText("Access denied")).toBeInTheDocument();
    expect(
      screen.getByText("This share link is not accessible with your account."),
    ).toBeInTheDocument();
  });

  it("shows not found for other API failures", async () => {
    mockedGetSharedAnswer.mockRejectedValue(apiError(404));
    renderPage();

    expect(await screen.findByText("Share link not found")).toBeInTheDocument();
    expect(
      screen.getByText(/The requested resource was not found\./),
    ).toBeInTheDocument();
  });

  it("renders nothing when the server returns no body", async () => {
    mockedGetSharedAnswer.mockResolvedValue(
      null as unknown as SharedAnswerResponse,
    );
    const { container } = renderPage();

    await vi.waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it("unlocks a password gate and refetches with the password", async () => {
    mockedGetSharedAnswer
      .mockRejectedValueOnce(apiError(403, PASSWORD_MESSAGE))
      .mockRejectedValueOnce(apiError(403, PASSWORD_MESSAGE))
      .mockRejectedValueOnce(apiError(403))
      .mockResolvedValue(answer());
    renderPage();

    expect(
      await screen.findByText("Password required", { selector: "h1" }),
    ).toBeInTheDocument();
    const unlock = screen.getByRole("button", { name: "Unlock" });
    expect(unlock).toBeDisabled();
    fireEvent.submit(unlock.closest("form") as HTMLFormElement);
    expect(mockedGetSharedAnswer).toHaveBeenCalledTimes(1);

    const input = screen.getByLabelText("Enter password");
    fireEvent.change(input, { target: { value: "wrong" } });
    fireEvent.click(unlock);
    expect(
      await screen.findByText("That password is not correct. Try again."),
    ).toBeInTheDocument();

    // Any other refusal keeps its own message.
    fireEvent.click(await screen.findByRole("button", { name: "Unlock" }));
    expect(
      await screen.findByText(/You do not have permission for this action\./),
    ).toBeInTheDocument();

    fireEvent.change(input, { target: { value: "letmein" } });
    fireEvent.click(screen.getByRole("button", { name: "Unlock" }));

    expect(await screen.findByText("Twenty days.")).toBeInTheDocument();
    expect(mockedGetSharedAnswer).toHaveBeenLastCalledWith("tok", "letmein");
  });

  it("offers the password gate for a password-protected link", async () => {
    mockedGetSharedAnswer.mockRejectedValue(apiError(403, PASSWORD_MESSAGE));
    renderPage();

    expect(await screen.findByLabelText("Enter password")).toBeInTheDocument();
  });

  it("keeps access denied for a viewer outside the allowed users", async () => {
    mockedGetSharedAnswer.mockRejectedValue(
      apiError(
        403,
        "You are not in the allowed-users list for this share link.",
      ),
    );
    renderPage();

    expect(await screen.findByText("Access denied")).toBeInTheDocument();
    expect(screen.queryByLabelText("Enter password")).not.toBeInTheDocument();
  });
});

describe("SharedAnswerPage content", () => {
  it("shows the expiry, the raw date fallback and a translated confidence", async () => {
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    mockedGetSharedAnswer.mockResolvedValue(
      answer({
        question: "",
        shared_at: "raw-shared",
        expires_at: "raw-expiry",
        confidence_category: "medium",
      }),
    );
    renderPage();

    expect(
      await screen.findByText("Shared raw-shared · Expires raw-expiry"),
    ).toBeInTheDocument();
    expect(screen.getByText("medium confidence")).toBeInTheDocument();
    expect(screen.queryByText("Question")).not.toBeInTheDocument();
  });

  it("keeps an unrecognised confidence category as sent", async () => {
    mockedGetSharedAnswer.mockResolvedValue(
      answer({ confidence_category: "unrated" }),
    );
    renderPage();

    expect(await screen.findByText("unrated confidence")).toBeInTheDocument();
  });

  it("labels citation file types and freshness reasons", async () => {
    mockedGetSharedAnswer.mockResolvedValue(
      answer({
        citations: [
          citation({ chunk_id: "a" }),
          citation({
            chunk_id: "b",
            filename: "notes.md",
            source_trust_status: "expired",
            source_freshness_warning: true,
            source_freshness_warning_reason: FIXED_REASON,
          }),
          citation({
            chunk_id: "c",
            filename: "data.csv",
            source_trust_status: "archived",
            source_freshness_warning: true,
            source_freshness_warning_reason: FIXED_REASON,
          }),
          citation({
            chunk_id: "d",
            filename: "scan.png",
            source_freshness_warning: true,
            source_freshness_warning_reason: null,
          }),
          citation({ chunk_id: "e", filename: "guide.pdf", page_number: 0 }),
        ],
      }),
    );
    renderPage();

    expect(await screen.findByText("FILE")).toHaveClass("text-app-ink");
    expect(screen.getByText("MD")).toHaveClass("text-app-success");
    expect(screen.getByText("CSV")).toHaveClass("text-app-warning");
    expect(screen.getByText("PNG")).toHaveClass("text-app-ink");
    expect(screen.getByText("PDF")).toHaveClass("text-app-accent");
    expect(screen.getByText("Document")).toBeInTheDocument();
    expect(screen.getByText("No longer valid")).toBeInTheDocument();
    expect(screen.getByText("Archived")).toBeInTheDocument();
    expect(screen.getByText("May be out of date")).toBeInTheDocument();
    expect(screen.getByText("Page 0")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Some citations come from stale, expired, or archived sources.",
      ),
    ).toBeInTheDocument();
  });

  it("opens the citations at the chosen position and closes again", async () => {
    mockedGetSharedAnswer.mockResolvedValue(
      answer({
        answer: "Leave is twenty days [1].",
        citations: [
          citation({ chunk_id: "first", source_title: "Alpha" }),
          citation({ chunk_id: "second", source_title: "Beta" }),
          citation({
            document_id: "doc-2",
            chunk_id: "other",
            source_title: "Gamma",
          }),
        ],
      }),
    );
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: /Beta/ }));
    expect(screen.getByText("first,second,other@1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "close preview" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    fireEvent.click(
      await screen.findByRole("button", { name: "Source 1: Alpha" }),
    );
    expect(screen.getByText("first,second,other@0")).toBeInTheDocument();
  });

  it("disables citations that cannot be opened", async () => {
    mockedGetSharedAnswer.mockResolvedValue(
      answer({
        answer: "Leave [1] and pay [2].",
        citations: [
          citation({ chunk_id: "", filename: "loose.txt" }),
          citation({ document_id: "", chunk_id: "x" }),
        ],
      }),
    );
    renderPage();

    expect(
      await screen.findByRole("button", { name: "Source 1: loose.txt" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Source 2: Document" }),
    ).toBeDisabled();
    expect(screen.getByText("TXT").closest("button")).toBeDisabled();
  });

  it.each([
    ["stale", "May be out of date"],
    ["deprecated", "Replaced"],
    ["superseded", "Replaced"],
    ["draft", "Draft"],
    ["needs_review", "Not checked yet"],
    ["unreviewed", "Not checked yet"],
  ])("labels a %s source as %s", async (status, label) => {
    mockedGetSharedAnswer.mockResolvedValue(
      answer({
        citations: [
          citation({
            source_trust_status: status,
            source_freshness_warning: true,
            source_freshness_warning_reason: FIXED_REASON,
          }),
        ],
      }),
    );
    renderPage();

    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(screen.queryByText("No longer valid")).not.toBeInTheDocument();
  });

  it("shows the numbers of the sentence sources in the answer", async () => {
    mockedGetSharedAnswer.mockResolvedValue(
      answer({
        answer: "Twenty days. More later.",
        citations: [citation(), citation({ chunk_id: "chunk-2" })],
        sentence_sources: [{ start: 0, end: 12, citation_numbers: [2] }],
      }),
    );
    renderPage();
    const sentence = await screen.findByText(/Twenty days\./);
    await vi.waitFor(() =>
      expect(sentence.closest("p, div")!.textContent).toMatch(
        /Twenty days\.\u00A02 More later\./,
      ),
    );
  });
});
