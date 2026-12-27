import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentQualityTab } from "@/components/documents/detail/DocumentQualityTab";
import {
  makeCtl,
  makeDetail,
} from "@/components/documents/detail/tests/fake-ctl";
import { listTeamMembers } from "@/lib/api/team";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/team", async (original) => ({
  ...(await original<object>()),
  listTeamMembers: vi.fn(),
}));

beforeEach(() => {
  vi.mocked(listTeamMembers).mockReset();
  vi.mocked(listTeamMembers).mockRejectedValue(new Error("not allowed"));
});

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
  renderWithProviders(
    <DocumentQualityTab ctl={ctl} detail={makeDetail(detailOver)} />,
  );
  return { setters, saveQualityMetadata };
}

describe("DocumentQualityTab warnings", () => {
  it("shows a quality warning for flagged states", () => {
    renderCard(
      { capabilities: { canEditQuality: false } },
      { quality_state: "deprecated" },
    );
    expect(
      screen.getByText('qualityWarning{"status":"qualityStates.deprecated"}'),
    ).toBeInTheDocument();
  });

  it("does not warn for healthy states", () => {
    renderCard(
      { capabilities: { canEditQuality: false } },
      { review_status: "current", quality_state: "verified" },
    );
    expect(screen.queryByText(/qualityWarning/)).toBeNull();
  });

  it("does not warn when states are absent", () => {
    renderCard({ capabilities: { canEditQuality: false } });
    expect(screen.queryByText(/qualityWarning/)).toBeNull();
  });
});

describe("DocumentQualityTab editor", () => {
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
    fireEvent.change(screen.getByLabelText(/^qualityOwner/), {
      target: { value: "owner-1" },
    });
    expect(setters.setQualityOwnerDraft).toHaveBeenCalledWith("owner-1");
    fireEvent.change(screen.getByLabelText(/^reviewer/), {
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

  it("offers the members by name and keeps someone who has left", async () => {
    vi.mocked(listTeamMembers).mockResolvedValue({
      items: [{ user_id: "u-ada", name: "Ada Lovelace" }],
    } as never);
    const { setters } = renderCard({ qualityReviewerDraft: "gone-1234-5678" });
    const owner = await screen.findByRole("combobox", { name: "qualityOwner" });
    fireEvent.change(owner, { target: { value: "u-ada" } });
    expect(setters.setQualityOwnerDraft).toHaveBeenCalledWith("u-ada");
    expect(
      screen.getByRole("combobox", { name: "reviewer" }),
    ).toHaveDisplayValue("gone-123");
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

describe("DocumentQualityTab metrics", () => {
  it("shows dashes for missing values", () => {
    renderCard({ capabilities: { canEditQuality: false } }, {});
    expect(screen.getAllByText("-")).toHaveLength(5);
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
        review_due_date: "2026-05-04T12:00:00Z",
        quality_notes: "Checked by legal",
      },
    );
    expect(screen.getByText("owner-9")).toBeInTheDocument();
    expect(screen.getByText("rev-9")).toBeInTheDocument();
    expect(screen.getByText("high")).toBeInTheDocument();
    expect(
      screen.getByText(new Date("2026-05-04T12:00:00Z").toLocaleDateString()),
    ).toBeInTheDocument();
    expect(screen.getByText("qualityStates.verified")).toBeInTheDocument();
    expect(screen.getByText("Checked by legal")).toBeInTheDocument();
  });
});
