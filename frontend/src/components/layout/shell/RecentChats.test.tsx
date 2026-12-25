import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  pathname: "/chat",
  params: new URLSearchParams(),
  push: vi.fn(),
  list: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
  useRouter: () => ({ push: mocks.push, replace: vi.fn() }),
  useSearchParams: () => mocks.params,
}));
vi.mock("@/lib/api/chat", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/chat")>()),
  listChatSessions: (...args: unknown[]) => mocks.list(...args),
  updateChatSession: (...args: unknown[]) => mocks.update(...args),
  deleteChatSession: (...args: unknown[]) => mocks.remove(...args),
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
      share {sessionId} {sessionTitle}
    </button>
  ),
}));

import { RecentChats } from "@/components/layout/shell/RecentChats";
import { normalizeApiError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

const chat = (id: string, title: string | null = `Chat ${id}`) => ({
  session_id: id,
  title,
  message_count: 2,
  created_at: "2026-05-20T10:00:00Z",
  updated_at: "2026-05-20T10:00:00Z",
});
const page = (items: ReturnType<typeof chat>[], total = items.length) => ({
  items,
  total,
  limit: 40,
  offset: 0,
});

async function chooseAction(title: string, action: string) {
  fireEvent.click(
    await screen.findByRole("button", { name: `Actions for ${title}` }),
  );
  fireEvent.click(screen.getByRole("button", { name: action }));
}

beforeEach(() => {
  mocks.pathname = "/chat";
  mocks.params = new URLSearchParams();
  mocks.push.mockReset();
  mocks.list.mockReset().mockResolvedValue(page([chat("a"), chat("b", " ")]));
  mocks.update.mockReset();
  mocks.remove.mockReset().mockResolvedValue(undefined);
});

describe("recent chats", () => {
  it("lists chats and marks the open one, on the chat page only", async () => {
    mocks.params = new URLSearchParams("session_id=a");
    const onNavigate = vi.fn();
    const view = renderWithProviders(<RecentChats onNavigate={onNavigate} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading chats");
    const link = await screen.findByRole("link", { name: "Chat a" });
    expect(link).toHaveAttribute("href", "/chat?session_id=a");
    expect(link).toHaveAttribute("aria-current", "page");
    expect(
      screen.getByRole("link", { name: "Untitled chat" }),
    ).not.toHaveAttribute("aria-current");
    fireEvent.click(link);
    expect(onNavigate).toHaveBeenCalledTimes(1);

    mocks.pathname = "/documents";
    view.rerender(<RecentChats />);
    expect(link).not.toHaveAttribute("aria-current");
  });

  it("searches after a short pause and can leave the search", async () => {
    renderWithProviders(<RecentChats />);
    await screen.findByRole("link", { name: "Chat a" });
    mocks.list.mockResolvedValue(page([]));
    fireEvent.click(screen.getByRole("button", { name: "Search chats" }));
    const input = screen.getByRole("searchbox", { name: "Search chats" });
    fireEvent.change(input, { target: { value: " tax " } });
    expect(await screen.findByText("No chat matches")).toBeInTheDocument();
    expect(mocks.list).toHaveBeenLastCalledWith(
      expect.objectContaining({ search: "tax", offset: 0 }),
    );
    fireEvent.keyDown(input, { key: "a" });
    expect(input).toBeInTheDocument();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(
      await screen.findByRole("link", { name: "Chat a" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Search chats" }));
    fireEvent.click(screen.getByRole("button", { name: "Close search" }));
    expect(screen.queryByRole("searchbox")).toBeNull();
  });

  it("copes with a list that has no total", async () => {
    mocks.list.mockResolvedValue({ ...page([chat("a")]), total: null });
    renderWithProviders(<RecentChats />);
    await chooseAction("Chat a", "Delete");
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
    mocks.list.mockResolvedValue({ ...page([]), total: null });
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Delete",
      }),
    );
    expect(await screen.findByText("Your chats appear here")).toBeVisible();
  });

  it("loads more and shows each chat once", async () => {
    mocks.list
      .mockResolvedValueOnce(page([chat("a")], 2))
      .mockResolvedValueOnce(page([chat("a"), chat("b")], 2));
    renderWithProviders(<RecentChats />);
    fireEvent.click(await screen.findByRole("button", { name: "Show more" }));
    await screen.findByRole("link", { name: "Chat b" });
    expect(screen.getAllByRole("link")).toHaveLength(2);
    expect(mocks.list).toHaveBeenLastCalledWith(
      expect.objectContaining({ offset: 1 }),
    );
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("renames in the list", async () => {
    mocks.update.mockRejectedValueOnce(new Error("no"));
    mocks.update.mockResolvedValue({ session_id: "a", title: "Budget" });
    renderWithProviders(<RecentChats />);
    await chooseAction("Chat a", "Rename");
    const dialog = screen.getByRole("dialog", { name: "Rename chat" });
    const input = within(dialog).getByRole("textbox", { name: "Chat name" });
    fireEvent.change(input, { target: { value: " Budget " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(
      await within(dialog).findByText("That did not work. Try again."),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(
      await screen.findByRole("link", { name: "Budget" }),
    ).toBeInTheDocument();
    expect(mocks.update).toHaveBeenLastCalledWith("a", { title: "Budget" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    // The dialog can be left without a change; an empty name clears the title.
    await chooseAction("Budget", "Rename");
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    mocks.update.mockResolvedValue({ session_id: "a", title: null });
    await chooseAction("Budget", "Rename");
    fireEvent.change(screen.getByRole("textbox", { name: "Chat name" }), {
      target: { value: " " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(mocks.update).toHaveBeenLastCalledWith("a", { title: null }),
    );
  });

  it("shares a chat", async () => {
    renderWithProviders(<RecentChats />);
    await chooseAction("Chat a", "Share");
    fireEvent.click(await screen.findByText("share a Chat a"));
    expect(screen.queryByText("share a Chat a")).toBeNull();
  });

  it("deletes a chat after a question and leaves the open one", async () => {
    mocks.params = new URLSearchParams("session_id=a");
    mocks.remove.mockRejectedValueOnce(new Error("no"));
    const onNewChat = vi.fn();
    window.addEventListener("rudix:new-chat", onNewChat);
    renderWithProviders(<RecentChats />);
    await chooseAction("Untitled chat", "Delete");
    const confirm = () =>
      within(screen.getByRole("dialog", { name: "Delete chat?" }));
    fireEvent.click(confirm().getByRole("button", { name: "Delete" }));
    expect(
      await confirm().findByText("That did not work. Try again."),
    ).toBeInTheDocument();
    mocks.list.mockResolvedValue(page([chat("a")]));
    fireEvent.click(confirm().getByRole("button", { name: "Delete" }));
    await waitFor(() =>
      expect(screen.queryByRole("link", { name: "Untitled chat" })).toBeNull(),
    );
    expect(mocks.push).not.toHaveBeenCalled();

    await chooseAction("Chat a", "Delete");
    fireEvent.click(confirm().getByRole("button", { name: /cancel/i }));
    expect(screen.queryByRole("dialog")).toBeNull();

    mocks.list.mockResolvedValue(page([]));
    await chooseAction("Chat a", "Delete");
    fireEvent.click(confirm().getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/chat"));
    expect(onNewChat).toHaveBeenCalledTimes(1);
    expect(mocks.remove).toHaveBeenLastCalledWith("a");
    expect(await screen.findByText("Your chats appear here")).toBeVisible();
    window.removeEventListener("rudix:new-chat", onNewChat);
  });

  it("offers a retry after an error and hides for roles without history", async () => {
    mocks.list.mockRejectedValueOnce(new Error("down"));
    const view = renderWithProviders(<RecentChats />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("link", { name: "Chat a" }),
    ).toBeInTheDocument();
    view.unmount();

    mocks.list.mockRejectedValue(
      normalizeApiError({ status: 403, payload: {} }),
    );
    const { container } = renderWithProviders(<RecentChats />);
    await act(async () => {
      await Promise.resolve();
    });
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
