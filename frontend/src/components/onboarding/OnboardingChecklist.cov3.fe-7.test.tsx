import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { OnboardingChecklist } from "@/components/onboarding/OnboardingChecklist";
import { OnboardingCtaBanner } from "@/components/onboarding/OnboardingCtaBanner";
import { trackOnboardingEvent } from "@/lib/analytics";
import type { AuthenticatedSession } from "@/lib/auth-session";
import {
  createDefaultOnboardingState,
  writeOnboardingState,
  type OnboardingState,
} from "@/lib/onboarding";

const api = vi.hoisted(() => ({
  getOnboardingConfig: vi.fn(),
  loadSampleDataset: vi.fn(),
  listDocuments: vi.fn(),
  listChatSessions: vi.fn(),
}));

const tour = vi.hoisted(() => ({
  setOptions: vi.fn(),
  onComplete: vi.fn(),
  onExit: vi.fn(),
  start: vi.fn(),
}));

vi.mock("intro.js", () => ({ default: { tour: () => tour } }));

vi.mock("@/lib/api/onboarding", () => ({
  getOnboardingConfig: api.getOnboardingConfig,
  loadSampleDataset: api.loadSampleDataset,
}));

vi.mock("@/lib/api/documents", () => ({ listDocuments: api.listDocuments }));

vi.mock("@/lib/api/chat", () => ({ listChatSessions: api.listChatSessions }));

vi.mock("@/lib/analytics", () => ({
  trackOnboardingEvent: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("@/lib/onboarding", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/onboarding")>()),
  writeOnboardingState: vi.fn(),
}));

const owner: AuthenticatedSession = {
  userId: "user-1",
  email: "owner@example.com",
  role: "owner",
  organizationId: "org-1",
  organizationName: "Test Org",
};

function renderChecklist(
  session: AuthenticatedSession = owner,
  state: OnboardingState = createDefaultOnboardingState(),
) {
  const onStateChange = vi.fn();
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <OnboardingChecklist
        session={session}
        state={state}
        onStateChange={onStateChange}
        onCollapse={vi.fn()}
        onDismiss={vi.fn()}
      />
    </QueryClientProvider>,
  );
  return { onStateChange, state };
}

async function startTour(label = "Start guided tour") {
  fireEvent.click(screen.getByRole("button", { name: label }));
  await waitFor(() => expect(tour.start).toHaveBeenCalled());
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getOnboardingConfig.mockResolvedValue({
    sample_docs_enabled: false,
    reset_at: null,
  });
  api.listDocuments.mockResolvedValue({ items: [], total: 0 });
  api.listChatSessions.mockResolvedValue({ items: [], total: 0 });
  tour.start.mockResolvedValue(undefined);
});

afterEach(() => {
  for (const node of document.querySelectorAll("[data-test-anchor]")) {
    node.remove();
  }
});

describe("OnboardingChecklist server reset", () => {
  it("replaces stale state when the server reset is newer", async () => {
    api.getOnboardingConfig.mockResolvedValue({
      sample_docs_enabled: false,
      reset_at: "2026-11-20T00:00:00Z",
    });
    const { onStateChange } = renderChecklist(owner, {
      ...createDefaultOnboardingState(),
      tourSeen: true,
      manuallyCompleted: ["invite_team"],
    });
    const expected = {
      ...createDefaultOnboardingState(),
      acknowledgedResetAt: "2026-11-20T00:00:00Z",
    };

    await waitFor(() => expect(onStateChange).toHaveBeenCalledWith(expected));
    expect(writeOnboardingState).toHaveBeenCalledWith("user-1", expected);
  });

  it("does not ask for admin config as a member", async () => {
    renderChecklist({ ...owner, role: "member" });

    await waitFor(() => expect(api.listDocuments).toHaveBeenCalledTimes(2));
    expect(api.getOnboardingConfig).not.toHaveBeenCalled();
    expect(screen.queryByText("Invite your team")).not.toBeInTheDocument();
  });
});

describe("OnboardingChecklist sample dataset", () => {
  beforeEach(() => {
    api.getOnboardingConfig.mockResolvedValue({
      sample_docs_enabled: true,
      reset_at: null,
    });
  });

  it.each([
    ["org-1", "org-1"],
    [null, ""],
  ])(
    "loads it, refreshes counts and tracks organization %s",
    async (organizationId, tracked) => {
      api.loadSampleDataset.mockResolvedValue({});
      renderChecklist({ ...owner, organizationId });

      fireEvent.click(
        await screen.findByRole("button", { name: "Load sample dataset" }),
      );

      await waitFor(() =>
        expect(trackOnboardingEvent).toHaveBeenCalledWith(
          "onboarding_sample_docs_loaded",
          { organization_id: tracked },
        ),
      );
      await waitFor(() => expect(api.listDocuments).toHaveBeenCalledTimes(4));
    },
  );

  it("disables the button while loading", async () => {
    api.loadSampleDataset.mockReturnValue(new Promise(() => {}));
    renderChecklist();

    fireEvent.click(
      await screen.findByRole("button", { name: "Load sample dataset" }),
    );

    expect(
      await screen.findByRole("button", { name: "Loading…" }),
    ).toBeDisabled();
  });
});

describe("OnboardingChecklist guided tour", () => {
  it("points steps at the anchors present in the page", async () => {
    const anchors = [
      "nav-documents",
      "nav-chat",
      "nav-settings",
      "checklist-trigger",
    ].map((name) => {
      const node = document.createElement("div");
      node.setAttribute("data-onboarding", name);
      node.setAttribute("data-test-anchor", "true");
      document.body.appendChild(node);
      return node;
    });
    renderChecklist();
    await startTour();

    const options = tour.setOptions.mock.calls[0][0];
    expect(
      options.steps.map((step: { element?: Element }) => step.element),
    ).toEqual([undefined, ...anchors]);
    expect(options.doneLabel).toBe("Done");
    expect(
      screen.getByRole("button", { name: "Start guided tour" }),
    ).toBeDisabled();
    expect(trackOnboardingEvent).toHaveBeenCalledWith(
      "onboarding_tour_started",
    );
  });

  it("records a completed tour", async () => {
    const { onStateChange, state } = renderChecklist();
    await startTour();

    expect(
      tour.setOptions.mock.calls[0][0].steps.map(
        (step: { element?: Element }) => step.element,
      ),
    ).toEqual([undefined, undefined, undefined, undefined, undefined]);

    act(() => tour.onComplete.mock.calls[0][0]());

    expect(onStateChange).toHaveBeenCalledWith({ ...state, tourSeen: true });
    expect(writeOnboardingState).toHaveBeenCalledWith("user-1", {
      ...state,
      tourSeen: true,
    });
    expect(trackOnboardingEvent).toHaveBeenCalledWith(
      "onboarding_tour_completed",
    );
    expect(
      screen.getByRole("button", { name: "Start guided tour" }),
    ).toBeEnabled();
  });

  it("re-enables replay after the tour is exited", async () => {
    const { onStateChange } = renderChecklist(owner, {
      ...createDefaultOnboardingState(),
      tourSeen: true,
    });
    await startTour("Replay guided tour");

    act(() => tour.onExit.mock.calls[0][0]());

    expect(
      screen.getByRole("button", { name: "Replay guided tour" }),
    ).toBeEnabled();
    expect(onStateChange).not.toHaveBeenCalled();
  });

  it("re-enables the button when the tour cannot start", async () => {
    tour.start.mockRejectedValue(new Error("no overlay"));
    renderChecklist();
    await startTour();

    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Start guided tour" }),
      ).toBeEnabled(),
    );
  });
});

describe("OnboardingCtaBanner without an action target", () => {
  it("renders neither a link nor a button", () => {
    render(
      <OnboardingCtaBanner
        title="Nudge"
        description="Details"
        actionLabel="Do it"
      />,
    );

    expect(screen.getByText("Nudge")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });
});
