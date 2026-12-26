import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminFeatureFlagsPage } from "@/components/admin/AdminFeatureFlagsPage";
import type { AppRole } from "@/lib/auth-session";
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

const FLAGS = "/admin/feature-flags";
const flag = (
  name: string,
  enabled: boolean,
  over: Record<string, unknown> = {},
) => ({
  name,
  enabled,
  env_default: enabled,
  has_org_override: false,
  override_enabled: null,
  override_reason: null,
  overridden_by_user_id: null,
  overridden_at: null,
  ...over,
});
const reply = (...flags: ReturnType<typeof flag>[]) =>
  api.current.reply({ [FLAGS]: { organization_id: "org-1", flags } });
const open = (role: AppRole = "admin") =>
  renderWithProviders(<AdminFeatureFlagsPage />, {
    session: testSession(role),
  });
const AGENT = "Agent";
const SOURCES = "Connected sources";

beforeEach(() => {
  api.current = createFakeApi();
  reply(
    flag("agents", false),
    flag("connectors", true, {
      env_default: false,
      has_org_override: true,
      override_enabled: true,
      override_reason: "Pilot team",
      overridden_at: "2026-12-20T10:00:00Z",
    }),
    flag("org_model_credentials", false),
    flag("newer_feature", true),
  );
});

describe("who can open features", () => {
  it("refuses a member without asking the server", () => {
    open("member");
    expect(
      screen.getByRole("region", { name: "Forbidden state" }),
    ).toBeInTheDocument();
    expect(api.current.calls).toEqual([]);
  });

  it("shows the refusal of the server", async () => {
    api.current.reply({ [FLAGS]: apiFailure(403) });
    open();
    expect(
      await screen.findByRole("region", { name: "Forbidden state" }),
    ).toBeInTheDocument();
  });
});

describe("feature list", () => {
  it("groups the features and keeps one that this page does not know", async () => {
    open();
    expect(await screen.findByRole("switch", { name: AGENT })).toHaveAttribute(
      "aria-checked",
      "false",
    );
    expect(
      screen.getByText(/asks before it changes anything/),
    ).toBeInTheDocument();
    const other = screen.getByRole("region", { name: "Other" });
    expect(
      within(other).getByRole("switch", { name: "newer_feature" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Answers" }),
    ).not.toBeInTheDocument();
  });

  it("shows what the operator decides without a switch", async () => {
    open();
    expect(
      await screen.findByText("Off. Set by the operator of this installation."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("switch", { name: "Own keys for model providers" }),
    ).not.toBeInTheDocument();
  });

  it("says that the operator turned a feature on", async () => {
    reply(flag("org_model_credentials", true));
    open();
    expect(
      await screen.findByText("On. Set by the operator of this installation."),
    ).toBeInTheDocument();
  });

  it("finds by name and by what a feature does", async () => {
    open();
    await screen.findByRole("switch", { name: AGENT });
    const search = screen.getByRole("searchbox", { name: "Find a feature" });
    fireEvent.change(search, { target: { value: "other apps" } });
    expect(screen.getAllByRole("switch")).toHaveLength(1);
    expect(screen.getByRole("switch", { name: SOURCES })).toBeInTheDocument();
    fireEvent.change(search, { target: { value: "nothing like this" } });
    expect(screen.getByText("No feature fits")).toBeInTheDocument();
  });

  it.each([
    ["on", [SOURCES, "newer_feature"]],
    ["off", [AGENT]],
    ["changed", [SOURCES]],
  ])("shows only the features that are %s", async (value, names) => {
    open();
    await screen.findByRole("switch", { name: AGENT });
    fireEvent.change(screen.getByLabelText("Show"), { target: { value } });
    expect(
      screen
        .getAllByRole("switch")
        .map((entry) =>
          document
            .getElementById(entry.getAttribute("aria-labelledby")!)
            ?.textContent?.trim(),
        ),
    ).toEqual(names);
  });

  it("can be loaded again after an error", async () => {
    api.current.reply({ [FLAGS]: apiFailure(503) });
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() => expect(api.current.callsTo(FLAGS)).toHaveLength(2));
  });
});

describe("changing a feature", () => {
  it("asks first, sends the reason and loads the list again", async () => {
    api.current.reply({ [`PUT ${FLAGS}/agents`]: {} });
    open();
    fireEvent.click(await screen.findByRole("switch", { name: AGENT }));
    const dialog = screen.getByRole("dialog", { name: "Turn on: Agent?" });
    expect(api.current.callsTo(`${FLAGS}/agents`, "PUT")).toHaveLength(0);
    fireEvent.change(within(dialog).getByLabelText("Reason (optional)"), {
      target: { value: "  Trial  " },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Turn on" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    const [, options] = api.current.request.mock.calls.find(
      ([path]) => path === `${FLAGS}/agents`,
    )! as [string, { body?: string }];
    expect(JSON.parse(options.body!)).toEqual({
      enabled: true,
      reason: "Trial",
    });
    expect(api.current.callsTo(FLAGS)).toHaveLength(2);
  });

  it("keeps the dialog with the error, and forgets it for the next one", async () => {
    api.current.reply({
      [`PUT ${FLAGS}/connectors`]: apiFailure(500, "Not saved"),
    });
    open();
    fireEvent.click(await screen.findByRole("switch", { name: SOURCES }));
    const dialog = screen.getByRole("dialog", {
      name: "Turn off: Connected sources?",
    });
    const reason = within(dialog).getByLabelText("Reason (optional)");
    expect(reason).toHaveValue("Pilot team");
    fireEvent.change(reason, { target: { value: " " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Turn off" }));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    const [, options] = api.current.request.mock.calls.at(-1)! as [
      string,
      { body?: string },
    ];
    expect(JSON.parse(options.body!)).toEqual({ enabled: false, reason: null });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("switch", { name: AGENT }));
    expect(
      within(screen.getByRole("dialog")).queryByRole("alert"),
    ).not.toBeInTheDocument();
  });

  it("warns that access is not blocked when the check is turned off", async () => {
    reply(flag("authorization_enforcement", true));
    open();
    fireEvent.click(await screen.findByRole("switch"));
    expect(
      within(screen.getByRole("dialog")).getByText(
        /access without permission is only logged, not blocked/,
      ),
    ).toBeInTheDocument();
  });

  it("goes back to the default", async () => {
    let finish: (value: unknown) => void = () => {};
    api.current.reply({
      [`DELETE ${FLAGS}/connectors`]: () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    });
    open();
    expect(
      await screen.findByText(/^Changed for your organization .+: Pilot team$/),
    ).toHaveAttribute("title", expect.stringContaining("2026"));
    fireEvent.click(
      screen.getByRole("button", { name: "Back to default (off)" }),
    );
    await waitFor(() =>
      expect(screen.getByRole("switch", { name: SOURCES })).toBeDisabled(),
    );
    expect(screen.getByRole("switch", { name: AGENT })).toBeEnabled();
    finish({});
    await waitFor(() => expect(api.current.callsTo(FLAGS)).toHaveLength(2));
  });

  it("says why it could not go back to the default", async () => {
    reply(flag("agents", false, { env_default: true, has_org_override: true }));
    api.current.reply({
      [`DELETE ${FLAGS}/agents`]: apiFailure(500, "Not reset"),
    });
    open();
    expect(
      await screen.findByText("Changed for your organization"),
    ).not.toHaveAttribute("title");
    fireEvent.click(
      screen.getByRole("button", { name: "Back to default (on)" }),
    );
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});
