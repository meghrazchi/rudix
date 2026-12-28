import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  listNotifications: vi.fn(),
  getUnreadCount: vi.fn(),
  markNotificationRead: vi.fn(),
  markNotificationUnread: vi.fn(),
  markAllNotificationsRead: vi.fn(),
}));

vi.mock("@/lib/api/notification-center", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/notification-center")>()),
  ...api,
}));
vi.mock("@/components/layout/NotificationPreferences", () => ({
  NotificationPreferences: ({ onClose }: { onClose: () => void }) => (
    <button type="button" onClick={onClose}>
      close-prefs
    </button>
  ),
}));

import {
  NotificationCenter,
  useNotificationUnreadCount,
} from "@/components/layout/NotificationCenter";
import enMessages from "@/i18n/messages/en.json";

function wrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <NextIntlClientProvider locale="en" messages={enMessages}>
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      </NextIntlClientProvider>
    );
  };
}

function ago(ms: number) {
  return new Date(Date.now() - ms).toISOString();
}

function note(over: Record<string, unknown> = {}) {
  return {
    notification_id: "n1",
    event_type: "upload_indexed",
    severity: "info",
    title: "Title",
    message: "Body",
    href: null,
    source_id: null,
    is_read: false,
    created_at: ago(30 * 1000),
    ...over,
  };
}

function response(items: unknown[], extra: Record<string, unknown> = {}) {
  return {
    items,
    total: items.length,
    limit: 20,
    offset: 0,
    unread_count: 0,
    ...extra,
  };
}

function renderCenter(
  props: { isOpen?: boolean; onNavigate?: () => void } = {},
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const invalidate = vi.spyOn(client, "invalidateQueries");
  const view = render(
    <NotificationCenter
      isOpen={props.isOpen ?? true}
      onNavigate={props.onNavigate ?? vi.fn()}
    />,
    { wrapper: wrapper(client) },
  );
  return { ...view, invalidate, client };
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.getUnreadCount.mockResolvedValue({ unread_count: 0 });
});

describe("NotificationCenter closed", () => {
  it("renders nothing and does not fetch", () => {
    const { container } = renderCenter({ isOpen: false });
    expect(container).toBeEmptyDOMElement();
    expect(api.listNotifications).not.toHaveBeenCalled();
  });
});

describe("NotificationCenter items", () => {
  it("renders every event type, severity and relative time", async () => {
    const types = [
      "upload_indexed",
      "upload_failed",
      "evaluation_complete",
      "evaluation_failed",
      "invite_received",
      "security_warning",
      "quota_warning",
      "connector_sync_issue",
      "automation_result",
      "automation_paused",
      "something_else",
    ];
    const items = types.map((event_type, index) =>
      note({
        notification_id: `n${index}`,
        event_type,
        severity: index === 1 ? "error" : index === 5 ? "warning" : "info",
        title: `T-${event_type}`,
        created_at:
          index === 0
            ? ago(10 * 1000)
            : index === 1
              ? ago(5 * 60_000)
              : index === 2
                ? ago(3 * 3_600_000)
                : index === 3
                  ? ago(3 * 24 * 3_600_000)
                  : index === 4
                    ? "not-a-date"
                    : ago(2 * 60_000),
      }),
    );
    api.listNotifications.mockResolvedValue(response(items));
    renderCenter();
    expect(await screen.findByText("T-upload_indexed")).toBeInTheDocument();
    const icons = Array.from(
      document.querySelectorAll(".material-symbols-outlined"),
    ).map((el) => el.textContent);
    expect(icons).toEqual(
      expect.arrayContaining([
        "check_circle",
        "error",
        "fact_check",
        "cancel",
        "person_add",
        "security",
        "warning",
        "sync_problem",
        "update",
        "hourglass_empty",
        "notifications",
      ]),
    );
    expect(screen.getByText("Just now")).toBeInTheDocument();
    expect(screen.getByText("5m ago")).toBeInTheDocument();
    expect(screen.getByText("3h ago")).toBeInTheDocument();
    expect(screen.getByText("not-a-date")).toBeInTheDocument();
    expect(screen.getByText("Error")).toHaveClass("bg-app-danger-soft");
    expect(screen.getByText("Warning")).toHaveClass("bg-app-warning-soft");
    expect(screen.getAllByText("Info")[0]).toHaveClass("bg-app-subtle");
    const upload = screen.getByText("T-upload_failed");
    expect(upload).toHaveClass("text-app-ink");
    const failedIcon = upload
      .closest("li")!
      .querySelector(".material-symbols-outlined");
    expect(failedIcon).toHaveClass("text-app-danger");
    const quotaIcon = screen
      .getByText("T-quota_warning")
      .closest("li")!
      .querySelector(".material-symbols-outlined");
    expect(quotaIcon).toHaveClass("text-app-warning");
  });

  it("renders links for internal and external hrefs and omits empty messages", async () => {
    const onNavigate = vi.fn();
    api.listNotifications.mockResolvedValue(
      response([
        note({ notification_id: "a", title: "Internal", href: "/documents" }),
        note({
          notification_id: "b",
          title: "External",
          href: "https://docs.example.com/x",
          message: "",
          is_read: true,
        }),
        note({ notification_id: "c", title: "Plain", href: null }),
      ]),
    );
    renderCenter({ onNavigate });
    const internal = (await screen.findByText("Internal")).closest("a")!;
    expect(internal).toHaveAttribute("href", "/documents");
    expect(internal).not.toHaveAttribute("target");
    fireEvent.click(internal);
    expect(onNavigate).toHaveBeenCalledTimes(1);
    const external = screen.getByText("External").closest("a")!;
    expect(external).toHaveAttribute("target", "_blank");
    expect(external).toHaveAttribute("rel", "noreferrer noopener");
    expect(screen.getByText("External")).toHaveClass("text-app-ink-subtle");
    expect(screen.getByText("Plain").closest("a")).toBeNull();
  });

  it("marks notifications read and unread and refreshes the lists", async () => {
    api.markNotificationRead.mockResolvedValue({});
    api.markNotificationUnread.mockResolvedValue({});
    api.listNotifications.mockResolvedValue(
      response([
        note({ notification_id: "u1", title: "Unread" }),
        note({ notification_id: "r1", title: "Read", is_read: true }),
      ]),
    );
    const { invalidate } = renderCenter();
    await screen.findByText("Unread");
    fireEvent.click(screen.getByRole("button", { name: "Mark read" }));
    await waitFor(() => expect(api.markNotificationRead).toHaveBeenCalled());
    expect(api.markNotificationRead.mock.calls[0][0]).toBe("u1");
    fireEvent.click(screen.getByRole("button", { name: "Mark unread" }));
    await waitFor(() => expect(api.markNotificationUnread).toHaveBeenCalled());
    expect(api.markNotificationUnread.mock.calls[0][0]).toBe("r1");
    await waitFor(() => expect(invalidate).toHaveBeenCalledTimes(2));
  });
});

describe("NotificationCenter header and states", () => {
  it("shows the unread badge and marks everything read", async () => {
    api.markAllNotificationsRead.mockResolvedValue({});
    api.listNotifications.mockResolvedValue(
      response([note()], { unread_count: 4 }),
    );
    const { invalidate } = renderCenter();
    expect(await screen.findByText("4")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mark all read" }));
    await waitFor(() =>
      expect(api.markAllNotificationsRead).toHaveBeenCalled(),
    );
    await waitFor(() => expect(invalidate).toHaveBeenCalled());
  });

  it("hides the badge and mark-all action without unread items", async () => {
    api.listNotifications.mockResolvedValue(
      response([note({ is_read: true })]),
    );
    renderCenter();
    await screen.findByText("Title");
    expect(screen.queryByRole("button", { name: "Mark all read" })).toBeNull();
  });

  it("toggles the preferences panel", async () => {
    api.listNotifications.mockResolvedValue(response([]));
    renderCenter();
    await screen.findByText(/all caught up/);
    fireEvent.click(
      screen.getByRole("button", { name: "Notification preferences" }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "close-prefs" }));
    expect(screen.queryByRole("button", { name: "close-prefs" })).toBeNull();
  });

  it("shows an error with retry", async () => {
    api.listNotifications.mockRejectedValueOnce(new Error("down"));
    api.listNotifications.mockResolvedValue(response([note()]));
    renderCenter();
    expect(
      await screen.findByText("Notifications could not be loaded."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Title")).toBeInTheDocument();
  });

  it("shows the loading message", () => {
    api.listNotifications.mockReturnValue(new Promise(() => undefined));
    renderCenter();
    expect(screen.getByText("Loading notifications…")).toBeInTheDocument();
  });

  it("paginates between newer and older pages", async () => {
    api.listNotifications.mockImplementation(
      async ({ offset }: { offset: number }) =>
        response(
          [note({ notification_id: `p${offset}`, title: `Page ${offset}` })],
          {
            total: 45,
            offset,
          },
        ),
    );
    renderCenter();
    await screen.findByText("Page 0");
    expect(screen.getByText("1–20 of 45")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "← Newer" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Older →" }));
    await screen.findByText("Page 20");
    expect(screen.getByText("21–40 of 45")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Older →" }));
    await screen.findByText("Page 40");
    expect(screen.getByText("41–45 of 45")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Older →" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "← Newer" }));
    await screen.findByText("Page 20");
    const menu = screen.getByRole("menu");
    expect(within(menu).getByText("21–40 of 45")).toBeInTheDocument();
  });

  it("omits pagination for a single page", async () => {
    api.listNotifications.mockResolvedValue(response([note()], { total: 20 }));
    renderCenter();
    await screen.findByText("Title");
    expect(screen.queryByRole("button", { name: "Older →" })).toBeNull();
  });

  it("treats a missing total as zero", async () => {
    api.listNotifications.mockResolvedValue({
      items: [note()],
      limit: 20,
      offset: 0,
      unread_count: 0,
    });
    renderCenter();
    await screen.findByText("Title");
    expect(screen.queryByRole("button", { name: "Older →" })).toBeNull();
  });
});

describe("useNotificationUnreadCount", () => {
  it("returns the unread count and zero before it loads", async () => {
    api.getUnreadCount.mockResolvedValue({ unread_count: 7 });
    const client = new QueryClient();
    const { result } = renderHook(() => useNotificationUnreadCount(), {
      wrapper: wrapper(client),
    });
    expect(result.current).toBe(0);
    await waitFor(() => expect(result.current).toBe(7));
  });
});
