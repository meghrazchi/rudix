import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { AdminQueryError } from "@/components/admin/bots/AdminQueryError";
import { apiError } from "@/components/admin/bots/testSupport";

const show = (error: unknown) => {
  const onRetry = vi.fn();
  render(<AdminQueryError error={error} onRetry={onRetry} />);
  return onRetry;
};

it("says that the page is for admins only", () => {
  show(apiError(403));
  expect(screen.getByText("Admins only")).toBeInTheDocument();
});

it("says how long to wait after too many requests", () => {
  const onRetry = show(apiError(429, { retry_after_seconds: 12 }));
  expect(screen.getByText(/Try again in 12 seconds/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(onRetry).toHaveBeenCalled();
});

it("asks to wait when the time is not known", () => {
  show(apiError(429));
  expect(screen.getByText(/Wait a moment/)).toBeInTheDocument();
});

it("shows other errors with a retry", () => {
  const onRetry = show(apiError(500));
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(onRetry).toHaveBeenCalled();
});
