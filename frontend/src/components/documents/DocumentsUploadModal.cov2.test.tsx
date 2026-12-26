import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  DocumentsUploadModal,
  type UploadProgressItem,
} from "./DocumentsUploadModal";

type Props = React.ComponentProps<typeof DocumentsUploadModal>;

function setup(overrides: Partial<Props> = {}) {
  const props: Props = {
    isOpen: true,
    canUpload: true,
    isUploading: false,
    acceptedTypesLabel: "PDF, TXT, DOCX",
    collections: [
      { collection_id: "c1", name: "Legal" } as never,
      { collection_id: "c2", name: "HR" } as never,
    ],
    onRequestClose: vi.fn(),
    onCancelAll: vi.fn(),
    onCancelItem: vi.fn(),
    onRetryItem: vi.fn(),
    onFilesSelected: vi.fn().mockResolvedValue(undefined),
    feedback: null,
    progress: null,
    uploadHistory: [],
    ...overrides,
  };
  const utils = render(<DocumentsUploadModal {...props} />);
  return { props, ...utils };
}

const file = (name = "a.pdf") => new File(["x"], name);

function item(
  state: UploadProgressItem["state"],
  extra: Partial<UploadProgressItem> = {},
): UploadProgressItem {
  return { fileName: `${state}.pdf`, state, ...extra };
}

describe("DocumentsUploadModal", () => {
  it("renders nothing when closed", () => {
    setup({ isOpen: false });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes from the close button and backdrop but not the dialog body", () => {
    const { props, container } = setup();
    fireEvent.click(screen.getByRole("dialog"));
    expect(props.onRequestClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText("Close upload center"));
    expect(props.onRequestClose).toHaveBeenCalledTimes(1);
    const backdrop = container.querySelector(".backdrop-blur-sm") as Element;
    fireEvent.click(backdrop);
    expect(props.onRequestClose).toHaveBeenCalledTimes(2);
  });

  it("uploads selected files with trimmed metadata and clears the input", async () => {
    const { props, container } = setup();
    fireEvent.click(screen.getByRole("button", { name: /Upload details/ }));
    expect(
      screen.getByRole("button", { name: /Upload details/ }),
    ).toHaveAttribute("aria-expanded", "true");
    fireEvent.change(screen.getByLabelText(/Tags/), {
      target: { value: " legal , ,2026 " },
    });
    fireEvent.change(screen.getByPlaceholderText("https://example.com/doc"), {
      target: { value: "  https://x.test  " },
    });
    fireEvent.change(screen.getAllByRole("combobox")[1], {
      target: { value: "de" },
    });
    fireEvent.change(screen.getAllByRole("combobox")[2], {
      target: { value: "archive" },
    });
    fireEvent.change(screen.getByPlaceholderText(/Internal notes/), {
      target: { value: " remember " },
    });

    const input = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const f = file();
    fireEvent.change(input, { target: { files: [f] } });
    await waitFor(() => expect(props.onFilesSelected).toHaveBeenCalledTimes(1));
    expect(props.onFilesSelected).toHaveBeenCalledWith([f], {
      collection_id: null,
      source: "https://x.test",
      language: "de",
      retention_class: "archive",
      notes: "remember",
      tags: ["legal", "2026"],
    });
  });

  it("ignores an empty file selection", () => {
    const { props, container } = setup();
    const input = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    fireEvent.change(input, { target: { files: [] } });
    expect(props.onFilesSelected).not.toHaveBeenCalled();
  });

  it("opens the file picker from the drop zone by click and keyboard", () => {
    const { container } = setup();
    const input = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const click = vi.spyOn(input, "click").mockImplementation(() => undefined);
    const zone = screen.getByRole("button", {
      name: "Drop files here or click to browse",
    });
    fireEvent.click(zone);
    fireEvent.keyDown(zone, { key: "Enter" });
    fireEvent.keyDown(zone, { key: " " });
    fireEvent.keyDown(zone, { key: "a" });
    expect(click).toHaveBeenCalledTimes(3);
  });

  it("does not open the picker when uploads are not allowed", () => {
    const { container } = setup({ canUpload: false });
    const input = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const click = vi.spyOn(input, "click").mockImplementation(() => undefined);
    const zone = screen.getByRole("button", {
      name: "Drop files here or click to browse",
    });
    fireEvent.click(zone);
    fireEvent.keyDown(zone, { key: "Enter" });
    expect(click).not.toHaveBeenCalled();
    expect(
      screen.getByText("Your role can view documents but cannot upload files."),
    ).toBeInTheDocument();
    expect(zone).toHaveAttribute("tabindex", "-1");
    expect(input).toBeDisabled();
  });

  it("handles drag over, leave and drop", async () => {
    const { props } = setup();
    const zone = screen.getByRole("button", {
      name: "Drop files here or click to browse",
    });
    fireEvent.dragOver(zone);
    expect(
      screen.getByText("Release to upload your files"),
    ).toBeInTheDocument();
    fireEvent.dragLeave(zone);
    expect(
      screen.getByText("Drop files here or click to browse", { selector: "p" }),
    ).toBeInTheDocument();
    const f = file();
    fireEvent.drop(zone, { dataTransfer: { files: [f] } });
    await waitFor(() => expect(props.onFilesSelected).toHaveBeenCalled());
    expect(props.onFilesSelected).toHaveBeenCalledWith(
      [f],
      expect.objectContaining({ tags: [] }),
    );
  });

  it("treats a missing file list as an empty selection", () => {
    const { props, container } = setup();
    const zone = screen.getByRole("button", {
      name: "Drop files here or click to browse",
    });
    fireEvent.drop(zone, { dataTransfer: {} });
    const input = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    Object.defineProperty(input, "files", { value: null, configurable: true });
    fireEvent.change(input);
    expect(props.onFilesSelected).not.toHaveBeenCalled();
  });

  it("falls back to the static language label when display names are missing", () => {
    const original = Intl.DisplayNames;
    class NoNames {
      of(): undefined {
        return undefined;
      }
    }
    Object.defineProperty(Intl, "DisplayNames", {
      value: NoNames,
      configurable: true,
    });
    try {
      setup();
      fireEvent.click(screen.getByRole("button", { name: /Upload details/ }));
      expect(
        screen.getByRole("option", { name: "German" }),
      ).toBeInTheDocument();
    } finally {
      Object.defineProperty(Intl, "DisplayNames", {
        value: original,
        configurable: true,
      });
    }
  });

  it("ignores drops that are empty, forbidden or during an upload", async () => {
    const empty = setup();
    const zone = screen.getByRole("button", {
      name: "Drop files here or click to browse",
    });
    fireEvent.drop(zone, { dataTransfer: { files: [] } });
    expect(empty.props.onFilesSelected).not.toHaveBeenCalled();
    empty.unmount();

    const busy = setup({ isUploading: true });
    const busyZone = screen.getByRole("button", {
      name: "Drop files here or click to browse",
    });
    fireEvent.dragOver(busyZone);
    expect(screen.queryByText("Release to upload your files")).toBeNull();
    fireEvent.drop(busyZone, { dataTransfer: { files: [file()] } });
    expect(busy.props.onFilesSelected).not.toHaveBeenCalled();
    expect(
      screen.getByText(
        "Uploads are running. You can cancel individual files below.",
      ),
    ).toBeInTheDocument();
  });

  it("toggles the upload history panel", () => {
    setup({
      uploadHistory: [
        {
          id: "b1",
          startedAt: "2026-01-01T10:00:00Z",
          total: 3,
          succeeded: 1,
          failed: 1,
          canceled: 1,
          files: ["a.pdf", "b.pdf"],
        },
        {
          id: "b2",
          startedAt: "2026-01-01T11:00:00Z",
          total: 1,
          succeeded: 0,
          failed: 0,
          canceled: 0,
          files: ["c.pdf"],
        },
      ],
    });
    expect(screen.queryByText("Upload History (this session)")).toBeNull();
    const toggle = screen.getByLabelText("Upload history");
    fireEvent.click(toggle);
    expect(
      screen.getByText("Upload History (this session)"),
    ).toBeInTheDocument();
    expect(screen.getByText("1 ok")).toBeInTheDocument();
    expect(screen.getByText("1 failed")).toBeInTheDocument();
    expect(screen.getByText("1 canceled")).toBeInTheDocument();
    expect(screen.getByText("a.pdf, b.pdf")).toBeInTheDocument();
    expect(screen.getByText(/3 files/)).toBeInTheDocument();
    expect(screen.getByText(/1 file$/)).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(screen.queryByText("Upload History (this session)")).toBeNull();
  });

  it("shows the queue with per-item states and actions", () => {
    const { props } = setup({
      progress: {
        total: 7,
        completed: 3,
        currentFileName: null,
        items: [
          item("pending"),
          item("uploading"),
          item("queued", { message: "Accepted", requestId: "req-1" }),
          item("queued_duplicate"),
          item("success"),
          item("failed", { canRetry: true, message: "Boom" }),
          item("canceled"),
        ],
      },
      feedback: { state: "failed", message: "Some failed", requestId: "req-9" },
    });
    expect(screen.getByText("Queue (2 active)")).toBeInTheDocument();
    expect(screen.getByText("3/7 done")).toBeInTheDocument();
    expect(screen.getByText("queued for indexing")).toBeInTheDocument();
    expect(screen.getByText("duplicate - queued")).toBeInTheDocument();
    expect(screen.getByText("Uploading…")).toBeInTheDocument();
    expect(
      screen.getByText(/Accepted \(Trace ID: req-1\)/),
    ).toBeInTheDocument();
    expect(screen.getByText("Boom")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Some failed (Trace ID: req-9)",
    );
    expect(screen.queryByText("PDF", { selector: "span" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Cancel all" }));
    expect(props.onCancelAll).toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText("Cancel upload for pending.pdf"));
    expect(props.onCancelItem).toHaveBeenCalledWith(0);
    fireEvent.click(screen.getByLabelText("Cancel upload for uploading.pdf"));
    expect(props.onCancelItem).toHaveBeenCalledWith(1);
    fireEvent.click(screen.getByLabelText("Retry upload for failed.pdf"));
    expect(props.onRetryItem).toHaveBeenCalledWith(5);
  });

  it("hides queue actions without upload permission or retry flag", () => {
    setup({
      canUpload: false,
      progress: {
        total: 3,
        completed: 0,
        currentFileName: null,
        items: [
          item("pending"),
          item("failed", { canRetry: true }),
          { fileName: "notes.txt", state: "failed", canRetry: false },
        ],
      },
    });
    expect(screen.queryByRole("button", { name: "Cancel all" })).toBeNull();
    expect(screen.queryByLabelText(/Cancel upload for/)).toBeNull();
    expect(screen.queryByLabelText(/Retry upload for/)).toBeNull();
  });

  it("omits Cancel all when nothing is active and feedback has no trace id", () => {
    setup({
      progress: {
        total: 1,
        completed: 1,
        currentFileName: null,
        items: [item("queued")],
      },
      feedback: { state: "success", message: "All good" },
    });
    expect(screen.queryByRole("button", { name: "Cancel all" })).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent(/^All good$/);
    expect(screen.getByRole("status").className).toContain("app-success");
  });

  it.each([
    ["queued", "app-warning"],
    ["canceled", "bg-app-subtle"],
    ["uploading", "bg-app-surface"],
  ] as const)("styles %s feedback", (state, marker) => {
    setup({ feedback: { state, message: "msg" } });
    expect(screen.getByRole("status").className).toContain(marker);
  });

  it("shows the idle type badges when the queue is empty", () => {
    setup({
      progress: { total: 0, completed: 0, currentFileName: null, items: [] },
    });
    expect(screen.getByText("PDF", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByText("DOCX", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByText("TXT", { selector: "span" })).toBeInTheDocument();
  });

  it("caps the progress bar width at 100 percent", () => {
    const { container } = setup({
      progress: {
        total: 2,
        completed: 5,
        currentFileName: null,
        items: [item("success"), item("success")],
      },
    });
    const bar = container.querySelector(".bg-app-accent.h-full") as HTMLElement;
    expect(bar.style.width).toBe("100%");
  });
});
