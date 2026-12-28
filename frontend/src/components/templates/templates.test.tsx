import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { StatTile } from "@/components/ui";
import {
  DashboardTemplate,
  DetailTemplate,
  FormTemplate,
  ListTemplate,
} from "@/components/templates";

describe("DashboardTemplate", () => {
  it("orders attention, numbers, charts and lists", () => {
    const { container, rerender } = render(
      <DashboardTemplate
        title="Overview"
        attention={<p>attention</p>}
        stats={
          <>
            <StatTile label="A" value="1" />
          </>
        }
        charts={<p>charts</p>}
      >
        <p>lists</p>
      </DashboardTemplate>,
    );
    expect(container.textContent).toMatch(
      /Overview.*attention.*A.*charts.*lists/,
    );
    rerender(
      <DashboardTemplate
        title="Overview"
        stats={["a", "b", "c", "d", "e"].map((id) => (
          <StatTile key={id} label={id} value="1" />
        ))}
      />,
    );
    expect(container.querySelector(".xl\\:grid-cols-5")).not.toBeNull();
    rerender(<DashboardTemplate title="Overview" />);
    expect(container.querySelector(".grid")).toBeNull();
  });
});

describe("ListTemplate and DetailTemplate", () => {
  it("renders header, summary, table and overlay", () => {
    render(
      <ListTemplate title="Members" summary={<p>12 people</p>} overlay={<i />}>
        table
      </ListTemplate>,
    );
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "Members",
    );
    expect(screen.getByText("12 people")).toBeInTheDocument();
  });

  it("renders facts and tabs, named by the title or a label", () => {
    const tabs = [{ id: "a", label: "Activity", content: "events" }];
    const { rerender } = render(
      <DetailTemplate
        title="Report.pdf"
        facts={[{ label: "Owner", value: "Mia" }]}
        tabs={tabs}
      />,
    );
    expect(screen.getByText("Mia")).toBeInTheDocument();
    expect(
      screen.getByRole("tablist", { name: "Report.pdf" }),
    ).toBeInTheDocument();
    rerender(
      <DetailTemplate title="Report.pdf" tabs={tabs} tabsLabel="Areas" />,
    );
    expect(screen.getByRole("tablist", { name: "Areas" })).toBeInTheDocument();
    rerender(
      <DetailTemplate title="Report.pdf" notice={<p>Saved</p>}>
        plain
      </DetailTemplate>,
    );
    expect(screen.getByText("Saved")).toBeInTheDocument();
    expect(screen.queryByRole("tablist")).toBeNull();
  });
});

describe("FormTemplate", () => {
  it("shows the save bar and guards leaving only with changes", async () => {
    const onDiscard = vi.fn();
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    const props = { title: "Limits", onDiscard, onSubmit };
    const { rerender } = render(
      <FormTemplate {...props} isDirty={false} history="Changed yesterday">
        fields
      </FormTemplate>,
    );
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("Changed yesterday")).toBeInTheDocument();
    expect(
      fireEvent(window, new Event("beforeunload", { cancelable: true })),
    ).toBe(true);

    rerender(
      <FormTemplate {...props} isDirty>
        fields
      </FormTemplate>,
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "You have unsaved changes",
    );
    expect(
      fireEvent(window, new Event("beforeunload", { cancelable: true })),
    ).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Discard" }));
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(onDiscard).toHaveBeenCalledOnce();
    expect(onSubmit).toHaveBeenCalledOnce();

    rerender(
      <FormTemplate {...props} isDirty isSaving error="Could not save">
        fields
      </FormTemplate>,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Could not save");
    expect(screen.getByRole("button", { name: "Discard" })).toBeDisabled();
  });
});
