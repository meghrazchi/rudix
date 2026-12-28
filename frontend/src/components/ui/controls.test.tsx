import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  Badge,
  Button,
  Checkbox,
  Field,
  FormSection,
  IconButton,
  Input,
  PageHeader,
  Select,
  StatusBadge,
  Switch,
  Textarea,
  buttonClass,
} from "@/components/ui";
import { PageHeadingContext } from "@/components/ui/page-heading";

describe("Button", () => {
  it("is a plain button by default and calls onClick", async () => {
    const onClick = vi.fn();
    render(
      <Button icon={<i data-testid="icon" />} onClick={onClick}>
        Add
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Add" });
    expect(button).toHaveAttribute("type", "button");
    expect(screen.getByTestId("icon")).toBeInTheDocument();
    await userEvent.click(button);
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("blocks a second click while loading and keeps the label", () => {
    render(<Button loading>Save</Button>);
    const button = screen.getByRole("button", { name: "Save" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
  });

  it("renders a link when it navigates", () => {
    render(
      <Button href="/documents" variant="primary" size="sm">
        Open
      </Button>,
    );
    expect(screen.getByRole("link", { name: "Open" })).toHaveAttribute(
      "href",
      "/documents",
    );
  });

  it("offers its class names for other elements", () => {
    expect(buttonClass()).toContain("bg-app-surface");
    expect(buttonClass("danger", "sm")).toContain("bg-app-danger");
  });
});

describe("IconButton", () => {
  it("names itself for screen readers and as a tooltip", () => {
    render(
      <>
        <IconButton label="Close" icon={<i />} />
        <IconButton label="Edit" icon={<i />} size="sm" />
      </>,
    );
    expect(screen.getByRole("button", { name: "Close" })).toHaveAttribute(
      "title",
      "Close",
    );
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
  });
});

describe("Field", () => {
  it("connects label, hint and error with the control", () => {
    render(
      <Field label="Name" hint="As on the invoice" error="Too long" required>
        <Input defaultValue="Acme" />
      </Field>,
    );
    const input = screen.getByRole("textbox", { name: /Name/ });
    expect(input).toBeRequired();
    expect(input).toBeInvalid();
    expect(input).toHaveAccessibleDescription("As on the invoice Too long");
    expect(screen.getByRole("alert")).toHaveTextContent("Too long");
  });

  it("works with select and textarea, and with a hidden label", () => {
    render(
      <>
        <Field label="Role" hideLabel>
          <Select>
            <option>Member</option>
          </Select>
        </Field>
        <Field label="Notes">
          <Textarea />
        </Field>
        <Input id="own" aria-label="Alone" />
      </>,
    );
    expect(screen.getByRole("combobox", { name: "Role" })).toBeValid();
    expect(screen.getByText("Role")).toHaveClass("sr-only");
    expect(screen.getByRole("textbox", { name: "Notes" })).toHaveAttribute(
      "rows",
      "4",
    );
    expect(screen.getByRole("textbox", { name: "Alone" })).toHaveAttribute(
      "id",
      "own",
    );
  });
});

describe("Checkbox and Switch", () => {
  it("toggles a checkbox through its label", async () => {
    const onChange = vi.fn();
    render(
      <>
        <Checkbox
          label="Send mail"
          description="Once a week"
          onChange={onChange}
        />
        <Checkbox id="row-1" label="Select row" hideLabel />
      </>,
    );
    await userEvent.click(screen.getByText("Send mail"));
    expect(onChange).toHaveBeenCalledOnce();
    expect(
      screen.getByRole("checkbox", { name: "Send mail" }),
    ).toHaveAccessibleDescription("Once a week");
    expect(
      screen.getByRole("checkbox", { name: "Select row" }),
    ).toHaveAttribute("id", "row-1");
  });

  it("reports the next value of a switch", async () => {
    const onCheckedChange = vi.fn();
    render(
      <>
        <Switch
          label="Bots"
          description="Slack and Teams"
          checked={false}
          onCheckedChange={onCheckedChange}
        />
        <Switch label="Fixed" checked disabled onCheckedChange={vi.fn()} />
      </>,
    );
    const bots = screen.getByRole("switch", { name: "Bots" });
    expect(bots).toHaveAttribute("aria-checked", "false");
    expect(bots).toHaveAccessibleDescription("Slack and Teams");
    await userEvent.click(bots);
    expect(onCheckedChange).toHaveBeenCalledWith(true);
    expect(screen.getByRole("switch", { name: "Fixed" })).toBeDisabled();
  });
});

describe("Badge, StatusBadge and FormSection", () => {
  it("always shows the status in words", () => {
    render(
      <>
        <Badge>Owner</Badge>
        <StatusBadge tone="danger" label="Failed" />
        <FormSection title="Profile" description="Shown to others">
          fields
        </FormSection>
        <FormSection title="Plain">more</FormSection>
      </>,
    );
    expect(screen.getByText("Owner")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("Shown to others")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 2, name: "Plain" }),
    ).toBeInTheDocument();
  });
});

describe("PageHeader", () => {
  it("owns the h1 while it is mounted", () => {
    const setOwned = vi.fn();
    const { unmount } = render(
      <PageHeadingContext.Provider value={setOwned}>
        <PageHeader
          title="Members"
          description="Who can sign in"
          status={<Badge>New</Badge>}
          actions={<Button>Invite</Button>}
          back={{ href: "/admin", label: "Overview" }}
        />
      </PageHeadingContext.Provider>,
    );
    expect(
      screen.getByRole("heading", { level: 1, name: "Members" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
      "href",
      "/admin",
    );
    expect(setOwned).toHaveBeenLastCalledWith(true);
    unmount();
    expect(setOwned).toHaveBeenLastCalledWith(false);
  });

  it("works outside the shell with a title only", () => {
    render(<PageHeader title="Alone" />);
    expect(screen.getByRole("heading", { name: "Alone" })).toBeInTheDocument();
  });
});
