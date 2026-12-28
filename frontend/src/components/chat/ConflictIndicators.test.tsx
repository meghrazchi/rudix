import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  agreementLevelClass,
  agreementLevelLabel,
  ConflictWarningCard,
} from "@/components/chat/ConflictIndicators";

type Response = Parameters<typeof ConflictWarningCard>[0]["response"];

function response(over: Partial<Response> = {}): Response {
  return {
    agreement_level: "conflicting",
    conflict_detected: true,
    conflict_summary: null,
    preferred_document_ids: [],
    conflicting_document_ids: [],
    citations: [
      { document_id: "doc-a", chunk_id: "a", filename: "policy-a.pdf" },
      { document_id: "doc-b", chunk_id: "b", filename: null },
    ] as Response["citations"],
    ...over,
  };
}

describe("agreement level helpers", () => {
  it("maps each level to a label key and style", () => {
    const t = ((key: string) => key) as never;
    expect(agreementLevelLabel("full", t)).toBe("conflict.level.full");
    expect(agreementLevelLabel("partial", t)).toBe("conflict.level.partial");
    expect(agreementLevelLabel("conflicting", t)).toBe(
      "conflict.level.conflicting",
    );
    expect(agreementLevelClass("conflicting")).toContain("text-app-danger");
    expect(agreementLevelClass("partial")).toContain("text-app-warning");
    expect(agreementLevelClass("full")).toContain("text-app-success");
  });
});

describe("ConflictWarningCard", () => {
  it("names the files that disagree and opens the sentence in them", async () => {
    const onOpen = vi.fn();
    render(
      <ConflictWarningCard
        onOpen={onOpen}
        response={response({
          conflict_summary: "One file says 20 days, the other 30.",
          preferred_document_ids: ["doc-a"],
          conflicting_document_ids: ["doc-a", "doc-b"],
        })}
      />,
    );
    expect(
      screen.getByText("Your files do not agree on this"),
    ).toBeInTheDocument();
    expect(screen.getByText(/20 days, the other 30/)).toBeInTheDocument();
    expect(screen.queryByText(/check which one applies/)).toBeNull();
    // The file the answer follows is not repeated among the others.
    expect(screen.getAllByRole("button")).toHaveLength(2);
    await userEvent.click(screen.getByRole("button", { name: "Document" }));
    expect(onOpen).toHaveBeenCalledWith(1);
  });

  it("says what to do when no file is more reliable", () => {
    render(
      <ConflictWarningCard
        onOpen={vi.fn()}
        response={response({ agreement_level: "partial" })}
      />,
    );
    expect(
      screen.getByText("Your files agree on this only in part"),
    ).toBeInTheDocument();
    expect(screen.getByText(/check which one applies/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("renders nothing when no conflict was detected", () => {
    const { container } = render(
      <ConflictWarningCard
        onOpen={vi.fn()}
        response={response({ conflict_detected: false })}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
