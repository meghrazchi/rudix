import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { stub } = await vi.hoisted(async () => {
  const { createElement } = await import("react");
  return {
    stub: (id: string) => () => createElement("div", { "data-testid": id }),
  };
});

vi.mock("@/components/documents/DocumentsPage", () => ({
  DocumentsPage: stub("documents"),
}));
vi.mock("@/components/documents/DocumentDetailPage", () => ({
  DocumentDetailPage: ({ documentId }: { documentId: string }) => (
    <div data-testid="detail">{documentId}</div>
  ),
}));

import DocumentsRoutePage from "./(app)/documents/page";
import DocumentDetailRoutePage from "./(app)/documents/[documentId]/page";

describe("thin app route pages", () => {
  it.each([["documents", DocumentsRoutePage]])(
    "renders the %s route component",
    (id, Page) => {
      render(<Page />);
      expect(screen.getByTestId(id)).toBeInTheDocument();
    },
  );

  it("passes the awaited documentId to the detail page", async () => {
    const element = await DocumentDetailRoutePage({
      params: Promise.resolve({ documentId: "doc-42" }),
    });
    render(element);
    expect(screen.getByTestId("detail")).toHaveTextContent("doc-42");
    expect(element.key).toBe("doc-42");
  });
});
