import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ highlight: "" }));

vi.mock("next-intl", () => ({
  useTranslations: (namespace: string) => (key: string) => {
    if (namespace === "public.product.hero" && key === "titleHighlight") {
      return mocks.highlight;
    }
    if (namespace === "public.product.hero" && key === "title") {
      return "The Infrastructure for High-Fidelity Document Intelligence";
    }
    return `${namespace}.${key}`;
  },
}));

import { ProductHero } from "@/components/public/product/ProductHero";
import { resolvePublicSiteLinks } from "@/lib/public-site/links";

const TITLE = "The Infrastructure for High-Fidelity Document Intelligence";

function renderHero(highlight: string) {
  mocks.highlight = highlight;
  return render(<ProductHero links={resolvePublicSiteLinks()} />);
}

describe("ProductHero title highlight", () => {
  it("wraps the highlighted phrase in an accent span", () => {
    renderHero("High-Fidelity");
    const heading = screen.getByRole("heading", { level: 1 });
    const span = heading.querySelector("span.text-site-accent");
    expect(span).toHaveTextContent("High-Fidelity");
    expect(heading.textContent).toBe(TITLE);
  });

  it("renders the plain title when the highlight is empty", () => {
    renderHero("");
    const heading = screen.getByRole("heading", { level: 1 });
    expect(heading.querySelector("span")).toBeNull();
    expect(heading).toHaveTextContent(TITLE);
  });

  it("renders the plain title when the highlight is not part of it", () => {
    renderHero("Not in the title");
    const heading = screen.getByRole("heading", { level: 1 });
    expect(heading.querySelector("span")).toBeNull();
    expect(heading).toHaveTextContent(TITLE);
  });
});
