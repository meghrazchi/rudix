import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/components/collections/CollectionsPage", () => ({
  CollectionsPage: () => <div>collections-page</div>,
}));
vi.mock("@/components/graph/GraphExplorerPage", () => ({
  GraphExplorerPage: () => <div>graph-page</div>,
}));
vi.mock("@/components/verified-answers/KnowledgePage", () => ({
  KnowledgePage: () => <div>knowledge-page</div>,
}));
vi.mock("@/components/chat/SharedSessionPage", () => ({
  SharedSessionPage: ({ token }: { token: string }) => (
    <div>shared-session:{token}</div>
  ),
}));

import SharedSessionRoutePage from "./(app)/chat/shared/[token]/page";
import CollectionsRoute from "./(app)/collections/page";
import GraphRoutePage from "./(app)/graph/page";
import KnowledgeRoutePage, {
  metadata as knowledgeMetadata,
} from "./(app)/knowledge/page";
import { generateMetadata as acceptableUseMetadata } from "./[locale]/(public)/legal/acceptable-use/page";
import { generateMetadata as termsMetadata } from "./[locale]/(public)/legal/terms/page";
import robots from "./robots";
import sitemap from "./sitemap";

describe("authenticated route pages", () => {
  it.each([
    ["collections", CollectionsRoute, "collections-page"],
    ["graph", GraphRoutePage, "graph-page"],
    ["knowledge", KnowledgeRoutePage, "knowledge-page"],
  ])("renders the %s route component", (_name, Page, text) => {
    render(<Page />);
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("sets the knowledge page title", () => {
    expect(knowledgeMetadata).toEqual({ title: "Knowledge Base" });
  });

  it("passes the awaited share token to the shared session page", async () => {
    const element = await SharedSessionRoutePage({
      params: Promise.resolve({ token: "tok-123" }),
    });
    render(element);
    expect(screen.getByText("shared-session:tok-123")).toBeInTheDocument();
  });
});

describe("legal page metadata", () => {
  it("builds localized acceptable-use metadata", async () => {
    const metadata = await acceptableUseMetadata({
      params: Promise.resolve({ locale: "en" }),
    });
    expect(String(metadata.alternates?.canonical)).toContain(
      "/legal/acceptable-use",
    );
  });

  it("builds localized terms metadata", async () => {
    const metadata = await termsMetadata({
      params: Promise.resolve({ locale: "en" }),
    });
    expect(String(metadata.alternates?.canonical)).toContain("/legal/terms");
  });
});

describe("robots and sitemap", () => {
  it("disallows private app routes for every crawler and links the sitemap", () => {
    const result = robots();
    const rules = Array.isArray(result.rules) ? result.rules : [result.rules];
    expect(rules).toHaveLength(2);
    for (const rule of rules) {
      expect(rule.allow).toBe("/");
      expect(rule.disallow).toEqual(
        expect.arrayContaining([
          "/admin",
          "/chat",
          "/*/login",
          "/*/sso/callback",
        ]),
      );
    }
    expect(rules[1].userAgent).toEqual(
      expect.arrayContaining(["GPTBot", "ClaudeBot"]),
    );
    expect(result.sitemap).toMatch(/\/sitemap\.xml$/);
  });

  it("lists public pages in the sitemap", () => {
    const entries = sitemap();
    expect(entries.length).toBeGreaterThan(10);
    expect(entries.some((entry) => entry.url.includes("/legal/terms"))).toBe(
      true,
    );
  });
});
