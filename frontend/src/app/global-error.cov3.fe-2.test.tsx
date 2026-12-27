import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import GlobalError from "./global-error";

vi.mock("@/lib/observability", () => ({
  addFrontendBreadcrumb: vi.fn(),
  captureFrontendException: vi.fn(() => Promise.resolve()),
}));
vi.mock("@/app/globals.css", () => ({}));

describe("GlobalError without a document", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    document.documentElement.lang = "";
  });

  it("renders the default locale on the server", () => {
    document.documentElement.lang = "de";
    vi.stubGlobal("document", undefined);

    const markup = renderToStaticMarkup(
      <GlobalError error={new Error("boom")} reset={() => {}} />,
    );

    expect(markup).toContain('lang="en');
    expect(markup).toContain('dir="ltr"');
    expect(markup).toContain("This page could not be shown");
    // No digest, so no reference line; the raw message is never shown.
    expect(markup).not.toContain("font-mono");
    expect(markup).not.toContain("boom");
  });
});
