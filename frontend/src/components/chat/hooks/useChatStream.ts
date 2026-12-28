import { useEffect, useRef } from "react";

import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { CHAT_WEBSOCKET_ENABLED } from "@/components/chat/chat-types";
import {
  queryChat,
  type ChatQueryRequest,
  type ChatQueryResponse,
} from "@/lib/api/chat";
import { EMPTY_STREAMING_TEXT_STORE } from "@/lib/chat/streaming-text-store";
import { useChatWebSocket, type ChatWSPhase } from "@/lib/use-chat-websocket";

export type ChatStreamPayload = ChatQueryRequest & { _scopeLabel?: string };

export type ChatStreamContext = {
  question: string;
  sessionId: string | null;
  scopeLabel: string | null;
};

type ChatStreamOptions = {
  /** Called once with the final response, for both transports. */
  onCompleted: (
    response: ChatQueryResponse,
    context: ChatStreamContext,
  ) => void | Promise<void>;
  /** Called when the HTTP request fails. */
  onFailed: (error: unknown) => void;
  /** Called when the WebSocket run errors or is cancelled. */
  onAborted: () => void;
};

const PHASE_LABEL: Partial<
  Record<
    ChatWSPhase,
    "wsRetrieving" | "wsReranking" | "wsGenerating" | "wsValidating"
  >
> = {
  retrieving: "wsRetrieving",
  reranking: "wsReranking",
  generating: "wsGenerating",
  validating_citations: "wsValidating",
};

/**
 * One interface over the WebSocket transport (useChatWebSocket) and the HTTP
 * transport (queryChat mutation). The transport is chosen by
 * NEXT_PUBLIC_CHAT_WEBSOCKET_ENABLED.
 */
export function useChatStream(options: ChatStreamOptions) {
  const tc = useTranslations("chat.page");
  const wsChat = useChatWebSocket();
  // Track the WS-submitted question + scopeLabel so the completion effect can
  // build the ChatTurn with the same data the HTTP path would have.
  const wsPendingRef = useRef<ChatStreamContext | null>(null);

  useEffect(() => {
    if (!CHAT_WEBSOCKET_ENABLED) return;
    if (wsChat.phase !== "completed" || !wsChat.finalResponse) return;
    const response = wsChat.finalResponse;
    const pending = wsPendingRef.current;
    if (!pending) return;

    wsPendingRef.current = null;
    queueMicrotask(() => {
      void options.onCompleted(response, pending);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wsChat.phase, wsChat.finalResponse]);

  useEffect(() => {
    if (!CHAT_WEBSOCKET_ENABLED) return;
    if (wsChat.phase !== "error" && wsChat.phase !== "cancelled") return;
    wsPendingRef.current = null;
    queueMicrotask(() => {
      options.onAborted();
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wsChat.phase]);

  const queryMutation = useMutation({
    mutationFn: (payload: ChatStreamPayload) => queryChat(payload),
    onSuccess: async (response, payload) => {
      await options.onCompleted(response, {
        question: payload.question,
        sessionId: payload.chat_session_id ?? null,
        scopeLabel: payload._scopeLabel ?? null,
      });
    },
    onError: (error) => {
      options.onFailed(error);
    },
  });

  function send(
    payload: ChatStreamPayload,
    mutateOptions?: { onError?: (error: unknown) => void },
  ): void {
    if (CHAT_WEBSOCKET_ENABLED) {
      wsPendingRef.current = {
        question: payload.question,
        sessionId: payload.chat_session_id ?? null,
        scopeLabel: payload._scopeLabel ?? null,
      };
      wsChat.sendQuery(payload);
      return;
    }
    queryMutation.mutate(payload, { onError: mutateOptions?.onError });
  }

  // What happens now, in the reader's words; one short line, no steps.
  const phaseLabel =
    CHAT_WEBSOCKET_ENABLED && wsChat.isPending
      ? wsChat.reconnecting
        ? tc("wsReconnecting")
        : tc(PHASE_LABEL[wsChat.phase] ?? "wsConnecting")
      : null;

  return {
    send,
    cancel: () => wsChat.cancel(),
    phase: wsChat.phase,
    phaseLabel,
    /** The text is there, but something still has to happen with it. */
    isFinishing:
      CHAT_WEBSOCKET_ENABLED &&
      (Boolean(wsChat.reconnecting) || wsChat.phase === "validating_citations"),
    /** Live read of the streamed text; does not subscribe (R05-11). */
    get partialAnswer() {
      return wsChat.partialAnswer;
    },
    /** Ref-backed streamed text; only StreamingMessage subscribes to it. */
    textStore: wsChat.textStore ?? EMPTY_STREAMING_TEXT_STORE,
    finalResponse: wsChat.finalResponse,
    /** WebSocket error code, when the WebSocket transport is active. */
    wsError: wsChat.error,
    /** Transport-aware error, as an Error instance. */
    error: ((CHAT_WEBSOCKET_ENABLED && wsChat.error
      ? new Error(wsChat.error)
      : null) ??
      (!CHAT_WEBSOCKET_ENABLED ? queryMutation.error : null)) as Error | null,
    isPending: CHAT_WEBSOCKET_ENABLED
      ? wsChat.isPending
      : queryMutation.isPending,
    /** True only while the HTTP mutation is in flight. */
    httpPending: queryMutation.isPending,
  };
}

export type ChatStreamController = ReturnType<typeof useChatStream>;
