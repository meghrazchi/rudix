import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useRecentChats } from "@/components/layout/shell/use-recent-chats";
import {
  deleteChatSession,
  listChatSessions,
  updateChatSession,
} from "@/lib/api/chat";
import { queryKeys } from "@/lib/api/query";

vi.mock("@/lib/api/chat", () => ({
  deleteChatSession: vi.fn(),
  listChatSessions: vi.fn(),
  updateChatSession: vi.fn(),
}));

// An unobserved cached search whose page lacks `items` (malformed payload).
const staleKey = queryKeys.chat.sessionsQuery({ search: "old" });

function renderRecentChats() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  client.setQueryData(staleKey, { pages: [{ total: 3 }], pageParams: [0] });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const view = renderHook(() => useRecentChats(), { wrapper });
  return { ...view, client };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listChatSessions).mockResolvedValue({
    items: [],
    total: 0,
    limit: 10,
    offset: 0,
  } as unknown as Awaited<ReturnType<typeof listChatSessions>>);
});

describe("useRecentChats cached pages without items", () => {
  it("normalises them when a session is renamed", async () => {
    vi.mocked(updateChatSession).mockResolvedValue({
      session_id: "s-1",
      title: "Renamed",
    } as unknown as Awaited<ReturnType<typeof updateChatSession>>);
    const { result, client } = renderRecentChats();

    await act(async () => {
      await result.current.rename.mutateAsync({
        id: "s-1",
        title: "Renamed",
      });
    });

    expect(client.getQueryData(staleKey)).toMatchObject({
      pages: [{ total: 3, items: [] }],
    });
  });

  it("normalises them when a session is deleted", async () => {
    vi.mocked(deleteChatSession).mockResolvedValue(
      undefined as unknown as Awaited<ReturnType<typeof deleteChatSession>>,
    );
    const { result, client } = renderRecentChats();

    act(() => {
      result.current.remove.mutate("s-1");
    });

    await waitFor(() =>
      expect(client.getQueryData(staleKey)).toMatchObject({
        pages: [{ total: 2, items: [] }],
      }),
    );
  });
});
