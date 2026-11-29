import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AdminMCPRoutePage from "./admin/mcp/page";
import RagPipelineRoute from "./rag-pipeline/page";

vi.mock("@/components/admin/AdminMCPPage", () => ({
  AdminMCPPage: () => <div>mcp admin screen</div>,
}));
vi.mock("@/components/pipeline/RagPipelinePage", () => ({
  RagPipelinePage: () => <div>rag pipeline screen</div>,
}));

describe("app route pages", () => {
  it("mounts the MCP administration screen", () => {
    render(<AdminMCPRoutePage />);
    expect(screen.getByText("mcp admin screen")).toBeInTheDocument();
  });

  it("mounts the RAG pipeline screen", () => {
    render(<RagPipelineRoute />);
    expect(screen.getByText("rag pipeline screen")).toBeInTheDocument();
  });
});
