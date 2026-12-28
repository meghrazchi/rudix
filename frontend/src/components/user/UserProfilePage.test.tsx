import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { UserProfilePage } from "@/components/user/UserProfilePage";
import { ApiClientError } from "@/lib/api/errors";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { PROFILE_UI_STORAGE_KEY } from "@/lib/schemas/settings";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api, logout, replace, refresh } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
  logout: vi.fn(),
  replace: vi.fn(),
  refresh: vi.fn(),
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
  performLogout: logout,
}));
const router = vi.hoisted(() => ({ current: {} }));
vi.mock("next/navigation", async (original) => ({
  ...(await original<object>()),
  useRouter: () => router.current,
}));

const URLS = {
  PROFILE_ME_URL: "/me",
  PROFILE_AVATAR_URL: "/me/avatar",
  PROFILE_SIGN_OUT_ALL_URL: "/me/sign-out-all",
  PROFILE_DELETE_ACCOUNT_URL: "/me",
  SECURITY_CHANGE_PASSWORD_URL: "/me/change-password",
  SETTINGS_PREFERENCES_LOAD_URL: "/prefs",
  SETTINGS_PREFERENCES_SAVE_URL: "/prefs",
};
const configure = (urls: Partial<typeof URLS>) => {
  for (const key of Object.keys(URLS)) {
    vi.stubEnv(`NEXT_PUBLIC_${key}`, urls[key as keyof typeof URLS] ?? "");
  }
};
const me = (over: Record<string, unknown> = {}) => ({
  id: "u1",
  email: "dana@example.com",
  name: "Dana Ortiz",
  avatar_url: null,
  created_at: null,
  ...over,
});
const render = (session: AuthenticatedSession | null = testSession("member")) =>
  renderWithProviders(<UserProfilePage />, { session });
const ready = async () => {
  await screen.findByLabelText("Full name");
  await screen.findByLabelText("Passages per question");
};
const button = (name: string) => screen.getByRole("button", { name });
const press = (name: string) => fireEvent.click(button(name));
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const dialog = () => within(screen.getByRole("dialog"));
const image = (size = 10, mime = "image/png") => {
  const file = new File(["x"], "me.png", { type: mime });
  Object.defineProperty(file, "size", { value: size });
  return file;
};
const pick = (...files: File[]) =>
  fireEvent.change(screen.getByLabelText("Upload photo"), {
    target: { files },
  });

beforeEach(() => {
  window.localStorage.clear();
  router.current = { replace, refresh };
  replace.mockReset();
  refresh.mockReset();
  logout.mockReset().mockResolvedValue(undefined);
  api.current = createFakeApi();
  api.current.reply({
    "/me": me(),
    "/prefs": {},
    "POST /prefs": {},
    "/connectors/account-links": { items: [], sees_everything: false },
  });
  configure(URLS);
});
afterEach(() => {
  vi.useRealTimers();
  document.documentElement.lang = "en";
  document.documentElement.dir = "ltr";
});

describe("identity", () => {
  it("shows name, email, role and ID, and never a token", async () => {
    const { container } = render();
    await ready();
    expect(
      screen.getByRole("heading", { level: 1, name: "Profile" }),
    ).toBeVisible();
    expect(screen.getByLabelText("Full name")).toHaveValue("Dana Ortiz");
    expect(screen.getByText("dana@example.com")).toBeVisible();
    expect(screen.getByText("Member")).toBeVisible();
    expect(screen.getByText("u1")).toBeVisible();
    expect(screen.getByText("DO")).toBeVisible();
    expect(container.innerHTML).not.toContain('"token"');
    expect(screen.queryByText("You have unsaved changes")).toBeNull();
  });

  it("copies the user ID and says so for a moment", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    render();
    await ready();
    vi.useFakeTimers();
    press("Copy ID");
    await act(async () => {});
    expect(writeText).toHaveBeenCalledWith("u1");
    expect(button("Copied")).toBeVisible();
    act(() => vi.advanceTimersByTime(2000));
    expect(button("Copy ID")).toBeVisible();
  });

  it("derives the name from the email when the profile cannot be changed", async () => {
    configure({});
    render();
    await screen.findByLabelText("Passages per question");
    expect(screen.queryByLabelText("Full name")).toBeNull();
    expect(screen.getByText("Dana")).toBeVisible();
    expect(
      screen.getByText("Photos are not offered by this installation."),
    ).toBeVisible();
    expect(
      screen.getByText("The password cannot be changed here."),
    ).toBeVisible();
    expect(
      screen.getAllByText("Not offered by this installation."),
    ).toHaveLength(2);
    for (const name of [
      "Change password",
      "Sign out everywhere",
      "Delete account",
    ])
      expect(screen.queryByRole("button", { name })).toBeNull();
    // Dropping a file does nothing without photo storage.
    fireEvent.dragOver(screen.getByTestId("photo-field"));
    fireEvent.drop(screen.getByTestId("photo-field"), {
      dataTransfer: { files: [image()] },
    });
    expect(
      api.current.calls.filter(({ path }) => !path.startsWith("/connectors")),
    ).toHaveLength(0);
  });

  it("copes without a session", async () => {
    configure({});
    render(null);
    await screen.findByLabelText("Passages per question");
    expect(screen.getAllByText("-")).toHaveLength(2);
    expect(screen.getByText("?")).toBeVisible();
    expect(screen.queryByText("User ID")).toBeNull();
  });

  it("offers a retry when the profile does not load", async () => {
    api.current.reply({ "/me": apiFailure(500) });
    render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(screen.queryByLabelText("Full name")).toBeNull();
    api.current.reply({ "/me": me() });
    fireEvent.click(retry);
    await ready();
  });
});

describe("photo", () => {
  it("uploads a chosen file and shows the new photo", async () => {
    api.current.reply({
      "POST /me/avatar": me({ avatar_url: "https://cdn.test/a.png" }),
    });
    render();
    await ready();
    const click = vi.spyOn(HTMLInputElement.prototype, "click");
    press("Upload photo");
    expect(click).toHaveBeenCalled();
    click.mockRestore();
    pick(image());
    expect(await screen.findByAltText("Your profile photo")).toHaveAttribute(
      "src",
      "https://cdn.test/a.png",
    );
    expect(screen.getByText("Photo updated.")).toBeVisible();
  });

  it("takes a dropped file and refuses wrong or large ones", async () => {
    api.current.reply({ "POST /me/avatar": me() });
    render();
    await ready();
    pick();
    pick(image(10, "text/plain"));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Choose a PNG, JPEG or WEBP file.",
    );
    pick(image(6 * 1024 * 1024));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "The file is larger than 5 MB.",
    );
    expect(api.current.callsTo("/me/avatar", "POST")).toHaveLength(0);
    const field = screen.getByTestId("photo-field");
    fireEvent.dragOver(field);
    expect(field.firstElementChild).toHaveClass("outline-2");
    fireEvent.dragLeave(field);
    expect(field.firstElementChild).not.toHaveClass("outline-2");
    fireEvent.drop(field, { dataTransfer: { files: [image()] } });
    await screen.findByText("Photo updated.");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("explains missing storage and other failures", async () => {
    api.current.reply({
      "POST /me/avatar": new ApiClientError({
        ...apiFailure(503),
        message: "x",
        code: "object_storage_unavailable",
      }),
    });
    render();
    await ready();
    pick(image());
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Photos are not offered by this installation.",
    );
    api.current.reply({ "POST /me/avatar": apiFailure(500, "Broken") });
    pick(image());
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Broken"),
    );
  });

  it("removes the photo and loads the profile again", async () => {
    api.current.reply({
      "/me": me({ avatar_url: "https://cdn.test/a.png" }),
      "DELETE /me/avatar": null,
    });
    render();
    await screen.findByAltText("Your profile photo");
    api.current.reply({ "/me": me() });
    press("Remove photo");
    await screen.findByText("Photo removed.");
    await waitFor(() =>
      expect(screen.queryByAltText("Your profile photo")).toBeNull(),
    );
  });
});

describe("saving", () => {
  it("saves name and answer defaults in the account and keeps the rest", async () => {
    api.current.reply({
      "/prefs": { expand_citations: true, rerank_enabled: true },
      "PATCH /me": me({ name: "Dana O." }),
    });
    render();
    await ready();
    type("Full name", "  Dana O. ");
    type("Passages per question", "8");
    type("Lowest confidence", "85");
    expect(
      screen.getByText("Very strict: many answers will count as uncertain."),
    ).toBeVisible();
    fireEvent.click(screen.getByLabelText("Sort passages a second time"));
    fireEvent.click(screen.getByLabelText("Expert mode"));
    fireEvent.click(screen.getByLabelText("Security warnings"));
    press("Save changes");
    await screen.findByText("Changes saved.");
    expect(api.current.callsTo("/me", "PATCH")[0].json).toEqual({
      name: "Dana O.",
    });
    expect(api.current.callsTo("/prefs", "POST")[0].json).toMatchObject({
      default_top_k: 8,
      confidence_threshold: 85,
      rerank_enabled: false,
      developer_mode: true,
      expand_citations: true,
      notifications: { security_alerts: false, document_processing: true },
    });
    await waitFor(() =>
      expect(screen.queryByText("You have unsaved changes")).toBeNull(),
    );
    expect(screen.getByLabelText("Full name")).toHaveValue("Dana O.");
    expect(refresh).not.toHaveBeenCalled();
  });

  it("saves only the name, and hides the notice after a while", async () => {
    api.current.reply({ "PATCH /me": me({ name: "Lena" }) });
    render();
    await ready();
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    type("Full name", "Lena");
    await act(async () => press("Save changes"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(screen.getByText("Changes saved.")).toBeVisible();
    expect(api.current.callsTo("/prefs", "POST")).toHaveLength(0);
    act(() => vi.advanceTimersByTime(5000));
    expect(screen.queryByText("Changes saved.")).toBeNull();
  });

  it("asks for a name", async () => {
    render();
    await ready();
    type("Full name", " ");
    press("Save changes");
    expect(await screen.findByText("Enter your name.")).toBeVisible();
    expect(api.current.callsTo("/me", "PATCH")).toHaveLength(0);
  });

  it("applies a new language at once, in this browser", async () => {
    render();
    await ready();
    type("Display language", "fa");
    press("Save changes");
    await screen.findByText("Changes saved in this browser.");
    expect(document.documentElement).toHaveAttribute("dir", "rtl");
    expect(document.cookie).toContain("=fa");
    expect(refresh).toHaveBeenCalledOnce();
    expect(api.current.callsTo("/me", "PATCH")).toHaveLength(0);
  });

  it("keeps the time zone of someone who had stored the dark theme", async () => {
    const old = {
      language: "en",
      timezone: "Asia/Tokyo",
      dateFormat: "YYYY-MM-DD",
      theme: "dark",
      landingPage: "/documents",
      keyboardShortcutHints: false,
    };
    window.localStorage.setItem(PROFILE_UI_STORAGE_KEY, JSON.stringify(old));
    render();
    await ready();
    expect(screen.getByLabelText("Time zone")).toHaveValue("Asia/Tokyo");
    expect(screen.getByLabelText("Time zone")).toHaveDisplayValue(
      "Tokyo (GMT+9)",
    );
    expect(screen.queryByText(/dark/i)).toBeNull();
    type("Time zone", "Europe/Paris");
    press("Save changes");
    await screen.findByText("Changes saved in this browser.");
    const { theme: _theme, ...kept } = old;
    expect(
      JSON.parse(window.localStorage.getItem(PROFILE_UI_STORAGE_KEY)!),
    ).toEqual({ ...kept, timezone: "Europe/Paris" });
  });

  it("says why saving failed and puts everything back on discard", async () => {
    // The silent fallback to this browser is off in production only.
    vi.stubEnv("NODE_ENV", "production");
    api.current.reply({ "POST /prefs": apiFailure(500, "No luck") });
    render();
    await ready();
    type("Passages per question", "9");
    press("Save changes");
    expect(await screen.findByText("No luck")).toBeVisible();
    type("Full name", "Someone");
    press("Discard");
    expect(screen.getByLabelText("Full name")).toHaveValue("Dana Ortiz");
    expect(screen.getByLabelText("Passages per question")).toHaveValue("5");
    expect(screen.queryByText("No luck")).toBeNull();
  });

  it("offers a retry when the answer defaults do not load", async () => {
    // The silent fallback to this browser is off in production only.
    vi.stubEnv("NODE_ENV", "production");
    api.current.reply({ "/prefs": apiFailure(500) });
    render();
    expect(screen.getByText("Loading preferences")).toBeVisible();
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(screen.queryByText("Notifications")).toBeNull();
    api.current.reply({ "/prefs": {} });
    fireEvent.click(retry);
    expect(await screen.findByText("Notifications")).toBeVisible();
  });
});

describe("password", () => {
  const open = async () => {
    render();
    await ready();
    press("Change password");
    // The dialog loads when it is opened.
    await screen.findByRole("dialog");
    return dialog();
  };
  const fill = (current: string, next: string, repeat = next) => {
    type("Current password", current);
    type("New password", next);
    type("Repeat the new password", repeat);
    fireEvent.click(dialog().getByRole("button", { name: "Change password" }));
  };

  it("checks the fields before it asks the server", async () => {
    const box = await open();
    fill("", "short", "other");
    expect(await box.findByText("Enter your current password.")).toBeVisible();
    expect(box.getByText("Use at least 8 characters.")).toBeVisible();
    expect(box.getByText("The two passwords are different.")).toBeVisible();
    fill("old", "x".repeat(129));
    expect(await box.findByText("Use at most 128 characters.")).toBeVisible();
    expect(api.current.callsTo("/me/change-password", "POST")).toHaveLength(0);
    fireEvent.click(box.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("changes the password, also after a refusal", async () => {
    api.current.reply({
      "POST /me/change-password": apiFailure(400, "Wrong password"),
    });
    await open();
    fill("old-secret", "new-secret-1");
    expect(await dialog().findByText("Wrong password")).toBeVisible();
    api.current.reply({ "POST /me/change-password": null });
    fill("old-secret", "new-secret-1");
    await screen.findByText(
      "Password changed. Your other devices are signed out.",
    );
    expect(api.current.callsTo("/me/change-password", "POST")[1].json).toEqual({
      current_password: "old-secret",
      new_password: "new-secret-1",
      confirm_new_password: "new-secret-1",
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("account", () => {
  it("signs out and goes to the login page", async () => {
    render();
    await ready();
    press("Sign out");
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith("/login?reason=signed_out"),
    );
    expect(logout).toHaveBeenCalled();
  });

  it("signs out everywhere after a question", async () => {
    api.current.reply({
      "POST /me/sign-out-all": apiFailure(500, "Try later"),
    });
    render();
    await ready();
    press("Sign out everywhere");
    const confirm = () =>
      fireEvent.click(
        dialog().getByRole("button", { name: "Sign out everywhere" }),
      );
    confirm();
    expect(await dialog().findByText("Try later")).toBeVisible();
    api.current.reply({ "POST /me/sign-out-all": null });
    confirm();
    await screen.findByText("Signed out from all devices.");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("deletes the account only after the email was typed", async () => {
    api.current.reply({ "DELETE /me": apiFailure(409, "You own a workspace") });
    render();
    await ready();
    press("Delete account");
    const confirm = dialog().getByRole("button", {
      name: "Permanently delete my account",
    });
    expect(confirm).toBeDisabled();
    type("Type “dana@example.com” to confirm", "dana@example.com");
    fireEvent.click(confirm);
    expect(await dialog().findByText("You own a workspace")).toBeVisible();
    api.current.reply({ "DELETE /me": null });
    fireEvent.click(confirm);
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith("/login?reason=account_deleted"),
    );
  });

  it("asks for the action name when the session has no email", async () => {
    render({ ...testSession("member"), email: null });
    await ready();
    press("Delete account");
    expect(
      screen.getByLabelText("Type “Delete account” to confirm"),
    ).toBeVisible();
  });

  it("has a place for linked accounts", async () => {
    render();
    expect(
      await screen.findByRole("heading", { name: "Linked accounts" }),
    ).toBeVisible();
  });
});
