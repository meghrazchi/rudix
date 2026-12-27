import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ShareModal } from "@/components/chat/ShareModal";
import { normalizeApiError } from "@/lib/api/errors";
import {
  createChatShare,
  listChatShares,
  revokeChatShare,
  type ChatShareListResponse,
  type ChatShareResponse,
} from "@/lib/api/shares";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/shares", () => ({
  createChatShare: vi.fn(),
  listChatShares: vi.fn(),
  revokeChatShare: vi.fn(),
}));

const mockedCreate = vi.mocked(createChatShare);
const mockedList = vi.mocked(listChatShares);
const mockedRevoke = vi.mocked(revokeChatShare);

function share(overrides: Partial<ChatShareResponse> = {}): ChatShareResponse {
  return {
    share_id: "share-1",
    session_id: "session-1",
    token: "tok/1",
    created_at: "2026-06-15T10:00:00Z",
    expires_at: null,
    is_revoked: false,
    shared_by_user_id: "user-1",
    ...overrides,
  };
}

function list(items: ChatShareResponse[]): ChatShareListResponse {
  return { items, total: items.length };
}

function renderModal(title: string | null = "Leave chat") {
  const onClose = vi.fn();
  renderWithProviders(
    <ShareModal sessionId="session-1" sessionTitle={title} onClose={onClose} />,
  );
  return onClose;
}

beforeEach(() => {
  mockedCreate.mockReset();
  mockedList.mockReset();
  mockedRevoke.mockReset();
  mockedList.mockResolvedValue(list([]));
  mockedCreate.mockResolvedValue(share());
  mockedRevoke.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("ShareModal", () => {
  it("shows the session title, the loading state and then the empty state", async () => {
    renderModal();

    expect(screen.getByText("Leave chat")).toBeInTheDocument();
    expect(screen.getByText("Loading share links...")).toBeInTheDocument();
    expect(
      await screen.findByText("No active share links for this session."),
    ).toBeInTheDocument();
    expect(mockedList).toHaveBeenCalledWith("session-1");
  });

  it("falls back to an untitled label for a blank title", () => {
    renderModal("   ");

    expect(screen.getByText("Untitled session")).toBeInTheDocument();
  });

  it("shows the list error", async () => {
    mockedList.mockRejectedValue(
      normalizeApiError({ status: 403, payload: {} }),
    );
    renderModal();

    expect(
      await screen.findByText(/You do not have permission for this action\./),
    ).toBeInTheDocument();
  });

  it.each([
    ["never", undefined],
    ["7d", 168],
  ])("creates a %s link and reloads the list", async (option, hours) => {
    renderModal();
    await screen.findByText("No active share links for this session.");

    fireEvent.change(screen.getByLabelText("Expires"), {
      target: { value: option },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generate link" }));

    await waitFor(() => expect(mockedList).toHaveBeenCalledTimes(2));
    expect(mockedCreate).toHaveBeenCalledWith("session-1", {
      expires_in_hours: hours,
    });
  });

  it("shows the pending label and then a create error", async () => {
    let reject: (reason: unknown) => void = () => {};
    mockedCreate.mockImplementation(
      () =>
        new Promise<ChatShareResponse>((_resolve, rejectPromise) => {
          reject = rejectPromise;
        }),
    );
    renderModal();

    fireEvent.click(screen.getByRole("button", { name: "Generate link" }));
    expect(
      await screen.findByRole("button", { name: "Creating..." }),
    ).toBeDisabled();
    await act(async () => {
      reject(normalizeApiError({ status: 429, payload: {} }));
    });

    expect(
      await screen.findByText(/Too many requests were sent\./),
    ).toBeInTheDocument();
  });

  it("lists links with expiry text and revokes one", async () => {
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    mockedList.mockResolvedValue(
      list([
        share(),
        share({ share_id: "share-2", token: "t2", expires_at: "raw-expiry" }),
      ]),
    );
    renderModal();

    expect(
      await screen.findByText(`${window.location.origin}/chat/shared/tok%2F1`),
    ).toBeInTheDocument();
    expect(screen.getByText("Expires: Never")).toBeInTheDocument();
    expect(screen.getByText("Expires: raw-expiry")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "Revoke link" })[1]);

    await waitFor(() => expect(mockedList).toHaveBeenCalledTimes(2));
    expect(mockedRevoke).toHaveBeenCalledWith("session-1", "share-2");
  });

  it("says when a link could not be revoked", async () => {
    mockedList.mockResolvedValue(list([share()]));
    mockedRevoke.mockRejectedValue(
      normalizeApiError({ status: 429, payload: {} }),
    );
    renderModal();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke link" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /Too many requests were sent\./,
    );
  });

  it("marks a copied link for two seconds", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    mockedList.mockResolvedValue(list([share()]));
    renderModal();
    const copy = await screen.findByRole("button", { name: "Copy link" });

    vi.useFakeTimers();
    await act(async () => {
      fireEvent.click(copy);
    });
    expect(copy).toHaveAccessibleName("Copied");
    expect(writeText).toHaveBeenCalledWith(
      `${window.location.origin}/chat/shared/tok%2F1`,
    );

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(copy).toHaveAccessibleName("Copy link");
  });

  it("ignores an unavailable clipboard", async () => {
    const writeText = vi.fn().mockRejectedValue(new Error("denied"));
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    mockedList.mockResolvedValue(list([share()]));
    renderModal();

    const copy = await screen.findByRole("button", { name: "Copy link" });
    await act(async () => {
      fireEvent.click(copy);
    });

    expect(writeText).toHaveBeenCalledTimes(1);
    expect(copy).toHaveAccessibleName("Copy link");
  });

  it("closes from Escape, the close button and the backdrop only", () => {
    const onClose = renderModal();
    expect(
      screen.getByRole("dialog", { name: "Share session" }),
    ).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Enter" });
    fireEvent.click(screen.getByText("Leave chat"));
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByTestId("overlay-backdrop"));
    expect(onClose).toHaveBeenCalledTimes(3);
  });
});
