import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ServiceAccountCard, TokenCard } from "./AccountCards";
import { AccountFormPanel } from "./AccountFormPanel";
import { CopyButton } from "./svcShared";
import { TokenFormPanel } from "./TokenFormPanel";
import { TokensPanel } from "./TokensPanel";
import { getApiErrorMessage } from "@/lib/api/errors";
import type {
  ServiceAccount,
  ServiceAccountToken,
} from "@/lib/api/service-accounts";
import { StepUpCancelledError } from "@/lib/auth/step-up";

const api = vi.hoisted(() => ({
  createServiceAccount: vi.fn(),
  updateServiceAccount: vi.fn(),
  createToken: vi.fn(),
  listTokens: vi.fn(),
  revokeToken: vi.fn(),
  rotateToken: vi.fn(),
}));

const stepUp = vi.hoisted(() => ({ cancel: false, run: vi.fn() }));

// The extra environment and scope have no label, to show the raw-value fallback.
vi.mock("@/lib/api/service-accounts", () => ({
  ...api,
  VALID_ENVIRONMENTS: ["production", "sandbox"],
  VALID_SCOPES: ["documents:read", "custom:scope"],
}));

vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: async <T,>(action: () => Promise<T>) => {
      stepUp.run();
      if (stepUp.cancel) throw new StepUpCancelledError();
      return action();
    },
    stepUpDialog: null,
  }),
}));

const account = {
  id: "sa-1",
  name: "Nightly sync",
  description: "Old description",
  environment: "sandbox",
  scopes: [],
  is_active: true,
  last_used_at: "2026-11-01T12:00:00Z",
} as unknown as ServiceAccount;

const token = {
  id: "tok-1",
  name: "Primary",
  status: "active",
  token_prefix: "svc_abc",
  last_used_at: "2026-11-01T12:00:00Z",
} as unknown as ServiceAccountToken;

const usedOn = new Date("2026-11-01T12:00:00Z").toLocaleDateString(undefined, {
  month: "short",
  day: "numeric",
  year: "numeric",
});

function wrap(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>,
  );
}

function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

beforeEach(() => {
  vi.clearAllMocks();
  stepUp.cancel = false;
});

describe("AccountFormPanel edit mode", () => {
  function open() {
    const onSaved = vi.fn();
    wrap(
      <AccountFormPanel
        mode="edit"
        existing={account}
        onClose={vi.fn()}
        onSaved={onSaved}
      />,
    );
    return { onSaved };
  }

  it("shows unlabelled environments by value and saves a trimmed edit", async () => {
    api.updateServiceAccount.mockResolvedValue(account);
    const { onSaved } = open();

    expect(screen.getByRole("option", { name: "sandbox" })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("Optional description"), {
      target: { value: "  New description " },
    });
    click("Save changes");

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(account));
    expect(api.updateServiceAccount).toHaveBeenCalledWith("sa-1", {
      name: "Nightly sync",
      description: "New description",
      environment: "sandbox",
    });
  });

  it("shows the API message when the update fails", async () => {
    const error = new Error("name taken");
    api.updateServiceAccount.mockRejectedValue(error);
    const { onSaved } = open();
    click("Save changes");

    expect(
      await screen.findByText(getApiErrorMessage(error)),
    ).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("shows unlabelled scopes by value when creating", () => {
    wrap(
      <AccountFormPanel mode="create" onClose={vi.fn()} onSaved={vi.fn()} />,
    );

    expect(
      screen.getByRole("checkbox", { name: "custom:scope" }),
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Documents — read" }),
    ).toBeInTheDocument();
  });
});

describe("TokenFormPanel step-up", () => {
  it("shows no error when the step-up is cancelled", async () => {
    stepUp.cancel = true;
    const onCreated = vi.fn();
    const { container } = wrap(
      <TokenFormPanel
        account={account}
        onClose={vi.fn()}
        onCreated={onCreated}
      />,
    );
    fireEvent.change(
      screen.getByPlaceholderText("e.g. Primary, GitHub Actions"),
      { target: { value: "CI" } },
    );
    click("Issue token");

    await waitFor(() => expect(stepUp.run).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Issue token" })).toBeEnabled(),
    );
    expect(container.querySelector(".bg-red-50")).toBeNull();
    expect(onCreated).not.toHaveBeenCalled();
    expect(api.createToken).not.toHaveBeenCalled();
  });
});

describe("TokensPanel", () => {
  beforeEach(() => {
    api.listTokens.mockResolvedValue({ items: [token] });
  });

  function open() {
    const onNewToken = vi.fn();
    wrap(
      <TokensPanel
        account={account}
        canManage
        onClose={vi.fn()}
        onIssue={vi.fn()}
        onNewToken={onNewToken}
      />,
    );
    return { onNewToken };
  }

  it("dismisses the revoke confirmation without revoking", async () => {
    open();
    expect(screen.getByText(/sandbox • Active/)).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Revoke “Primary”?");

    click("Cancel");

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.revokeToken).not.toHaveBeenCalled();
  });

  it("issues no new token when rotation fails", async () => {
    api.rotateToken.mockRejectedValue(new Error("rotation refused"));
    const { onNewToken } = open();
    fireEvent.click(await screen.findByRole("button", { name: "Rotate" }));

    await waitFor(() =>
      expect(api.rotateToken).toHaveBeenCalledWith("sa-1", "tok-1"),
    );
    expect(onNewToken).not.toHaveBeenCalled();
    expect(screen.getByText("Primary")).toBeInTheDocument();
    expect(api.listTokens).toHaveBeenCalledTimes(1);
  });
});

describe("account and token cards", () => {
  it("shows when each was last used and unlabelled environments", () => {
    render(
      <>
        <ServiceAccountCard
          account={account}
          canManage={false}
          onEdit={vi.fn()}
          onViewTokens={vi.fn()}
          onDeactivate={vi.fn()}
          onReactivate={vi.fn()}
        />
        <TokenCard
          token={token}
          canManage={false}
          onRevoke={vi.fn()}
          onRotate={vi.fn()}
        />
      </>,
    );

    expect(screen.getByText("sandbox")).toBeInTheDocument();
    expect(screen.getAllByText(`Last used: ${usedOn}`)).toHaveLength(2);
    expect(screen.queryByText("Never used")).not.toBeInTheDocument();
  });
});

describe("CopyButton", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("copies the value and resets its label after two seconds", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    render(<CopyButton value="svc_secret" />);

    await act(async () => {
      click("Copy token");
    });
    expect(writeText).toHaveBeenCalledWith("svc_secret");
    expect(screen.getByRole("button")).toHaveTextContent("Copied!");

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(screen.getByRole("button")).toHaveTextContent("Copy token");
  });
});
