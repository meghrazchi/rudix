import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DynamicRuleBuilder } from "@/components/collections/DynamicRuleBuilder";
import type { DynamicRuleSet, RuleCondition } from "@/lib/api/collections";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const mockApi = vi.hoisted(() => ({
  previewCollectionRules: vi.fn(),
}));

vi.mock("@/lib/api/collections", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/collections")>();
  return {
    ...actual,
    previewCollectionRules: (...args: unknown[]) =>
      mockApi.previewCollectionRules(...args),
  };
});

const onChange = vi.fn<(next: DynamicRuleSet) => void>();

function Harness({ initial }: { initial: DynamicRuleSet }) {
  const [value, setValue] = useState(initial);
  return (
    <DynamicRuleBuilder
      collectionId="col-1"
      value={value}
      onChange={(next) => {
        onChange(next);
        setValue(next);
      }}
    />
  );
}

function renderBuilder(conditions: RuleCondition[]) {
  return renderWithProviders(
    <Harness initial={{ logic: "and", conditions }} />,
    { queryClient: createTestQueryClient() },
  );
}

function lastConditions(): RuleCondition[] {
  return onChange.mock.lastCall![0].conditions;
}

const fileType: RuleCondition = {
  field: "file_type",
  operator: "eq",
  value: "pdf",
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe("DynamicRuleBuilder field changes", () => {
  it.each<[string, RuleCondition]>([
    ["tags", { field: "tags", operator: "contains", value: "" }],
    [
      "uploaded_by_user_id",
      { field: "uploaded_by_user_id", operator: "eq", value: "" },
    ],
    [
      "ingestion_source",
      { field: "ingestion_source", operator: "eq", value: "upload" },
    ],
    ["status", { field: "status", operator: "eq", value: "indexed" }],
  ])("resets operator and value for %s", async (field, expected) => {
    renderBuilder([fileType]);
    await userEvent.selectOptions(screen.getByLabelText("Rule field"), field);
    expect(lastConditions()).toEqual([expected]);
  });

  it("keeps typed text for a text field", async () => {
    renderBuilder([{ field: "tags", operator: "contains", value: "" }]);
    await userEvent.type(screen.getByLabelText("Rule value"), "hr");
    expect(lastConditions()[0]!.value).toBe("hr");
    expect(screen.getByLabelText("Rule value")).toHaveValue("hr");
  });

  it("shows an empty text input when the stored value is a list", () => {
    renderBuilder([{ field: "tags", operator: "contains", value: ["a"] }]);
    expect(screen.getByLabelText("Rule value")).toHaveValue("");
  });

  it("stores the chosen option of a single select", async () => {
    renderBuilder([
      { field: "ingestion_source", operator: "eq", value: "upload" },
    ]);
    await userEvent.selectOptions(
      screen.getByLabelText("Rule value"),
      "connector",
    );
    expect(lastConditions()[0]!.value).toBe("connector");
  });

  it("falls back to the first option when a single select holds a list", () => {
    renderBuilder([{ field: "file_type", operator: "eq", value: ["docx"] }]);
    expect(screen.getByLabelText("Rule value")).toHaveValue("pdf");
  });
});

describe("DynamicRuleBuilder operator changes", () => {
  it.each<[string, RuleCondition, string, string | string[]]>([
    ["wraps a string into a list", fileType, "in", ["pdf"]],
    ["drops an empty string", { ...fileType, value: "" }, "in", []],
    [
      "resets a non-string single value",
      { ...fileType, value: ["pdf"] },
      "in",
      [],
    ],
    [
      "takes the first list entry",
      { ...fileType, operator: "in", value: ["docx", "txt"] },
      "eq",
      "docx",
    ],
    [
      "uses an empty string for an empty list",
      { ...fileType, operator: "in", value: [] },
      "neq",
      "",
    ],
    [
      "uses an empty string for a non-list multi value",
      { ...fileType, operator: "in", value: "pdf" },
      "eq",
      "",
    ],
    [
      "keeps the list between multi operators",
      { ...fileType, operator: "in", value: ["txt"] },
      "not_in",
      ["txt"],
    ],
  ])("%s", async (_name, condition, operator, expected) => {
    renderBuilder([condition]);
    await userEvent.selectOptions(
      screen.getByLabelText("Rule operator"),
      operator,
    );
    expect(lastConditions()).toEqual([
      { field: "file_type", operator, value: expected },
    ]);
  });

  it("adds and removes multi-select values", async () => {
    renderBuilder([{ ...fileType, operator: "in", value: ["pdf"] }]);

    await userEvent.click(screen.getByRole("checkbox", { name: "TXT" }));
    expect(lastConditions()[0]!.value).toEqual(["pdf", "txt"]);

    await userEvent.click(screen.getByRole("checkbox", { name: "PDF" }));
    expect(lastConditions()[0]!.value).toEqual(["txt"]);
    expect(screen.getByRole("checkbox", { name: "PDF" })).not.toBeChecked();
  });

  it("treats a non-list multi value as nothing selected", () => {
    renderBuilder([{ ...fileType, operator: "in", value: "pdf" }]);
    expect(screen.getByRole("checkbox", { name: "PDF" })).not.toBeChecked();
  });
});

describe("DynamicRuleBuilder condition list", () => {
  it("updates only the edited row and removes the chosen row", async () => {
    renderBuilder([
      fileType,
      { field: "tags", operator: "contains", value: "x" },
    ]);
    const second = screen.getByTestId("condition-row-1");

    await userEvent.type(within(second).getByLabelText("Rule value"), "y");
    expect(lastConditions()).toEqual([
      fileType,
      { field: "tags", operator: "contains", value: "xy" },
    ]);

    await userEvent.click(
      within(screen.getByTestId("condition-row-0")).getByLabelText(
        "Remove condition",
      ),
    );
    expect(lastConditions()).toEqual([
      { field: "tags", operator: "contains", value: "xy" },
    ]);
    expect(screen.queryByLabelText("Remove condition")).not.toBeInTheDocument();
  });

  it("hides the add button at twenty conditions", () => {
    renderBuilder(Array.from({ length: 20 }, () => ({ ...fileType })));
    expect(screen.getAllByTestId(/condition-row-/)).toHaveLength(20);
    expect(screen.queryByText("Add condition")).not.toBeInTheDocument();
  });
});

describe("DynamicRuleBuilder preview", () => {
  function doc(id: string, fileTypeName: string) {
    return {
      document_id: id,
      filename: `${id}.${fileTypeName}`,
      file_type: fileTypeName,
      language: "en",
      status: "indexed",
      trust_status: "current",
      tags: null,
      ingestion_source: "upload",
    };
  }

  async function openAndRun() {
    renderBuilder([fileType]);
    await userEvent.click(screen.getByText("Show document preview"));
    await userEvent.click(screen.getByText("Run preview"));
  }

  it("shows the pending state while the preview runs", async () => {
    mockApi.previewCollectionRules.mockReturnValue(new Promise(() => {}));
    await openAndRun();

    expect(screen.getByRole("button", { name: /Running…/ })).toBeDisabled();
    expect(screen.getByText("Matching documents…")).toBeInTheDocument();
    expect(mockApi.previewCollectionRules).toHaveBeenCalledWith(
      "col-1",
      { logic: "and", conditions: [fileType] },
      20,
    );
  });

  it("reports when nothing matches", async () => {
    mockApi.previewCollectionRules.mockResolvedValue({ total: 0, items: [] });
    await openAndRun();

    expect(await screen.findByText("No documents match")).toBeInTheDocument();
    expect(screen.queryByRole("listitem")).not.toBeInTheDocument();
  });

  it("uses the singular form and a per-type icon", async () => {
    mockApi.previewCollectionRules.mockResolvedValue({
      total: 1,
      items: [doc("a", "docx")],
    });
    await openAndRun();

    expect(await screen.findByText("1 document matches")).toBeInTheDocument();
    expect(screen.getByRole("listitem")).toHaveTextContent("article");
    expect(screen.queryByText("(showing first 20)")).not.toBeInTheDocument();
  });

  it("notes truncation above twenty matches", async () => {
    mockApi.previewCollectionRules.mockResolvedValue({
      total: 25,
      items: [doc("b", "txt"), doc("c", "pdf")],
    });
    await openAndRun();

    expect(await screen.findByText("25 documents match")).toBeInTheDocument();
    expect(screen.getByText("(showing first 20)")).toBeInTheDocument();
    const rows = screen.getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("description");
    expect(rows[1]).toHaveTextContent("picture_as_pdf");
  });

  it("hides the panel again", async () => {
    renderBuilder([fileType]);
    await userEvent.click(screen.getByText("Show document preview"));
    await userEvent.click(screen.getByText("Hide preview"));
    expect(screen.queryByText("Run preview")).not.toBeInTheDocument();
    expect(screen.getByText("Show document preview")).toBeInTheDocument();
  });
});
