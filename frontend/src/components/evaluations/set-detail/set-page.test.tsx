import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SetPage } from "@/components/evaluations/set-detail/SetPage";
import {
  codedError,
  flags,
  page,
  questionSet,
  runRow,
} from "@/test/evaluations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";
import { testSession } from "@/test/session";
import type { AppRole } from "@/lib/auth-session";

const api = vi.hoisted(() => ({ request: vi.fn(), download: vi.fn() }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));
vi.mock("@/lib/evaluations/run-format", async (original) => ({
  ...(await original<object>()),
  downloadBlob: api.download,
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));
vi.mock("@/components/evaluations/set-detail/QuestionsTab", () => ({
  QuestionsTab: () => <p>the questions</p>,
}));
vi.mock("@/components/evaluations/runs/RunsTable", () => ({
  RunsTable: ({ setId }: { setId: string }) => <p>checks of {setId}</p>,
}));
vi.mock("@/components/evaluations/pass-marks/PassMarksTab", () => ({
  PassMarksTab: () => <p>the pass marks</p>,
}));

const fake = createFakeApi();

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  api.download.mockReset();
  setAddress("/evaluations/sets/set-1");
  fake.reply({
    "/feature-flags": flags(),
    "/evaluation-sets": page([questionSet()]),
    "/evaluations/runs": page([
      runRow(),
      runRow({ evaluation_run_id: "r0", summary: { overall_score: 0.9 } }),
    ]),
  });
});

const show = (role: AppRole = "admin") =>
  renderWithProviders(<SetPage setId="set-1" />, {
    session: testSession(role),
  });
const opened = () =>
  screen.findByRole("heading", { level: 1, name: "Policies" });

describe("question set", () => {
  it("shows the last result, its date and the version, with three tabs", async () => {
    show();
    await opened();
    expect(await screen.findByText("80%")).toBeInTheDocument();
    expect(screen.getByText("10 points worse")).toBeInTheDocument();
    expect(screen.getByText("3, published")).toBeInTheDocument();
    expect(screen.getByText("the questions")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Checks" }));
    expect(await screen.findByText("checks of set-1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Pass marks" }));
    expect(await screen.findByText("the pass marks")).toBeInTheDocument();
    expect(currentAddress()).toContain("tab=pass-marks");
  });

  it("claims nothing for a set that was never checked", async () => {
    fake.reply({
      "/evaluation-sets": page([questionSet({ status: "draft" })]),
      "/evaluations/runs": page([]),
    });
    show("viewer");
    await opened();
    expect(await screen.findByText("Not checked yet")).toBeInTheDocument();
    expect(screen.getByText("Not published")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Actions for/ })).toBeNull();
  });

  it("shows one score without a change", async () => {
    fake.reply({ "/evaluations/runs": page([runRow()]) });
    show();
    await opened();
    expect(await screen.findByText("80%")).toBeInTheDocument();
    expect(screen.queryByText(/points/)).toBeNull();
  });

  it("says when the set does not exist, and offers a second try", async () => {
    fake.reply({ "/evaluation-sets": apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ "/evaluation-sets": page([]) });
    fireEvent.click(retry);
    expect(
      await screen.findByText("This question set does not exist"),
    ).toBeInTheDocument();
  });
});

describe("menu of a set", () => {
  it("offers a member only what a member may do", async () => {
    show("member");
    await opened();
    await openRowMenu("Policies");
    expect(screen.getByRole("button", { name: "Rename" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Publish" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });

  it("renames", async () => {
    fake.reply({
      "PATCH /evaluation-sets/set-1": questionSet({ name: "Rules" }),
    });
    show();
    await opened();
    await chooseRowAction("Rename", "Policies");
    fireEvent.change(await screen.findByLabelText("Name"), {
      target: { value: "Rules" },
    });
    fireEvent.change(screen.getByLabelText("What is it for? (optional)"), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fake.callsTo("/evaluation-sets/set-1", "PATCH")[0].json).toEqual({
      name: "Rules",
      description: null,
    });
  });

  it("duplicates and opens the copy, or says why not", async () => {
    fake.reply({
      "POST /evaluation-sets/set-1/duplicate": apiFailure(500, "Not now"),
    });
    show();
    await opened();
    await chooseRowAction("Duplicate", "Policies");
    expect(await screen.findByText("Not now")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /dismiss|close/i }));
    expect(screen.queryByText("Not now")).toBeNull();
    fake.reply({
      "POST /evaluation-sets/set-1/duplicate": { evaluation_set_id: "copy" },
    });
    await chooseRowAction("Duplicate", "Policies");
    await waitFor(() =>
      expect(currentAddress()).toBe("/evaluations/sets/copy"),
    );
  });

  it("publishes after asking, and confirms it", async () => {
    fake.reply({
      "POST /evaluation-sets/set-1/publish": apiFailure(409, "No questions"),
    });
    show();
    await opened();
    await chooseRowAction("Publish", "Policies");
    fireEvent.click(await screen.findByRole("button", { name: "Publish" }));
    expect(await screen.findByText("No questions")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fake.reply({ "POST /evaluation-sets/set-1/publish": { version: 4 } });
    await chooseRowAction("Publish", "Policies");
    // The reason of the first try is gone.
    expect(screen.queryByText("No questions")).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "Publish" }));
    expect(
      await screen.findByText("The question set is published."),
    ).toBeInTheDocument();
  });

  it("exports in both formats", async () => {
    fake.reply({ "/evaluation-sets/set-1/export": { data: "question" } });
    show();
    await opened();
    await chooseRowAction("Export as CSV", "Policies");
    await waitFor(() => expect(api.download).toHaveBeenCalledTimes(1));
    expect(api.download.mock.calls[0][1]).toBe("Policies.csv");
    fake.reply({ "/evaluation-sets/set-1/export": codedError("x") });
    await chooseRowAction("Export as JSON", "Policies");
    expect(await screen.findByText("Refused")).toBeInTheDocument();
    expect(
      fake.callsTo("/evaluation-sets/set-1/export").map((c) => c.query.format),
    ).toEqual(["csv", "json"]);
  });

  it("deletes after asking, then goes back to the list", async () => {
    fake.reply({ "DELETE /evaluation-sets/set-1": null });
    show();
    await opened();
    await chooseRowAction("Delete", "Policies");
    expect(await screen.findByText("Delete Policies?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(currentAddress()).toBe("/evaluations"));
  });
});
