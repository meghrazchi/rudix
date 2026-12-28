import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/components/admin/portability/FullExportSection", () => ({
  FullExportSection: () => <div>full export loaded</div>,
}));
vi.mock("@/components/admin/portability/OrgImportWizard", () => ({
  OrgImportWizard: () => <div>import wizard loaded</div>,
}));

import {
  FullExportSection,
  OrgImportWizard,
} from "@/components/admin/portability/PortabilitySectionsLazy";

describe("PortabilitySectionsLazy", () => {
  it("loads the full export section and the import wizard on demand", async () => {
    render(
      <>
        <FullExportSection />
        <OrgImportWizard />
      </>,
    );
    expect(await screen.findByText("full export loaded")).toBeInTheDocument();
    expect(await screen.findByText("import wizard loaded")).toBeInTheDocument();
  });
});
