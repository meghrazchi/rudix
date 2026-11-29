import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ChatScopeController } from "@/components/chat/hooks/useChatScope";
import type { ChatSessionController } from "@/components/chat/hooks/useChatSession";
import type { ChatSettingsController } from "@/components/chat/hooks/useChatSettings";
import { useChatSubmit } from "@/components/chat/hooks/useChatSubmit";
import { createAgentRun } from "@/lib/api/agent";
import { ApiClientError } from "@/lib/api/errors";

const stream = vi.hoisted(() => ({
  options: null as null | {
    onCompleted: (response: unknown, context: unknown) => Promise<void>;
  },
  send: vi.fn(),
}));

vi.mock("@/components/chat/hooks/useChatStream", () => ({
  useChatStream: (options: NonNullable<typeof stream.options>) => {
    stream.options = options;
    return {
      send: stream.send,
      isPending: false,
      httpPending: false,
      error: null,
      wsError: null,
      phaseLabel: null,
    };
  },
}));

vi.mock("@/lib/api/agent", () => ({ createAgentRun: vi.fn() }));

vi.mock("@/lib/analytics", () => ({
  trackActivationEvent: vi.fn(),
  trackFeatureEvent: vi.fn(),
}));

function setup(
  options: {
    activeSessionId?: string | null;
    scopeMode?: string;
    documentIds?: string[];
    agenticMode?: boolean;
    question?: string;
    hasDocuments?: boolean;
    createSession?: () => Promise<unknown>;
  } = {},
) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const setQuestion = vi.fn();
  const session = {
    activeSessionId: options.activeSessionId ?? null,
    setActiveSessionId: vi.fn(),
    setThreadsBySession: vi.fn(),
    setSelectedResponseMessageId: vi.fn(),
    setPendingQuestion: vi.fn(),
    setSubmitRequestId: vi.fn(),
    createSessionMutation: {
      isPending: false,
      error: null,
      mutateAsync: vi.fn(
        options.createSession ?? (async () => ({ session_id: "new-session" })),
      ),
    },
  };
  const scope = {
    scopeMode: options.scopeMode ?? "all",
    effectiveDocumentIds: options.documentIds ?? [],
    hasAvailableDocuments: options.hasDocuments ?? true,
    requiresUploadedDocuments: true,
    isScopeInvalid: false,
    indexedDocumentsQuery: { isError: false, isLoading: false },
    buildScopeLabel: () => "scope label",
    buildSourceScopePayload: () => null,
  };
  const settings = {
    topK: 4,
    rerank: true,
    agenticMode: options.agenticMode ?? false,
    setAgenticMode: vi.fn(),
    answerLanguage: "auto",
  };
  const view = renderHook(
    () =>
      useChatSubmit({
        question: options.question ?? "  What changed?  ",
        setQuestion,
        scope: scope as unknown as ChatScopeController,
        settings: settings as unknown as ChatSettingsController,
        session: session as unknown as ChatSessionController,
      }),
    { wrapper },
  );
  return { ...view, session, settings, setQuestion };
}

function featureError(code: "feature_not_available" | "forbidden") {
  return new ApiClientError({
    status: 403,
    code,
    message: code,
    details: null,
    requestId: "req-agent-1",
    userMessage: code,
    actionMessage: null,
    retryable: false,
  });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("useChatSubmit completion", () => {
  it("files an answer without any session id under the draft thread", async () => {
    const { session } = setup();
    await act(async () => {
      await stream.options!.onCompleted(
        {
          chat_session_id: null,
          message_id: "m-1",
          answer: "Yes",
          citations: [],
          created_at: "2026-05-14T10:00:00Z",
        },
        { question: "Q", sessionId: null, scopeLabel: null },
      );
    });

    const update = session.setThreadsBySession.mock.calls[0][0] as (
      previous: Record<string, unknown[]>,
    ) => Record<string, unknown[]>;
    const next = update({});
    expect(Object.keys(next)).toEqual(["__draft__"]);
    expect(next.__draft__).toHaveLength(1);
    expect(session.setActiveSessionId).toHaveBeenCalledWith(null);
    expect(session.setSelectedResponseMessageId).toHaveBeenCalledWith("m-1");
  });
});

describe("useChatSubmit guards and failures", () => {
  it("ignores a blank question", async () => {
    const { result, session } = setup({ question: "    " });
    await act(async () => {
      await result.current.submitQuestion();
    });
    expect(session.setPendingQuestion).not.toHaveBeenCalled();
    expect(stream.send).not.toHaveBeenCalled();
    expect(result.current.isComposerDisabled).toBe(true);
  });

  it("restores the question when the session cannot be created", async () => {
    const { result, session, setQuestion } = setup({
      createSession: async () => {
        throw { requestId: "req-create-1" };
      },
    });
    await act(async () => {
      await result.current.submitQuestion();
    });
    expect(session.setSubmitRequestId).toHaveBeenLastCalledWith("req-create-1");
    expect(session.setPendingQuestion).toHaveBeenLastCalledWith(null);
    expect(setQuestion.mock.calls).toEqual([[""], ["What changed?"]]);
    expect(stream.send).not.toHaveBeenCalled();
  });

  it("leaves the composer alone when a regeneration cannot start", async () => {
    const { result, setQuestion } = setup({
      createSession: async () => {
        throw new Error("down");
      },
    });
    await act(async () => {
      await result.current.submitQuestionText("Again?", false);
    });
    expect(setQuestion).not.toHaveBeenCalled();
    expect(stream.send).not.toHaveBeenCalled();
  });

  it("keeps the composer on a send error during regeneration", async () => {
    const { result, session, setQuestion } = setup({ activeSessionId: "s-1" });
    await act(async () => {
      await result.current.submitQuestionText("Again?", false);
    });
    const [, mutateOptions] = stream.send.mock.calls[0];
    act(() => mutateOptions.onError({ request_id: "req-send-1" }));
    expect(session.setSubmitRequestId).toHaveBeenLastCalledWith("req-send-1");
    expect(session.setPendingQuestion).toHaveBeenLastCalledWith(null);
    expect(setQuestion).not.toHaveBeenCalled();
  });
});

describe("useChatSubmit agentic mode", () => {
  it("omits document ids for a collection scope", async () => {
    vi.mocked(createAgentRun).mockResolvedValue({
      run: { run_id: "run-1", status: "completed", outcome: null, error: null },
    } as unknown as Awaited<ReturnType<typeof createAgentRun>>);
    const { result, session } = setup({
      agenticMode: true,
      scopeMode: "collection",
      documentIds: ["d1"],
    });
    await act(async () => {
      await result.current.submitQuestion();
    });
    expect(vi.mocked(createAgentRun).mock.calls[0][0].request).toMatchObject({
      document_ids: undefined,
      top_k: 4,
    });
    expect(session.setSelectedResponseMessageId).toHaveBeenCalledWith("run-1");
    expect(stream.send).not.toHaveBeenCalled();
  });

  it("falls back to the standard query when the agent feature is off", async () => {
    vi.mocked(createAgentRun).mockRejectedValue(
      featureError("feature_not_available"),
    );
    const { result, settings, session } = setup({
      agenticMode: true,
      activeSessionId: "s-1",
      documentIds: ["d1"],
    });
    await act(async () => {
      await result.current.submitQuestion();
    });
    expect(settings.setAgenticMode).toHaveBeenCalledWith(false);
    expect(session.setSubmitRequestId).toHaveBeenLastCalledWith(null);
    expect(stream.send).toHaveBeenCalledTimes(1);
    expect(stream.send.mock.calls[0][0]).toMatchObject({
      question: "What changed?",
      chat_session_id: "s-1",
      document_ids: ["d1"],
      _scopeLabel: "scope label",
    });
    await waitFor(() =>
      expect(result.current.agentRunMutation.error).toBeNull(),
    );
  });

  it("does not restore the composer for a failed agent regeneration", async () => {
    vi.mocked(createAgentRun).mockRejectedValue(featureError("forbidden"));
    const { result, session, setQuestion } = setup({ agenticMode: true });
    await act(async () => {
      await result.current.submitQuestionText("Again?", false);
    });
    expect(session.setSubmitRequestId).toHaveBeenLastCalledWith("req-agent-1");
    expect(session.setPendingQuestion).toHaveBeenLastCalledWith(null);
    expect(setQuestion).not.toHaveBeenCalled();
    expect(stream.send).not.toHaveBeenCalled();
    await waitFor(() => expect(result.current.composerForbidden).toBe(true));
  });
});
