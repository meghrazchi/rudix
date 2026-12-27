import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  readFrequency,
  toCron,
} from "@/components/evaluations/schedules/frequency";
import { SchedulesPage } from "@/components/evaluations/schedules/SchedulesPage";
import type { AppRole } from "@/lib/auth-session";
import {
  codedError,
  flags,
  page,
  questionSet,
  schedule,
} from "@/test/evaluations";
import { apiFailure, createFakeApi, type FakeCall } from "@/test/fake-api";
import { setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
  apiRequestVoid: api.request,
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const fake = createFakeApi();
const PATH = "/evaluations/schedules";
const ONE = `${PATH}/plan-1`;

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  setAddress(PATH);
  fake.reply({
    "/feature-flags": flags({ evaluation_schedules: true }),
    "/evaluation-sets": page([questionSet()]),
    [PATH]: { items: [schedule()], next_after_id: null },
  });
});

const show = (role: AppRole = "admin") =>
  renderWithProviders(<SchedulesPage />, { session: testSession(role) });
const row = async (name: string) =>
  (await screen.findByText(name)).closest("tr") as HTMLElement;
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const save = () =>
  fireEvent.click(screen.getByRole("button", { name: "Save" }));

describe("how often", () => {
  it("reads simple schedules from cron and writes them back", () => {
    expect(readFrequency(undefined)).toMatchObject({
      kind: "daily",
      time: "03:00",
    });
    for (const [cron, kind, time, weekday] of [
      ["5 9 * * *", "daily", "09:05", 1],
      ["0 18 * * 7", "weekly", "18:00", 0],
      ["0 18 * * 5", "weekly", "18:00", 5],
    ] as const) {
      expect(readFrequency(cron)).toEqual({ kind, time, weekday, cron });
    }
    for (const cron of ["0 3 1 * *", "61 3 * * *", "0 25 * * *"]) {
      expect(readFrequency(cron)).toMatchObject({ kind: "custom", cron });
    }
    const form = { time: "09:05", weekday: 5, cron: " 0 3 1 * * " };
    expect(toCron({ ...form, kind: "daily" })).toBe("5 9 * * *");
    expect(toCron({ ...form, kind: "weekly" })).toBe("5 9 * * 5");
    expect(toCron({ ...form, kind: "custom" })).toBe("0 3 1 * *");
  });
});

describe("schedules", () => {
  it("says in words what runs when, and how the last one went", async () => {
    fake.reply({
      [PATH]: ({ query }: FakeCall) =>
        query.after_id
          ? {
              items: [
                schedule({
                  schedule_id: "p4",
                  name: "Fourth",
                  cron: "0 3 1 * *",
                }),
              ],
              next_after_id: null,
            }
          : {
              items: [
                schedule({
                  last_run_id: "run-1",
                  last_run_at: "2026-12-05T00:00:00Z",
                }),
                schedule({
                  schedule_id: "p2",
                  name: "Second",
                  enabled: false,
                  cron: "0 18 * * 5",
                  evaluation_set_id: "gone",
                }),
                schedule({
                  schedule_id: "p3",
                  name: "Third",
                  last_error_code: "dataset_not_published",
                }),
              ],
              next_after_id: "p3",
            },
    });
    show("viewer");
    const first = await row("Every night");
    expect(first).toHaveTextContent("Every day at 3:00 AM");
    await within(first).findByRole("link", { name: "Policies" });
    expect(
      within(first).getAllByRole("link").at(-1)?.getAttribute("href"),
    ).toBe("/evaluations/runs/run-1");
    const second = await row("Second");
    expect(second).toHaveTextContent("Every Friday at 6:00 PM");
    expect(second).toHaveTextContent("Paused");
    expect(second).toHaveTextContent("Open question set");
    expect(second).toHaveTextContent("Not yet");
    expect(await row("Third")).toHaveTextContent("Could not start");
    fireEvent.click(screen.getByRole("button", { name: /more/i }));
    expect(await row("Fourth")).toHaveTextContent("Own rhythm (0 3 1 * *)");
    expect(screen.queryByRole("button", { name: "New schedule" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Actions for/ })).toBeNull();
  });

  it("only pauses and deletes while the feature is off", async () => {
    fake.reply({
      "/feature-flags": flags(),
      [PATH]: {
        items: [
          schedule(),
          schedule({ schedule_id: "p2", name: "Second", enabled: false }),
        ],
      },
    });
    show();
    expect(
      await screen.findByText(/Scheduled checks are turned off/),
    ).toBeInTheDocument();
    await row("Every night");
    expect(screen.queryByRole("button", { name: "New schedule" })).toBeNull();
    // A paused one cannot be resumed: only "Delete" is left for it.
    expect(
      within(await row("Second")).getByRole("button", { name: "Delete" }),
    ).toBeInTheDocument();
    await openRowMenu("Every night");
    expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
  });

  it("pauses, resumes, and says why not", async () => {
    fake.reply({ [`PATCH ${ONE}`]: apiFailure(500, "Busy") });
    show();
    await row("Every night");
    await chooseRowAction("Pause", "Every night");
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    fake.reply({
      [`PATCH ${ONE}`]: {},
      [PATH]: { items: [schedule({ enabled: false })] },
    });
    await chooseRowAction("Pause", "Every night");
    await screen.findByText("Paused");
    await chooseRowAction("Resume", "Every night");
    await waitFor(() =>
      expect(fake.callsTo(ONE, "PATCH").at(-1)?.json).toEqual({
        enabled: true,
      }),
    );
  });

  it("deletes after asking, and says why it could not", async () => {
    fake.reply({ [`DELETE ${ONE}`]: apiFailure(500, "Busy") });
    show();
    await row("Every night");
    await chooseRowAction("Delete", "Every night");
    let dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(await within(dialog).findByText("Busy")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fake.reply({ [`DELETE ${ONE}`]: null });
    await chooseRowAction("Delete", "Every night");
    dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByText("Busy")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("offers a second try, and explains an empty list", async () => {
    fake.reply({ [PATH]: apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [PATH]: { items: [] } });
    fireEvent.click(retry);
    expect(await screen.findByText("No schedules yet")).toBeInTheDocument();
  });
});

describe("one schedule", () => {
  const openNew = async () => {
    show();
    await row("Every night");
    fireEvent.click(screen.getByRole("button", { name: "New schedule" }));
    await screen.findByLabelText("How often");
  };

  it("plans a daily check with the name of the set", async () => {
    fake.reply({ [`POST ${PATH}`]: schedule() });
    await openNew();
    save();
    expect(await screen.findByText("Fill in this field.")).toBeInTheDocument();
    fill("Question set", "set-1");
    fill("Time", "");
    save();
    await waitFor(() => expect(screen.getByLabelText("Time")).toBeInvalid());
    fill("Time", "09:05");
    save();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fake.callsTo(PATH, "POST")[0].json).toEqual({
      evaluation_set_id: "set-1",
      name: "Policies",
      cron: "5 9 * * *",
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      enabled: true,
    });
  });

  it("plans a weekly check with its own name and zone", async () => {
    fake.reply({ [`POST ${PATH}`]: codedError("schedule_limit_reached") });
    await openNew();
    fill("Question set", "set-1");
    fill("How often", "weekly");
    fireEvent.change(await screen.findByLabelText("Day"), {
      target: { value: "0" },
    });
    fireEvent.click(screen.getByText("Advanced"));
    fill("Name", "x".repeat(121));
    save();
    expect(
      await screen.findByText("This text is too long."),
    ).toBeInTheDocument();
    fill("Name", "Sunday");
    fill("Time zone", "UTC");
    save();
    expect(
      await screen.findByText(/You have reached the number of schedules/),
    ).toBeInTheDocument();
    expect(fake.callsTo(PATH, "POST")[0].json).toMatchObject({
      name: "Sunday",
      cron: "0 3 * * 0",
      timezone: "UTC",
    });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("changes one, also with its own cron text", async () => {
    fake.reply({ [`PATCH ${ONE}`]: {} });
    show();
    fireEvent.click(await screen.findByText("Every night"));
    const set = await screen.findByLabelText("Question set");
    expect(set).toBeDisabled();
    fill("How often", "custom");
    fireEvent.change(await screen.findByLabelText("Cron expression"), {
      target: { value: "0 3" },
    });
    save();
    expect(
      await screen.findByText("Enter five parts separated by spaces."),
    ).toBeInTheDocument();
    fill("Cron expression", "0 3 1 * *");
    save();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fake.callsTo(ONE, "PATCH")[0].json).toEqual({
      name: "Every night",
      cron: "0 3 1 * *",
      timezone: "Europe/Berlin",
    });
  });

  it("names a schedule of a set that is gone after the page", async () => {
    fake.reply({
      "/evaluation-sets": page([]),
      [PATH]: { items: [schedule({ name: "" })] },
      [`PATCH ${ONE}`]: {},
    });
    show();
    await screen.findByText("Every day at 3:00 AM");
    fireEvent.click(screen.getAllByRole("row")[1].querySelector("button")!);
    await screen.findByLabelText("How often");
    save();
    await waitFor(() =>
      expect(fake.callsTo(ONE, "PATCH")[0]?.json).toMatchObject({
        name: "Schedules",
      }),
    );
  });

  it("offers a second try when the sets do not load", async () => {
    fake.reply({ "/evaluation-sets": apiFailure(500) });
    show();
    await row("Every night");
    fireEvent.click(screen.getByRole("button", { name: "New schedule" }));
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    fake.reply({ "/evaluation-sets": page([questionSet()]) });
    fireEvent.click(retry);
    expect(await screen.findByLabelText("Question set")).toBeInTheDocument();
  });
});
