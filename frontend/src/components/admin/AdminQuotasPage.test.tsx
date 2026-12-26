import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminQuotasPage } from "@/components/admin/AdminQuotasPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api, search } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
  search: { current: "" },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));
vi.mock("next/navigation", async (original) => ({
  ...(await original<object>()),
  usePathname: () => "/admin/organization/limits",
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(search.current),
}));

const USAGE = "/admin/quotas/usage";
const POLICY = "/admin/quotas/policy";
const EXCEPTIONS = "/admin/quotas/overrides";
const HISTORY = "/admin/quotas/change-log";
const GB = 1024 ** 3;

const usage = (over: Record<string, unknown> = {}) => ({
  quota_type: "questions",
  current_value: 100,
  soft_limit: 400,
  hard_limit: 500,
  reset_window: "per_day",
  over_hard_limit: false,
  over_soft_limit: false,
  near_limit: false,
  ...over,
});
const render = (tab = "", role: AppRole = "owner") => {
  search.current = tab ? `tab=${tab}` : "";
  return renderWithProviders(<AdminQuotasPage />, {
    session: testSession(role),
  });
};
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const set = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL", "/team/members");
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  api.current = createFakeApi();
  api.current.reply({
    [USAGE]: {
      quota_usage: [
        usage(),
        usage({
          quota_type: "uploads",
          current_value: 500,
          over_hard_limit: true,
        }),
        usage({
          quota_type: "tokens",
          current_value: 410,
          over_soft_limit: true,
        }),
        usage({ quota_type: "seats", current_value: 390, near_limit: true }),
        usage({
          quota_type: "storage_bytes",
          current_value: 5 * GB,
          soft_limit: 10 * GB + 5,
          hard_limit: null,
          reset_window: "none",
        }),
        usage({
          quota_type: "new_kind",
          soft_limit: null,
          hard_limit: null,
        }),
      ],
    },
    [POLICY]: { stage_limits: { rerank: false }, limits: {}, version: 4 },
    [EXCEPTIONS]: {
      items: [
        {
          override_id: "e1",
          quota_type: "questions",
          target_user_id: "u1",
          hard_limit_override: 900,
          reason: "Migration",
          expires_at: "2027-01-31T12:00:00Z",
        },
        {
          override_id: "e2",
          quota_type: "uploads",
          target_user_id: null,
          hard_limit_override: null,
          reason: "Import",
          expires_at: null,
        },
      ],
    },
    [HISTORY]: {
      items: [
        {
          entry_id: "h1",
          version_number: 4,
          change_note: "More room",
          changed_by_id: "u1",
          created_at: "2026-12-24T10:00:00Z",
        },
        {
          entry_id: "h2",
          version_number: 3,
          change_note: null,
          changed_by_id: null,
          created_at: "2026-12-23T10:00:00Z",
        },
      ],
    },
    "/team/members": { items: [{ user_id: "u1", name: "Dana Ortiz" }] },
  });
});

describe("limits", () => {
  it("shows what is used of every limit, and what is stopped", async () => {
    render();
    expect(
      await screen.findByText(/^1 limit is reached\. Nothing more/),
    ).toBeInTheDocument();
    expect(
      screen
        .getAllByRole("row")
        .slice(1)
        .map((row) => row.textContent),
    ).toEqual([
      "Questions100 (20%)400500Every day",
      "Uploads500 (100%)Limit reached, stopped400500Every day",
      "Tokens410 (82%)Over the warning limit400500Every day",
      "People390 (78%)Close to the limit400500Every day",
      "Storage5 GB (50%)10 GBNo limitNever",
      "new_kind100No limitNo limitEvery day",
    ]);
  });

  it("changes a limit, its period and says why", async () => {
    api.current.reply({ [`PATCH ${POLICY}`]: apiFailure(500, "Not saved") });
    render("", "admin");
    fireEvent.click(await screen.findByRole("button", { name: "Questions" }));
    expect(screen.getByText("In use now: 100")).toBeInTheDocument();
    set("Warn at", "900");
    expect(
      screen.getByText("The warning must come before the stop."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    set("Warn at", "");
    set("Stop at", "750");
    set("Starts again", "per_month");
    press("Save");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    set("Why (optional)", " Busy season ");
    api.current.reply({ [`PATCH ${POLICY}`]: {} });
    press("Save");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const config = {
      soft_limit: null,
      hard_limit: 750,
      reset_window: "per_month",
    };
    expect(
      api.current.callsTo(POLICY, "PATCH").map((call) => call.json),
    ).toEqual([
      { questions: config, change_note: null },
      { questions: config, change_note: "Busy season" },
    ]);
  });

  it("takes storage in gigabytes and keeps an untouched value exact", async () => {
    api.current.reply({ [`PATCH ${POLICY}`]: {} });
    render();
    fireEvent.click(await screen.findByRole("button", { name: "Storage" }));
    expect(screen.getByLabelText("Warn at (GB)")).toHaveValue(10);
    set("Stop at (GB)", "20.5");
    press("Save");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.current.callsTo(POLICY, "PATCH")[0].json).toEqual({
      storage_bytes: {
        soft_limit: 10 * GB + 5,
        hard_limit: 20.5 * GB,
        reset_window: "none",
      },
      change_note: null,
    });
    fireEvent.click(screen.getByRole("button", { name: "Tokens" }));
    set("Warn at", "300");
    press("Save");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.current.callsTo(POLICY, "PATCH")[1].json).toMatchObject({
      tokens: { soft_limit: 300, hard_limit: 500 },
    });
  });

  it("removes all limits after a confirmation", async () => {
    api.current.reply({ [`DELETE ${POLICY}`]: apiFailure(500, "Not removed") });
    render();
    fireEvent.click(
      await screen.findByRole("button", { name: "Remove all limits" }),
    );
    const dialog = () => within(screen.getByRole("dialog"));
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    press("Remove all limits");
    fireEvent.click(
      dialog().getByRole("button", { name: "Remove all limits" }),
    );
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    api.current.reply({ [`DELETE ${POLICY}`]: undefined });
    fireEvent.click(
      dialog().getByRole("button", { name: "Remove all limits" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("lists exceptions with names and removes one", async () => {
    api.current.reply({ [`DELETE ${EXCEPTIONS}/e1`]: apiFailure(500) });
    render("exceptions");
    expect(await screen.findByText("Dana Ortiz")).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /Import/ })).toHaveTextContent(
      "UploadsEveryoneNo limitNeverImportRemove",
    );
    press("Remove the exception for Questions");
    const dialog = within(screen.getByRole("dialog"));
    fireEvent.click(dialog.getByRole("button", { name: "Remove" }));
    expect(await dialog.findByRole("alert")).toBeInTheDocument();
    fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    api.current.reply({ [`DELETE ${EXCEPTIONS}/e1`]: undefined });
    press("Remove the exception for Questions");
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Remove",
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("adds an exception for everyone or for one person", async () => {
    api.current.reply({ [`POST ${EXCEPTIONS}`]: apiFailure(500, "Not added") });
    render("exceptions");
    fireEvent.click(
      await screen.findByRole("button", { name: "Add exception" }),
    );
    press("Cancel");
    press("Add exception");
    set(/^Reason/, "Import");
    press("Add");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    set("Limit for", "storage_bytes");
    set("Applies to", "u1");
    set("Stop at (GB)", "2");
    set("Until (optional)", "2027-01-31T12:00");
    api.current.reply({ [`POST ${EXCEPTIONS}`]: {} });
    press("Add");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(
      api.current.callsTo(EXCEPTIONS, "POST").map((call) => call.json),
    ).toEqual([
      {
        quota_type: "uploads",
        target_user_id: null,
        hard_limit_override: null,
        reason: "Import",
        expires_at: null,
      },
      {
        quota_type: "storage_bytes",
        target_user_id: "u1",
        hard_limit_override: 2 * GB,
        reason: "Import",
        expires_at: new Date("2027-01-31T12:00").toISOString(),
      },
    ]);
  });

  it("lets admins see exceptions, but not change them", async () => {
    api.current.reply({ [EXCEPTIONS]: apiFailure(500) });
    render("exceptions", "admin");
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [EXCEPTIONS]: { items: [] } });
    fireEvent.click(retry);
    expect(await screen.findByText("No exceptions")).toBeInTheDocument();
    expect(
      screen.getByText("Only owners can add or remove exceptions."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add exception" })).toBeNull();
  });

  it("shows the answer steps of the plan, also before any limit is set", async () => {
    const { unmount } = render("steps");
    expect(await screen.findByLabelText("Reranking")).not.toBeChecked();
    unmount();
    api.current.reply({ [POLICY]: apiFailure(500) });
    render("steps");
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [POLICY]: apiFailure(404) });
    fireEvent.click(retry);
    expect(await screen.findByLabelText("Allow every stage")).toBeChecked();
    expect(
      screen.queryByRole("button", { name: "Remove all limits" }),
    ).toBeNull();
  });

  it("lists the last changes", async () => {
    render("history");
    expect(await screen.findByText("Dana Ortiz")).toBeInTheDocument();
    expect(
      screen
        .getAllByRole("row")
        .slice(1)
        .map((row) => row.textContent),
    ).toEqual([
      "More roomDana Ortizyesterday",
      "Version 3, no note-2 days ago",
    ]);
  });

  it("tries the list of changes again", async () => {
    api.current.reply({ [HISTORY]: apiFailure(500) });
    render("history");
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [HISTORY]: { items: [] } });
    fireEvent.click(retry);
    expect(await screen.findByText("No changes yet")).toBeInTheDocument();
  });

  it("explains no limits, a failure and a refusal", async () => {
    api.current.reply({ [USAGE]: { quota_usage: [usage()] } });
    const fine = render();
    expect(
      await screen.findByText("Everything is within its limits."),
    ).toBeInTheDocument();
    fine.unmount();
    api.current.reply({ [USAGE]: apiFailure(500) });
    const failed = render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [USAGE]: apiFailure(403) });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Only for owners and admins"),
    ).toBeInTheDocument();
    failed.unmount();
    api.current.reset();
    render("", "member");
    expect(screen.getByText("Only for owners and admins")).toBeInTheDocument();
    expect(api.current.calls).toHaveLength(0);
  });
});
