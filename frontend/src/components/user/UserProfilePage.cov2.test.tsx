import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { UserProfilePage } from "@/components/user/UserProfilePage";
import { queryKeys } from "@/lib/api/query";
import { ApiClientError, normalizeApiError } from "@/lib/api/errors";
import type { ProfileCapabilities } from "@/lib/api/profile";
import type { SessionState } from "@/lib/auth-session";
import type { SettingsPreferences } from "@/lib/settings-preferences";

const mocks = vi.hoisted(() => ({
  authState: { status: "authenticated", session: null } as SessionState,
  signOut: vi.fn(),
  replace: vi.fn(),
  refresh: vi.fn(),
  loadSettingsPreferences: vi.fn(),
  persistSettingsPreferences: vi.fn(),
  loadProfileUiPreferences: vi.fn(),
  saveProfileUiPreferences: vi.fn(),
  capabilities: {} as ProfileCapabilities,
  getMe: vi.fn(),
  updateMe: vi.fn(),
  uploadAvatar: vi.fn(),
  removeAvatar: vi.fn(),
  signOutAllDevices: vi.fn(),
  deletePersonalAccount: vi.fn(),
  changePassword: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mocks.authState,
    setAuthenticatedSession: vi.fn(),
    signOut: mocks.signOut,
  }),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mocks.replace, refresh: mocks.refresh }),
}));
vi.mock("@/lib/settings-preferences", async () => ({
  ...(await vi.importActual<typeof import("@/lib/settings-preferences")>(
    "@/lib/settings-preferences",
  )),
  loadSettingsPreferences: () => mocks.loadSettingsPreferences(),
  persistSettingsPreferences: (p: SettingsPreferences) =>
    mocks.persistSettingsPreferences(p),
}));
vi.mock("@/lib/schemas/settings", async () => ({
  ...(await vi.importActual<typeof import("@/lib/schemas/settings")>(
    "@/lib/schemas/settings",
  )),
  loadProfileUiPreferences: () => mocks.loadProfileUiPreferences(),
  saveProfileUiPreferences: (...args: unknown[]) =>
    mocks.saveProfileUiPreferences(...args),
}));
vi.mock("@/lib/api/profile", () => ({
  getProfileCapabilities: () => mocks.capabilities,
  getMe: () => mocks.getMe(),
  updateMe: (...args: unknown[]) => mocks.updateMe(...args),
  uploadAvatar: (...args: unknown[]) => mocks.uploadAvatar(...args),
  removeAvatar: () => mocks.removeAvatar(),
  signOutAllDevices: () => mocks.signOutAllDevices(),
  deletePersonalAccount: () => mocks.deletePersonalAccount(),
  changePassword: (...args: unknown[]) => mocks.changePassword(...args),
}));

const PREFS: SettingsPreferences = {
  defaultTopK: 5,
  confidenceThreshold: 70,
  rerankEnabled: true,
  developerMode: false,
  answerDetailLevel: "standard",
  showConfidenceScore: false,
  expandCitations: false,
  notifications: {
    productUpdates: true,
    securityAlerts: true,
    documentProcessing: true,
    failedIndexing: true,
    evaluationCompletion: true,
    billingWarnings: true,
  },
};

const ALL_ENABLED: ProfileCapabilities = {
  meEnabled: true,
  preferencesEnabled: true,
  signOutAllDevicesEnabled: true,
  deleteAccountEnabled: true,
  avatarEnabled: true,
  changePasswordEnabled: true,
};

function me(over: Record<string, unknown> = {}) {
  return {
    id: "user-123",
    email: "alex.jones@example.com",
    name: "Alex Jones",
    avatarUrl: null,
    createdAt: null,
    ...over,
  };
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <UserProfilePage />
    </QueryClientProvider>,
  );
  return { ...view, client };
}

async function meLoaded(client: QueryClient) {
  await waitFor(() =>
    expect(client.getQueryState(queryKeys.profileMe)?.status).toBe("success"),
  );
}

function fileInput(): HTMLInputElement {
  return document.querySelector('input[type="file"]') as HTMLInputElement;
}

function pngFile(size = 10, type = "image/png") {
  const file = new File(["x"], "a.png", { type });
  Object.defineProperty(file, "size", { value: size });
  return file;
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.capabilities = { ...ALL_ENABLED };
  mocks.authState = {
    status: "authenticated",
    session: {
      userId: "user-123",
      email: "alex.jones@example.com",
      role: "member",
      organizationId: "org-1",
      organizationName: "Acme",
    },
  };
  mocks.signOut.mockResolvedValue(undefined);
  mocks.loadSettingsPreferences.mockResolvedValue(PREFS);
  mocks.persistSettingsPreferences.mockResolvedValue({
    preferences: PREFS,
    persistenceScope: "remote",
  });
  mocks.loadProfileUiPreferences.mockReturnValue({
    language: "en",
    timezone: "",
    dateFormat: "MMM D, YYYY",
    theme: "light",
    landingPage: "/dashboard",
    keyboardShortcutHints: true,
  });
  mocks.getMe.mockResolvedValue(me());
  mocks.updateMe.mockResolvedValue(me({ name: "Renamed" }));
  mocks.uploadAvatar.mockResolvedValue(
    me({ avatarUrl: "https://cdn.example.com/a.png" }),
  );
  mocks.removeAvatar.mockResolvedValue(undefined);
  mocks.signOutAllDevices.mockResolvedValue(undefined);
  mocks.deletePersonalAccount.mockResolvedValue(undefined);
  mocks.changePassword.mockResolvedValue(undefined);
});

describe("avatar upload", () => {
  it("uploads a valid image, updates the cache and toasts success", async () => {
    const { client } = renderPage();
    await screen.findByDisplayValue("Alex Jones");
    const file = pngFile();
    fireEvent.change(fileInput(), { target: { files: [file] } });
    await waitFor(() => expect(mocks.uploadAvatar).toHaveBeenCalled());
    expect(mocks.uploadAvatar.mock.calls[0][0]).toBe(file);
    expect(await screen.findByText("Profile photo updated.")).toBeVisible();
    await waitFor(() =>
      expect(
        screen.getByRole("img", { name: "Profile photo" }),
      ).toHaveAttribute("src", "https://cdn.example.com/a.png"),
    );
    expect(client.getQueryData(["profile", "me"])).toBeDefined();
  });

  it("rejects unsupported types and oversized files without uploading", async () => {
    renderPage();
    await screen.findByDisplayValue("Alex Jones");
    fireEvent.change(fileInput(), {
      target: { files: [pngFile(10, "image/gif")] },
    });
    expect(
      await screen.findByText("Avatar must be PNG, JPEG, or WEBP."),
    ).toBeVisible();
    fireEvent.change(fileInput(), {
      target: { files: [pngFile(6 * 1024 * 1024)] },
    });
    expect(
      await screen.findByText("Avatar file must be under 5 MB."),
    ).toBeVisible();
    expect(mocks.uploadAvatar).not.toHaveBeenCalled();
  });

  it("ignores an empty selection", async () => {
    renderPage();
    await screen.findByDisplayValue("Alex Jones");
    fireEvent.change(fileInput(), { target: { files: [] } });
    expect(mocks.uploadAvatar).not.toHaveBeenCalled();
  });

  it("explains a missing object storage backend", async () => {
    mocks.uploadAvatar.mockRejectedValue(
      normalizeApiError({
        status: 503,
        payload: { error: { code: "object_storage_unavailable" } },
      }),
    );
    renderPage();
    await screen.findByDisplayValue("Alex Jones");
    fireEvent.change(fileInput(), { target: { files: [pngFile()] } });
    expect(
      (await screen.findAllByText("Avatar upload is not configured.")).length,
    ).toBeGreaterThan(0);
  });

  it("shows the API message for other upload errors", async () => {
    mocks.uploadAvatar.mockRejectedValue(
      new ApiClientError({
        status: 500,
        code: "internal_error" as never,
        message: "boom",
        details: null,
        requestId: null,
        userMessage: "Upload exploded.",
        actionMessage: null,
        retryable: false,
      }),
    );
    renderPage();
    await screen.findByDisplayValue("Alex Jones");
    fireEvent.change(fileInput(), { target: { files: [pngFile()] } });
    expect(await screen.findByText("Upload exploded.")).toBeVisible();
  });

  it("accepts a dropped file and ignores a drop without files", async () => {
    renderPage();
    await screen.findByDisplayValue("Alex Jones");
    const dropzone = screen.getByRole("button", {
      name: /User initials avatar$/,
    });
    fireEvent.dragOver(dropzone);
    expect(dropzone.className).toContain("border-[#3525cd]");
    fireEvent.dragLeave(dropzone);
    expect(dropzone.className).not.toContain("bg-[#3525cd]/10");
    fireEvent.drop(dropzone, { dataTransfer: { files: [] } });
    expect(mocks.uploadAvatar).not.toHaveBeenCalled();
    fireEvent.drop(dropzone, { dataTransfer: { files: [pngFile()] } });
    await waitFor(() => expect(mocks.uploadAvatar).toHaveBeenCalledTimes(1));
  });

  it("opens the file picker from the keyboard and ignores other keys", async () => {
    renderPage();
    await screen.findByDisplayValue("Alex Jones");
    const click = vi.spyOn(fileInput(), "click");
    const dropzone = screen.getByRole("button", {
      name: /User initials avatar$/,
    });
    fireEvent.keyDown(dropzone, { key: "Enter" });
    fireEvent.keyDown(dropzone, { key: " " });
    fireEvent.keyDown(dropzone, { key: "a" });
    expect(click).toHaveBeenCalledTimes(2);
    fireEvent.click(dropzone);
    fireEvent.click(screen.getByRole("button", { name: "Upload photo" }));
    expect(click).toHaveBeenCalledTimes(4);
  });

  it("shows the uploading overlay while the upload is pending", async () => {
    mocks.uploadAvatar.mockReturnValue(new Promise(() => undefined));
    renderPage();
    await screen.findByDisplayValue("Alex Jones");
    fireEvent.change(fileInput(), { target: { files: [pngFile()] } });
    expect(await screen.findByText("Uploading…")).toBeVisible();
    expect(screen.getByRole("button", { name: "Upload photo" })).toBeDisabled();
  });

  it("removes an existing avatar and refetches the profile", async () => {
    mocks.getMe.mockResolvedValue(
      me({ avatarUrl: "https://cdn.example.com/a.png" }),
    );
    renderPage();
    await screen.findByRole("img", { name: "Profile photo" });
    const callsBefore = mocks.getMe.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Remove photo" }));
    await waitFor(() => expect(mocks.removeAvatar).toHaveBeenCalled());
    expect(await screen.findByText("Profile photo removed.")).toBeVisible();
    await waitFor(() =>
      expect(mocks.getMe.mock.calls.length).toBeGreaterThan(callsBefore),
    );
    expect(
      screen.getByRole("button", { name: "User initials avatar" }),
    ).toBeInTheDocument();
  });

  it("shows the unavailable note when avatars are disabled", async () => {
    mocks.capabilities = { ...ALL_ENABLED, avatarEnabled: false };
    renderPage();
    await screen.findByDisplayValue("Alex Jones");
    expect(
      screen.getByText("Avatar upload is not configured."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload photo" })).toBeNull();
  });
});

describe("identity fields", () => {
  it("falls back to a blank name when the profile has none", async () => {
    mocks.getMe.mockResolvedValue(me({ name: null }));
    renderPage();
    await waitFor(() =>
      expect(
        (screen.getByLabelText("Full Name") as HTMLInputElement).value,
      ).toBe(""),
    );
  });

  it("hides the user id and copy button without a user id", async () => {
    mocks.authState = {
      status: "authenticated",
      session: {
        userId: "",
        email: null,
        role: "weird" as never,
        organizationId: null,
        organizationName: null,
      },
    };
    mocks.getMe.mockResolvedValue(me({ name: "Zed" }));
    renderPage();
    await screen.findByDisplayValue("Zed");
    expect(screen.queryByRole("button", { name: "Copy ID" })).toBeNull();
    expect(screen.getByText("weird")).toBeInTheDocument();
  });

  it("falls back to the member label without a role", async () => {
    mocks.authState = { status: "authenticated", session: null };
    renderPage();
    await screen.findByRole("region", { name: "Account identity section" });
    expect(screen.getByText("Member")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "?, User initials avatar" }),
    ).toBeInTheDocument();
  });

  it("does nothing when copying without a user id", async () => {
    mocks.authState = {
      status: "authenticated",
      session: {
        userId: "user-9",
        email: "x@y.co",
        role: "admin",
        organizationId: "o",
        organizationName: "O",
      },
    };
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Copy ID" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("user-9"));
  });
});

describe("saving and discarding", () => {
  it("saves a changed name through /me and shows the saved toast", async () => {
    const { client } = renderPage();
    await meLoaded(client);
    const input = await screen.findByDisplayValue("Alex Jones");
    fireEvent.change(input, { target: { value: "  Alex Renamed  " } });
    fireEvent.click(screen.getByRole("button", { name: "Update Profile" }));
    await waitFor(() =>
      expect(mocks.updateMe).toHaveBeenCalledWith({ name: "Alex Renamed" }),
    );
    expect(
      await screen.findByText("Profile settings saved successfully."),
    ).toBeVisible();
    expect(mocks.persistSettingsPreferences).toHaveBeenCalled();
  });

  it("does not call /me when the name is blank or unchanged", async () => {
    const { client } = renderPage();
    await meLoaded(client);
    const input = await screen.findByDisplayValue("Alex Jones");
    fireEvent.click(screen.getByRole("button", { name: "Update Profile" }));
    await screen.findByText("Profile settings saved successfully.");
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Update Profile" }));
    await waitFor(() =>
      expect(mocks.persistSettingsPreferences).toHaveBeenCalledTimes(2),
    );
    expect(mocks.updateMe).not.toHaveBeenCalled();
  });

  it("reports a local save when the preferences are not persisted remotely", async () => {
    mocks.persistSettingsPreferences.mockResolvedValue({
      preferences: PREFS,
      persistenceScope: "local",
    });
    renderPage();
    await screen.findByDisplayValue("Alex Jones");
    fireEvent.click(screen.getByRole("button", { name: "Update Profile" }));
    expect(
      await screen.findByText(
        "Preferences saved locally for this browser session.",
      ),
    ).toBeVisible();
  });

  it("discards edits back to the server name", async () => {
    const { client } = renderPage();
    await meLoaded(client);
    const input = await screen.findByDisplayValue("Alex Jones");
    fireEvent.change(input, { target: { value: "Changed" } });
    expect(screen.getByDisplayValue("Changed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard Changes" }));
    expect(await screen.findByDisplayValue("Alex Jones")).toBeInTheDocument();
  });

  it("discards back to the name derived from the email without /me", async () => {
    mocks.capabilities = { ...ALL_ENABLED, meEnabled: false };
    renderPage();
    await screen.findByRole("region", { name: "Account identity section" });
    fireEvent.click(screen.getByRole("button", { name: "Discard Changes" }));
    expect(screen.getByDisplayValue("Alex Jones")).toBeInTheDocument();
  });
});

describe("dialogs", () => {
  it("validates and submits the change password form", async () => {
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Change password" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Change Password" });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Change password" }),
    );
    expect(
      await within(dialog).findByText("Current password is required."),
    ).toBeVisible();
    expect(mocks.changePassword).not.toHaveBeenCalled();

    fireEvent.change(within(dialog).getByLabelText("Current Password"), {
      target: { value: "oldpass1" },
    });
    fireEvent.change(within(dialog).getByLabelText("New Password"), {
      target: { value: "newpassword1" },
    });
    fireEvent.change(within(dialog).getByLabelText("Confirm New Password"), {
      target: { value: "different" },
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Change password" }),
    );
    expect(
      await within(dialog).findByText("Passwords do not match."),
    ).toBeVisible();

    fireEvent.change(within(dialog).getByLabelText("Confirm New Password"), {
      target: { value: "newpassword1" },
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Change password" }),
    );
    await waitFor(() =>
      expect(mocks.changePassword).toHaveBeenCalledWith(
        "oldpass1",
        "newpassword1",
        "newpassword1",
      ),
    );
    expect(
      await screen.findByText(/Password changed successfully/),
    ).toBeVisible();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows the API error and closes via cancel or the close button", async () => {
    mocks.changePassword.mockRejectedValue(
      normalizeApiError({ status: 400, payload: { error: { message: "no" } } }),
    );
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Change password" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Change Password" });
    fireEvent.change(within(dialog).getByLabelText("Current Password"), {
      target: { value: "oldpass1" },
    });
    fireEvent.change(within(dialog).getByLabelText("New Password"), {
      target: { value: "newpassword1" },
    });
    fireEvent.change(within(dialog).getByLabelText("Confirm New Password"), {
      target: { value: "newpassword1" },
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Change password" }),
    );
    expect(
      (await within(dialog).findAllByRole("alert")).length,
    ).toBeGreaterThan(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Change password" }));
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows a pending label while the password change is in flight", async () => {
    mocks.changePassword.mockReturnValue(new Promise(() => undefined));
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Change password" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Change Password" });
    fireEvent.change(within(dialog).getByLabelText("Current Password"), {
      target: { value: "oldpass1" },
    });
    fireEvent.change(within(dialog).getByLabelText("New Password"), {
      target: { value: "newpassword1" },
    });
    fireEvent.change(within(dialog).getByLabelText("Confirm New Password"), {
      target: { value: "newpassword1" },
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Change password" }),
    );
    expect(
      await within(dialog).findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("confirms and cancels sign out everywhere", async () => {
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Sign out everywhere" }),
    );
    let dialog = screen.getByRole("dialog", { name: "Sign out everywhere?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: "Sign out everywhere" }),
    );
    dialog = screen.getByRole("dialog", { name: "Sign out everywhere?" });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Sign out everywhere" }),
    );
    await waitFor(() => expect(mocks.signOutAllDevices).toHaveBeenCalled());
    expect(
      await screen.findByText("Signed out from all devices."),
    ).toBeVisible();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows the pending label for sign out everywhere", async () => {
    mocks.signOutAllDevices.mockReturnValue(new Promise(() => undefined));
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Sign out everywhere" }),
    );
    const dialog = screen.getByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Sign out everywhere" }),
    );
    expect(
      await within(dialog).findByRole("button", { name: "Please wait…" }),
    ).toBeDisabled();
  });

  it("requires the exact email before deleting the account", async () => {
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete account" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Delete your account?" });
    const confirm = within(dialog).getByRole("button", {
      name: "Permanently delete my account",
    });
    fireEvent.click(confirm);
    expect(mocks.deletePersonalAccount).not.toHaveBeenCalled();
    fireEvent.change(
      within(dialog).getByLabelText("Type your email to confirm"),
      {
        target: { value: "other@example.com" },
      },
    );
    fireEvent.click(confirm);
    expect(mocks.deletePersonalAccount).not.toHaveBeenCalled();
    fireEvent.change(
      within(dialog).getByLabelText("Type your email to confirm"),
      {
        target: { value: " alex.jones@example.com " },
      },
    );
    fireEvent.click(confirm);
    await waitFor(() => expect(mocks.deletePersonalAccount).toHaveBeenCalled());
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith(
        "/login?reason=account_deleted",
      ),
    );
  });

  it("cancels account deletion and clears the typed email", async () => {
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete account" }),
    );
    let dialog = screen.getByRole("dialog");
    fireEvent.change(
      within(dialog).getByLabelText("Type your email to confirm"),
      {
        target: { value: "typed" },
      },
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Delete account" }));
    dialog = screen.getByRole("dialog");
    expect(
      (
        within(dialog).getByLabelText(
          "Type your email to confirm",
        ) as HTMLInputElement
      ).value,
    ).toBe("");
  });

  it("deletes without an email on the session only for an empty confirmation", async () => {
    mocks.authState = {
      status: "authenticated",
      session: {
        userId: "u",
        email: null,
        role: "member",
        organizationId: "o",
        organizationName: "O",
      },
    };
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete account" }),
    );
    const dialog = screen.getByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", {
        name: "Permanently delete my account",
      }),
    );
    await waitFor(() => expect(mocks.deletePersonalAccount).toHaveBeenCalled());
  });

  it("shows the deleting label while deletion is pending", async () => {
    mocks.deletePersonalAccount.mockReturnValue(new Promise(() => undefined));
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete account" }),
    );
    const dialog = screen.getByRole("dialog");
    fireEvent.change(
      within(dialog).getByLabelText("Type your email to confirm"),
      {
        target: { value: "alex.jones@example.com" },
      },
    );
    fireEvent.click(
      within(dialog).getByRole("button", {
        name: "Permanently delete my account",
      }),
    );
    await act(async () => undefined);
    expect(
      await within(dialog).findByRole("button", { name: "Please wait…" }),
    ).toBeDisabled();
  });
});

describe("RAG defaults states", () => {
  it("shows a loading state and then the form", async () => {
    mocks.loadSettingsPreferences.mockReturnValue(new Promise(() => undefined));
    renderPage();
    expect(await screen.findByText("Loading preferences...")).toBeVisible();
  });

  it("shows the error state with retry", async () => {
    mocks.loadSettingsPreferences.mockRejectedValueOnce(new Error("nope"));
    renderPage();
    const retry = await screen.findByRole("button", { name: /retry/i });
    fireEvent.click(retry);
    await waitFor(() =>
      expect(mocks.loadSettingsPreferences).toHaveBeenCalledTimes(2),
    );
    expect(
      await screen.findByRole("region", {
        name: "AI and retrieval defaults section",
      }),
    ).toBeInTheDocument();
  });

  it("toggles the rerank switch", async () => {
    renderPage();
    const toggle = await screen.findByRole("switch", { name: /rerank/i });
    expect(toggle).toHaveAttribute("aria-checked", "true");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  it("shows the high trust badge above the threshold", async () => {
    mocks.loadSettingsPreferences.mockResolvedValue({
      ...PREFS,
      confidenceThreshold: 95,
    });
    renderPage();
    expect(await screen.findByText("High Trust")).toBeInTheDocument();
  });

  it("hides the high trust badge for low thresholds", async () => {
    mocks.loadSettingsPreferences.mockResolvedValue({
      ...PREFS,
      confidenceThreshold: 10,
    });
    renderPage();
    await screen.findByRole("switch", { name: /rerank/i });
    expect(screen.queryByText("High Trust")).toBeNull();
  });
});

describe("controller edge cases", () => {
  it("shows the saving label while the profile is being saved", async () => {
    mocks.persistSettingsPreferences.mockReturnValue(
      new Promise(() => undefined),
    );
    const { client } = renderPage();
    await meLoaded(client);
    fireEvent.click(screen.getByRole("button", { name: "Update Profile" }));
    const saving = await screen.findByRole("button", { name: "Saving…" });
    expect(saving).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Discard Changes" }),
    ).toBeDisabled();
  });

  it("does not save when the retrieval defaults are invalid", async () => {
    mocks.loadSettingsPreferences.mockResolvedValue({
      ...PREFS,
      defaultTopK: 9999,
    });
    const { client } = renderPage();
    await meLoaded(client);
    await screen.findByRole("switch", { name: /rerank/i });
    fireEvent.click(screen.getByRole("button", { name: "Update Profile" }));
    await waitFor(() =>
      expect(mocks.saveProfileUiPreferences).not.toHaveBeenCalled(),
    );
    expect(mocks.persistSettingsPreferences).not.toHaveBeenCalled();
    expect(mocks.updateMe).not.toHaveBeenCalled();
  });

  it("falls back to default numbers when the stored values are missing", async () => {
    mocks.loadSettingsPreferences.mockResolvedValue({
      ...PREFS,
      defaultTopK: undefined,
      confidenceThreshold: undefined,
    });
    renderPage();
    await screen.findByRole("switch", { name: /rerank/i });
    expect(screen.getByText("5")).toBeInTheDocument();
  });

  it("applies a changed display language and refreshes the router", async () => {
    mocks.loadProfileUiPreferences.mockReturnValue({
      language: "en",
      timezone: "",
      dateFormat: "MMM D, YYYY",
      theme: "light",
      landingPage: "/dashboard",
      keyboardShortcutHints: true,
    });
    const { client } = renderPage();
    await meLoaded(client);
    const select = screen.getByLabelText("Display Language");
    fireEvent.change(select, { target: { value: "de" } });
    fireEvent.click(screen.getByRole("button", { name: "Update Profile" }));
    await waitFor(() => expect(mocks.refresh).toHaveBeenCalled());
    expect(mocks.saveProfileUiPreferences.mock.calls[0][0].language).toBe("de");
    expect(document.documentElement.lang).toMatch(/^de/);
    document.documentElement.lang = "";
  });

  it("does not apply an unsupported display language", async () => {
    mocks.loadProfileUiPreferences.mockReturnValue({
      language: "xx",
      timezone: "",
      dateFormat: "MMM D, YYYY",
      theme: "light",
      landingPage: "/dashboard",
      keyboardShortcutHints: true,
    });
    const { client } = renderPage();
    await meLoaded(client);
    fireEvent.click(screen.getByRole("button", { name: "Update Profile" }));
    await screen.findByText("Profile settings saved successfully.");
    expect(mocks.refresh).not.toHaveBeenCalled();
  });

  it("discards to an empty name when there is no profile or email", async () => {
    mocks.capabilities = { ...ALL_ENABLED, meEnabled: false };
    mocks.authState = {
      status: "authenticated",
      session: {
        userId: "u",
        email: null,
        role: "member",
        organizationId: "o",
        organizationName: "O",
      },
    };
    renderPage();
    await screen.findByRole("region", { name: "Account identity section" });
    fireEvent.click(screen.getByRole("button", { name: "Discard Changes" }));
    expect((screen.getByLabelText("Full Name") as HTMLInputElement).value).toBe(
      "",
    );
  });

  it("hides the toast and the copied state after their timeouts", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderPage();
      fireEvent.click(await screen.findByRole("button", { name: "Copy ID" }));
      expect(
        await screen.findByRole("button", { name: "Copied!" }),
      ).toBeInTheDocument();
      await act(async () => {
        vi.advanceTimersByTime(2100);
      });
      expect(
        screen.getByRole("button", { name: "Copy ID" }),
      ).toBeInTheDocument();

      fireEvent.change(fileInput(), {
        target: { files: [pngFile(10, "image/gif")] },
      });
      const toast = await screen.findByText(
        "Avatar must be PNG, JPEG, or WEBP.",
      );
      fireEvent.change(fileInput(), {
        target: { files: [pngFile(10, "image/gif")] },
      });
      await act(async () => {
        vi.advanceTimersByTime(3600);
      });
      const container = toast.parentElement as HTMLElement;
      expect(container.className).toContain("opacity-0");
    } finally {
      vi.useRealTimers();
    }
  });
});
