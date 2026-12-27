import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RepeatQuestionButton } from "@/components/automations/chat/RepeatQuestionButton";
import en from "@/i18n/messages/en.json";
import type { AppRole } from "@/lib/auth-session";
import { gallery, plan, refusal } from "@/test/automations";
import { flags } from "@/test/evaluations";
import { createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const api = createFakeApi();
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.request>) => api.request(...args),
}));

const texts = en.automations;
const show = (role: AppRole = "viewer") =>
  renderWithProviders(<RepeatQuestionButton question="How many days?" />, {
    session: testSession(role),
  });
const press = async () =>
  fireEvent.click(
    await screen.findByRole("button", { name: texts.repeat.action }),
  );

beforeEach(() => {
  api.reset();
  api.reply({
    "/feature-flags": flags({ automations: true }),
    "/automations/gallery": gallery(),
  });
});

describe("repeat this question", () => {
  it("opens the card with the question, ready to turn on", async () => {
    api.reply({
      "POST /automations/draft": {
        matched: true,
        notes: [],
        draft: {
          recipe_key: "repeat_question",
          name: "How many days?",
          settings: { question: "How many days?", scope: { mode: "all" } },
          schedule: plan(),
        },
      },
    });
    show();
    await press();
    expect(await screen.findByText(texts.card.based)).toBeInTheDocument();
    expect(api.callsTo("/automations/draft", "POST")[0].json).toMatchObject({
      text: "How many days?",
      repeat_question: true,
    });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says why it did not work, and opens nothing without a draft", async () => {
    api.reply({ "POST /automations/draft": refusal("automations_disabled") });
    const { queryClient } = show();
    await press();
    expect(
      await screen.findByText(texts.errors.automations_disabled),
    ).toBeInTheDocument();
    api.reply({
      "POST /automations/draft": { matched: false, draft: null, notes: [] },
    });
    await press();
    await waitFor(() =>
      expect(api.callsTo("/automations/draft", "POST")).toHaveLength(2),
    );
    // The button is enabled before the click has taken effect, so wait for the answer itself.
    await waitFor(() =>
      expect(queryClient.getMutationCache().getAll().at(-1)?.state.status).toBe(
        "success",
      ),
    );
    expect(screen.getByRole("button")).toBeEnabled();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("is only there for people who may have automations", async () => {
    show("reviewer");
    await waitFor(() => expect(api.callsTo("/feature-flags")).toHaveLength(1));
    expect(screen.queryByRole("button")).toBeNull();
  });
});
