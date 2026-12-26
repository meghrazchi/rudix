import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OnboardingChecklist } from "@/components/onboarding/OnboardingChecklist";
import { trackOnboardingEvent } from "@/lib/analytics";
import type { AuthenticatedSession } from "@/lib/auth-session";
import {
  createDefaultOnboardingState,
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
  state: OnboardingState = createDefaultOnboardingState(),
) {
  const onStateChange = vi.fn();
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <OnboardingChecklist
        session={owner}
        state={state}
        onStateChange={onStateChange}
        onCollapse={vi.fn()}
        onDismiss={vi.fn()}
      />
    </QueryClientProvider>,
  );
  return { onStateChange };
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getOnboardingConfig.mockResolvedValue({
    sample_docs_enabled: false,
    reset_at: null,
  });
  api.listDocuments.mockResolvedValue({ items: [] });
  api.listChatSessions.mockResolvedValue({ items: [], total: 0 });
  tour.start.mockResolvedValue(undefined);
});

describe("OnboardingChecklist edges", () => {
  it("treats document pages without totals as no documents", async () => {
    renderChecklist();

    await waitFor(() => expect(api.listDocuments).toHaveBeenCalledTimes(2));
    await act(async () => {
      await Promise.resolve();
    });
    // Only the workspace step is complete.
    expect(screen.getByText(/^1 of \d+ steps done$/)).toBeInTheDocument();
  });

  it("keeps earlier manual steps when another is marked done", () => {
    const state: OnboardingState = {
      ...createDefaultOnboardingState(),
      manuallyCompleted: ["invite_team"],
    };
    const { onStateChange } = renderChecklist(state);

    fireEvent.click(screen.getAllByRole("button", { name: "Mark done" })[0]);

    expect(onStateChange).toHaveBeenCalledWith({
      ...state,
      manuallyCompleted: ["invite_team", "inspect_citations"],
    });
  });

  it("ignores a second launch while a tour is running", async () => {
    renderChecklist();
    const button = screen.getByRole("button", { name: "Start guided tour" });
    fireEvent.click(button);
    await waitFor(() => expect(tour.start).toHaveBeenCalledTimes(1));
    expect(button).toBeDisabled();

    // The disabled attribute blocks real clicks, so call the handler React
    // holds to exercise the re-entrancy guard behind it.
    const propsKey = Object.keys(button).find((key) =>
      key.startsWith("__reactProps$"),
    ) as string;
    const props = (
      button as unknown as Record<string, { onClick: () => void }>
    )[propsKey];
    await act(async () => {
      props.onClick();
    });

    expect(tour.start).toHaveBeenCalledTimes(1);
    expect(trackOnboardingEvent).toHaveBeenCalledTimes(1);
  });
});
