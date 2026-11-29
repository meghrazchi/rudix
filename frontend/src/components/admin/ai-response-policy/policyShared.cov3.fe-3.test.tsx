import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  PolicyStatusBadge,
  emptyForm,
  formToRequest,
  policyToForm,
  topicsToRaw,
} from "@/components/admin/ai-response-policy/policyShared";
import type { AiResponsePolicyResponse } from "@/lib/api/ai-response-policy";

const bare: AiResponsePolicyResponse = {
  policy_id: "p-1",
  organization_id: "org-1",
  policy_name: "Default",
  description: null,
  is_active: false,
  citation_mode: "disabled",
  min_confidence_threshold: null,
  no_answer_behavior: "allow",
  grounded_verification_mode: "off",
  grounded_verification_threshold: null,
  stale_source_behavior: "ignore",
  blocked_topics: [],
  allowed_topics: null,
  min_sources_required: null,
  disclaimer_text: null,
  disclaimer_position: "append",
  refusal_message: null,
  created_by_id: null,
  updated_by_id: null,
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
};

describe("policyToForm", () => {
  it("turns null fields into empty inputs", () => {
    expect(policyToForm(bare)).toMatchObject({
      description: "",
      min_confidence_threshold: "",
      blocked_topics: "",
      allowed_topics: "",
      min_sources_required: "",
      disclaimer_text: "",
      refusal_message: "",
      disclaimer_position: "append",
    });
    expect(topicsToRaw(undefined)).toBe("");
  });

  it("keeps zero thresholds and joins topics", () => {
    expect(
      policyToForm({
        ...bare,
        description: "d",
        min_confidence_threshold: 0,
        min_sources_required: 0,
        blocked_topics: ["a", "b"],
        allowed_topics: ["c"],
        disclaimer_text: "note",
        refusal_message: "no",
      }),
    ).toMatchObject({
      description: "d",
      min_confidence_threshold: "0",
      min_sources_required: "0",
      blocked_topics: "a, b",
      allowed_topics: "c",
      disclaimer_text: "note",
      refusal_message: "no",
    });
  });
});

describe("formToRequest", () => {
  it("sends nulls for blank optional inputs", () => {
    expect(formToRequest({ ...emptyForm(), policy_name: "  Name  " })).toEqual({
      policy_name: "Name",
      description: null,
      citation_mode: "recommended",
      min_confidence_threshold: null,
      no_answer_behavior: "warn",
      stale_source_behavior: "warn",
      blocked_topics: [],
      allowed_topics: null,
      min_sources_required: null,
      disclaimer_text: null,
      disclaimer_position: "prepend",
      refusal_message: null,
    });
  });

  it("parses numbers and trims text and topics", () => {
    expect(
      formToRequest({
        ...emptyForm(),
        policy_name: "N",
        description: " about ",
        min_confidence_threshold: "0.5",
        min_sources_required: "2",
        blocked_topics: " a , ,b ",
        allowed_topics: "c, d",
        disclaimer_text: " note ",
        refusal_message: " no ",
      }),
    ).toMatchObject({
      description: "about",
      min_confidence_threshold: 0.5,
      min_sources_required: 2,
      blocked_topics: ["a", "b"],
      allowed_topics: ["c", "d"],
      disclaimer_text: "note",
      refusal_message: "no",
    });
  });
});

describe("PolicyStatusBadge", () => {
  it.each([
    [true, "Active", "bg-green-100"],
    [false, "Inactive", "bg-gray-100"],
  ])("renders active=%s", (isActive, label, className) => {
    render(<PolicyStatusBadge isActive={isActive} />);
    expect(screen.getByText(label)).toHaveClass(className);
  });
});
