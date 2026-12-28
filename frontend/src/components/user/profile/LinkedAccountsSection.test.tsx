import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { createTranslator } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LinkedAccountsSection } from "@/components/user/profile/LinkedAccountsSection";
import ar from "@/i18n/messages/ar.json";
import de from "@/i18n/messages/de.json";
import en from "@/i18n/messages/en.json";
import es from "@/i18n/messages/es.json";
import fa from "@/i18n/messages/fa.json";
import fr from "@/i18n/messages/fr.json";
import { ApiClientError } from "@/lib/api/errors";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));

const LIST = "/connectors/account-links";
const COMPLETE = `POST ${LIST}/complete`;
const source = (over: Record<string, unknown> = {}) => ({
  connection_id: "c1",
  display_name: "Engineering",
  provider_key: "github",
  provider_name: "GitHub",
  linked_at: null,
  matched_by_email: false,
  can_link: true,
  ...over,
});
const list = (items: unknown[], seesEverything = false) => ({
  items,
  sees_everything: seesEverything,
});
const refusal = (status: number, code: string) =>
  new ApiClientError({
    status,
    code,
    message: "Not translated",
    details: null,
    requestId: "req-1",
    userMessage: "Not translated",
    actionMessage: null,
    retryable: false,
  });

const onDone = vi.fn();
const assign = vi.fn();
const show = () =>
  renderWithProviders(
    <StrictMode>
      <LinkedAccountsSection onDone={onDone} />
    </StrictMode>,
    { session: testSession("member") },
  );
const calls = (method: string) =>
  api.current.calls.filter((call) => call.method === method);

beforeEach(() => {
  onDone.mockReset();
  assign.mockReset();
  api.current = createFakeApi();
  api.current.reply({ [LIST]: list([source()]) });
  vi.stubGlobal("location", {
    get hash() {
      return new URL(document.URL).hash;
    },
    pathname: "/user/profile",
    search: "?tab=1",
    assign,
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("LinkedAccountsSection", () => {
  it("opens the sign-in of the source", async () => {
    api.current.reply({
      "POST /connectors/c1/account-link": {
        authorization_url: "https://provider.test/auth",
        expires_at: "2027-01-01T00:00:00Z",
      },
    });
    show();
    expect(await screen.findByText("GitHub")).toBeVisible();
    expect(screen.getByText("Not linked")).toBeVisible();
    fireEvent.click(
      screen.getByRole("button", { name: "Link my account: Engineering" }),
    );
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith("https://provider.test/auth"),
    );
    expect(onDone).not.toHaveBeenCalled();
  });

  it("opens one sign-in at a time", async () => {
    api.current.reply({
      [LIST]: list([
        source(),
        source({ connection_id: "c2", display_name: "Support" }),
      ]),
      "POST /connectors/c1/account-link": () => new Promise(() => undefined),
    });
    show();
    fireEvent.click(await screen.findByRole("button", { name: /Engineering/ }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Support/ })).toBeDisabled(),
    );
    expect(calls("POST")).toHaveLength(1);
  });

  it("says why a sign-in cannot start", async () => {
    api.current.reply({
      "POST /connectors/c1/account-link": refusal(502, "source_unavailable"),
    });
    show();
    fireEvent.click(await screen.findByRole("button", { name: /Link my/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The source did not answer. Try again later.",
    );
    expect(assign).not.toHaveBeenCalled();
  });

  it("finishes a sign-in once and clears the address", async () => {
    window.history.replaceState(
      null,
      "",
      "/user/profile?tab=1#link_state=link_s&link_code=a%2Bb",
    );
    let answer: (value: unknown) => void = () => undefined;
    api.current.reply({
      [COMPLETE]: () => new Promise((resolve) => (answer = resolve)),
    });
    show();
    expect(await screen.findByText("Linking your account…")).toBeVisible();
    expect(
      screen.getByRole("heading", { name: "Linked accounts" }),
    ).toHaveFocus();
    expect(document.URL).toMatch(/\/user\/profile\?tab=1$/);
    expect(calls("POST").map((call) => call.json)).toEqual([
      { state: "link_s", code: "a+b" },
    ]);
    api.current.reply({
      [LIST]: list([source({ linked_at: "2026-12-01T10:00:00Z" })]),
    });
    answer({ connection_id: "c1" });
    expect(
      await screen.findByRole("button", { name: "Unlink: Engineering" }),
    ).toBeVisible();
    expect(onDone).toHaveBeenCalledWith("Account linked.");
    expect(calls("POST")).toHaveLength(1);
  });

  it("explains a refused sign-in and lets the person start again", async () => {
    window.history.replaceState(null, "", "/user/profile#link_state=link_s");
    api.current.reply({ [COMPLETE]: refusal(409, "account_taken") });
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Another member already linked this account.",
    );
    expect(calls("POST")[0]?.json).toEqual({ state: "link_s", code: null });
    api.current.reply({
      "POST /connectors/c1/account-link": { authorization_url: "https://p" },
    });
    fireEvent.click(await screen.findByRole("button", { name: /Link my/ }));
    await waitFor(() => expect(assign).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("removes a link after a question", async () => {
    api.current.reply({
      [LIST]: list([
        source({
          display_name: "GitHub",
          linked_at: "2026-12-01T10:00:00Z",
          matched_by_email: true,
        }),
      ]),
      "DELETE /connectors/c1/account-link": apiFailure(500, "Broken"),
    });
    show();
    const unlink = await screen.findByRole("button", {
      name: "Unlink: GitHub",
    });
    expect(screen.getAllByText("GitHub")).toHaveLength(1);
    fireEvent.click(unlink);
    const dialog = () => within(screen.getByRole("dialog"));
    fireEvent.click(dialog().getByRole("button", { name: "Unlink" }));
    expect(await dialog().findByText("Broken")).toBeVisible();
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onDone).not.toHaveBeenCalled();

    api.current.reply({
      "DELETE /connectors/c1/account-link": null,
      [LIST]: list([source({ display_name: "GitHub" })]),
    });
    fireEvent.click(unlink);
    fireEvent.click(dialog().getByRole("button", { name: "Unlink" }));
    expect(
      await screen.findByRole("button", { name: "Link my account: GitHub" }),
    ).toBeVisible();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onDone).toHaveBeenCalledWith("Account unlinked.");
  });

  it("offers nothing where the source knows the person", async () => {
    api.current.reply({ [LIST]: list([source({ matched_by_email: true })]) });
    show();
    expect(
      await screen.findByText(
        "This source already knows you by your email address.",
      ),
    ).toBeVisible();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("tells owners and admins that they need no link", async () => {
    api.current.reply({
      [LIST]: list(
        [
          source(),
          source({
            connection_id: "c2",
            display_name: "Old",
            linked_at: "2026-12-01T10:00:00Z",
          }),
        ],
        true,
      ),
    });
    show();
    expect(await screen.findByText(/You see all documents/)).toBeVisible();
    expect(screen.queryByText("Engineering")).toBeNull();
    expect(screen.getByRole("button", { name: "Unlink: Old" })).toBeVisible();
  });

  it("says when there is nothing to link", async () => {
    api.current.reply({ [LIST]: list([]) });
    show();
    expect(
      await screen.findByText("No connected source needs this."),
    ).toBeVisible();
  });

  it("can try again after an error, and respects a refusal", async () => {
    api.current.reply({ [LIST]: apiFailure(500, "Broken") });
    const { unmount } = show();
    const again = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    api.current.reply({ [LIST]: list([source()]) });
    fireEvent.click(again);
    expect(await screen.findByText("Engineering")).toBeVisible();
    unmount();
    api.current.reply({ [LIST]: apiFailure(403) });
    show();
    await waitFor(() => expect(screen.getByText(/req-403/)).toBeVisible());
  });

  it("is absent where connected sources are switched off", async () => {
    api.current.reply({ [LIST]: apiFailure(503) });
    show();
    expect(screen.getByText("Linked accounts")).toBeVisible();
    await waitFor(() =>
      expect(screen.queryByText("Linked accounts")).toBeNull(),
    );
  });
});

describe("texts of linked accounts", () => {
  it.each(Object.entries({ en, de, es, fr, ar, fa }))(
    "format in %s",
    (locale, messages) => {
      const t = createTranslator({
        locale,
        messages: messages as typeof en,
        namespace: "connectors.detail.linkedPeople",
        onError: (error) => {
          throw error;
        },
      });
      const texts = [0, 1, 2, 3, 11, 100].map((count) => t("count", { count }));
      expect(new Set(texts).size).toBeGreaterThanOrEqual(5);
      expect(texts.join(" ")).not.toMatch(/[{}#]/);
    },
  );
});
