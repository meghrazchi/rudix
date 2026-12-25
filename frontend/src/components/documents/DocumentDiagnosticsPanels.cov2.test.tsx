import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const getChunkingStrategyCatalog = vi.fn();
const listChunkingProfiles = vi.fn();

vi.mock("@/lib/api/chunking-profiles", () => ({
  getChunkingStrategyCatalog: () => getChunkingStrategyCatalog(),
  listChunkingProfiles: () => listChunkingProfiles(),
}));

import { DocumentChunkingDiagnosticsPanel } from "./DocumentChunkingDiagnosticsPanel";
import { DocumentExtractionDiagnosticsPanel } from "./DocumentExtractionDiagnosticsPanel";

const snapshot = (overrides: Record<string, unknown> = {}) =>
  ({
    document_profile: "text_based",
    page_count: 2,
    total_text_blocks: 10,
    total_table_blocks: 0,
    total_image_blocks: 0,
    extraction_engine: "pymupdf",
    extraction_confidence: 0.9,
    duration_ms: 120,
    is_encrypted: false,
    warnings: [],
    pages: [],
    ...overrides,
  }) as never;

const page = (n: number, overrides: Record<string, unknown> = {}) => ({
  page_number: n,
  char_count: 1234,
  table_block_count: 0,
  image_block_count: 0,
  requires_ocr: false,
  warnings: [],
  ...overrides,
});

describe("DocumentExtractionDiagnosticsPanel", () => {
  it("renders a minimal snapshot with none labels", () => {
    render(<DocumentExtractionDiagnosticsPanel snapshot={snapshot()} />);
    expect(screen.getByText("Text-based")).toBeInTheDocument();
    expect(screen.getAllByText("None")).toHaveLength(3);
    expect(screen.getByText("120 ms")).toBeInTheDocument();
    expect(screen.getByText("90%")).toBeInTheDocument();
    expect(screen.queryByText("Page breakdown")).toBeNull();
    expect(screen.queryByText(/Extraction warnings/)).toBeNull();
  });

  it("counts pages with OCR, tables and images and shows per-page flags", () => {
    render(
      <DocumentExtractionDiagnosticsPanel
        snapshot={snapshot({
          document_profile: "scanned",
          is_encrypted: true,
          pages: [
            page(1, { requires_ocr: true, table_block_count: 2 }),
            page(2, { image_block_count: 3, warnings: ["blurry scan"] }),
          ],
        })}
      />,
    );
    expect(screen.getByText("Scanned")).toBeInTheDocument();
    expect(screen.getByText("Encrypted")).toBeInTheDocument();
    expect(screen.getByText("Page breakdown")).toBeInTheDocument();
    expect(screen.getByText("Page 1")).toBeInTheDocument();
    expect(screen.getAllByText("1,234 chars")).toHaveLength(2);
    expect(screen.getByText("2T")).toBeInTheDocument();
    expect(screen.getByText("3I")).toBeInTheDocument();
    expect(screen.getByText("OCR")).toBeInTheDocument();
    expect(screen.getByText("⚠")).toHaveAttribute("title", "blurry scan");
    expect(screen.queryAllByText("None")).toHaveLength(0);
  });

  it("limits warnings to five and summarises the rest", () => {
    const warnings = Array.from({ length: 7 }, (_, i) => `warn-${i}`);
    render(
      <DocumentExtractionDiagnosticsPanel snapshot={snapshot({ warnings })} />,
    );
    expect(screen.getByText("Extraction warnings (7)")).toBeInTheDocument();
    expect(screen.getByText("warn-4")).toBeInTheDocument();
    expect(screen.queryByText("warn-5")).toBeNull();
    expect(screen.getByText("+2 more warnings")).toBeInTheDocument();
  });

  it("colours the confidence bar by level", () => {
    const { container, rerender } = render(
      <DocumentExtractionDiagnosticsPanel
        snapshot={snapshot({ extraction_confidence: 0.6 })}
      />,
    );
    expect(container.querySelector(".bg-app-warning")).not.toBeNull();
    rerender(
      <DocumentExtractionDiagnosticsPanel
        snapshot={snapshot({ extraction_confidence: 0.2 })}
      />,
    );
    expect(container.querySelector(".bg-app-danger")).not.toBeNull();
    expect(screen.getByText("20%")).toBeInTheDocument();
  });

  it("falls back to the raw profile name when it is unknown", () => {
    render(
      <DocumentExtractionDiagnosticsPanel
        snapshot={snapshot({ document_profile: "novel_profile" })}
      />,
    );
    expect(screen.getByText("novel_profile").children).toHaveLength(0);
  });
});

function renderChunking(
  props: Partial<
    React.ComponentProps<typeof DocumentChunkingDiagnosticsPanel>
  > = {},
) {
  const onQueueReindex = vi.fn();
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const utils = render(
    <QueryClientProvider client={client}>
      <DocumentChunkingDiagnosticsPanel
        documentId="doc-1"
        detail={{ filename: "guide.pdf", language: "en" } as never}
        canReindex={false}
        isReindexPending={false}
        chunkingIssueCount={0}
        onQueueReindex={onQueueReindex}
        {...props}
      />
    </QueryClientProvider>,
  );
  return { ...utils, onQueueReindex };
}

beforeEach(() => {
  getChunkingStrategyCatalog.mockReset();
  listChunkingProfiles.mockReset();
});

describe("DocumentChunkingDiagnosticsPanel", () => {
  it("shows the empty state and warning count without diagnostics", () => {
    renderChunking({ chunkingIssueCount: 3 });
    expect(screen.getByText("3 chunking warnings")).toBeInTheDocument();
    expect(
      screen.getByText(/Detailed chunking diagnostics are unavailable/),
    ).toBeInTheDocument();
    expect(screen.queryByText("Re-index with selected profile")).toBeNull();
    expect(getChunkingStrategyCatalog).not.toHaveBeenCalled();
  });

  it("renders full diagnostics with reason codes and adaptive signals", () => {
    renderChunking({
      detail: {
        filename: "guide.pdf",
        language: "de",
        chunking_diagnostics: {
          selected_strategy: "semantic",
          strategy: "fixed",
          ocr_applied: true,
          chunk_size_tokens: 512,
          chunk_overlap_tokens: 64,
          token_distribution: {
            min_tokens: 10,
            avg_tokens: 200,
            max_tokens: 500,
          },
          profile_source: "org",
          profile_version: 3,
          reason_codes: ["long_doc", "has_tables"],
          adaptive_signals: {
            page_count: 12,
            total_token_count: 9000,
            heading_density: 0.456,
            ocr_applied: false,
          },
        },
      } as never,
    });
    expect(screen.getByText("semantic")).toBeInTheDocument();
    expect(screen.getByText("fixed")).toBeInTheDocument();
    expect(screen.getByText("512 / 64")).toBeInTheDocument();
    expect(screen.getByText("10 / 200 / 500")).toBeInTheDocument();
    expect(screen.getByText("org")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("de")).toBeInTheDocument();
    expect(screen.getByText("long_doc")).toBeInTheDocument();
    expect(screen.getByText("has_tables")).toBeInTheDocument();
    expect(screen.getByText("0.46")).toBeInTheDocument();
    expect(screen.getByText("Yes")).toBeInTheDocument();
    expect(screen.getByText("No")).toBeInTheDocument();
  });

  it("uses dashes for missing diagnostic values", () => {
    renderChunking({
      detail: {
        filename: "g.pdf",
        chunking_diagnostics: {
          adaptive_signals: {
            page_count: 1,
            total_token_count: 2,
            heading_density: null,
            ocr_applied: null,
          },
          reason_codes: [],
        },
      } as never,
    });
    expect(screen.getByText("Legacy index")).toBeInTheDocument();
    expect(screen.getAllByText("-").length).toBeGreaterThanOrEqual(8);
    expect(screen.queryByText("Reason codes")).toBeNull();
  });

  it("omits reason codes and adaptive signals when absent", () => {
    renderChunking({
      detail: { filename: "g.pdf", chunking_diagnostics: {} } as never,
    });
    expect(screen.getByText("Applied strategy")).toBeInTheDocument();
    expect(screen.queryByText("Reason codes")).toBeNull();
    expect(screen.queryByText("Adaptive signals")).toBeNull();
  });

  it("shows a loading state while strategies load", () => {
    getChunkingStrategyCatalog.mockReturnValue(new Promise(() => undefined));
    renderChunking({ canReindex: true });
    expect(
      screen.getByText("Loading chunking profiles..."),
    ).toBeInTheDocument();
  });

  it("shows an error with retry when strategies fail", async () => {
    getChunkingStrategyCatalog.mockRejectedValue(new Error("catalog down"));
    renderChunking({ canReindex: true });
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    getChunkingStrategyCatalog.mockResolvedValue({
      feature_chunking_profiles_enabled: false,
    });
    fireEvent.click(retry);
    expect(
      await screen.findByText(/Organization chunking profiles are disabled/),
    ).toBeInTheDocument();
    expect(getChunkingStrategyCatalog).toHaveBeenCalledTimes(2);
  });

  it("shows a loading state while profiles load", async () => {
    getChunkingStrategyCatalog.mockResolvedValue({
      feature_chunking_profiles_enabled: true,
    });
    listChunkingProfiles.mockReturnValue(new Promise(() => undefined));
    renderChunking({ canReindex: true });
    expect(
      await screen.findByText("Loading organization profiles..."),
    ).toBeInTheDocument();
  });

  it("shows an error with retry when profiles fail", async () => {
    getChunkingStrategyCatalog.mockResolvedValue({
      feature_chunking_profiles_enabled: true,
    });
    listChunkingProfiles.mockRejectedValue(new Error("profiles down"));
    renderChunking({ canReindex: true });
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    listChunkingProfiles.mockResolvedValue({ profiles: [] });
    fireEvent.click(retry);
    expect(await screen.findByLabelText("Profile")).toBeInTheDocument();
    expect(listChunkingProfiles).toHaveBeenCalledTimes(2);
  });

  describe("with profiles", () => {
    const profiles = {
      profiles: [
        { profile_id: "p1", name: "Dense", is_default: true },
        { profile_id: "p2", name: "Sparse", is_default: false },
      ],
    };

    beforeEach(() => {
      getChunkingStrategyCatalog.mockResolvedValue({
        feature_chunking_profiles_enabled: true,
      });
      listChunkingProfiles.mockResolvedValue(profiles);
    });

    it("preselects the default profile and queues it after confirmation", async () => {
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
      const { onQueueReindex } = renderChunking({ canReindex: true });
      const select = await screen.findByLabelText("Profile");
      await waitFor(() => expect(select).toHaveValue("p1"));
      expect(screen.getByText("Dense (Default)")).toBeInTheDocument();
      expect(
        screen.getByText("Queueing document doc-1 with Dense."),
      ).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Queue re-index" }));
      expect(confirm).toHaveBeenCalledWith(
        expect.stringContaining('Re-index "guide.pdf" with Dense?'),
      );
      expect(onQueueReindex).toHaveBeenCalledWith(
        { chunking_profile_id: "p1" },
        "Dense",
      );
      confirm.mockRestore();
    });

    it("queues the system default without a payload", async () => {
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
      const { onQueueReindex } = renderChunking({ canReindex: true });
      const select = await screen.findByLabelText("Profile");
      await waitFor(() => expect(select).toHaveValue("p1"));
      fireEvent.change(select, { target: { value: "system" } });
      fireEvent.click(screen.getByRole("button", { name: "Queue re-index" }));
      expect(onQueueReindex).toHaveBeenCalledWith(undefined, "System default");
      confirm.mockRestore();
    });

    it("does not queue when the confirmation is declined", async () => {
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
      const { onQueueReindex } = renderChunking({ canReindex: true });
      const select = await screen.findByLabelText("Profile");
      await waitFor(() => expect(select).toHaveValue("p1"));
      fireEvent.change(select, { target: { value: "p2" } });
      expect(
        screen.getByText("Queueing document doc-1 with Sparse."),
      ).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Queue re-index" }));
      expect(onQueueReindex).not.toHaveBeenCalled();
      confirm.mockRestore();
    });

    it("disables the button while a re-index is pending", async () => {
      renderChunking({ canReindex: true, isReindexPending: true });
      const button = await screen.findByRole("button", { name: "Queueing…" });
      expect(button).toBeDisabled();
    });

    it("falls back to the system default for an unknown selection", async () => {
      listChunkingProfiles.mockResolvedValue({ profiles: [] });
      renderChunking({ canReindex: true });
      const select = await screen.findByLabelText("Profile");
      expect(select).toHaveValue("system");
      fireEvent.change(select, { target: { value: "ghost" } });
      expect(select).toHaveValue("system");
    });
  });

  it("marks files that could not be read", () => {
    render(
      <DocumentExtractionDiagnosticsPanel
        snapshot={snapshot({ document_profile: "encrypted" })}
      />,
    );
    expect(screen.getByText("Encrypted").children).toHaveLength(1);
  });
});
