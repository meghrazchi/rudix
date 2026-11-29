import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { QualityWorkflowCard } from "@/components/documents/detail/QualityWorkflowCard";
import {
  makeCtl,
  makeDetail,
} from "@/components/documents/detail/tests/fake-ctl";

function renderCard(
  ctlOver: Record<string, unknown> = {},
  detailOver: Record<string, unknown> = {},
) {
  const setters = {
    setQualityStateDraft: vi.fn(),
    setQualityNotesDraft: vi.fn(),
    setQualityOwnerDraft: vi.fn(),
    setQualityReviewerDraft: vi.fn(),
    setQualityDueDateDraft: vi.fn(),
    setQualityExpiryDateDraft: vi.fn(),
    setQualityReviewDateDraft: vi.fn(),
    setQualityTrustLevelDraft: vi.fn(),
  };
  const saveQualityMetadata = vi.fn().mockResolvedValue(undefined);
  const ctl = makeCtl({
    capabilities: { canEditQuality: true },
    qualityStateDraft: "unreviewed",
    qualityNotesDraft: "",
    qualityOwnerDraft: "",
    qualityReviewerDraft: "",
    qualityDueDateDraft: "",
    qualityExpiryDateDraft: "",
    qualityReviewDateDraft: "",
    qualityTrustLevelDraft: "",
    qualityMutation: { isPending: false, mutate: vi.fn() },
    saveQualityMetadata,
    ...setters,
    ...ctlOver,
  });
  render(<QualityWorkflowCard ctl={ctl} detail={makeDetail(detailOver)} />);
  return { setters, saveQualityMetadata };
}

describe("QualityWorkflowCard warnings", () => {
  it("shows freshness and quality warnings for flagged states", () => {
    renderCard(
      { capabilities: { canEditQuality: false } },
      { review_status: "stale", quality_state: "deprecated" },
    );
    expect(
      screen.getByText('freshnessWarning{"status":"freshnessStatuses.stale"}'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('qualityWarning{"status":"qualityStates.deprecated"}'),
    ).toBeInTheDocument();
  });

  it("does not warn for healthy states", () => {
    renderCard(
      { capabilities: { canEditQuality: false } },
      { review_status: "current", quality_state: "verified" },
    );
    expect(screen.queryByText(/freshnessWarning/)).toBeNull();
    expect(screen.queryByText(/qualityWarning/)).toBeNull();
  });

  it("does not warn when states are absent", () => {
    renderCard({ capabilities: { canEditQuality: false } });
    expect(screen.queryByText(/freshnessWarning/)).toBeNull();
    expect(screen.queryByText(/qualityWarning/)).toBeNull();
  });
});

describe("QualityWorkflowCard editor", () => {
  it("hides the editor without the capability", () => {
    renderCard({ capabilities: { canEditQuality: false } });
    expect(screen.queryByText("qualityWorkflow")).toBeNull();
  });

  it("propagates every field edit to its setter", () => {
    const { setters } = renderCard();
    fireEvent.change(screen.getByLabelText("qualityState"), {
      target: { value: "verified" },
    });
    expect(setters.setQualityStateDraft).toHaveBeenCalledWith("verified");
    fireEvent.change(screen.getByLabelText("qualityOwnerId"), {
      target: { value: "owner-1" },
    });
    expect(setters.setQualityOwnerDraft).toHaveBeenCalledWith("owner-1");
    fireEvent.change(screen.getByLabelText("reviewerId"), {
      target: { value: "rev-1" },
    });
    expect(setters.setQualityReviewerDraft).toHaveBeenCalledWith("rev-1");
    fireEvent.change(screen.getByLabelText("reviewDue"), {
      target: { value: "2026-02-01" },
    });
    expect(setters.setQualityDueDateDraft).toHaveBeenCalledWith("2026-02-01");
    fireEvent.change(screen.getByLabelText("reviewDate"), {
      target: { value: "2026-02-02" },
    });
    expect(setters.setQualityReviewDateDraft).toHaveBeenCalledWith(
      "2026-02-02",
    );
    fireEvent.change(screen.getByLabelText("expiryDate"), {
      target: { value: "2026-03-01" },
    });
    expect(setters.setQualityExpiryDateDraft).toHaveBeenCalledWith(
      "2026-03-01",
    );
    fireEvent.change(screen.getByLabelText("trustLevel"), {
      target: { value: "high" },
    });
    expect(setters.setQualityTrustLevelDraft).toHaveBeenCalledWith("high");
    fireEvent.change(screen.getByLabelText("qualityNotes"), {
      target: { value: "looks good" },
    });
    expect(setters.setQualityNotesDraft).toHaveBeenCalledWith("looks good");
  });

  it("saves quality metadata and shows the pending state", () => {
    const { saveQualityMetadata } = renderCard();
    fireEvent.click(screen.getByRole("button", { name: "saveQuality" }));
    expect(saveQualityMetadata).toHaveBeenCalledTimes(1);
  });

  it("disables saving while pending", () => {
    renderCard({ qualityMutation: { isPending: true, mutate: vi.fn() } });
    expect(screen.getByRole("button", { name: "saving" })).toBeDisabled();
  });
});

describe("QualityWorkflowCard metrics", () => {
  it("shows dashes for missing values", () => {
    renderCard(
      { capabilities: { canEditQuality: false } },
      { page_count: null, updated_at: null },
    );
    expect(screen.getAllByText("-").length).toBeGreaterThanOrEqual(6);
    expect(screen.getByText("qualityStates.unreviewed")).toBeInTheDocument();
    expect(screen.queryByText("qualityNotes")).toBeNull();
  });

  it("shows provided values and notes", () => {
    renderCard(
      { capabilities: { canEditQuality: false } },
      {
        quality_state: "verified",
        review_owner_id: "owner-9",
        trusted_by_id: "rev-9",
        trust_level: "high",
        quality_notes: "Checked by legal",
      },
    );
    expect(screen.getByText("owner-9")).toBeInTheDocument();
    expect(screen.getByText("rev-9")).toBeInTheDocument();
    expect(screen.getByText("high")).toBeInTheDocument();
    expect(screen.getByText("PDF")).toBeInTheDocument();
    expect(screen.getByText("qualityStates.verified")).toHaveClass(
      "bg-emerald-100",
    );
    expect(screen.getByText("Checked by legal")).toBeInTheDocument();
  });
});
