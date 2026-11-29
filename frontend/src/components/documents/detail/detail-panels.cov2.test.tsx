import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { CitationEvidenceCallout } from "@/components/documents/detail/CitationEvidenceCallout";
import { DocumentErrorsTab } from "@/components/documents/detail/DocumentErrorsTab";
import { DocumentLanguagePanel } from "@/components/documents/detail/DocumentLanguagePanel";
import { DocumentLifecycleTimeline } from "@/components/documents/detail/DocumentLifecycleTimeline";
import { DocumentOcrPanels } from "@/components/documents/detail/DocumentOcrPanels";
import { MetricCard } from "@/components/documents/detail/MetricCard";
import { OriginalPreviewCard } from "@/components/documents/detail/OriginalPreviewCard";
import {
  makeCtl,
  makeDetail,
  makeMutation,
  makeTd,
} from "@/components/documents/detail/tests/fake-ctl";

vi.mock("@/components/help/ContextualHelpLink", () => ({
  ContextualHelpLink: ({ topic }: { topic: string }) => (
    <span data-testid={`help-${topic}`} />
  ),
}));

describe("CitationEvidenceCallout", () => {
  it("renders nothing without a highlighted chunk", () => {
    const { container } = render(
      <CitationEvidenceCallout ctl={makeCtl()} detail={makeDetail()} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the snippet and opens a one-citation preview", () => {
    const setPreviewCitationSet = vi.fn();
    const ctl = makeCtl({
      highlightedChunkId: "chunk-0123456789abcdefXYZ",
      highlightedSnippet: "quoted text",
      highlightedChunk: { page_number: 7 },
      setPreviewCitationSet,
    });
    render(<CitationEvidenceCallout ctl={ctl} detail={makeDetail()} />);
    expect(screen.getByText("quoted text")).toBeInTheDocument();
    expect(
      screen.getByText('chunkIdShort{"id":"chunk-0123456789"}'),
    ).toHaveAttribute(
      "title",
      'chunkIdTitle{"id":"chunk-0123456789abcdefXYZ"}',
    );
    fireEvent.click(screen.getByRole("button", { name: /previewCitation/ }));
    expect(setPreviewCitationSet).toHaveBeenCalledWith({
      citations: [
        {
          document_id: "doc-1",
          chunk_id: "chunk-0123456789abcdefXYZ",
          filename: "report.pdf",
          page_number: 7,
          text_snippet: "quoted text",
          score: null,
          similarity_score: null,
          rerank_score: null,
        },
      ],
      initialIndex: 0,
    });
  });

  it("falls back to null page and snippet and switches to the chunks tab", () => {
    const setPreviewCitationSet = vi.fn();
    const setActiveTab = vi.fn();
    const ctl = makeCtl({
      highlightedChunkId: "c1",
      setPreviewCitationSet,
      setActiveTab,
    });
    render(<CitationEvidenceCallout ctl={ctl} detail={makeDetail()} />);
    fireEvent.click(screen.getByRole("button", { name: /previewCitation/ }));
    expect(setPreviewCitationSet.mock.calls[0][0].citations[0]).toMatchObject({
      page_number: null,
      text_snippet: null,
    });
    fireEvent.click(screen.getByRole("button", { name: "viewInChunks" }));
    expect(setActiveTab).toHaveBeenCalledWith("chunks");
  });

  it("hides the view-in-chunks link on the chunks tab and ignores a missing detail", () => {
    const setPreviewCitationSet = vi.fn();
    const ctl = makeCtl({
      highlightedChunkId: "c1",
      activeTab: "chunks",
      setPreviewCitationSet,
    });
    render(
      <CitationEvidenceCallout
        ctl={ctl}
        detail={undefined as unknown as ReturnType<typeof makeDetail>}
      />,
    );
    expect(screen.queryByRole("button", { name: "viewInChunks" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /previewCitation/ }));
    expect(setPreviewCitationSet).not.toHaveBeenCalled();
  });
});

describe("DocumentErrorsTab", () => {
  it("shows counts, empty log and recommendations", () => {
    const ctl = makeCtl({
      errorSummary: { critical: 2, warnings: 3 },
      recommendations: ["do this", "do that"],
    });
    render(<DocumentErrorsTab ctl={ctl} />);
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("noErrors")).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByText("do this")).toBeInTheDocument();
    expect(screen.getByText("do that")).toBeInTheDocument();
  });

  it("renders error rows with severity, code and timestamp", () => {
    const ctl = makeCtl({
      errorRows: [
        {
          key: "a",
          type: "chunk",
          severity: "critical",
          message: "boom",
          timestamp: null,
          code: "E_CHUNK",
        },
        {
          key: "b",
          type: "ocr",
          severity: "warning",
          message: "slow",
          timestamp: null,
          code: null,
        },
      ],
    });
    render(<DocumentErrorsTab ctl={ctl} />);
    const rows = within(screen.getByRole("table")).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent("chunkcriticalboom(E_CHUNK)-");
    expect(within(rows[1]).getByText("critical")).toHaveClass("bg-rose-100");
    expect(rows[2]).toHaveTextContent("ocrwarningslow-");
    expect(rows[2]).not.toHaveTextContent("(");
    expect(within(rows[2]).getByText("warning")).toHaveClass("bg-amber-100");
  });
});

describe("MetricCard", () => {
  it("renders a plain card with a title for string values", () => {
    render(<MetricCard label="Pages" value="12" />);
    const value = screen.getByText("12");
    expect(value).toHaveAttribute("title", "12");
    expect(value).not.toHaveClass("break-all");
  });

  it("omits the title for numbers and supports wrap and mono", () => {
    render(<MetricCard label="Size" value={42} wrap mono />);
    const value = screen.getByText("42");
    expect(value).not.toHaveAttribute("title");
    expect(value).toHaveClass("break-all");
    expect(value.style.fontFamily).toContain("JetBrains Mono");
  });

  it("renders a custom value element when not plain", () => {
    render(
      <MetricCard label="State" value="ok" plain={false} valueClass="pill" />,
    );
    expect(screen.getByText("ok")).toHaveClass("pill");
    expect(screen.getByText("ok").tagName).toBe("SPAN");
  });

  it("falls back to the plain card when not plain but no class is given", () => {
    render(<MetricCard label="State" value="ok" plain={false} />);
    expect(screen.getByText("ok").tagName).toBe("P");
  });
});

describe("DocumentLifecycleTimeline", () => {
  it("renders steps with timestamp, description and the first log only", () => {
    render(
      <DocumentLifecycleTimeline
        td={makeTd() as never}
        lifecycle={
          [
            {
              key: "extract",
              label: "Extracted",
              description: "desc",
              state: "completed",
              timestamp: "2026-01-01T00:00:00Z",
              logs: ["first", "second"],
            },
            {
              key: "chunk",
              label: "Chunked",
              description: "",
              state: "failed",
              timestamp: null,
              logs: [],
            },
          ] as never
        }
      />,
    );
    expect(screen.getByText("lifecycleTitle")).toBeInTheDocument();
    expect(screen.getByText("first")).toBeInTheDocument();
    expect(screen.queryByText("second")).toBeNull();
    const items = screen.getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("✓");
    expect(items[1]).toHaveTextContent("!");
    expect(within(items[1]).getByText("-")).toBeInTheDocument();
  });
});

describe("OriginalPreviewCard", () => {
  it("triggers a download and clears the action feedback", () => {
    const downloadMutation = makeMutation();
    const setActionFeedback = vi.fn();
    const setActionRequestId = vi.fn();
    const ctl = makeCtl({
      downloadMutation,
      setActionFeedback,
      setActionRequestId,
    });
    render(<OriginalPreviewCard ctl={ctl} detail={makeDetail()} />);
    expect(screen.getByText('viewOriginal{"type":"PDF"}')).toBeInTheDocument();
    expect(
      screen.getByText(/\/api\/v1\/documents\/doc-1\s*\/download/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /download/ }));
    expect(setActionFeedback).toHaveBeenCalledWith(null);
    expect(setActionRequestId).toHaveBeenCalledWith(null);
    expect(downloadMutation.mutate).toHaveBeenCalledTimes(1);
  });

  it("disables the button while downloading or when not allowed", () => {
    const { rerender } = render(
      <OriginalPreviewCard
        ctl={makeCtl({
          downloadMutation: { isPending: true, mutate: vi.fn() },
        })}
        detail={makeDetail()}
      />,
    );
    expect(screen.getByRole("button", { name: /downloading/ })).toBeDisabled();
    rerender(
      <OriginalPreviewCard
        ctl={makeCtl({ canDownloadOriginal: false })}
        detail={makeDetail()}
      />,
    );
    expect(screen.getByRole("button", { name: /download/ })).toBeDisabled();
  });
});

describe("DocumentLanguagePanel", () => {
  it("shows a dash when no language is detected and hides optional rows", () => {
    render(
      <DocumentLanguagePanel
        ctl={makeCtl({ capabilities: { canOverrideLanguage: false } })}
        detail={makeDetail()}
      />,
    );
    expect(screen.getByText("-")).toBeInTheDocument();
    expect(screen.queryByText("confidence")).toBeNull();
    expect(screen.queryByText("source")).toBeNull();
    expect(screen.queryByText("overrideLanguage")).toBeNull();
    expect(screen.getByTestId("help-multilingual")).toBeInTheDocument();
  });

  it("shows label, confidence and source for known languages", () => {
    render(
      <DocumentLanguagePanel
        ctl={makeCtl()}
        detail={makeDetail({
          language: "de",
          language_confidence: 0.876,
          language_source: "auto_detected",
        })}
      />,
    );
    expect(screen.getByText("German")).toBeInTheDocument();
    expect(screen.getByText("88%")).toBeInTheDocument();
    expect(screen.getByText("auto detected")).toBeInTheDocument();
  });

  it("uppercases unknown languages and shows zero confidence", () => {
    render(
      <DocumentLanguagePanel
        ctl={makeCtl()}
        detail={makeDetail({ language: "xx", language_confidence: 0 })}
      />,
    );
    expect(screen.getByText("XX")).toBeInTheDocument();
    expect(screen.getByText("0%")).toBeInTheDocument();
  });

  it("opens the override editor seeded with the detected language", () => {
    const setLangOverrideValue = vi.fn();
    const setLangOverrideOpen = vi.fn();
    render(
      <DocumentLanguagePanel
        ctl={makeCtl({ setLangOverrideValue, setLangOverrideOpen })}
        detail={makeDetail({ language: "fr" })}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "overrideLanguage" }));
    expect(setLangOverrideValue).toHaveBeenCalledWith("fr");
    expect(setLangOverrideOpen).toHaveBeenCalledWith(true);
  });

  it("seeds an empty value when no language was detected", () => {
    const setLangOverrideValue = vi.fn();
    render(
      <DocumentLanguagePanel
        ctl={makeCtl({ setLangOverrideValue })}
        detail={makeDetail()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "overrideLanguage" }));
    expect(setLangOverrideValue).toHaveBeenCalledWith("");
  });

  it("saves, clears and cancels from the editor", () => {
    const langOverrideMutation = makeMutation();
    const setLangOverrideValue = vi.fn();
    const setLangOverrideOpen = vi.fn();
    render(
      <DocumentLanguagePanel
        ctl={makeCtl({
          langOverrideOpen: true,
          langOverrideValue: "es",
          langOverrideMutation,
          setLangOverrideValue,
          setLangOverrideOpen,
        })}
        detail={makeDetail()}
      />,
    );
    fireEvent.change(screen.getByLabelText("selectOverrideLanguage"), {
      target: { value: "de" },
    });
    expect(setLangOverrideValue).toHaveBeenCalledWith("de");
    fireEvent.click(screen.getByRole("button", { name: "save" }));
    expect(langOverrideMutation.mutate).toHaveBeenCalledWith({
      language: "es",
    });
    fireEvent.click(screen.getByRole("button", { name: "cancel" }));
    expect(setLangOverrideOpen).toHaveBeenCalledWith(false);
  });

  it("sends null when the override is cleared and shows saving state", () => {
    const langOverrideMutation = makeMutation();
    const { rerender } = render(
      <DocumentLanguagePanel
        ctl={makeCtl({
          langOverrideOpen: true,
          langOverrideValue: "",
          langOverrideMutation,
        })}
        detail={makeDetail()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "save" }));
    expect(langOverrideMutation.mutate).toHaveBeenCalledWith({
      language: null,
    });
    rerender(
      <DocumentLanguagePanel
        ctl={makeCtl({
          langOverrideOpen: true,
          langOverrideMutation: { isPending: true, mutate: vi.fn() },
        })}
        detail={makeDetail()}
      />,
    );
    expect(screen.getByRole("button", { name: "saving" })).toBeDisabled();
  });
});

describe("DocumentOcrPanels", () => {
  const ocrMeta = {
    required: true,
    mode: "scanned",
    status: "completed",
    languages: ["en", "de"],
    pagesProcessed: 5,
    pagesCompleted: 4,
    pagesFailed: 1,
    nativeTextPages: 2,
    durationMs: 2500,
    warnings: ["blurry page"],
  };

  it("renders nothing for non-PDF documents without overrides", () => {
    const { container } = render(
      <DocumentOcrPanels
        ctl={makeCtl({ ocrMetadata: ocrMeta })}
        detail={makeDetail({ file_type: "txt" })}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("shows full OCR metadata with warnings and duration", () => {
    render(
      <DocumentOcrPanels
        ctl={makeCtl({
          ocrMetadata: ocrMeta,
          capabilities: { canOverrideLanguage: false },
        })}
        detail={makeDetail()}
      />,
    );
    expect(screen.getByText("ErrorYes")).toBeInTheDocument();
    expect(screen.getByText("scanned")).toBeInTheDocument();
    expect(screen.getByText("completed")).toHaveClass("text-emerald-700");
    expect(screen.getByText("en, de")).toBeInTheDocument();
    expect(screen.getByText("4 / 5")).toBeInTheDocument();
    expect(screen.getByText("2.5s")).toBeInTheDocument();
    expect(screen.getByText("blurry page")).toBeInTheDocument();
    expect(screen.queryByText("ocrQuality")).toBeNull();
  });

  it("styles failed and partial statuses and handles empty extras", () => {
    const { rerender } = render(
      <DocumentOcrPanels
        ctl={makeCtl({
          ocrMetadata: {
            ...ocrMeta,
            status: "failed",
            languages: [],
            durationMs: null,
            warnings: [],
          },
          capabilities: { canOverrideLanguage: false },
        })}
        detail={makeDetail()}
      />,
    );
    expect(screen.getByText("failed")).toHaveClass("text-rose-600");
    expect(screen.queryByText("ocrDuration")).toBeNull();
    expect(screen.queryByText("ocrWarnings")).toBeNull();
    rerender(
      <DocumentOcrPanels
        ctl={makeCtl({
          ocrMetadata: { ...ocrMeta, status: "partial" },
          capabilities: { canOverrideLanguage: false },
        })}
        detail={makeDetail()}
      />,
    );
    expect(screen.getByText("partial")).toHaveClass("text-amber-600");
  });

  it("shows the native text note when OCR is not required", () => {
    render(
      <DocumentOcrPanels
        ctl={makeCtl({
          ocrMetadata: { ...ocrMeta, required: false, mode: "text" },
          capabilities: { canOverrideLanguage: false },
        })}
        detail={makeDetail()}
      />,
    );
    expect(screen.getByText("nativeTextNote")).toBeInTheDocument();
    expect(screen.queryByText("ocrStatus")).toBeNull();
  });

  it("shows the quality snapshot with confidence tiers and warnings", () => {
    const base = {
      languages: ["en"],
      pages_failed: 0,
      pages_completed: 3,
      avg_confidence: 0.85,
    };
    const render1 = (snapshot: Record<string, unknown>, extra = {}) =>
      render(
        <DocumentOcrPanels
          ctl={makeCtl({ capabilities: { canOverrideLanguage: false } })}
          detail={makeDetail({
            ocr_quality_snapshot: snapshot,
            ocr_languages_override: "en+de",
            ...extra,
          })}
        />,
      );
    const first = render1(base);
    expect(screen.getByText("85%")).toHaveClass("text-emerald-700");
    expect(screen.getByText("en+de")).toBeInTheDocument();
    expect(screen.getByText("en")).toBeInTheDocument();
    expect(screen.queryByText("lowConfidence")).toBeNull();
    first.unmount();

    const second = render1({ ...base, avg_confidence: 0.5, pages_failed: 1 });
    expect(screen.getByText("50%")).toHaveClass("text-amber-600");
    expect(screen.getByText('pagesFailed{"count":1}')).toBeInTheDocument();
    second.unmount();

    const third = render1({
      ...base,
      avg_confidence: 0.1,
      pages_failed: 2,
      languages: [],
    });
    expect(screen.getByText("10%")).toHaveClass("text-rose-600");
    expect(
      screen.getByText('pagesFailedPlural{"count":2}'),
    ).toBeInTheDocument();
    expect(screen.getByText("lowConfidence")).toBeInTheDocument();
    third.unmount();

    render1({ ...base, avg_confidence: null });
    expect(screen.getAllByText("-").length).toBeGreaterThan(0);
    expect(
      screen.getByText("-", { selector: "span.text-rose-600" }),
    ).toBeInTheDocument();
  });

  it("allows setting, saving, clearing and cancelling the OCR language", () => {
    const setOcrLangOverrideValue = vi.fn();
    const setOcrLangOverrideOpen = vi.fn();
    const ocrConfigMutation = makeMutation();
    const { rerender } = render(
      <DocumentOcrPanels
        ctl={makeCtl({ setOcrLangOverrideValue, setOcrLangOverrideOpen })}
        detail={makeDetail()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "setOcrLanguage" }));
    expect(setOcrLangOverrideValue).toHaveBeenCalledWith("");
    expect(setOcrLangOverrideOpen).toHaveBeenCalledWith(true);

    rerender(
      <DocumentOcrPanels
        ctl={makeCtl({
          ocrLangOverrideOpen: true,
          ocrLangOverrideValue: "de",
          ocrConfigMutation,
          setOcrLangOverrideValue,
          setOcrLangOverrideOpen,
        })}
        detail={makeDetail()}
      />,
    );
    fireEvent.change(screen.getByLabelText("selectOcrLanguage"), {
      target: { value: "en" },
    });
    expect(setOcrLangOverrideValue).toHaveBeenCalledWith("en");
    fireEvent.click(screen.getByRole("button", { name: "save" }));
    expect(ocrConfigMutation.mutate).toHaveBeenCalledWith({
      ocr_languages: ["de"],
    });
    fireEvent.click(screen.getByRole("button", { name: "cancel" }));
    expect(setOcrLangOverrideOpen).toHaveBeenCalledWith(false);

    rerender(
      <DocumentOcrPanels
        ctl={makeCtl({
          ocrLangOverrideOpen: true,
          ocrLangOverrideValue: "",
          ocrConfigMutation,
        })}
        detail={makeDetail()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "save" }));
    expect(ocrConfigMutation.mutate).toHaveBeenLastCalledWith({
      ocr_languages: null,
    });

    rerender(
      <DocumentOcrPanels
        ctl={makeCtl({
          ocrLangOverrideOpen: true,
          ocrConfigMutation: { isPending: true, mutate: vi.fn() },
        })}
        detail={makeDetail()}
      />,
    );
    expect(screen.getByRole("button", { name: "saving" })).toBeDisabled();
  });
});
