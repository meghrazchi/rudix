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
    const { props } = setup();
    fireEvent.click(screen.getByRole("dialog"));
    expect(props.onRequestClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(props.onRequestClose).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId("overlay-backdrop"));
    expect(props.onRequestClose).toHaveBeenCalledTimes(2);
  });

  it("uploads selected files with trimmed metadata and clears the input", async () => {
    const { props, container } = setup();
    fireEvent.change(screen.getByLabelText("Collection"), {
      target: { value: "c2" },
    });
    fireEvent.change(screen.getByLabelText(/Tags/), {
      target: { value: " legal , ,2026 " },
    });
    fireEvent.change(screen.getByLabelText("Source"), {
      target: { value: "  https://x.test  " },
    });
    fireEvent.change(screen.getByLabelText("Language"), {
      target: { value: "de" },
    });
    fireEvent.change(screen.getByLabelText("How long to keep it"), {
      target: { value: "archive" },
    });
    fireEvent.change(screen.getByLabelText("Notes"), {
      target: { value: " remember " },
    });

    const input = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const f = file();
    fireEvent.change(input, { target: { files: [f] } });
    await waitFor(() => expect(props.onFilesSelected).toHaveBeenCalledTimes(1));
    expect(props.onFilesSelected).toHaveBeenCalledWith([f], {
      collection_id: "c2",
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

  it("opens the file picker from the drop zone", () => {
    const { container } = setup();
    const input = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const click = vi.spyOn(input, "click").mockImplementation(() => undefined);
    const zone = screen.getByRole("button", {
      name: /Drop files here or click to browse/,
    });
    fireEvent.click(zone);
    expect(click).toHaveBeenCalledTimes(1);
  });

  it("does not open the picker when uploads are not allowed", () => {
    const { container } = setup({ canUpload: false });
    const input = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const click = vi.spyOn(input, "click").mockImplementation(() => undefined);
    const zone = screen.getByRole("button", {
      name: /Drop files here or click to browse/,
    });
    fireEvent.click(zone);
    expect(click).not.toHaveBeenCalled();
    expect(
      screen.getByText("Your role can view documents but cannot upload files."),
    ).toBeInTheDocument();
    expect(zone).toBeDisabled();
    expect(input).toBeDisabled();
  });

  it("handles drag over, leave and drop", async () => {
    const { props } = setup();
    const zone = screen.getByRole("button", {
      name: /Drop files here or click to browse/,
    });
    fireEvent.dragOver(zone);
    expect(
      screen.getByText("Release to upload your files"),
    ).toBeInTheDocument();
    fireEvent.dragLeave(zone);
    expect(
      screen.getByText("Drop files here or click to browse", {
        selector: "span",
      }),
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
      name: /Drop files here or click to browse/,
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
      name: /Drop files here or click to browse/,
    });
    fireEvent.drop(zone, { dataTransfer: { files: [] } });
    expect(empty.props.onFilesSelected).not.toHaveBeenCalled();
    empty.unmount();

    const busy = setup({ isUploading: true });
    const busyZone = screen.getByRole("button", {
      name: /Drop files here or click to browse/,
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

  it("lists earlier uploads", () => {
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
    expect(
      screen.getByText("Uploaded since you opened this page"),
    ).toBeInTheDocument();
    expect(screen.getByText("1 ok")).toBeInTheDocument();
    expect(screen.getByText("1 failed")).toBeInTheDocument();
    expect(screen.getByText("1 canceled")).toBeInTheDocument();
    expect(screen.getByText("a.pdf, b.pdf")).toBeInTheDocument();
    expect(screen.getByText(/3 files/)).toBeInTheDocument();
    expect(screen.getByText(/1 file$/)).toBeInTheDocument();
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
    expect(screen.getByText("Uploaded, being prepared")).toBeInTheDocument();
    expect(
      screen.getByText("Already here, being prepared"),
    ).toBeInTheDocument();
    expect(screen.getByText("Uploading")).toBeInTheDocument();
    expect(
      screen.getByText(/Accepted \(Trace ID: req-1\)/),
    ).toBeInTheDocument();
    expect(screen.getByText("Boom")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Some failed (Trace ID: req-9)",
    );

    fireEvent.click(screen.getByRole("button", { name: "Cancel all" }));
    expect(props.onCancelAll).toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText("Cancel the upload of pending.pdf"));
    expect(props.onCancelItem).toHaveBeenCalledWith(0);
    fireEvent.click(
      screen.getByLabelText("Cancel the upload of uploading.pdf"),
    );
    expect(props.onCancelItem).toHaveBeenCalledWith(1);
    fireEvent.click(screen.getByLabelText("Upload failed.pdf again"));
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
    expect(screen.queryByLabelText(/Cancel the upload/)).toBeNull();
    expect(screen.queryByLabelText(/again$/)).toBeNull();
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
    ["uploading", "bg-app-subtle"],
  ] as const)("styles %s feedback", (state, marker) => {
    setup({ feedback: { state, message: "msg" } });
    expect(screen.getByRole("status").className).toContain(marker);
  });

  it("shows no queue without files", () => {
    setup({
      progress: { total: 0, completed: 0, currentFileName: null, items: [] },
    });
    expect(screen.queryByRole("progressbar")).toBeNull();
  });
});
