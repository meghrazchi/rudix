import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import RagPipelineRoute from "./rag-pipeline/page";

vi.mock("@/components/pipeline/RagPipelinePage", () => ({
  RagPipelinePage: () => <div>rag pipeline screen</div>,
}));

describe("app route pages", () => {
  it("mounts the RAG pipeline screen", () => {
    render(<RagPipelineRoute />);
    expect(screen.getByText("rag pipeline screen")).toBeInTheDocument();
  });
});
