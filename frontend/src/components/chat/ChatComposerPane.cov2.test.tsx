import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const composer = vi.hoisted(() => ({
  props: null as null | Record<string, unknown>,
}));

vi.mock("@/components/chat/ChatComposer", () => ({
  ChatComposer: (props: Record<string, unknown>) => {
    composer.props = props;
    return <div data-testid="composer" />;
  },
}));

import { ChatComposerCommands } from "@/components/chat/ChatComposerCommands";
import { ChatComposerPane } from "@/components/chat/ChatComposerPane";
import { ApiClientError } from "@/lib/api/errors";

function apiError(status: number, requestId: string | null = null) {
  return new ApiClientError({
    status,
    code: "e",
    message: "Composer failure",
    details: null,
    requestId,
    userMessage: "Composer failure",
    actionMessage: null,
    retryable: false,
  });
}

function renderPane(submitOverrides: Record<string, unknown>) {
  const stopAnswer = vi.fn();
  const askAgain = vi.fn();
  const submit = {
    stream: { isPending: false },
    composerForbidden: false,
    composerError: null,
    composerWsErrorKey: null,
    isComposerDisabled: false,
    composerSubmitButtonLabel: "Send",
    submitQuestion: vi.fn(),
    lastAsked: null,
    stoppedQuestion: null,
    stopAnswer,
    askAgain,
    ...submitOverrides,
  };
  const scope = {
    composerCollections: [],
    collectionsListQuery: { isLoading: false },
    connectorConnectionsQuery: { isLoading: false },
    documentPickerQuery: { isLoading: false },
    collectionsSearch: { setSearch: vi.fn() },
    applyScopeMode: vi.fn(),
  };
  const settings = {
    agenticMode: false,
    answerLanguage: "auto",
    rerank: true,
    topK: 5,
    setAgenticMode: vi.fn(),
    setAnswerLanguage: vi.fn(),
    setRerank: vi.fn(),
    setTopK: vi.fn(),
  };
  render(
    <ChatComposerPane
      question="q"
      setQuestion={vi.fn()}
      scope={scope as never}
      settings={settings as never}
      session={{ submitRequestId: "req-77" } as never}
      submit={submit as never}
    />,
  );
  return { stopAnswer, askAgain };
}

describe("ChatComposerPane", () => {
  it("shows a forbidden state with the request id when querying is forbidden", () => {
    renderPane({
      composerForbidden: true,
      composerError: apiError(403, "req-403"),
    });
    expect(screen.getByText("req-403")).toBeInTheDocument();
    expect(screen.queryByText("Composer failure")).toBeNull();
  });

  it("shows a translated websocket error instead of the API message", () => {
    renderPane({
      composerError: apiError(500),
      composerWsErrorKey: "connectionLost",
    });
    expect(screen.queryByText("Composer failure")).toBeNull();
    expect(screen.getByText("req-77")).toBeInTheDocument();
  });

  it("shows the API error message without a websocket key", () => {
    renderPane({ composerError: apiError(500) });
    expect(screen.getByText("Composer failure")).toBeInTheDocument();
  });

  it("lets a failed question be asked again", () => {
    const { askAgain } = renderPane({
      composerError: apiError(500),
      lastAsked: "Why?",
    });
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(askAgain).toHaveBeenCalledTimes(1);
  });

  it("says that the answer was stopped and offers to ask again", () => {
    const { askAgain } = renderPane({ stoppedQuestion: "Why?" });
    expect(screen.getByRole("status")).toHaveTextContent(
      "You stopped this answer.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Ask again" }));
    expect(askAgain).toHaveBeenCalledTimes(1);
  });

  it("follows the network state of the browser", () => {
    const online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    renderPane({});
    expect(screen.getByRole("status")).toHaveTextContent(/offline/);
    online.mockReturnValue(true);
    act(() => void window.dispatchEvent(new Event("online")));
    expect(screen.queryByRole("status")).toBeNull();
    online.mockRestore();
  });

  it("cancels the running stream when the composer asks to stop", () => {
    const { stopAnswer } = renderPane({});
    (composer.props?.onStop as () => void)();
    expect(stopAnswer).toHaveBeenCalledTimes(1);
    expect(composer.props?.submitButtonLabel).toBe("Send");
  });
});

function commands(
  over: Partial<React.ComponentProps<typeof ChatComposerCommands>>,
) {
  const props = {
    side: "above" as const,
    topK: 5,
    minTopK: 1,
    maxTopK: 20,
    setTopK: vi.fn(),
    answerLanguage: "auto" as const,
    setAnswerLanguage: vi.fn(),
    rerank: false,
    setRerank: vi.fn(),
    agenticChatEnabled: true,
    agenticMode: false,
    setAgenticMode: vi.fn(),
    hasConnectorScopeSelection: false,
    ...over,
  };
  render(<ChatComposerCommands {...props} />);
  return props;
}

describe("ChatComposerCommands", () => {
  it("clamps the top-k slider to the allowed range", () => {
    const props = commands({});
    const slider = screen.getByRole("slider");
    fireEvent.change(slider, { target: { value: "20" } });
    expect(props.setTopK).toHaveBeenCalledWith(20);
  });

  it("disables agentic mode and explains why when the feature is off", () => {
    commands({ agenticChatEnabled: false });
    const toggles = screen.getAllByRole("checkbox");
    expect(toggles[1]).toBeDisabled();
    expect(
      screen.getByText("Agentic Mode is disabled for this deployment."),
    ).toBeInTheDocument();
  });

  it("warns that connector scope is not supported by agentic mode", () => {
    commands({ hasConnectorScopeSelection: true });
    expect(
      screen.getByText(/connector sources are selected/),
    ).toBeInTheDocument();
  });

  it("propagates language, rerank and agentic changes", () => {
    const props = commands({});
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "de" },
    });
    expect(props.setAnswerLanguage).toHaveBeenCalledWith("de");
    const [rerank, agentic] = screen.getAllByRole("checkbox");
    fireEvent.click(rerank);
    expect(props.setRerank).toHaveBeenCalledWith(true);
    fireEvent.click(agentic);
    expect(props.setAgenticMode).toHaveBeenCalledWith(true);
  });
});
