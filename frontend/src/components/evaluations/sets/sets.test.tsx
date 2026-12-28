import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SetsPage } from "@/components/evaluations/sets/SetsPage";
import { flags, page, questionSet, runRow, schedule } from "@/test/evaluations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const fake = createFakeApi();
const SETS = [
  questionSet(),
  questionSet({
    evaluation_set_id: "set-2",
    name: "Contracts",
    description: null,
  }),
];

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  setAddress("/evaluations");
  fake.reply({
    "/feature-flags": flags({ evaluation_schedules: true }),
    "/evaluation-sets": page(SETS),
    "/evaluations/runs": page([
      runRow(),
      runRow({ evaluation_run_id: "r0", summary: { overall_score: 0.7 } }),
      runRow({
        evaluation_run_id: "r2",
        evaluation_set_id: "set-2",
        status: "failed",
        summary: null,
      }),
    ]),
    "/evaluations/schedules": {
      items: [
        schedule({ enabled: false, cron: "0 9 * * *" }),
        schedule({ schedule_id: "plan-2" }),
      ],
    },
  });
});

const show = (role: "admin" | "viewer" = "admin") =>
  renderWithProviders(<SetsPage />, { session: testSession(role) });
const row = async (name: string) =>
  (await screen.findByRole("link", { name })).closest("tr") as HTMLElement;

describe("question sets", () => {
  it("shows how each set did, from one request for all of them", async () => {
    show();
    const policies = await row("Policies");
    await within(policies).findByText("80%");
    expect(policies).toHaveTextContent("10 points better");
    await waitFor(() =>
      expect(policies).toHaveTextContent("Every day at 3:00 AM"),
    );
    // A check without a score says how it ended instead of a number.
    expect(await row("Contracts")).toHaveTextContent("Failed");
    expect(fake.callsTo("/evaluations/runs")).toHaveLength(1);
    expect(
      screen.getByRole("link", { name: "Policies" }).getAttribute("href"),
    ).toBe("/evaluations/sets/set-1");
  });

  it("has one main action, and forgets the runs earlier releases stored", async () => {
    window.localStorage.setItem("rudix.evaluations.run-history.v1", "[]");
    show();
    await row("Policies");
    expect(
      screen.getByRole("heading", { level: 1, name: "Question sets" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Check quality" }),
    ).toBeInTheDocument();
    expect(
      window.localStorage.getItem("rudix.evaluations.run-history.v1"),
    ).toBeNull();
  });

  it("says nothing of schedules while they are off", async () => {
    fake.reply({ "/feature-flags": flags() });
    show("viewer");
    await row("Policies");
    expect(
      screen.queryByRole("columnheader", { name: "Schedule" }),
    ).not.toBeInTheDocument();
    expect(fake.callsTo("/evaluations/schedules")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "New set" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Check quality" })).toBeNull();
  });

  it("sorts by name, questions, result, change and date", async () => {
    // The third set was never checked.
    const unchecked = questionSet({ evaluation_set_id: "set-3", name: "New" });
    fake.reply({ "/evaluation-sets": page([...SETS, unchecked]) });
    show();
    await row("Policies");
    for (const name of [
      "Name",
      "Questions",
      "Last result",
      "Change",
      "Last checked",
    ]) {
      const header = screen.getByRole("columnheader", { name });
      fireEvent.click(within(header).getByRole("button"));
      expect(header).toHaveAttribute("aria-sort", "ascending");
    }
  });

  it("claims no change while the results are missing", async () => {
    fake.reply({ "/evaluations/runs": apiFailure(500) });
    show();
    expect(await row("Policies")).not.toHaveTextContent(/points|%/);
  });

  it("searches name and description, and keeps the search in the address", async () => {
    setAddress("/evaluations?q=holiday");
    show();
    await row("Policies");
    expect(screen.queryByRole("link", { name: "Contracts" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Search question sets"), {
      target: { value: "contr" },
    });
    expect(await row("Contracts")).toBeInTheDocument();
    expect(currentAddress()).toBe("/evaluations?q=contr");
  });

  it("cuts a long list into pages", async () => {
    fake.reply({
      "/evaluation-sets": page(
        Array.from({ length: 27 }, (_, index) =>
          questionSet({
            evaluation_set_id: `set-${index}`,
            name: `Set ${index}`,
          }),
        ),
      ),
    });
    show();
    await row("Set 0");
    expect(screen.queryByRole("link", { name: "Set 26" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await row("Set 26")).toBeInTheDocument();
    expect(currentAddress()).toBe("/evaluations?page=2");
  });

  it("explains an empty list, and offers a second try after an error", async () => {
    fake.reply({ "/evaluation-sets": apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ "/evaluation-sets": page([]) });
    fireEvent.click(retry);
    expect(await screen.findByText("No question sets yet")).toBeInTheDocument();
  });

  it("creates a set and opens it", async () => {
    fake.reply({
      "POST /evaluation-sets": questionSet({ evaluation_set_id: "new" }),
    });
    show();
    await row("Policies");
    fireEvent.click(screen.getByRole("button", { name: "New set" }));
    fireEvent.click(await screen.findByRole("button", { name: "Create set" }));
    expect(await screen.findByText("Enter a name.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Name"), {
      target: { value: " Travel " },
    });
    fireEvent.change(screen.getByLabelText("What is it for? (optional)"), {
      target: { value: "Trips" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create set" }));
    await waitFor(() => expect(currentAddress()).toBe("/evaluations/sets/new"));
    expect(fake.callsTo("/evaluation-sets", "POST")[0].json).toEqual({
      name: "Travel",
      description: "Trips",
    });
  });

  it("says why a set was not created, and can be closed", async () => {
    fake.reply({ "POST /evaluation-sets": apiFailure(400, "Name is taken") });
    show();
    await row("Policies");
    fireEvent.click(screen.getByRole("button", { name: "New set" }));
    fireEvent.change(await screen.findByLabelText("Name"), {
      target: { value: "Policies" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create set" }));
    expect(await screen.findByText("Name is taken")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
