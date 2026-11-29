import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { FeedbackModal } from "@/components/chat/FeedbackModal";

function renderModal(
  overrides: Partial<React.ComponentProps<typeof FeedbackModal>> = {},
) {
  const props = {
    existingReason: null,
    existingCategory: null,
    existingComment: null,
    isSubmitting: false,
    isDeleting: false,
    onSubmit: vi.fn(),
    onDelete: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
  render(<FeedbackModal {...props} />);
  return props;
}

describe("FeedbackModal selection state", () => {
  it("submits the chosen category, legacy reason and trimmed comment", async () => {
    const props = renderModal();
    await userEvent.click(screen.getByLabelText(/bad citation/i));
    await userEvent.click(screen.getByLabelText(/Other$/));
    await userEvent.type(
      screen.getByLabelText(/additional details/i),
      "  oops ",
    );
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(props.onSubmit).toHaveBeenCalledWith(
      "other",
      "oops",
      "bad_citation",
    );
  });

  it("clears category and reason through their 'none' options", async () => {
    const props = renderModal({
      existingCategory: "wrong_answer",
      existingReason: "hallucination",
      existingComment: "   ",
    });
    expect(screen.getByLabelText(/wrong answer/i)).toBeChecked();
    await userEvent.click(screen.getByLabelText("None of the above"));
    await userEvent.click(screen.getByLabelText("None / prefer not to say"));
    expect(screen.getByLabelText("None of the above")).toBeChecked();
    expect(screen.getByLabelText("None / prefer not to say")).toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(props.onSubmit).toHaveBeenCalledWith(null, null, null);
  });

  it("shows the removing label and disables actions while deleting", async () => {
    const props = renderModal({ existingComment: "x", isDeleting: true });
    const remove = screen.getByRole("button", { name: /Removing/ });
    expect(remove).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(props.onDelete).not.toHaveBeenCalled();
  });

  it("calls onDelete from the remove button when editing", async () => {
    const props = renderModal({ existingComment: "x" });
    await userEvent.click(
      screen.getByRole("button", { name: "Remove feedback" }),
    );
    expect(props.onDelete).toHaveBeenCalledTimes(1);
  });
});
