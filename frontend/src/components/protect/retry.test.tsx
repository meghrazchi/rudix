import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentType } from "react";
import { describe, expect, it, vi } from "vitest";

import { AgentInsightsPage } from "@/components/protect/AgentInsightsPage";
import { DetectorsPage } from "@/components/protect/DetectorsPage";
import { FindingsPage } from "@/components/protect/FindingsPage";
import { PoliciesPage } from "@/components/protect/PoliciesPage";
import { ProtectSettingsPage } from "@/components/protect/ProtectSettingsPage";
import { ScanPoliciesPage } from "@/components/protect/ScanPoliciesPage";
import { ScopeLabelDialog } from "@/components/protect/ScopeLabelDialog";
import {
  answer,
  apiError,
  renderProtect,
  sent,
  setUpProtectBackend,
} from "@/test/protect";

vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (await import("@/test/protect")).serve,
}));
vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => ({ hasPermission: () => true }),
}));

setUpProtectBackend();

const ALL = [
  "GET /ai-security/policies",
  "GET /ai-security/settings",
  "GET /ai-security/insights/trends",
  "GET /ai-security/insights/agents",
  "GET /ai-security/insights/topics",
  "GET /content-detectors",
  "GET /data-scan/findings",
  "GET /data-scan/policies",
  "GET /data-scopes",
];

describe("a page that could not be loaded", () => {
  it.each<[string, ComponentType, number, string]>([
    ["insights", AgentInsightsPage, 0, "GET /ai-security/insights/trends"],
    ["policies", PoliciesPage, 0, "GET /ai-security/policies"],
    ["detectors", DetectorsPage, 0, "GET /content-detectors"],
    ["findings", FindingsPage, 0, "GET /data-scan/findings"],
    ["scan policies", ScanPoliciesPage, 0, "GET /data-scan/policies"],
    ["scope labels", ProtectSettingsPage, 1, "GET /data-scopes"],
  ])("%s asks again on request", async (_name, Page, position, route) => {
    ALL.forEach((path) => answer(path, apiError(500)));
    renderProtect(<Page />);
    await vi.waitFor(() =>
      expect(
        screen.getAllByRole("button", { name: "Retry" }).length,
      ).toBeGreaterThan(position),
    );
    const before = sent(route).length;
    await userEvent.click(
      screen.getAllByRole("button", { name: "Retry" })[position],
    );
    await vi.waitFor(() => expect(sent(route)).toHaveLength(before + 1));
  });
  it("a scope label that could not be loaded can be closed", async () => {
    answer("GET /data-scopes/a", apiError(500));
    const onClose = vi.fn();
    renderProtect(<ScopeLabelDialog labelId="a" onClose={onClose} />);
    const retry = await screen.findByRole("button", { name: "Retry" });
    await userEvent.click(retry);
    await vi.waitFor(() => expect(sent("GET /data-scopes/a")).toHaveLength(2));
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });
});
