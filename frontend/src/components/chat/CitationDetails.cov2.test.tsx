import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  copy: vi.fn(async () => undefined),
  download: vi.fn(),
}));

vi.mock("@/lib/export-utils", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/export-utils")>()),
  copyToClipboard: h.copy,
}));
vi.mock("@/lib/api/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/documents")>()),
  downloadDocumentFile: h.download,
}));
vi.mock("@/components/citations/CitedPassage", () => ({
  CitedPassage: (props: Record<string, unknown>) => (
    <p data-testid="passage">{JSON.stringify(props)}</p>
  ),
}));
vi.mock("@/components/chat/KnowledgeHub", () => ({
  KnowledgeHub: () => <p>All details</p>,
}));

import { EvidenceAside } from "@/components/chat/EvidenceAside";
import { useCitationPanel } from "@/components/chat/hooks/useCitationPanel";
import type { ChatCitationResponse } from "@/lib/api/chat";

function cit(over: Record<string, unknown> = {}): ChatCitationResponse {
  return {
    document_id: "d1",
    chunk_id: "chunk-1",
    filename: "Policy.pdf",
    text_snippet: "Employees get 30 days.",
    ...over,
  } as unknown as ChatCitationResponse;
}

function Harness({
  citations,
  debug,
}: {
  citations: ChatCitationResponse[];
  debug: boolean;
}) {
  const panel = useCitationPanel({ activeSessionId: "s1" });
  const [openerGone, setOpenerGone] = useState(false);
  return (
    <>
      {openerGone ? null : (
        <button
          type="button"
          onClick={() =>
            panel.setPreviewCitationSet({ citations, initialIndex: 0 })
          }
        >
          open
        </button>
      )}
      <button type="button" onClick={() => setOpenerGone(true)}>
        drop opener
      </button>
      <EvidenceAside
        panel={panel}
        agentRun={{} as never}
        selectedCitationTurn={null}
        canDecideApprovals={false}
        showDebugDetails={debug}
      />
    </>
  );
}

async function open(citations: ChatCitationResponse[], debug = false) {
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Harness citations={citations} debug={debug} />
    </QueryClientProvider>,
  );
  expect(screen.queryByRole("complementary")).toBeNull();
  await user.click(screen.getByRole("button", { name: "open" }));
  return user;
}

beforeEach(() => {
  h.copy.mockClear();
  h.download.mockReset();
});
afterEach(() => vi.useRealTimers());

describe("opened source: the way in and back", () => {
  it("moves the focus to the file name and back to where it was opened", async () => {
    const user = await open([cit()]);
    const title = screen.getByRole("heading", { name: "Policy.pdf" });
    expect(title).toHaveFocus();
    expect(screen.queryByRole("button", { name: "Next source" })).toBeNull();

    await user.keyboard("{Enter}");
    expect(screen.getByRole("complementary")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("complementary")).toBeNull();
    expect(screen.getByRole("button", { name: "open" })).toHaveFocus();
  });

  it("closes when the element it was opened from is gone", async () => {
    const user = await open([cit()]);
    await user.click(screen.getByRole("button", { name: "drop opener" }));
    await user.click(
      screen.getByRole("button", { name: "Back to the answer" }),
    );
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it("steps through the sources and stops at both ends", async () => {
    const user = await open([
      cit(),
      cit({ document_id: "d2", filename: "Rules.pdf" }),
    ]);
    const next = screen.getByRole("button", { name: "Next source" });
    const previous = screen.getByRole("button", { name: "Previous source" });
    expect(screen.getByText("Source 1 of 2")).toBeInTheDocument();
    expect(previous).toHaveAttribute("aria-disabled", "true");
    await user.click(previous);
    expect(screen.getByText("Source 1 of 2")).toBeInTheDocument();
    await user.click(next);
    expect(screen.getByText("Source 2 of 2")).toBeInTheDocument();
    expect(next).toHaveFocus();
    await user.click(next);
    expect(
      screen.getByRole("heading", { name: "Rules.pdf" }),
    ).toBeInTheDocument();
    await user.click(previous);
    expect(
      screen.getByRole("heading", { name: "Policy.pdf" }),
    ).toBeInTheDocument();
  });

  it("offers the technical details only to those who maintain Rudix", async () => {
    const user = await open([cit()], true);
    await user.click(screen.getByRole("button", { name: "Technical details" }));
    expect(
      screen.getByRole("heading", { name: "Sources and details" }),
    ).toHaveFocus();
    expect(await screen.findByText("All details")).toBeInTheDocument();
  });
});

describe("opened source: what it shows", () => {
  it("shows the passage with its place, provider and state", async () => {
    await open([
      cit({
        page_number: 3,
        start_offset: 4,
        end_offset: 9,
        source_provider_label: "Confluence",
        doc_expired_warning: true,
        source_last_synced_at: "2026-05-01T00:00:00Z",
      }),
    ]);
    expect(JSON.parse(screen.getByTestId("passage").textContent!)).toEqual({
      documentId: "d1",
      chunkId: "chunk-1",
      start: 4,
      end: 9,
      snippet: "Employees get 30 days.",
      page: 3,
    });
    expect(screen.getByText("Confluence")).toBeInTheDocument();
    expect(screen.getByText("No longer valid")).toHaveClass("text-app-danger");
    expect(screen.getByText(/synced/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Technical/ })).toBeNull();
  });

  it("shows the stored quote and its place when there is no passage", async () => {
    await open([
      cit({
        chunk_id: "",
        source_section: "Leave > Annual",
        doc_review_status: "stale",
      }),
    ]);
    expect(screen.queryByTestId("passage")).toBeNull();
    expect(screen.getByText("Employees get 30 days.")).toBeInTheDocument();
    expect(screen.getByText("Leave > Annual")).toBeInTheDocument();
    expect(screen.getByText("May be out of date")).toHaveClass(
      "text-app-warning",
    );
  });

  it("copes with a source that has no name, quote or place", async () => {
    await open([cit({ chunk_id: "", filename: null, text_snippet: null })]);
    expect(
      screen.getByRole("heading", { name: "Unknown document" }),
    ).toBeInTheDocument();
  });

  it("leads to the other sentences of the same file", async () => {
    const user = await open([
      cit(),
      cit({
        chunk_id: "c2",
        page_number: 7,
        text_snippet: "Another sentence.",
      }),
      cit({ chunk_id: "c3", text_snippet: null }),
    ]);
    expect(
      screen.getByRole("heading", { name: "More from this file" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Source 3" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: /Source 2 · Page 7/ }));
    expect(screen.getByText("Source 2 of 3")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "open" })).toHaveFocus();
  });
});

describe("opened source: actions", () => {
  it("opens the file in Rudix with the way back to this chat", async () => {
    await open([cit()]);
    expect(screen.getByRole("link", { name: "Open the file" })).toHaveAttribute(
      "href",
      "/documents/d1?chunk_id=chunk-1&back=%2Fchat%3Fsession_id%3Ds1",
    );
  });

  it("opens a connected source where it lives", async () => {
    await open([
      cit({
        source_url: "https://example.test/page",
        source_provider_label: "Confluence",
      }),
    ]);
    expect(
      screen.getByRole("link", { name: "Open in Confluence" }),
    ).toHaveAttribute("target", "_blank");
  });

  it("copies the quote with its source and says so for a moment", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await open([cit({ page_number: 2 })]);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await user.click(screen.getByRole("button", { name: "Copy quote" }));
    expect(h.copy).toHaveBeenCalledWith(
      '"Employees get 30 days."\nPolicy.pdf, Page 2',
    );
    expect(await screen.findByText("Copied")).toBeInTheDocument();
    vi.advanceTimersByTime(1800);
    expect(await screen.findByText("Copy quote")).toBeInTheDocument();
  });

  it("downloads the file and says when that fails", async () => {
    let fail: (error: Error) => void = () => undefined;
    h.download.mockReturnValue(
      new Promise((_, reject) => {
        fail = reject;
      }),
    );
    const user = await open([cit()]);
    await user.click(screen.getByRole("button", { name: "Download" }));
    expect(
      await screen.findByRole("button", { name: "Downloading" }),
    ).toBeDisabled();
    fail(new Error("no network"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
  });
});
