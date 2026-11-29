import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  ConnectorIngestionStatusBadge,
  ConnectorIngestionStatusRow,
  type ConnectorFileStatus,
} from "@/components/connectors/ConnectorIngestionStatusBadge";

const LABELS: Array<[ConnectorFileStatus, string, string]> = [
  ["pending_scan", "Pending scan", "bg-yellow-100"],
  ["infected", "Infected", "bg-red-100"],
  ["extraction_failed", "Extraction failed", "bg-red-100"],
  ["ocr_applied", "OCR applied", "bg-teal-100"],
  ["skipped", "Skipped", "bg-gray-100"],
  ["unsupported", "Unsupported", "bg-gray-100"],
  ["uploaded", "Uploaded", "bg-blue-100"],
  ["processing", "Processing", "bg-blue-100"],
  ["indexed", "Indexed", "bg-green-100"],
  ["failed", "Failed", "bg-red-100"],
  ["quarantined", "Quarantined", "bg-orange-100"],
  ["blocked", "Blocked", "bg-orange-100"],
  ["delete_requested", "Delete requested", "bg-gray-100"],
  ["deleting", "Deleting", "bg-gray-100"],
  ["deleted", "Deleted", "bg-gray-100"],
  ["retained_by_policy", "Retained", "bg-indigo-100"],
];

describe("ConnectorIngestionStatusBadge", () => {
  it.each(LABELS)("renders %s as %s", (status, label, colorClass) => {
    render(<ConnectorIngestionStatusBadge status={status} />);
    const badge = screen.getByText(label);
    expect(badge).toHaveClass(colorClass);
    expect(badge.getAttribute("title")).toBeTruthy();
  });

  it("falls back to Unknown for an unrecognised status", () => {
    render(<ConnectorIngestionStatusBadge status="teleported" />);
    expect(screen.getByText("Unknown")).toHaveAttribute(
      "title",
      "Status is not recognised.",
    );
  });

  it("can omit the tooltip and accepts extra classes", () => {
    render(
      <ConnectorIngestionStatusBadge
        status="indexed"
        showTooltip={false}
        className="ml-2"
      />,
    );
    const badge = screen.getByText("Indexed");
    expect(badge).not.toHaveAttribute("title");
    expect(badge).toHaveClass("ml-2");
  });
});

describe("ConnectorIngestionStatusRow", () => {
  it.each(["infected", "extraction_failed", "failed", "blocked"])(
    "shows the error message for the terminal status %s",
    (status) => {
      render(
        <ConnectorIngestionStatusRow
          status={status}
          errorMessage="scanner said no"
        />,
      );
      expect(screen.getByText("Error")).toBeInTheDocument();
      expect(screen.getByText("scanner said no")).toBeInTheDocument();
    },
  );

  it("hides the error message for a non-terminal status", () => {
    const { container } = render(
      <ConnectorIngestionStatusRow
        status="processing"
        errorMessage="stale message"
        className="pt-4"
      />,
    );
    expect(screen.getByText("Processing")).toBeInTheDocument();
    expect(screen.queryByText("stale message")).not.toBeInTheDocument();
    expect(container.firstElementChild).toHaveClass("pt-4");
  });

  it("hides the error block when there is no message", () => {
    render(<ConnectorIngestionStatusRow status="failed" errorMessage={null} />);
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.queryByText("Error")).not.toBeInTheDocument();
  });
});
