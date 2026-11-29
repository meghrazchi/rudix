import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ChatSidebar } from "@/components/chat/ChatSidebar";
import type { ChatSessionController } from "@/components/chat/hooks/useChatSession";
import { ApiClientError } from "@/lib/api/errors";

vi.mock("@/components/onboarding/OnboardingCtaBanner", () => ({
  OnboardingCtaBanner: ({ title }: { title: string }) => (
    <div data-testid="onboarding-banner">{title}</div>
  ),
}));

function controller(over: Record<string, unknown> = {}) {
  const base = {
    resetForNewChat: vi.fn(),
    sessionSearchQuery: "",
    setSessionSearchQuery: vi.fn(),
    sessionsQuery: {
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
      hasNextPage: false,
      isFetchingNextPage: false,
      fetchNextPage: vi.fn(),
    },
    sessions: [
      { session_id: "s1", title: null },
      { session_id: "s2", title: "Named" },
    ],
    activeSessionId: "s2",
    sessionDisplayTitleById: new Map([["s2", "Named"]]),
    openSessionMenuId: null,
    editingSessionId: null,
    editSessionInputRef: { current: null },
    editingSessionTitle: "",
    setEditingSessionTitle: vi.fn(),
    handleRenameSave: vi.fn(),
    handleRenameCancel: vi.fn(),
    updateSessionMutation: { isPending: false },
    setActiveSessionId: vi.fn(),
    setSubmitRequestId: vi.fn(),
    setPendingQuestion: vi.fn(),
    sessionMenuRef: { current: null },
    setOpenSessionMenuId: vi.fn(),
    handleRenameRequest: vi.fn(),
    handleDeleteRequest: vi.fn(),
    totalSessions: 9,
    debouncedSearchQuery: "",
    ...over,
  };
  return base as unknown as ChatSessionController & typeof base;
}

describe("ChatSidebar states", () => {
  it("falls back to 'Untitled session' and selects a session", async () => {
    const session = controller();
    render(<ChatSidebar session={session} />);
    await userEvent.click(
      screen.getByRole("button", { name: "Untitled session" }),
    );
    expect(session.setActiveSessionId).toHaveBeenCalledWith("s1");
    expect(session.setSubmitRequestId).toHaveBeenCalledWith(null);
    expect(session.setPendingQuestion).toHaveBeenCalledWith(null);
    expect(window.location.search).toBe("?session_id=s1");
  });

  it("offers a retry when sessions fail to load", async () => {
    const refetch = vi.fn();
    const error = new ApiClientError({
      status: 500,
      code: "x",
      message: "Sessions down",
      details: null,
      requestId: null,
      userMessage: "Sessions down",
      actionMessage: null,
      retryable: true,
    });
    render(
      <ChatSidebar
        session={controller({
          sessionsQuery: {
            isLoading: false,
            isError: true,
            error,
            refetch,
          },
        })}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("shows the loading label and the next page control", async () => {
    const fetchNextPage = vi.fn();
    const { rerender } = render(
      <ChatSidebar
        session={controller({
          sessionsQuery: {
            isLoading: false,
            isError: false,
            hasNextPage: true,
            isFetchingNextPage: false,
            fetchNextPage,
          },
        })}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /Load more/ }));
    expect(fetchNextPage).toHaveBeenCalledTimes(1);

    rerender(
      <ChatSidebar
        session={controller({
          sessionsQuery: {
            isLoading: false,
            isError: false,
            hasNextPage: true,
            isFetchingNextPage: true,
            fetchNextPage,
          },
        })}
      />,
    );
    expect(screen.getByRole("button", { name: /Loading more/ })).toBeDisabled();
  });

  it("shows search-specific empty text without onboarding when searching", () => {
    render(
      <ChatSidebar
        session={controller({
          sessions: [],
          debouncedSearchQuery: "zzz",
        })}
      />,
    );
    expect(screen.getByText(/zzz/)).toBeInTheDocument();
    expect(screen.queryByTestId("onboarding-banner")).toBeNull();
  });

  it("shows the onboarding banner for an empty session list", () => {
    render(<ChatSidebar session={controller({ sessions: [] })} />);
    expect(screen.getByTestId("onboarding-banner")).toBeInTheDocument();
  });
});

describe("ChatSidebar rename and menu", () => {
  it("saves on Enter, cancels on Escape and via buttons", async () => {
    const session = controller({
      editingSessionId: "s2",
      editingSessionTitle: "Named",
    });
    render(<ChatSidebar session={session} />);
    const input = screen.getByRole("textbox", { name: "Session title" });
    await userEvent.type(input, "x{Enter}");
    expect(session.handleRenameSave).toHaveBeenCalledWith("s2");
    await userEvent.type(input, "{Escape}");
    expect(session.handleRenameCancel).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("button", { name: "Save rename" }));
    expect(session.handleRenameSave).toHaveBeenCalledTimes(2);
    await userEvent.click(
      screen.getByRole("button", { name: "Cancel rename" }),
    );
    expect(session.handleRenameCancel).toHaveBeenCalledTimes(2);
    expect(screen.getByText("check")).toBeInTheDocument();
  });

  it("disables saving while the rename is pending", () => {
    render(
      <ChatSidebar
        session={controller({
          editingSessionId: "s2",
          updateSessionMutation: { isPending: true },
        })}
      />,
    );
    expect(screen.getByRole("button", { name: "Save rename" })).toBeDisabled();
    expect(screen.getByText("progress_activity")).toBeInTheDocument();
  });

  it("opens the action menu and routes rename and delete requests", async () => {
    const session = controller({ openSessionMenuId: "s2" });
    render(<ChatSidebar session={session} />);
    await userEvent.click(
      screen.getAllByRole("button", { name: "Session actions" })[0],
    );
    expect(session.setOpenSessionMenuId).toHaveBeenCalledTimes(1);
    const toggle = vi.mocked(session.setOpenSessionMenuId).mock.calls[0][0] as (
      current: string | null,
    ) => string | null;
    expect(toggle(null)).toBe("s1");
    expect(toggle("s1")).toBeNull();

    await userEvent.click(screen.getByRole("menuitem", { name: /Rename/ }));
    expect(session.handleRenameRequest).toHaveBeenCalledWith("s2", "Named");
    await userEvent.click(screen.getByRole("menuitem", { name: /Delete/ }));
    expect(session.handleDeleteRequest).toHaveBeenCalledWith("s2");
    expect(session.setOpenSessionMenuId).toHaveBeenLastCalledWith(null);
  });

  it("closes an already open menu when its toggle is clicked again", async () => {
    const session = controller({ openSessionMenuId: "s2" });
    render(<ChatSidebar session={session} />);
    await userEvent.click(
      screen.getAllByRole("button", { name: "Session actions" })[1],
    );
    const toggle = vi.mocked(session.setOpenSessionMenuId).mock.calls[0][0] as (
      current: string | null,
    ) => string | null;
    expect(toggle("s2")).toBeNull();
  });

  it("passes a null title when renaming an untitled session", async () => {
    const session = controller({ openSessionMenuId: "s1" });
    render(<ChatSidebar session={session} />);
    await userEvent.click(screen.getByRole("menuitem", { name: /Rename/ }));
    expect(session.handleRenameRequest).toHaveBeenCalledWith("s1", null);
  });
});
