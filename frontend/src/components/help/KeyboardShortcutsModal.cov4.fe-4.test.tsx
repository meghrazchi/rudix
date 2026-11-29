// @vitest-environment node
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { KeyboardShortcutsModal } from "@/components/help/KeyboardShortcutsModal";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("KeyboardShortcutsModal without a navigator", () => {
  it("falls back to the Ctrl modifier during server rendering", () => {
    vi.stubGlobal("navigator", undefined);

    const html = renderToStaticMarkup(
      <KeyboardShortcutsModal isOpen onClose={() => {}} />,
    );

    expect(html).toContain(">Ctrl</kbd>");
    expect(html).not.toContain("⌘");
  });
});
