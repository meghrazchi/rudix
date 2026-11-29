import { fireEvent, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";

import {
  CreateEvaluationSetDialog,
  StartEvaluationRunDialog,
} from "@/components/evaluations/evaluation-dialogs";
import { renderWithProviders } from "@/test/render";

type RunDialogProps = ComponentProps<typeof StartEvaluationRunDialog>;

function createProps(overrides: Record<string, unknown> = {}) {
  return {
    isOpen: true,
    isSubmitting: false,
    name: "",
    description: "",
    error: null,
    onNameChange: vi.fn(),
    onDescriptionChange: vi.fn(),
    onClose: vi.fn(),
    onSubmit: vi.fn(),
    ...overrides,
  };
}

describe("CreateEvaluationSetDialog", () => {
  it("renders nothing when closed", () => {
    const { container } = renderWithProviders(
      <CreateEvaluationSetDialog {...createProps({ isOpen: false })} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("wires inputs, submit, cancel, close and backdrop", () => {
    const props = createProps({ error: "Name taken" });
    renderWithProviders(<CreateEvaluationSetDialog {...props} />);
    expect(screen.getByText("Name taken")).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("Regression suite"), {
      target: { value: "Suite" },
    });
    expect(props.onNameChange).toHaveBeenCalledWith("Suite");
    fireEvent.change(
      screen.getByPlaceholderText(
        "Optional context for this evaluation dataset",
      ),
      { target: { value: "About" } },
    );
    expect(props.onDescriptionChange).toHaveBeenCalledWith("About");
    fireEvent.click(screen.getByRole("button", { name: "Create set" }));
    expect(props.onSubmit).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(props.onClose).toHaveBeenCalledTimes(2);
    // clicks inside the dialog do not bubble to the backdrop
    fireEvent.click(screen.getByRole("dialog"));
    expect(props.onClose).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("dialog").parentElement as Element);
    expect(props.onClose).toHaveBeenCalledTimes(3);
  });

  it("disables actions and shows the creating label while submitting", () => {
    renderWithProviders(
      <CreateEvaluationSetDialog {...createProps({ isSubmitting: true })} />,
    );
    expect(screen.getByRole("button", { name: "Creating..." })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Close" })).toBeDisabled();
  });
});

function profile(id: string, overrides: Record<string, unknown> = {}) {
  return {
    profile_id: id,
    name: `Profile ${id}`,
    is_default: false,
    config: { strategy: "token_recursive" },
    ...overrides,
  };
}

function runProps(overrides: Record<string, unknown> = {}) {
  return {
    isOpen: true,
    isSubmitting: false,
    setName: "Regression Set",
    topK: 5,
    rerank: true,
    modelName: "",
    metricOptions: "",
    selectedDocumentIds: [] as string[],
    chunkingProfiles: [],
    isChunkingProfilesLoading: false,
    chunkingProfilesError: null,
    selectedChunkingProfileIds: [] as string[],
    regressionThresholds: {
      retrievalHitRateMin: "",
      citationAccuracyScoreMin: "",
      faithfulnessScoreMin: "",
      maxNotFoundRate: "",
    },
    indexedDocuments: [],
    isDocumentsLoading: false,
    documentsError: null,
    modelProfiles: [],
    isModelProfilesLoading: false,
    modelProfilesError: null,
    selectedModelProfileId: "",
    error: null,
    onClose: vi.fn(),
    onSubmit: vi.fn(),
    onTopKChange: vi.fn(),
    onRerankChange: vi.fn(),
    onModelNameChange: vi.fn(),
    onMetricOptionsChange: vi.fn(),
    onToggleDocument: vi.fn(),
    onToggleChunkingProfile: vi.fn(),
    onModelProfileChange: vi.fn(),
    onRegressionThresholdChange: vi.fn(),
    ...overrides,
  };
}

describe("StartEvaluationRunDialog", () => {
  it("renders nothing when closed", () => {
    const { container } = renderWithProviders(
      <StartEvaluationRunDialog
        {...(runProps({ isOpen: false }) as unknown as RunDialogProps)}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("wires every input callback and the form actions", () => {
    const props = runProps({ error: "Run failed" });
    renderWithProviders(
      <StartEvaluationRunDialog {...(props as unknown as RunDialogProps)} />,
    );
    expect(screen.getByText("Regression Set")).toBeInTheDocument();
    expect(screen.getByText("Run failed")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Top K"), {
      target: { value: "12" },
    });
    expect(props.onTopKChange).toHaveBeenCalledWith(12);
    fireEvent.change(screen.getByLabelText("Top K"), { target: { value: "" } });
    expect(props.onTopKChange).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByLabelText("Model override"), {
      target: { value: "gpt" },
    });
    expect(props.onModelNameChange).toHaveBeenCalledWith("gpt");
    fireEvent.click(screen.getByRole("checkbox", { name: /Enable rerank/ }));
    expect(props.onRerankChange).toHaveBeenCalledWith(false);
    fireEvent.change(screen.getByLabelText("Metric options JSON"), {
      target: { value: "{}" },
    });
    expect(props.onMetricOptionsChange).toHaveBeenCalledWith("{}");

    const thresholds: [string, string][] = [
      ["Min retrieval hit rate", "retrievalHitRateMin"],
      ["Min citation accuracy", "citationAccuracyScoreMin"],
      ["Min faithfulness", "faithfulnessScoreMin"],
      ["Max not-found rate", "maxNotFoundRate"],
    ];
    for (const [label, key] of thresholds) {
      fireEvent.change(screen.getByLabelText(label), {
        target: { value: "0.5" },
      });
      expect(props.onRegressionThresholdChange).toHaveBeenCalledWith(
        key,
        "0.5",
      );
    }

    fireEvent.click(screen.getByRole("button", { name: "Queue run" }));
    expect(props.onSubmit).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("dialog").parentElement as Element);
    expect(props.onClose).toHaveBeenCalledTimes(3);
  });

  it("disables actions and shows the queueing label while submitting", () => {
    renderWithProviders(
      <StartEvaluationRunDialog
        {...(runProps({ isSubmitting: true }) as unknown as RunDialogProps)}
      />,
    );
    expect(screen.getByRole("button", { name: "Queueing..." })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Close" })).toBeDisabled();
  });

  it("shows loading states for model profiles, documents and chunking", () => {
    renderWithProviders(
      <StartEvaluationRunDialog
        {...(runProps({
          isModelProfilesLoading: true,
          isDocumentsLoading: true,
          isChunkingProfilesLoading: true,
        }) as unknown as RunDialogProps)}
      />,
    );
    expect(screen.getByText("Loading model profiles...")).toBeInTheDocument();
    expect(
      screen.getByText("Loading indexed documents..."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Loading chunking profiles..."),
    ).toBeInTheDocument();
  });

  it("shows error states for each loader", () => {
    renderWithProviders(
      <StartEvaluationRunDialog
        {...(runProps({
          modelProfilesError: new Error("profiles down"),
          documentsError: new Error("docs down"),
          chunkingProfilesError: new Error("chunking down"),
        }) as unknown as RunDialogProps)}
      />,
    );
    expect(screen.getByText("profiles down")).toBeInTheDocument();
    expect(screen.getByText("docs down")).toBeInTheDocument();
    expect(screen.getByText("chunking down")).toBeInTheDocument();
  });

  it("shows empty states for documents and chunking profiles", () => {
    renderWithProviders(
      <StartEvaluationRunDialog
        {...(runProps() as unknown as RunDialogProps)}
      />,
    );
    expect(
      screen.getByText("No indexed documents available."),
    ).toBeInTheDocument();
    expect(screen.getByText("No saved chunking profiles.")).toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: "Org default (evaluations profile)" }),
    ).toBeInTheDocument();
  });

  it("lists model profiles, documents and chunking profiles and toggles them", () => {
    const props = runProps({
      modelProfiles: [
        {
          profile_id: "mp-1",
          profile_name: "Fast",
          provider_type: "openai",
          base_model: "gpt-mini",
          is_experimental: true,
        },
        {
          profile_id: "mp-2",
          profile_name: "Stable",
          provider_type: "local",
          base_model: "llama",
          is_experimental: false,
        },
      ],
      selectedModelProfileId: "mp-2",
      indexedDocuments: [
        { document_id: "d1", filename: "policy.pdf" },
        { document_id: "d2", filename: "faq.pdf" },
      ],
      selectedDocumentIds: ["d2"],
      chunkingProfiles: [profile("p1", { is_default: true }), profile("p2")],
      selectedChunkingProfileIds: ["p2"],
    });
    renderWithProviders(
      <StartEvaluationRunDialog {...(props as unknown as RunDialogProps)} />,
    );

    expect(
      screen.getByRole("option", {
        name: "Fast — openai/gpt-mini (experimental)",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: "Stable — local/llama" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("combobox")).toHaveValue("mp-2");
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "mp-1" },
    });
    expect(props.onModelProfileChange).toHaveBeenCalledWith("mp-1");

    expect(
      screen.getByRole("checkbox", { name: "policy.pdf" }),
    ).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "faq.pdf" })).toBeChecked();
    fireEvent.click(screen.getByRole("checkbox", { name: "policy.pdf" }));
    expect(props.onToggleDocument).toHaveBeenCalledWith("d1");

    expect(screen.getByText("Default")).toBeInTheDocument();
    expect(screen.getAllByText("(token_recursive)")).toHaveLength(2);
    const chunkBox = screen.getByRole("checkbox", { name: /Profile p2/ });
    expect(chunkBox).toBeChecked();
    fireEvent.click(screen.getByRole("checkbox", { name: /Profile p1/ }));
    expect(props.onToggleChunkingProfile).toHaveBeenCalledWith("p1");
  });
});
