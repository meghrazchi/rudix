import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getMyNotificationPreferences: vi.fn(),
  updateMyNotificationPreference: vi.fn(),
}));

vi.mock("@/lib/api/admin-email", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/admin-email")>()),
  ...api,
}));

import { NotificationPreferences } from "@/components/layout/NotificationPreferences";
import { queryKeys } from "@/lib/api/query";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

beforeEach(() => {
  api.getMyNotificationPreferences.mockReset();
  api.updateMyNotificationPreference.mockReset();
  api.getMyNotificationPreferences.mockResolvedValue({
    items: [
      { event_type: "upload_indexed", email_enabled: true, mandatory: false },
      { event_type: "security_alert", email_enabled: true, mandatory: true },
    ],
  });
});

describe("NotificationPreferences", () => {
  it("updates the cached preference after saving", async () => {
    api.updateMyNotificationPreference.mockResolvedValue({
      event_type: "upload_indexed",
      email_enabled: false,
      mandatory: false,
    });
    const client = createTestQueryClient();
    renderWithProviders(<NotificationPreferences onClose={vi.fn()} />, {
      queryClient: client,
    });
    const checkbox = await screen.findByRole("checkbox", {
      name: "Upload indexed",
    });
    fireEvent.click(checkbox);
    await waitFor(() =>
      expect(api.updateMyNotificationPreference).toHaveBeenCalledWith(
        "upload_indexed",
        false,
      ),
    );
    await waitFor(() =>
      expect(
        client.getQueryData<{ items: Array<{ email_enabled: boolean }> }>(
          queryKeys.adminEmail.preferences,
        )?.items[0].email_enabled,
      ).toBe(false),
    );
  });

  it("leaves the cache empty when the preferences were evicted before saving finished", async () => {
    let resolveSave: (value: unknown) => void = () => undefined;
    api.updateMyNotificationPreference.mockReturnValue(
      new Promise((resolve) => {
        resolveSave = resolve;
      }),
    );
    const client = createTestQueryClient();
    renderWithProviders(<NotificationPreferences onClose={vi.fn()} />, {
      queryClient: client,
    });
    fireEvent.click(
      await screen.findByRole("checkbox", { name: "Upload indexed" }),
    );
    api.getMyNotificationPreferences.mockReturnValue(
      new Promise(() => undefined),
    );
    client.removeQueries({ queryKey: queryKeys.adminEmail.preferences });
    resolveSave({
      event_type: "upload_indexed",
      email_enabled: false,
      mandatory: false,
    });
    await waitFor(() =>
      expect(api.updateMyNotificationPreference).toHaveBeenCalled(),
    );
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(
      client.getQueryData(queryKeys.adminEmail.preferences),
    ).toBeUndefined();
  });
});
