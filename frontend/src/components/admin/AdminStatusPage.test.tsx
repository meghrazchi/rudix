import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminStatusPage } from "@/components/admin/AdminStatusPage";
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

const LIST = "/admin/incidents";
const NOW = "/admin/status";
const incident = (over: Record<string, unknown> = {}) => ({
  id: "i1",
  title: "Search is slow",
  status: "investigating",
  severity: "critical",
  affected_services: ["chat", "search"],
  message: null,
  is_public: false,
  started_at: "2026-12-24T10:00:00Z",
  resolved_at: null,
  updated_at: "2026-12-24T10:00:00Z",
  ...over,
});
const render = (role: AppRole = "admin") =>
  renderWithProviders(<AdminStatusPage />, { session: testSession(role) });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const set = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const openFirst = async () => {
  fireEvent.click(
    await screen.findByRole("button", { name: "Search is slow" }),
  );
  const drawer = within(screen.getByRole("dialog"));
  await drawer.findByLabelText("Status");
  return drawer;
};
const pick = (
  drawer: { getByLabelText: (label: string) => HTMLElement },
  label: string,
  value: string,
) => fireEvent.change(drawer.getByLabelText(label), { target: { value } });

beforeEach(() => {
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  api.current = createFakeApi();
  api.current.reply({
    [LIST]: {
      items: [
        incident(),
        incident({
          id: "i2",
          title: "Uploads failed",
          status: "resolved",
          affected_services: [],
          is_public: true,
        }),
      ],
      total: 60,
    },
    [NOW]: {
      active_incidents: [incident()],
      recently_resolved: [incident()],
      open_failed_job_count: 3,
    },
    [`${LIST}/i1`]: incident({
      notes: [
        {
          id: "n1",
          note: "Moving the load",
          status_change: "identified",
          created_at: "2026-12-24T12:00:00Z",
        },
        {
          id: "n2",
          note: "Still slow",
          status_change: null,
          created_at: "2026-12-24T13:00:00Z",
        },
      ],
    }),
  });
});

describe("incidents", () => {
  it("says what is wrong now and lists every disruption", async () => {
    render();
    expect(
      await screen.findByText("1 disruption right now."),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/1 solved in the last 24 hours\./),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "3 failed jobs are waiting" }),
    ).toHaveAttribute("href", "/admin/sources/processing?tab=failed");
    await screen.findByText("Search is slow");
    expect(
      screen
        .getAllByRole("row")
        .slice(1)
        .map((row) => row.textContent),
    ).toEqual([
      "Search is slowLooking into itCriticalchat, searchAdminsyesterday",
      "Uploads failedSolvedCritical-Everyoneyesterday",
    ]);
  });

  it("filters by status and severity, and pages", async () => {
    render();
    await screen.findByText("Search is slow");
    const last = () => api.current.callsTo(LIST).at(-1)?.query;
    press("Next page");
    await waitFor(() => expect(last()?.page).toBe("2"));
    set("Status", "open");
    await waitFor(() =>
      expect(last()).toEqual({
        active_only: "true",
        page: "1",
        page_size: "25",
      }),
    );
    set("Status", "monitoring");
    set("Severity", "low");
    await waitFor(() =>
      expect(last()).toEqual({
        status: "monitoring",
        severity: "low",
        page: "1",
        page_size: "25",
      }),
    );
  });

  it("reports a disruption", async () => {
    api.current.reply({ [`POST ${LIST}`]: apiFailure(500, "Not reported") });
    render();
    press("Report a disruption");
    expect(screen.getByRole("button", { name: "Report" })).toBeDisabled();
    set(/^What happened/, " Chat is down ");
    press("Report");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    const dialog = within(screen.getByRole("dialog"));
    pick(dialog, "Severity", "high");
    set("Affected parts", "chat, , search ");
    set("Message for everyone", " We are on it ");
    fireEvent.click(
      screen.getByLabelText("Show to everyone at the top of the app"),
    );
    api.current.reply({ [`POST ${LIST}`]: {} });
    press("Report");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.current.callsTo(LIST, "POST").map((call) => call.json)).toEqual([
      {
        title: "Chat is down",
        severity: "medium",
        affected_services: [],
        message: null,
        is_public: false,
      },
      {
        title: "Chat is down",
        severity: "high",
        affected_services: ["chat", "search"],
        message: "We are on it",
        is_public: true,
      },
    ]);
  });

  it("closes the report without saving", async () => {
    render();
    press("Report a disruption");
    press("Cancel");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows the history of a disruption", async () => {
    api.current.reply({
      [`${LIST}/i2`]: incident({
        id: "i2",
        status: "resolved",
        message: "Works again",
        resolved_at: "2026-12-24T15:00:00Z",
        notes: undefined,
      }),
    });
    render();
    const drawer = await openFirst();
    expect(
      drawer.getAllByRole("listitem").map((entry) => entry.textContent),
    ).toEqual([
      "Moving the loadCause found, 22 hours ago",
      "Still slow21 hours ago",
      "Disruption startedyesterday",
    ]);
    fireEvent.click(drawer.getAllByRole("button", { name: "Close" })[1]);
    press("Uploads failed");
    expect(await screen.findByText("Works again")).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")[0]).toHaveTextContent("Solved");
  });

  it("saves only what changed", async () => {
    const PATCH = `PATCH ${LIST}/i1`;
    api.current.reply({ [PATCH]: apiFailure(500, "Not saved") });
    render();
    const drawer = await openFirst();
    pick(drawer, "Status", "resolved");
    fireEvent.click(drawer.getByRole("button", { name: "Save" }));
    expect(await drawer.findByRole("alert")).toBeInTheDocument();
    api.current.reply({ [PATCH]: {} });
    pick(drawer, "Status", "investigating");
    pick(drawer, "Severity", "low");
    pick(drawer, "Affected parts", "chat");
    pick(drawer, "Message for everyone", " Slow answers ");
    fireEvent.click(
      drawer.getByLabelText("Show to everyone at the top of the app"),
    );
    const save = drawer.getByRole("button", { name: "Save" });
    fireEvent.click(save);
    await waitFor(() => expect(drawer.queryByRole("alert")).toBeNull());
    await waitFor(() => expect(save).not.toHaveAttribute("aria-busy"));
    expect(
      api.current.callsTo(`${LIST}/i1`, "PATCH").map((call) => call.json),
    ).toEqual([
      { status: "resolved" },
      {
        severity: "low",
        is_public: true,
        message: "Slow answers",
        affected_services: ["chat"],
      },
    ]);
    expect(api.current.callsTo(`${LIST}/i1/notes`, "POST")).toHaveLength(0);
  });

  it("puts a new status into the history together with the update", async () => {
    api.current.reply({ [`POST ${LIST}/i1/notes`]: {} });
    render();
    const drawer = await openFirst();
    pick(drawer, "New update", " Found it ");
    fireEvent.click(drawer.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(drawer.getByLabelText("New update")).toHaveValue(""),
    );
    pick(drawer, "New update", "Watching");
    pick(drawer, "Status", "monitoring");
    fireEvent.click(drawer.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(
        api.current
          .callsTo(`${LIST}/i1/notes`, "POST")
          .map((call) => call.json),
      ).toEqual([
        { note: "Found it" },
        { note: "Watching", status_change: "monitoring" },
      ]),
    );
    expect(api.current.callsTo(`${LIST}/i1`, "PATCH")).toHaveLength(0);
  });

  it("tries a disruption again that did not load", async () => {
    api.current.reply({ [`${LIST}/i2`]: apiFailure(500) });
    render();
    fireEvent.click(
      await screen.findByRole("button", { name: "Uploads failed" }),
    );
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    api.current.reply({ [`${LIST}/i2`]: incident() });
    fireEvent.click(retry);
    expect(
      await within(screen.getByRole("dialog")).findByLabelText("Status"),
    ).toBeInTheDocument();
  });

  it("explains an empty list, a failure and a refusal", async () => {
    api.current.reply({
      [LIST]: { items: [], total: 0 },
      [NOW]: {
        active_incidents: [],
        recently_resolved: [],
        open_failed_job_count: 0,
      },
    });
    const empty = render();
    expect(await screen.findByText("No disruptions")).toBeInTheDocument();
    expect(
      await screen.findByText("No disruptions right now."),
    ).toBeInTheDocument();
    empty.unmount();
    api.current.reply({ [LIST]: apiFailure(500) });
    const failed = render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [LIST]: apiFailure(403) });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Only for owners and admins"),
    ).toBeInTheDocument();
    failed.unmount();
    api.current.reset();
    render("member");
    expect(screen.getByText("Only for owners and admins")).toBeInTheDocument();
    expect(api.current.calls).toHaveLength(0);
  });
});
