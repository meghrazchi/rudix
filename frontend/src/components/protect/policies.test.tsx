import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { PoliciesPage } from "@/components/protect/PoliciesPage";
import {
  answer,
  apiError,
  findDialog,
  granted,
  renderProtect,
  sent,
  setUpProtectBackend,
} from "@/test/protect";

vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (await import("@/test/protect")).serve,
}));
vi.mock("@/lib/use-permissions", async () => {
  const { granted: names } = await import("@/test/protect");
  return {
    useEffectivePermissions: () => ({
      hasPermission: (name: string) => names.has(name),
    }),
  };
});

setUpProtectBackend();

const int = (minimum?: number, maximum?: number) => ({
  type: "integer",
  minimum,
  maximum,
});
const DETECTORS = [
  {
    key: "cross_scope_exposure",
    available: true,
    default_severity: "high",
    default_thresholds: {
      window_minutes: 60,
      min_scope_values: 2,
      scope_types: [],
    },
    threshold_schema: {
      properties: {
        window_minutes: int(5, 1440),
        min_scope_values: int(2, 50),
        scope_types: { type: "array" },
      },
    },
    actions: ["record", "alert", "require_approval", "block"],
  },
  {
    key: "sensitive_output",
    available: true,
    default_severity: null,
    default_thresholds: {
      window_minutes: 60,
      min_findings: 1,
      min_confidence: "high",
      redact_personal_data: false,
      brand_new_limit: 3,
    },
    threshold_schema: {
      properties: {
        window_minutes: int(5, 1440),
        min_findings: int(1, 100),
        min_confidence: { type: "string" },
        redact_personal_data: { type: "boolean" },
        // A limit of a newer backend, without a text or a range.
        brand_new_limit: int(),
      },
    },
    actions: ["record", "alert"],
  },
  {
    key: "restricted_topic",
    available: true,
    default_severity: "medium",
    default_thresholds: { topic_ids: [] },
    threshold_schema: { properties: { topic_ids: { type: "array" } } },
    actions: ["record", "alert"],
  },
  {
    key: "data_harvesting",
    available: false,
    default_severity: "medium",
    default_thresholds: {},
    threshold_schema: {},
    actions: ["record"],
  },
];
const POLICY = {
  id: "p1",
  name: "Client mix",
  detector: "cross_scope_exposure",
  is_builtin: true,
  enabled: true,
  severity: "critical",
  thresholds: {
    window_minutes: 30,
    min_scope_values: 3,
    scope_types: ["customer"],
  },
  applies_to: "agents",
  action: "record",
  version: 7,
};
const SETTINGS = {
  monitoring_enabled: true,
  event_retention_days: 90,
  issue_retention_days: 365,
  event_retention_is_default: true,
  issue_retention_is_default: true,
  show_monitoring_notice: true,
};

function backend(extra: object = {}, settings: object = {}) {
  answer("GET /ai-security/policies", {
    items: [POLICY],
    detectors: DETECTORS,
    inline_guard_enabled: true,
    ...extra,
  });
  answer("GET /ai-security/settings", { ...SETTINGS, ...settings });
  answer("GET /content-detectors", {
    items: [
      { id: "t1", kind: "topic", name: "Mergers" },
      { id: "t2", kind: "regex", name: "Contract number" },
    ].map((item) => ({
      ...item,
      config: {},
      enabled: true,
      blocks_answers: false,
      version: 1,
    })),
  });
}

describe("policy list", () => {
  it("tells when monitoring and outbound checks are off", async () => {
    backend(
      { inline_guard_enabled: false, items: [{ ...POLICY, enabled: false }] },
      { monitoring_enabled: false },
    );
    renderProtect(<PoliciesPage />);
    expect(await screen.findByText("Client mix")).toBeInTheDocument();
    expect(screen.getByText("Off")).toBeInTheDocument();
    expect(await screen.findByText(/monitoring is off/)).toBeInTheDocument();
    expect(screen.getByText(/^Outbound checks are off/)).toBeInTheDocument();
  });

  it("is empty and read-only for a reader", async () => {
    granted.delete("ai_security:manage");
    backend({ items: [] });
    const { unmount } = renderProtect(<PoliciesPage />);
    expect(await screen.findByText("No policies yet")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    unmount();
    backend();
    renderProtect(<PoliciesPage />);
    expect(await screen.findByText("Client mix")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});

describe("policy dialog", () => {
  it("changes a policy and keeps its version", async () => {
    backend({
      items: [{ ...POLICY, action: "block" }],
      detectors: [
        { ...DETECTORS[0], actions: ["record", "alert"] },
        DETECTORS[1],
      ],
    });
    const user = userEvent.setup();
    answer("PUT /ai-security/policies/p1", POLICY);
    renderProtect(<PoliciesPage />);
    await user.click(await screen.findByRole("button", { name: "Client mix" }));
    const dialog = await findDialog();
    expect(within(dialog).getByLabelText("What to watch for")).toBeDisabled();
    // The action stays selectable although it is not offered now.
    expect(within(dialog).getByLabelText("Action")).toHaveValue("block");
    expect(
      within(dialog).getByText(/It reacts when content of 3 or more scopes/),
    ).toHaveTextContent("within 30 minutes");
    expect(within(dialog).getByText(/covers agents only/)).toBeInTheDocument();

    const window = within(dialog).getByLabelText("Period in minutes");
    await user.clear(window);
    expect(within(dialog).getByText(/within \? minutes/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(
      await within(dialog).findByText("Enter a whole number within the limits"),
    ).toBeInTheDocument();
    expect(sent("PUT /ai-security/policies/p1")).toHaveLength(0);

    await user.type(window, "60");
    const types = within(dialog).getByLabelText("Scope types");
    await user.clear(types);
    await user.type(types, "customer\n\n region \ncustomer");
    await user.click(within(dialog).getByLabelText("Policy is on"));
    expect(
      within(dialog).getByText("Nothing: the policy is off."),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    // 60 is the default, so it is not stored and follows later defaults.
    expect(sent("PUT /ai-security/policies/p1")[0].json).toEqual({
      name: "Client mix",
      enabled: false,
      severity: "critical",
      applies_to: "agents",
      action: "block",
      thresholds: { min_scope_values: 3, scope_types: ["customer", "region"] },
      version: 7,
    });
  });

  it("creates a policy for another detector and shows a refusal", async () => {
    backend();
    const user = userEvent.setup();
    answer("POST /ai-security/policies", apiError(409, "policy_exists"));
    renderProtect(<PoliciesPage />);
    await user.click(await screen.findByRole("button", { name: "New policy" }));
    const dialog = await findDialog();
    // A detector that is not available is not offered.
    expect(
      within(dialog).queryByRole("option", { name: "Data harvesting" }),
    ).not.toBeInTheDocument();
    await user.selectOptions(
      within(dialog).getByLabelText("What to watch for"),
      "sensitive_output",
    );
    // The window has no effect on this detector, so it is not asked for.
    expect(
      within(dialog).queryByLabelText("Period in minutes"),
    ).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText("brand_new_limit")).toHaveValue("3");
    expect(within(dialog).getByLabelText("Severity")).toHaveValue("medium");
    expect(
      within(dialog).getByText(/not available for this policy now/),
    ).toBeInTheDocument();
    await user.selectOptions(
      within(dialog).getByLabelText("Confidence needed"),
      "medium",
    );
    await user.click(within(dialog).getByLabelText(/Replace personal data/));
    await user.type(within(dialog).getByLabelText("Name"), " Outgoing ");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "already in use",
    );
    expect(sent("POST /ai-security/policies")[0].json).toEqual({
      detector: "sensitive_output",
      name: "Outgoing",
      enabled: true,
      severity: "medium",
      applies_to: "all",
      action: "record",
      thresholds: { min_confidence: "medium", redact_personal_data: true },
    });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("says that there are no topics", async () => {
    backend({ detectors: [DETECTORS[2]] });
    answer("GET /content-detectors", { items: [] });
    renderProtect(<PoliciesPage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "New policy" }),
    );
    expect(
      await screen.findByText("There are no topic detectors yet."),
    ).toBeInTheDocument();
  });

  it("chooses topics", async () => {
    backend();
    const user = userEvent.setup();
    answer("POST /ai-security/policies", {
      ...POLICY,
      detector: "restricted_topic",
    });
    renderProtect(<PoliciesPage />);
    await user.click(await screen.findByRole("button", { name: "New policy" }));
    const dialog = await findDialog();
    await user.selectOptions(
      within(dialog).getByLabelText("What to watch for"),
      "restricted_topic",
    );
    await user.click(await within(dialog).findByLabelText("Mergers"));
    expect(
      within(dialog).queryByLabelText("Contract number"),
    ).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Name"), "Deals");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(sent("POST /ai-security/policies")[0]?.json).toMatchObject({
        thresholds: { topic_ids: ["t1"] },
      }),
    );
  });

  it("offers no form when no detector is available", async () => {
    backend({ detectors: [DETECTORS[3]], items: [] });
    renderProtect(<PoliciesPage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "New policy" }),
    );
    const dialog = await findDialog();
    expect(
      within(dialog).queryByRole("button", { name: "Save" }),
    ).not.toBeInTheDocument();
    expect(
      within(dialog).getByText(/is not available on this server now/),
    ).toBeInTheDocument();
  });

  it("explains a policy whose detector is gone", async () => {
    backend({ detectors: [DETECTORS[1]] });
    renderProtect(<PoliciesPage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Client mix" }),
    );
    const dialog = await findDialog();
    expect(dialog).toHaveAccessibleName("Edit policy");
    expect(
      within(dialog).getByText(/is not available on this server now/),
    ).toBeInTheDocument();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Close" }),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
