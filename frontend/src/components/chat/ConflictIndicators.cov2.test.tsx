import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  agreementLevelClass,
  agreementLevelLabel,
  ConflictSourceComparison,
  ConflictWarningCard,
} from "@/components/chat/ConflictIndicators";
import type { ChatCitationResponse } from "@/lib/api/chat";

const t = ((key: string) => key) as never;

describe("agreement level helpers", () => {
  it("maps each level to a label key and style", () => {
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

describe("ConflictWarningCard variants", () => {
  it("renders nothing when no conflict was detected", () => {
    const { container } = render(
      <ConflictWarningCard
        conflictDetected={false}
        agreementLevel="full"
        conflictSummary="hidden"
        preferredDocumentIds={["a"]}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("omits summary and preferred ids when absent", () => {
    render(
      <ConflictWarningCard
        conflictDetected
        agreementLevel="partial"
        conflictSummary={null}
        preferredDocumentIds={[]}
      />,
    );
    expect(screen.getByText("Source conflict detected")).toBeInTheDocument();
    expect(screen.queryByText(/Preferred source IDs/)).toBeNull();
  });
});

describe("ConflictSourceComparison variants", () => {
  it("renders nothing when no conflict was detected", () => {
    const { container } = render(
      <ConflictSourceComparison
        conflictDetected={false}
        agreementLevel="full"
        conflictSummary={null}
        preferredDocumentIds={[]}
        citations={[]}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("falls back to generic labels when filename and snippet are missing", () => {
    const citations = [
      {
        document_id: "doc-a",
        chunk_id: "c-a",
        filename: null,
        text_snippet: null,
      },
      {
        document_id: "doc-b",
        chunk_id: "c-b",
        filename: null,
        text_snippet: null,
        conflict_status: "conflicting",
      },
    ] as unknown as ChatCitationResponse[];
    render(
      <ConflictSourceComparison
        conflictDetected
        agreementLevel="conflicting"
        conflictSummary="Summary text"
        preferredDocumentIds={["doc-a"]}
        citations={citations}
      />,
    );
    expect(screen.getByText("Summary text")).toBeInTheDocument();
    expect(screen.getAllByText("Document")).toHaveLength(2);
    expect(screen.getAllByText("No snippet available.")).toHaveLength(2);
  });

  it("omits the summary when none is provided", () => {
    render(
      <ConflictSourceComparison
        conflictDetected
        agreementLevel="full"
        conflictSummary={null}
        preferredDocumentIds={[]}
        citations={[]}
      />,
    );
    expect(screen.queryByText("Summary text")).toBeNull();
  });
});
