import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminFreshnessThresholdPage } from "@/components/admin/AdminFreshnessThresholdPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({ get: vi.fn(), patch: vi.fn() }));
vi.mock("@/lib/api/freshness-thresholds", () => ({
  getFreshnessThresholds: () => m.get(),
  patchFreshnessThresholds: (body: unknown) => m.patch(body),
}));

const RULES = {
  organization_id: "o1",
  warn_stale_after_days: 30,
  warn_unreviewed_after_days: null,
  auto_exclude_deprecated: true,
  auto_exclude_expired: false,
  label: null,
  updated_at: null as string | null,
};
const save = () => screen.getByRole("button", { name: "Save changes" });
const stale = () => screen.getByLabelText("Outdated after (days)");
const unreviewed = () =>
  screen.getByLabelText("Warn without review after (days)");
const set = (field: HTMLElement, value: string) =>
  fireEvent.change(field, { target: { value } });

beforeEach(() => {
  vi.resetAllMocks();
  m.get.mockResolvedValue(RULES);
  m.patch.mockImplementation(async (body: object) => ({
    ...RULES,
    ...body,
    updated_at: "2026-06-01T00:00:00Z",
  }));
});

it("shows the rules; saving needs a change", async () => {
  renderWithProviders(<AdminFreshnessThresholdPage />);
  await screen.findByTestId("freshness-threshold-form");
  expect(stale()).toHaveValue("30");
  expect(unreviewed()).toHaveValue("");
  expect(
    screen.getByRole("checkbox", { name: "Leave out replaced sources" }),
  ).toBeChecked();
  expect(
    screen.getByRole("checkbox", { name: "Leave out expired sources" }),
  ).not.toBeChecked();
  expect(save()).toBeDisabled();
  expect(screen.queryByText(/Last change/)).toBeNull();
});

it("saves the changes, an empty field means the default", async () => {
  m.patch.mockRejectedValueOnce(apiError(500, "Not saved"));
  renderWithProviders(<AdminFreshnessThresholdPage />);
  await screen.findByTestId("freshness-threshold-form");
  set(stale(), "");
  set(unreviewed(), "120");
  fireEvent.click(
    screen.getByRole("checkbox", { name: "Leave out expired sources" }),
  );
  await waitFor(() => expect(save()).toBeEnabled());
  fireEvent.click(save());
  expect(await screen.findByRole("alert")).toHaveTextContent("Not saved");
  fireEvent.click(save());
  expect(await screen.findByRole("status")).toHaveTextContent("Saved");
  expect(m.patch).toHaveBeenLastCalledWith({
    warn_stale_after_days: null,
    warn_unreviewed_after_days: 120,
    auto_exclude_deprecated: true,
    auto_exclude_expired: true,
  });
  expect(screen.getByText(/Last change/)).toBeInTheDocument();
  expect(save()).toBeDisabled();
});

it("refuses days outside 1 to 3650", async () => {
  renderWithProviders(<AdminFreshnessThresholdPage />);
  await screen.findByTestId("freshness-threshold-form");
  for (const [field, value] of [
    [stale(), "0"],
    [unreviewed(), "3651"],
    [stale(), "1.5"],
  ] as const) {
    set(field, value);
    await waitFor(() => expect(field).toBeInvalid());
  }
  expect(screen.getAllByText(/whole number from 1 to/)).toHaveLength(2);
  expect(save()).toBeDisabled();
});

it("shows forbidden, and an error with retry", async () => {
  m.get.mockRejectedValueOnce(apiError(403));
  const { unmount } = renderWithProviders(<AdminFreshnessThresholdPage />);
  expect(await screen.findByText("You do not have access")).toBeInTheDocument();
  unmount();
  m.get.mockRejectedValueOnce(apiError(500, "Rules are down"));
  renderWithProviders(<AdminFreshnessThresholdPage />);
  await screen.findByText("Rules are down");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(
    await screen.findByTestId("freshness-threshold-form"),
  ).toBeInTheDocument();
});
