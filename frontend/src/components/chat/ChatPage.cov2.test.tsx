import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  address: "",
  role: "member" as string | null,
  preferences: { developerMode: false } as { developerMode: boolean },
  indexedError: null as unknown,
  sessionsError: null as unknown,
  overlays: {} as Record<string, unknown>,
  reset: vi.fn(),
  submitQuestionText: vi.fn(),
  hasDocuments: true,
  thread: [] as Array<{ response: { message_id: string } }>,
  evidence: [] as Array<Record<string, unknown>>,
  trustModal: [] as Array<Record<string, unknown>>,
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(h.address),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: h.role
        ? { role: h.role, organizationId: "o1", userId: "u1" }
        : null,
    },
  }),
}));
vi.mock("@/lib/settings-preferences", () => ({
  loadSettingsPreferences: async () => h.preferences,
}));

vi.mock("@/components/chat/hooks/useChatSettings", () => ({
  useChatSettings: () => ({ persistedSettings: {} }),
}));
vi.mock("@/components/chat/hooks/useChatFeedback", () => ({
  useChatFeedback: () => ({
    chatFeedbackEnabled: true,
    setFeedbackByMessageId: vi.fn(),
  }),
}));
vi.mock("@/components/chat/hooks/useChatOverlays", () => ({
  useChatOverlays: () => h.overlays,
}));
vi.mock("@/components/chat/hooks/useContextModal", () => ({
  useContextModal: () => ({}),
}));
vi.mock("@/components/chat/hooks/useChatScope", () => ({
  useChatScope: () => ({
    indexedDocumentsQuery: { error: h.indexedError },
    selectedCollectionIds: [],
    isScopeInvalid: false,
    hasAvailableDocuments: h.hasDocuments,
    requiresUploadedDocuments: true,
  }),
}));
vi.mock("@/components/chat/hooks/useChatSession", () => ({
  useChatSession: () => ({
    thread: h.thread,
    activeSessionId: "s1",
    activeSession: null,
    pendingQuestion: null,
    sessionMessagesQuery: { isLoading: false },
    activeSessionDisplayTitle: "Title",
    selectedCitationTurn: null,
    sessionsQuery: { error: h.sessionsError },
    resetForNewChat: h.reset,
  }),
}));
vi.mock("@/components/chat/hooks/useCitationPanel", () => ({
  useCitationPanel: () => ({
    isKnowledgeHubOpen: false,
    previewCitationSet: null,
  }),
}));
vi.mock("@/components/chat/hooks/useAgentRunTimeline", () => ({
  useAgentRunTimeline: () => ({}),
}));
vi.mock("@/components/chat/hooks/useChatSubmit", () => ({
  useChatSubmit: () => ({ submitQuestionText: h.submitQuestionText }),
}));

vi.mock("@/components/chat/ChatHeader", () => ({ ChatHeader: () => null }));
vi.mock("@/components/chat/ChatThread", () => ({ ChatThread: () => null }));
vi.mock("@/components/chat/ChatComposerPane", () => ({
  ChatComposerPane: ({ question }: { question: string }) => (
    <output>{question}</output>
  ),
}));
vi.mock("@/components/chat/ChatSuggestions", () => ({
  ChatSuggestions: ({ onAsk }: { onAsk: (question: string) => void }) => (
    <button type="button" onClick={() => onAsk("Suggested?")}>
      suggestion
    </button>
  ),
}));
vi.mock("@/components/chat/ScopeControls", () => ({
  ScopeControls: () => null,
}));
vi.mock("@/components/chat/ChatFeedbackModals", () => ({
  ChatFeedbackModals: () => null,
}));
vi.mock("@/components/chat/EvidenceAside", () => ({
  EvidenceAside: (props: Record<string, unknown>) => {
    h.evidence.push(props);
    return null;
  },
}));
vi.mock("@/components/chat/TrustPanelModal", () => ({
  TrustPanelModal: (props: Record<string, unknown>) => {
    h.trustModal.push(props);
    return <div data-testid="trust-modal" />;
  },
}));
vi.mock("@/components/chat/ShareModal", () => ({
  ShareModal: ({
    sessionId,
    sessionTitle,
    onClose,
  }: {
    sessionId: string;
    sessionTitle: string;
    onClose: () => void;
  }) => (
    <button type="button" onClick={onClose}>
      {`close share ${sessionId} ${sessionTitle}`}
    </button>
  ),
}));
vi.mock("@/components/chat/AnswerShareModal", () => ({
  AnswerShareModal: ({
    messageId,
    onClose,
  }: {
    messageId: string;
    onClose: () => void;
  }) => (
    <button type="button" onClick={onClose}>
      {`close answer ${messageId}`}
    </button>
  ),
}));
vi.mock("@/components/verified-answers/CreateVerifiedAnswerModal", () => ({
  CreateVerifiedAnswerModal: ({
    mode,
    onClose,
  }: {
    mode: { messageId: string };
    onClose: () => void;
  }) => (
    <button type="button" onClick={onClose}>
      {`close card ${mode.messageId}`}
    </button>
  ),
}));

import { ChatPage } from "@/components/chat/ChatPage";
import { ApiClientError } from "@/lib/api/errors";
import { announceNewChat } from "@/lib/chat/new-chat";

function forbidden() {
  return new ApiClientError({
    status: 403,
    code: "forbidden",
    message: "no",
    details: null,
    requestId: "req-forbidden-1",
    userMessage: "no",
    actionMessage: null,
    retryable: false,
  });
}

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <ChatPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  h.address = "";
  h.role = "member";
  h.preferences = { developerMode: false };
  h.indexedError = null;
  h.sessionsError = null;
  h.thread = [];
  h.hasDocuments = true;
  h.evidence.length = 0;
  h.trustModal.length = 0;
  h.overlays = {
    openTrustPanelMessageId: null,
    isShareModalOpen: false,
    answerShareMessageId: null,
    saveKnowledgeCardMessageId: null,
    setIsShareModalOpen: vi.fn(),
    setAnswerShareMessageId: vi.fn(),
    setSaveKnowledgeCardMessageId: vi.fn(),
  };
});

describe("ChatPage with a question from a link", () => {
  it("puts it in the field without asking it", () => {
    h.address = "question=How%20many%20days%3F";
    renderPage();
    expect(screen.getByText("How many days?")).toBeInTheDocument();
    expect(h.submitQuestionText).not.toHaveBeenCalled();
  });
});

describe("ChatPage forbidden state", () => {
  it("shows the access restricted state with the request id from the documents error", () => {
    h.indexedError = forbidden();
    renderPage();
    expect(screen.getByText("Chat access is restricted")).toBeInTheDocument();
    expect(screen.getByText("req-forbidden-1")).toBeInTheDocument();
  });

  it("shows it when only the sessions list is forbidden", () => {
    h.sessionsError = forbidden();
    renderPage();
    expect(screen.getByText("req-forbidden-1")).toBeInTheDocument();
  });
});

describe("ChatPage overlays", () => {
  it("closes the session share modal", async () => {
    h.overlays.isShareModalOpen = true;
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "close share s1 Title" }),
    );
    expect(h.overlays.setIsShareModalOpen).toHaveBeenCalledWith(false);
  });

  it("closes the answer share modal and the knowledge card modal", async () => {
    h.overlays.answerShareMessageId = "m-1";
    h.overlays.saveKnowledgeCardMessageId = "m-2";
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "close answer m-1" }),
    );
    expect(h.overlays.setAnswerShareMessageId).toHaveBeenCalledWith(null);
    await userEvent.click(
      screen.getByRole("button", { name: "close card m-2" }),
    );
    expect(h.overlays.setSaveKnowledgeCardMessageId).toHaveBeenCalledWith(null);
  });

  it("opens the trust panel only for a turn that exists in the thread", () => {
    h.thread = [{ response: { message_id: "m-9" } }];
    h.overlays.openTrustPanelMessageId = "missing";
    const { unmount } = renderPage();
    expect(screen.queryByTestId("trust-modal")).toBeNull();
    unmount();

    h.overlays.openTrustPanelMessageId = "m-9";
    renderPage();
    expect(screen.getByTestId("trust-modal")).toBeInTheDocument();
  });
});

describe("ChatPage role-aware evidence", () => {
  it("lets admins decide approvals and see debug details", () => {
    h.role = "admin";
    renderPage();
    const props = h.evidence.at(-1) as Record<string, unknown>;
    expect(props.canDecideApprovals).toBe(true);
    expect(props.showDebugDetails).toBe(true);
  });

  it("keeps members without approvals or debug unless developer mode is on", async () => {
    renderPage();
    const first = h.evidence.at(-1) as Record<string, unknown>;
    expect(first.canDecideApprovals).toBe(false);
    expect(first.showDebugDetails).toBe(false);
  });

  it("enables debug details for developer mode and handles a missing session", async () => {
    h.role = null;
    h.preferences = { developerMode: true };
    renderPage();
    await vi.waitFor(() => {
      const last = h.evidence.at(-1) as Record<string, unknown>;
      expect(last.showDebugDetails).toBe(true);
    });
    expect(
      (h.evidence.at(-1) as Record<string, unknown>).canDecideApprovals,
    ).toBe(false);
  });
});

describe("ChatPage new chat", () => {
  it("asks a suggested question", async () => {
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "suggestion" }));
    expect(h.submitQuestionText).toHaveBeenCalledWith("Suggested?", true);
  });

  it("offers no questions that cannot be asked, and none in an open chat", () => {
    h.hasDocuments = false;
    const { unmount } = renderPage();
    expect(screen.queryByRole("button", { name: "suggestion" })).toBeNull();
    unmount();

    h.hasDocuments = true;
    h.thread = [{ response: { message_id: "m-9" } }];
    renderPage();
    expect(screen.queryByRole("button", { name: "suggestion" })).toBeNull();
  });

  it("starts over when the sidebar asks for a new chat", () => {
    renderPage();
    announceNewChat();
    expect(h.reset).toHaveBeenCalledTimes(1);
  });
});
