import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SharedSessionPage } from "@/components/chat/SharedSessionPage";
import type {
  ChatCitationResponse,
  ChatSessionMessageResponse,
} from "@/lib/api/chat";
import { normalizeApiError } from "@/lib/api/errors";
import { getSharedSession, type SharedSessionResponse } from "@/lib/api/shares";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/shares", () => ({
  getSharedSession: vi.fn(),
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

const mockedGetSharedSession = vi.mocked(getSharedSession);

function citation(
  overrides: Partial<ChatCitationResponse> = {},
): ChatCitationResponse {
  return {
    document_id: "doc-1",
    chunk_id: "chunk-1",
    doc_stale_warning: false,
    doc_expired_warning: false,
    doc_is_excluded_status: false,
    doc_unreviewed_warning: false,
    doc_deprecated_warning: false,
    doc_draft_warning: false,
    is_table_chunk: false,
    doc_ocr_low_confidence_warning: false,
    table_low_confidence_warning: false,
    doc_extraction_warning: false,
    doc_processing_warning: false,
    ...overrides,
  };
}

function messages(
  citations: ChatCitationResponse[],
): ChatSessionMessageResponse[] {
  return [
    {
      message_id: "q-1",
      role: "user",
      content: "What is the policy?",
      created_at: "2026-06-23T10:00:00Z",
    },
    {
      message_id: "a-1",
      role: "assistant",
      content: "Twenty days.",
      citations,
      created_at: "2026-06-23T10:00:01Z",
    },
  ];
}

function session(
  overrides: Partial<SharedSessionResponse> = {},
): SharedSessionResponse {
  return {
    session_id: "session-1",
    title: "Leave",
    shared_at: "2026-06-23T10:00:00Z",
    messages: [],
    total_messages: 0,
    ...overrides,
  };
}

function renderPage() {
  return renderWithProviders(<SharedSessionPage token="tok" />);
}

beforeEach(() => {
  mockedGetSharedSession.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("SharedSessionPage states", () => {
  it("shows the loading state", () => {
    mockedGetSharedSession.mockImplementation(
      () => new Promise<SharedSessionResponse>(() => {}),
    );
    renderPage();

    expect(screen.getByText("Loading shared session...")).toBeInTheDocument();
  });

  it("explains the organization restriction when forbidden", async () => {
    mockedGetSharedSession.mockRejectedValue(
      normalizeApiError({ status: 403, payload: {} }),
    );
    renderPage();

    expect(await screen.findByText("Access denied")).toBeInTheDocument();
    expect(
      screen.getByText(/member of the organization that created it/),
    ).toBeInTheDocument();
  });

  it("shows not found for other failures", async () => {
    mockedGetSharedSession.mockRejectedValue(
      normalizeApiError({ status: 404, payload: {} }),
    );
    renderPage();

    expect(await screen.findByText("Share link not found")).toBeInTheDocument();
  });

  it("renders nothing when the server returns no body", async () => {
    mockedGetSharedSession.mockResolvedValue(
      null as unknown as SharedSessionResponse,
    );
    const { container } = renderPage();

    await vi.waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it("uses a fallback title, raw dates and an empty message state", async () => {
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    mockedGetSharedSession.mockResolvedValue(
      session({ title: "   ", shared_at: "raw-date", total_messages: 1 }),
    );
    renderPage();

    expect(
      await screen.findByRole("heading", { name: "Shared session" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Shared raw-date • 1 message")).toBeInTheDocument();
    expect(
      screen.getByText("No messages in this shared session."),
    ).toBeInTheDocument();
  });
});

describe("SharedSessionPage content", () => {
  it("labels citation types, providers and trust states", async () => {
    mockedGetSharedSession.mockResolvedValue(
      session({
        messages: messages([
          citation({ chunk_id: "a" }),
          citation({
            chunk_id: "b",
            filename: "notes.docx",
            source_trust_status: "stale",
            source_key: "KEY-1",
            source_section: "Leave / Annual",
          }),
          citation({
            chunk_id: "c",
            filename: "data.xlsx",
            source_trust_status: "revoked",
          }),
          citation({
            chunk_id: "d",
            filename: "scan.png",
            source_trust_status: "deleted",
          }),
          citation({
            chunk_id: "e",
            filename: "guide.pdf",
            source_trust_status: "trusted",
          }),
          citation({ chunk_id: "f", source_provider: "jira" }),
        ]),
        total_messages: 2,
      }),
    );
    renderPage();

    expect(await screen.findByText("FILE")).toHaveClass("text-app-ink");
    expect(screen.getByText("DOCX")).toHaveClass("text-app-success");
    expect(screen.getByText("XLSX")).toHaveClass("text-app-warning");
    expect(screen.getByText("PNG")).toHaveClass("text-app-ink");
    expect(screen.getByText("PDF")).toHaveClass("text-app-accent");
    expect(screen.getByText("JIRA")).toBeInTheDocument();
    expect(screen.getByText("May be out of date")).toBeInTheDocument();
    expect(screen.getByText("Revoked")).toBeInTheDocument();
    expect(screen.getByText("Deleted")).toBeInTheDocument();
    expect(screen.queryByText("Trusted")).not.toBeInTheDocument();
    expect(screen.getByText("trusted")).toBeInTheDocument();
    expect(screen.getByTitle("KEY-1")).toBeInTheDocument();
    expect(screen.getByTitle("Leave / Annual")).toBeInTheDocument();
    expect(
      screen.queryByText(/Some citations in this shared session/),
    ).not.toBeInTheDocument();
  });

  it.each([
    ["doc_stale_warning"],
    ["doc_expired_warning"],
    ["doc_is_excluded_status"],
  ] as const)("warns when a citation has %s", async (flag) => {
    mockedGetSharedSession.mockResolvedValue(
      session({ messages: messages([citation({ [flag]: true })]) }),
    );
    renderPage();

    expect(
      await screen.findByText(/Some citations in this shared session/),
    ).toBeInTheDocument();
  });

  it("opens a citation card among all citations and closes it", async () => {
    mockedGetSharedSession.mockResolvedValue(
      session({
        messages: messages([
          citation({ chunk_id: "first", source_title: "Alpha" }),
          citation({ chunk_id: "second", source_title: "Beta" }),
          citation({
            document_id: "doc-2",
            chunk_id: "other",
            source_title: "Gamma",
          }),
        ]),
      }),
    );
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: /Beta/ }));
    expect(screen.getByText("first,second,other@1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "close preview" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("copies and downloads the transcript as Markdown", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    const createObjectURL = vi.fn(() => "blob:md");
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const names: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      names.push(this.download);
    });
    mockedGetSharedSession.mockResolvedValue(
      session({ title: "Leave: 2026?", messages: messages([]) }),
    );
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: /Copy all/ }));
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    expect(writeText.mock.calls[0][0]).toContain("# Leave: 2026?");
    expect(writeText.mock.calls[0][0]).toContain("**Q:** What is the policy?");

    fireEvent.click(screen.getByRole("button", { name: /Download \.md/ }));
    expect(names).toEqual(["Leave_ 2026_.md"]);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:md");
  });
});
