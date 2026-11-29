import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ChatScopeController } from "@/components/chat/hooks/useChatScope";
import type { ChatSessionController } from "@/components/chat/hooks/useChatSession";
import type { ChatSettingsController } from "@/components/chat/hooks/useChatSettings";
import { useChatSubmit } from "@/components/chat/hooks/useChatSubmit";

const stream = vi.hoisted(() => ({ send: vi.fn() }));

vi.mock("@/components/chat/hooks/useChatStream", () => ({
  useChatStream: () => ({
    send: stream.send,
    isPending: false,
    httpPending: false,
    error: null,
    wsError: null,
    phaseLabel: null,
  }),
}));

vi.mock("@/lib/api/agent", () => ({ createAgentRun: vi.fn() }));

vi.mock("@/lib/analytics", () => ({
  trackActivationEvent: vi.fn(),
  trackFeatureEvent: vi.fn(),
}));

function setup(isLoadingDocuments: boolean) {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const session = {
    activeSessionId: "s-1",
    setActiveSessionId: vi.fn(),
    setThreadsBySession: vi.fn(),
    setSelectedResponseMessageId: vi.fn(),
    setPendingQuestion: vi.fn(),
    setSubmitRequestId: vi.fn(),
    createSessionMutation: {
      isPending: false,
      error: null,
      mutateAsync: vi.fn(),
    },
  };
  const scope = {
    scopeMode: "all",
    effectiveDocumentIds: [],
    hasAvailableDocuments: false,
    requiresUploadedDocuments: true,
    isScopeInvalid: false,
    indexedDocumentsQuery: { isError: false, isLoading: isLoadingDocuments },
    buildScopeLabel: () => null,
    buildSourceScopePayload: () => null,
  };
  const settings = {
    topK: 4,
    rerank: true,
    agenticMode: false,
    setAgenticMode: vi.fn(),
    answerLanguage: "auto",
  };
  const view = renderHook(
    () =>
      useChatSubmit({
        question: "What changed?",
        setQuestion: vi.fn(),
        scope: scope as unknown as ChatScopeController,
        settings: settings as unknown as ChatSettingsController,
        session: session as unknown as ChatSessionController,
      }),
    { wrapper },
  );
  return { ...view, session };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("useChatSubmit without available documents", () => {
  it("does not send once the document list is known to be empty", async () => {
    const { result, session } = setup(false);
    await act(async () => {
      await result.current.submitQuestion();
    });
    expect(session.setPendingQuestion).not.toHaveBeenCalled();
    expect(stream.send).not.toHaveBeenCalled();
  });

  it("still sends while the document list is loading", async () => {
    const { result } = setup(true);
    await act(async () => {
      await result.current.submitQuestion();
    });
    expect(stream.send).toHaveBeenCalledTimes(1);
  });
});
