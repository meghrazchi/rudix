import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PolicyPreviewPanel } from "@/components/admin/ai-response-policy/PolicyPreviewPanel";
import type {
  AiResponsePolicyResponse,
  PolicyPreviewResponse,
} from "@/lib/api/ai-response-policy";

const previewAiResponsePolicy = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/ai-response-policy", () => ({
  previewAiResponsePolicy: (...args: unknown[]) =>
    previewAiResponsePolicy(...args),
}));

const policy = {
  policy_id: "p-1",
  policy_name: "Strict policy",
} as AiResponsePolicyResponse;

const result: PolicyPreviewResponse = {
  outcome: "allowed",
  policy_source: "org",
  policy_id: "p-1",
  violated_rules: [],
  warning_flags: [],
  refusal_message: null,
  disclaimer_text: null,
  disclaimer_position: "prepend",
};

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <PolicyPreviewPanel policy={policy} />
    </QueryClientProvider>,
  );
  const numbers = view.container.querySelectorAll('input[type="number"]');
  return {
    question: screen.getByPlaceholderText("e.g. What are the payment options?"),
    confidence: numbers[0] as HTMLInputElement,
    citations: numbers[1] as HTMLInputElement,
    stale: numbers[2] as HTMLInputElement,
  };
}

beforeEach(() => {
  previewAiResponsePolicy.mockReset();
});

describe("PolicyPreviewPanel", () => {
  it("sends the edited scenario and shows every outcome detail", async () => {
    previewAiResponsePolicy.mockResolvedValue({
      ...result,
      outcome: "blocked",
      violated_rules: ["blocked_topic"],
      warning_flags: ["stale_source"],
      refusal_message: "Cannot answer that.",
      disclaimer_text: "Check the source.",
    });
    const fields = renderPanel();

    await userEvent.type(fields.question, "Salaries?");
    fireEvent.change(fields.confidence, { target: { value: "0.25" } });
    fireEvent.change(fields.citations, { target: { value: "3" } });
    fireEvent.change(fields.stale, { target: { value: "2" } });
    await userEvent.click(screen.getByRole("button", { name: "Run Preview" }));

    expect(await screen.findByText("Blocked")).toBeInTheDocument();
    expect(previewAiResponsePolicy).toHaveBeenCalledWith({
      question: "Salaries?",
      confidence_score: 0.25,
      citation_count: 3,
      stale_source_count: 2,
      policy_id: "p-1",
    });
    expect(screen.getByText("via org")).toBeInTheDocument();
    expect(screen.getByText("• blocked_topic")).toBeInTheDocument();
    expect(screen.getByText("• stale_source")).toBeInTheDocument();
    expect(screen.getByText("Cannot answer that.")).toBeInTheDocument();
    expect(screen.getByText("Check the source.")).toBeInTheDocument();
  });

  it("hides empty sections for a clean result", async () => {
    previewAiResponsePolicy.mockResolvedValue(result);
    const fields = renderPanel();

    await userEvent.type(fields.question, "Hours?");
    await userEvent.click(screen.getByRole("button", { name: "Run Preview" }));

    expect(await screen.findByText("Allowed")).toBeInTheDocument();
    expect(screen.queryByText("Violated rules:")).not.toBeInTheDocument();
    expect(screen.queryByText("Warnings:")).not.toBeInTheDocument();
    expect(screen.queryByText("Refusal message:")).not.toBeInTheDocument();
    expect(screen.queryByText("Disclaimer:")).not.toBeInTheDocument();
  });

  it("disables the button while simulating", async () => {
    previewAiResponsePolicy.mockReturnValue(new Promise(() => {}));
    const fields = renderPanel();

    await userEvent.type(fields.question, "Hours?");
    await userEvent.click(screen.getByRole("button", { name: "Run Preview" }));

    expect(
      await screen.findByRole("button", { name: "Simulating…" }),
    ).toBeDisabled();
  });

  it("shows a failure and clears it on the next run", async () => {
    previewAiResponsePolicy
      .mockRejectedValueOnce(new Error("preview unavailable"))
      .mockResolvedValue(result);
    const fields = renderPanel();

    await userEvent.type(fields.question, "Hours?");
    await userEvent.click(screen.getByRole("button", { name: "Run Preview" }));
    expect(await screen.findByText("preview unavailable")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Run Preview" }));
    expect(await screen.findByText("Allowed")).toBeInTheDocument();
    expect(screen.queryByText("preview unavailable")).not.toBeInTheDocument();
  });
});
