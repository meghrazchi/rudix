import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CreateVerifiedAnswerModal } from "@/components/verified-answers/CreateVerifiedAnswerModal";

const api = vi.hoisted(() => ({
  createVerifiedAnswer: vi.fn(),
  createVerifiedAnswerFromFeedback: vi.fn(),
  createVerifiedAnswerFromMessage: vi.fn(),
}));

vi.mock("@/lib/api/verified-answers", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/verified-answers")>();
  return { ...actual, ...api };
});

function setup(
  mode: React.ComponentProps<typeof CreateVerifiedAnswerModal>["mode"],
  props: Partial<React.ComponentProps<typeof CreateVerifiedAnswerModal>> = {},
) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const invalidate = vi.spyOn(qc, "invalidateQueries");
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={qc}>
      <CreateVerifiedAnswerModal mode={mode} onClose={onClose} {...props} />
    </QueryClientProvider>,
  );
  return { onClose, invalidate };
}

beforeEach(() => {
  vi.clearAllMocks();
  for (const fn of Object.values(api)) {
    fn.mockResolvedValue({ answer_id: "new-1" });
  }
});

describe("from-message mode", () => {
  it("prefills the answer, promotes with optional fields and reports the id", async () => {
    const onCreated = vi.fn();
    const user = userEvent.setup();
    const { onClose, invalidate } = setup(
      {
        kind: "from-message",
        messageId: "msg-1",
        prefillAnswerText: "Prefilled",
      },
      { onCreated, invalidateKey: ["verified-answers"] },
    );
    expect(screen.getByText("Promote to knowledge card")).toBeInTheDocument();
    expect(
      screen.getByText(/Citations will be copied automatically/),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText(/^Answer/)).toBeNull();
    const create = screen.getByRole("button", { name: "Create draft" });
    expect(create).toBeDisabled();
    await user.type(screen.getByLabelText(/^Title/), "  Card  ");
    await user.type(
      screen.getByLabelText("Question (optional override)"),
      " Q? ",
    );
    await user.type(screen.getByLabelText("Tags"), " a,b ");
    fireEvent.change(screen.getByLabelText("Review date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.change(screen.getByLabelText("Expiry date"), {
      target: { value: "2027-01-01" },
    });
    await user.click(create);
    await waitFor(() =>
      expect(api.createVerifiedAnswerFromMessage).toHaveBeenCalledWith(
        "msg-1",
        {
          title: "Card",
          question: "Q?",
          tags: "a,b",
          review_date: "2026-12-01",
          expiry_date: "2027-01-01",
        },
      ),
    );
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith("new-1"));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["verified-answers"] });
    expect(onClose).toHaveBeenCalled();
  });

  it("omits blank optional fields", async () => {
    const user = userEvent.setup();
    setup({ kind: "from-message", messageId: "msg-1" });
    await user.type(screen.getByLabelText(/^Title/), "Only title");
    await user.click(screen.getByRole("button", { name: "Create draft" }));
    await waitFor(() =>
      expect(api.createVerifiedAnswerFromMessage).toHaveBeenCalledWith(
        "msg-1",
        {
          title: "Only title",
          question: undefined,
          tags: undefined,
          review_date: undefined,
          expiry_date: undefined,
        },
      ),
    );
  });
});

describe("from-feedback mode", () => {
  it("creates from the feedback review item", async () => {
    const user = userEvent.setup();
    const { onClose, invalidate } = setup({
      kind: "from-feedback",
      reviewId: "rev-1",
    });
    expect(
      screen.getByText("Save answer as knowledge card"),
    ).toBeInTheDocument();
    expect(screen.getByText(/feedback item/)).toBeInTheDocument();
    await user.type(screen.getByLabelText(/^Title/), "From feedback");
    await user.type(screen.getByLabelText("Question (optional override)"), "Q");
    await user.type(screen.getByLabelText("Tags"), "t");
    fireEvent.change(screen.getByLabelText("Review date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.change(screen.getByLabelText("Expiry date"), {
      target: { value: "2027-01-01" },
    });
    await user.click(screen.getByRole("button", { name: "Create draft" }));
    await waitFor(() =>
      expect(api.createVerifiedAnswerFromFeedback).toHaveBeenCalledWith(
        "rev-1",
        {
          title: "From feedback",
          question: "Q",
          tags: "t",
          review_date: "2026-12-01",
          expiry_date: "2027-01-01",
        },
      ),
    );
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    // No invalidateKey given: nothing is invalidated and onCreated is optional.
    expect(invalidate).not.toHaveBeenCalled();
  });

  it("omits blank optional fields", async () => {
    const user = userEvent.setup();
    setup({ kind: "from-feedback", reviewId: "rev-1" });
    await user.type(screen.getByLabelText(/^Title/), "T");
    await user.click(screen.getByRole("button", { name: "Create draft" }));
    await waitFor(() =>
      expect(api.createVerifiedAnswerFromFeedback).toHaveBeenCalledWith(
        "rev-1",
        {
          title: "T",
          question: undefined,
          tags: undefined,
          review_date: undefined,
          expiry_date: undefined,
        },
      ),
    );
  });
});

describe("manual mode", () => {
  it("requires title, question and answer, and sends the dates and tags", async () => {
    const user = userEvent.setup();
    setup({ kind: "manual" });
    const create = screen.getByRole("button", { name: "Create draft" });
    await user.type(screen.getByLabelText(/^Title/), "T");
    expect(create).toBeDisabled();
    await user.type(screen.getByLabelText(/^Canonical question/), "Q?");
    expect(create).toBeDisabled();
    await user.type(screen.getByLabelText(/^Answer/), "A.");
    expect(create).toBeEnabled();
    await user.type(screen.getByLabelText("Tags"), "x");
    fireEvent.change(screen.getByLabelText("Review date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.change(screen.getByLabelText("Expiry date"), {
      target: { value: "2027-01-01" },
    });
    await user.click(create);
    await waitFor(() =>
      expect(api.createVerifiedAnswer).toHaveBeenCalledWith({
        title: "T",
        question: "Q?",
        answer_text: "A.",
        tags: "x",
        review_date: "2026-12-01",
        expiry_date: "2027-01-01",
      }),
    );
  });

  it("shows a pending label and then the error without closing", async () => {
    let reject: (e: unknown) => void = () => {};
    api.createVerifiedAnswer.mockImplementationOnce(
      () => new Promise((_, r) => (reject = r)),
    );
    const user = userEvent.setup();
    const { onClose } = setup({ kind: "manual" });
    await user.type(screen.getByLabelText(/^Title/), "T");
    await user.type(screen.getByLabelText(/^Canonical question/), "Q?");
    await user.type(screen.getByLabelText(/^Answer/), "A.");
    await user.click(screen.getByRole("button", { name: "Create draft" }));
    expect(
      await screen.findByRole("button", { name: "Creating…" }),
    ).toBeDisabled();
    reject(new Error("Duplicate title"));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("closes from the X and Cancel buttons", async () => {
    const user = userEvent.setup();
    const { onClose } = setup({ kind: "manual" });
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});
