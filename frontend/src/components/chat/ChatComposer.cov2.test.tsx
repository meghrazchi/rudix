import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  direction: "ltr" as "ltr" | "rtl",
  selector: null as null | Record<string, unknown>,
}));

vi.mock("@/i18n/direction", () => ({
  getLocaleDirection: () => h.direction,
}));
vi.mock("@/components/chat/SourceScopeSelector", () => ({
  SourceScopeSelector: (props: Record<string, unknown>) => {
    h.selector = props;
    return <div data-testid="scope-selector">{String(props.triggerLabel)}</div>;
  },
}));

import { ChatComposer } from "@/components/chat/ChatComposer";

function baseProps(over: Record<string, unknown> = {}) {
  return {
    agenticChatEnabled: true,
    agenticMode: false,
    answerLanguage: "auto",
    disabled: false,
    hasConnectorScopeSelection: false,
    hasAvailableDocuments: true,
    isCollectionsLoading: false,
    isConnectorsLoading: false,
    isDocumentsLoading: false,
    indexedDocuments: [],
    totalIndexedDocuments: 7,
    maxTopK: 20,
    minTopK: 1,
    question: "",
    requiresUploadedDocuments: true,
    rerank: false,
    scopeMode: "all",
    scopeWarning: null,
    selectedCollectionIds: [],
    selectedConnectorConnectionIds: [],
    selectedProviderSourceIds: [],
    selectedDocumentIds: [],
    documentSearchQuery: "",
    collections: [],
    connectorConnections: [],
    onToggleCollection: vi.fn(),
    onToggleConnectorConnection: vi.fn(),
    onToggleDocument: vi.fn(),
    onToggleProviderSource: vi.fn(),
    setAgenticMode: vi.fn(),
    setAnswerLanguage: vi.fn(),
    setDocumentSearchQuery: vi.fn(),
    setQuestion: vi.fn(),
    setRerank: vi.fn(),
    setScopeMode: vi.fn(),
    setTopK: vi.fn(),
    submitButtonLabel: "Send",
    topK: 5,
    onSubmit: vi.fn(),
    ...over,
  };
}

function renderComposer(over: Record<string, unknown> = {}) {
  const props = baseProps(over);
  render(
    <ChatComposer
      {...(props as unknown as React.ComponentProps<typeof ChatComposer>)}
    />,
  );
  return props;
}

beforeEach(() => {
  h.direction = "ltr";
  h.selector = null;
});

describe("ChatComposer scope label", () => {
  it.each<[Record<string, unknown>, string]>([
    [{ scopeMode: "none" }, "Without documents"],
    [{ scopeMode: "collection" }, "collection"],
    [{ scopeMode: "collection", selectedCollectionIds: ["a", "b"] }, "2"],
    [{ scopeMode: "connectors" }, "connectors"],
    [
      {
        scopeMode: "connectors",
        selectedConnectorConnectionIds: ["c1"],
        selectedProviderSourceIds: ["p1", "p2"],
      },
      "3",
    ],
    [{ scopeMode: "documents" }, "documents"],
    [{ scopeMode: "documents", selectedDocumentIds: ["d1"] }, "1"],
    [{ scopeMode: "all" }, "7"],
  ])("labels %j", (over, fragment) => {
    renderComposer(over);
    expect(screen.getByTestId("scope-selector").textContent).toContain(
      fragment,
    );
  });

  it("describes documents with or without a last-updated date", () => {
    renderComposer();
    const subtitle = h.selector?.getDocumentSubtitle as (
      doc: unknown,
    ) => string;
    expect(subtitle({ chunk_count: 4, updated_at: "2026-05-01" })).toBe(
      `4 chunks • updated ${new Date("2026-05-01").toLocaleString()}`,
    );
    expect(subtitle({ chunk_count: 4, updated_at: null })).toBe("4 chunks");
  });
});

describe("ChatComposer behaviour", () => {
  it("follows the direction of the locale until something is typed", () => {
    h.direction = "rtl";
    renderComposer();
    expect(screen.getByRole("textbox")).toHaveAttribute("dir", "rtl");
  });

  it("submits on Enter, Cmd+Enter and on form submit", () => {
    const props = renderComposer({ question: "hello" });
    const box = screen.getByRole("textbox");
    fireEvent.keyDown(box, { key: "Enter", metaKey: true });
    expect(props.onSubmit).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(props.onSubmit).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    expect(props.onSubmit).toHaveBeenCalledTimes(2);
    fireEvent.submit(box.closest("form") as HTMLFormElement);
    expect(props.onSubmit).toHaveBeenCalledTimes(3);
  });

  it("does not send on Shift+Enter or while an input method is open", () => {
    const props = renderComposer({ question: "hello" });
    const box = screen.getByRole("textbox");
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    fireEvent.keyDown(box, { key: "Enter", isComposing: true });
    fireEvent.keyDown(box, { key: "a" });
    expect(props.onSubmit).not.toHaveBeenCalled();
  });

  it.each([{ disabled: true }, { isGenerating: true }])(
    "ignores Enter with %j",
    (over) => {
      const props = renderComposer({ question: "hello", ...over });
      fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
      expect(props.onSubmit).not.toHaveBeenCalled();
    },
  );

  it("shows why the chosen scope cannot be used", () => {
    renderComposer({ scopeWarning: "Select at least one collection." });
    expect(screen.getByRole("status")).toHaveTextContent(
      "Select at least one collection.",
    );
  });

  it("closes the settings on Escape or an outside click", () => {
    renderComposer();
    const button = screen.getByRole("button", { name: "Advanced settings" });
    const panel = () =>
      screen.queryByRole("group", { name: "Advanced settings" });
    fireEvent.click(button);
    fireEvent.pointerDown(panel()!);
    fireEvent.keyDown(document, { key: "a" });
    expect(panel()).toHaveClass("top-full");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(panel()).toBeNull();

    vi.spyOn(button, "getBoundingClientRect").mockReturnValue({
      top: 700,
      bottom: 736,
    } as DOMRect);
    fireEvent.click(button);
    expect(panel()).toHaveClass("bottom-full");
    fireEvent.pointerDown(document.body);
    expect(panel()).toBeNull();
  });

  it("shows the agentic-disabled hint and the way to add documents", () => {
    renderComposer({
      agenticChatEnabled: false,
      hasAvailableDocuments: false,
    });
    expect(screen.getByRole("link", { name: "Add documents" })).toHaveAttribute(
      "href",
      "/documents",
    );
    fireEvent.click(screen.getByRole("button", { name: "Advanced settings" }));
    expect(
      screen.getAllByText("Agentic Mode is disabled for this deployment.")
        .length,
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("textbox")).toBeDisabled();
  });

  it("swaps the send button for a stop button while generating", () => {
    const onStop = vi.fn();
    renderComposer({ isGenerating: true, onStop });
    fireEvent.click(screen.getByRole("button", { name: /stop/i }));
    expect(onStop).toHaveBeenCalledTimes(1);
  });

  it("grows the textarea height and scroll mode with the line count", () => {
    const lines = Array.from({ length: 12 }, (_, i) => `line ${i}`).join("\n");
    renderComposer({ question: lines });
    const box = screen.getByRole("textbox") as HTMLTextAreaElement;
    expect(box.style.height).toBe("264px");
    expect(box.style.overflowY).toBe("auto");
  });
});
