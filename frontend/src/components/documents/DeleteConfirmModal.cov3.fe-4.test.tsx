import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DeleteConfirmModal } from "@/components/documents/DeleteConfirmModal";

function setup(filenames: string[] = ["report.pdf"], open = true) {
  const onConfirm = vi.fn();
  const onCancel = vi.fn();
  render(
    <DeleteConfirmModal
      open={open}
      filenames={filenames}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />,
  );
  return { onConfirm, onCancel };
}

describe("DeleteConfirmModal", () => {
  it("renders nothing and ignores Escape while closed", () => {
    const { onCancel } = setup(["report.pdf"], false);

    fireEvent.keyDown(document, { key: "Escape" });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(onCancel).not.toHaveBeenCalled();
  });

  it("names a single file and focuses the cancel button", async () => {
    setup();

    expect(
      screen.getByRole("dialog", { name: "Delete document?" }),
    ).toHaveTextContent("You are about to permanently delete report.pdf.");
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus(),
    );
  });

  it("counts the files for a bulk delete and confirms", () => {
    const { onConfirm, onCancel } = setup(["a.pdf", "b.pdf"]);

    expect(
      screen.getByRole("dialog", { name: "Delete 2 documents?" }),
    ).toHaveTextContent("You are about to permanently delete 2 documents.");
    fireEvent.click(screen.getByRole("button", { name: "Delete permanently" }));

    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onCancel).not.toHaveBeenCalled();
  });

  it("cancels on Escape only", () => {
    const { onCancel } = setup();

    fireEvent.keyDown(document, { key: "Enter" });
    expect(onCancel).not.toHaveBeenCalled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("cancels on a backdrop click but not a click inside the dialog", () => {
    const { onCancel } = setup();

    fireEvent.click(screen.getByText("This action cannot be undone."));
    expect(onCancel).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("overlay-backdrop"));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
