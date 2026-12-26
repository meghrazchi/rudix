import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AppQueryProvider } from "@/components/providers/AppQueryProvider";
import { EmptyState } from "@/components/states/EmptyState";
import { LoadingState } from "@/components/states/LoadingState";
import { ErrorState } from "@/components/states/ErrorState";
import { RateLimitState } from "@/components/states/RateLimitState";
import { RetryAction } from "@/components/states/RetryAction";
import { clearAuthSensitiveQueryState } from "@/lib/api/query";
import { normalizeApiError } from "@/lib/api/errors";

describe("ErrorState status titles", () => {
  it("titles a 401 as an invalid session", () => {
    const error = normalizeApiError({
      status: 401,
      payload: null,
      requestId: null,
    });
    render(<ErrorState error={error} compact />);
    expect(screen.getByText("Session is not valid")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveClass("px-3");
  });

  it("falls back to the generic title for a non-API error", () => {
    render(<ErrorState error={new Error("boom")} />);
    expect(screen.getByText("Unable to load")).toBeInTheDocument();
  });

  it("keeps an explicit title and sanitized request id", () => {
    render(
      <ErrorState title="Custom" description="Detail" requestId="req-9" />,
    );
    expect(screen.getByText("Custom")).toBeInTheDocument();
    expect(screen.getByText("Detail")).toBeInTheDocument();
    expect(screen.getByText("req-9")).toBeInTheDocument();
  });

  it("forwards title, description, request id and retry to the rate-limit state", async () => {
    const onRetry = vi.fn();
    const error = normalizeApiError({
      status: 429,
      payload: null,
      requestId: "t-1",
    });
    render(
      <ErrorState
        error={error}
        title="Slow down"
        description="Try later"
        requestId="req-429"
        retryLabel="Again"
        onRetry={onRetry}
        compact
      />,
    );
    expect(screen.getByText("Slow down")).toBeInTheDocument();
    expect(screen.getByText("Try later")).toBeInTheDocument();
    expect(screen.getByText("req-429")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Again" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe("RateLimitState variants", () => {
  it("renders custom copy compactly and without a trace id when none is given", () => {
    render(
      <RateLimitState
        compact
        title="Hold on"
        description="Wait"
        requestId={null}
      />,
    );
    expect(screen.getByText("Hold on")).toBeInTheDocument();
    expect(screen.getByText("Wait")).toBeInTheDocument();
    expect(screen.queryByText("Trace ID:")).toBeNull();
    expect(screen.getByRole("alert")).toHaveClass("px-3");
  });

  it("renders a retry button with a custom label", async () => {
    const onRetry = vi.fn();
    render(<RateLimitState onRetry={onRetry} retryLabel="Go again" />);
    await userEvent.click(screen.getByRole("button", { name: "Go again" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe("RetryAction", () => {
  it("renders nothing without a handler and honors disabled and className", () => {
    const { container, rerender } = render(<RetryAction onRetry={null} />);
    expect(container).toBeEmptyDOMElement();
    rerender(
      <RetryAction onRetry={() => undefined} disabled className="x-btn" />,
    );
    const button = screen.getByRole("button", { name: "Retry" });
    expect(button).toBeDisabled();
    expect(button).toHaveClass("x-btn");
  });
});

describe("RetryAction defaults", () => {
  it("uses the default styling when no className is given", () => {
    render(<RetryAction onRetry={() => undefined} />);
    expect(screen.getByRole("button", { name: "Retry" })).toHaveClass(
      "text-app-ink",
    );
  });
});

describe("AppQueryProvider", () => {
  it("registers its client for auth-sensitive clears and deregisters on unmount", async () => {
    let client: QueryClient | null = null;
    function Probe() {
      client = useQueryClient();
      return null;
    }
    const view = render(
      <AppQueryProvider>
        <Probe />
      </AppQueryProvider>,
    );
    const active = client as unknown as QueryClient;
    active.setQueryData(["secret"], "value");
    await clearAuthSensitiveQueryState();
    expect(active.getQueryData(["secret"])).toBeUndefined();

    view.unmount();
    active.setQueryData(["secret"], "value");
    await clearAuthSensitiveQueryState();
    expect(active.getQueryData(["secret"])).toBe("value");
  });
});

describe("compact and full states", () => {
  it("has a title of its own", () => {
    render(<EmptyState />);
    expect(screen.getByRole("region")).not.toBeEmptyDOMElement();
  });

  it.each([true, false])("shows text and action (compact: %s)", (compact) => {
    render(
      <>
        <EmptyState
          compact={compact}
          title="Nothing here"
          description="Add one"
          action={<button type="button">Add</button>}
        />
        <LoadingState compact={compact} description="One moment" />
      </>,
    );
    expect(screen.getByText("Nothing here")).toHaveClass(
      compact ? "text-sm" : "text-base",
    );
    expect(screen.getByRole("button", { name: "Add" })).toBeInTheDocument();
    expect(screen.getByText("One moment")).toBeInTheDocument();
  });
});
