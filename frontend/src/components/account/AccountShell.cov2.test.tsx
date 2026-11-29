import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AccountErrorNotice } from "@/components/account/AccountShell";
import { renderWithProviders } from "@/test/render";

type Notice = Parameters<typeof AccountErrorNotice>[0]["error"];

function renderNotice(error: Notice) {
  return renderWithProviders(<AccountErrorNotice error={error} />);
}

const base = {
  kind: "generic" as const,
  violations: [],
  retryAfterSeconds: null,
  requestId: null,
};

describe("AccountErrorNotice", () => {
  it("renders nothing without an error", () => {
    const { container } = renderNotice(null);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the generic message without a reference when there is no request id", () => {
    renderNotice(base);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong. Please try again.");
    expect(alert).not.toHaveTextContent("Reference");
  });

  it("shows the request id reference", () => {
    renderNotice({ ...base, requestId: "req-42" });
    expect(screen.getByRole("alert")).toHaveTextContent("Reference: req-42");
  });

  it("shows the retry time for rate limits", () => {
    renderNotice({ ...base, kind: "rate_limited", retryAfterSeconds: 30 });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Too many attempts. Try again in 30 seconds.",
    );
  });

  it("shows the no-time rate limit message", () => {
    renderNotice({ ...base, kind: "rate_limited" });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Too many attempts. Please wait a little and try again.",
    );
  });
});
