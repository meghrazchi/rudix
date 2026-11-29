import { describe, expect, it } from "vitest";

import type {
  GovernancePolicyResponse,
  GovernancePolicyState,
} from "@/lib/api/admin-governance";

import {
  DEFAULT_NEW_SERVER,
  clonePolicy,
  formatCommaList,
  parseCommaList,
  parseDecimal,
  parseInteger,
  resolveInitialPolicy,
} from "./utils";

const makePolicy = (): GovernancePolicyState =>
  ({
    agentic_mode_enabled: true,
    mcp_exposure_enabled: false,
    allow_side_effect_tools: false,
    allowed_tool_names: ["search"],
    budgets: { max_steps: 3 },
    external_mcp_servers: [
      {
        server_id: "s1",
        allow_tools: ["a"],
        read_only_tools: ["b"],
        side_effect_tools: ["c"],
        required_roles: ["admin"],
      },
    ],
  }) as unknown as GovernancePolicyState;

describe("governance utils", () => {
  it("parses and formats comma lists", () => {
    expect(parseCommaList(" a, b ,, c ,")).toEqual(["a", "b", "c"]);
    expect(parseCommaList("")).toEqual([]);
    expect(formatCommaList(["x", "y"])).toBe("x, y");
  });

  it("parses integers and decimals, returning null for blank/invalid", () => {
    expect(parseInteger("  ")).toBeNull();
    expect(parseInteger("abc")).toBeNull();
    expect(parseInteger("42")).toBe(42);
    expect(parseDecimal("")).toBeNull();
    expect(parseDecimal("x")).toBeNull();
    expect(parseDecimal("1.5")).toBe(1.5);
  });

  it("exposes safe defaults for new servers", () => {
    expect(DEFAULT_NEW_SERVER.required_roles).toBe("owner,admin");
    expect(DEFAULT_NEW_SERVER.expose_on_mcp_surface).toBe(false);
    expect(DEFAULT_NEW_SERVER.approval_required_for_side_effect).toBe(true);
  });

  it("clones policies deeply so mutations do not leak", () => {
    const original = makePolicy();
    const copy = clonePolicy(original);
    expect(copy).toEqual(original);
    copy.allowed_tool_names.push("z");
    copy.budgets.max_steps = 99;
    copy.external_mcp_servers[0].allow_tools.push("q");
    expect(original.allowed_tool_names).toEqual(["search"]);
    expect(original.budgets.max_steps).toBe(3);
    expect(original.external_mcp_servers[0].allow_tools).toEqual(["a"]);
  });

  it("resolves the initial policy from draft, response, or null", () => {
    const draft = makePolicy();
    const response = { policy: makePolicy() } as GovernancePolicyResponse;
    expect(resolveInitialPolicy(draft, response)).toBe(draft);
    expect(resolveInitialPolicy(null, undefined)).toBeNull();
    const resolved = resolveInitialPolicy(null, response);
    expect(resolved).toEqual(response.policy);
    expect(resolved).not.toBe(response.policy);
  });
});
