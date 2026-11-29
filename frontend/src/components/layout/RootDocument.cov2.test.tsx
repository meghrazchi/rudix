import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/script", () => ({
  default: ({ src, strategy }: { src: string; strategy: string }) => (
    <script async src={src} data-strategy={strategy} />
  ),
}));

vi.mock("@/lib/runtime-config", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/runtime-config")>()),
  getFrontendRuntimeConfigErrors: () => [],
}));

import { RootDocument } from "./RootDocument";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("RootDocument runtime config source", () => {
  it("loads the request-time runtime config script in request mode", () => {
    vi.stubEnv("NEXT_PUBLIC_RUNTIME_CONFIG_SOURCE", "request");
    const html = renderToStaticMarkup(
      <RootDocument locale="en" messages={{}}>
        <p>child</p>
      </RootDocument>,
    );
    expect(html).toContain('src="/runtime-config.js"');
    expect(html).toContain('data-strategy="beforeInteractive"');
    expect(html).toContain("<p>child</p>");
  });

  it("keeps the head free of the script in build mode", () => {
    vi.stubEnv("NEXT_PUBLIC_RUNTIME_CONFIG_SOURCE", "build");
    const html = renderToStaticMarkup(
      <RootDocument locale="en" messages={{}}>
        <p>child</p>
      </RootDocument>,
    );
    expect(html).not.toContain("/runtime-config.js");
  });
});
