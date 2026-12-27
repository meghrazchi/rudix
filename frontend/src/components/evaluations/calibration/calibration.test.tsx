import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CalibrationPage } from "@/components/evaluations/calibration/CalibrationPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi, type FakeCall } from "@/test/fake-api";
import { setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
  apiRequestVoid: api.request,
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const fake = createFakeApi();
const PATH = "/evaluations/calibration";
const example = (id: string) => ({
  example_id: id,
  question: `Question ${id}`,
  answer: "Thirty days",
  human_scores: { faithfulness: 1, relevance: 0.5 },
});

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  setAddress(PATH);
  fake.reply({
    [PATH]: {
      judge: { model: "big" },
      verified: true,
      stale: false,
      judge_errors: 0,
      computed_at: "2026-12-05T00:00:00Z",
      metrics: { faithfulness: { agreement_rate: 0.9, n: 20 } },
    },
    [`${PATH}/examples`]: ({ query }: FakeCall) =>
      query.after_id
        ? { items: [example("b")], next_after_id: null }
        : { items: [example("a")], next_after_id: "a" },
  });
});

const show = (role: AppRole = "admin") =>
  renderWithProviders(<CalibrationPage />, { session: testSession(role) });

describe("the AI judge", () => {
  it("says whether it agrees with people, and shows the examples", async () => {
    show("viewer");
    expect(
      await screen.findByText("Yes, it agrees with people"),
    ).toBeInTheDocument();
    expect(screen.getByText("90% of 20 examples")).toBeInTheDocument();
    expect(await screen.findByText("Question a")).toBeInTheDocument();
    expect(
      screen.getByText("True to the sources: 100%, Answers the question: 50%"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /more/i }));
    expect(await screen.findByText("Question b")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Test the judge" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add example" })).toBeNull();
  });

  it("does not claim trust that was never shown", async () => {
    fake.reply({
      [PATH]: {
        judge: { model: "big" },
        verified: false,
        stale: false,
        judge_errors: 2,
        computed_at: null,
      },
    });
    const view = show();
    expect(await screen.findByText("Not shown yet")).toBeInTheDocument();
    expect(screen.getByText("Not yet")).toBeInTheDocument();
    expect(screen.getByText("Examples it could not rate")).toBeInTheDocument();
    view.unmount();
    fake.reply({
      [PATH]: {
        judge: { model: "big" },
        verified: false,
        stale: true,
        judge_errors: 0,
        metrics: { faithfulness: null },
      },
    });
    show();
    expect(
      await screen.findByText("Out of date, test again"),
    ).toBeInTheDocument();
    expect(screen.getByText("- of 0 examples")).toBeInTheDocument();
  });

  it("starts a test, or says why not", async () => {
    fake.reply({ [`POST ${PATH}/run`]: apiFailure(409, "Too few examples") });
    show();
    const test = await screen.findByRole("button", { name: "Test the judge" });
    fireEvent.click(test);
    expect(await screen.findByText("Too few examples")).toBeInTheDocument();
    fake.reply({ [`POST ${PATH}/run`]: {} });
    fireEvent.click(test);
    expect(await screen.findByText(/The test has started/)).toBeInTheDocument();
  });

  it("deletes an example after asking", async () => {
    fake.reply({ [`DELETE ${PATH}/examples/a`]: null });
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete example" }),
    );
    let dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Delete example" }));
    dialog = await screen.findByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Delete example" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fake.callsTo(`${PATH}/examples/a`, "DELETE")).toHaveLength(1);
  });

  it("offers a second try for the state and the examples", async () => {
    fake.reply({
      [PATH]: apiFailure(500),
      [`${PATH}/examples`]: apiFailure(500),
    });
    show();
    await waitFor(() =>
      expect(
        screen.getAllByRole("button", { name: /retry|try again/i }),
      ).toHaveLength(2),
    );
    fake.reply({
      [PATH]: { judge: { model: "big" }, verified: true, metrics: {} },
      [`${PATH}/examples`]: { items: [], next_after_id: null },
    });
    for (const retry of screen.getAllByRole("button", {
      name: /retry|try again/i,
    })) {
      fireEvent.click(retry);
    }
    expect(await screen.findByText("No examples yet")).toBeInTheDocument();
    expect(
      await screen.findByText("Yes, it agrees with people"),
    ).toBeInTheDocument();
  });
});

describe("one example", () => {
  const open = async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Add example" }));
    return screen.findByRole("dialog");
  };
  const fill = (label: string, value: string) =>
    fireEvent.change(screen.getByLabelText(label), { target: { value } });

  it("needs a question, an answer and one score", async () => {
    fake.reply({ [`POST ${PATH}/examples`]: example("c") });
    const drawer = await open();
    const save = () =>
      fireEvent.click(
        within(drawer).getByRole("button", { name: "Add example" }),
      );
    save();
    expect(await screen.findAllByText("Fill in this field.")).toHaveLength(2);
    fill("Question", "Why?");
    fill("Answer", "Because");
    save();
    expect(
      await screen.findByText("Give at least one score."),
    ).toBeInTheDocument();
    fill("True to the sources (%)", "150");
    save();
    expect(
      await screen.findByText("Enter a number from 0 to 100."),
    ).toBeInTheDocument();
    fill("True to the sources (%)", "80");
    save();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fake.callsTo(`${PATH}/examples`, "POST")[0].json).toEqual({
      question: "Why?",
      answer: "Because",
      expected_answer: null,
      context: [],
      human_scores: { faithfulness: 0.8 },
    });
  });

  it("sends passages one by one, and says why it failed", async () => {
    fake.reply({ [`POST ${PATH}/examples`]: apiFailure(500, "Busy") });
    const drawer = await open();
    fill("Question", "Why?");
    fill("Answer", "Because");
    fill("Right answer", "So");
    fill("Passages from the documents", "One\n\n Two \n\n\n");
    fill("Correct answer (%)", "0");
    fireEvent.click(
      within(drawer).getByRole("button", { name: "Add example" }),
    );
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    expect(fake.callsTo(`${PATH}/examples`, "POST")[0].json).toMatchObject({
      expected_answer: "So",
      context: ["One", "Two"],
      human_scores: { correctness: 0 },
    });
    fireEvent.click(within(drawer).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
