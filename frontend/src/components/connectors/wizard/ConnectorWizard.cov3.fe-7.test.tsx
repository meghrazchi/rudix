import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ConnectorWizard } from "@/components/connectors/wizard/ConnectorWizard";
import type {
  ConnectorWizardConfig,
  WizardStepProps,
} from "@/components/connectors/wizard/types";

type State = { name: string };

function Step({ state, onNext }: WizardStepProps<State>) {
  return (
    <div>
      <p>step for {state.name}</p>
      <button type="button" onClick={onNext}>
        advance from step
      </button>
    </div>
  );
}

function config(keys: string[]): ConnectorWizardConfig<State> {
  return {
    providerKey: "demo",
    displayName: "Demo",
    initialState: { name: "drive" },
    steps: keys.map((key) => ({ key, label: key, component: Step })),
    onComplete: vi.fn(),
  };
}

describe("ConnectorWizard navigation edges", () => {
  it("steps back to the previous step", () => {
    render(<ConnectorWizard config={config(["one", "two"])} />);

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("two").closest("li")).toHaveAttribute(
      "aria-current",
      "step",
    );
    expect(
      screen.getByRole("button", { name: "Complete Connection" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));

    expect(screen.getByRole("button", { name: "Next" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Back" })).toBeDisabled();
  });

  it("ignores a step advancing past the last step", () => {
    const single = config(["only"]);
    render(<ConnectorWizard config={single} />);

    fireEvent.click(screen.getByRole("button", { name: "advance from step" }));

    expect(screen.getByText("step for drive")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Complete Connection" }),
    ).toBeEnabled();
    expect(
      screen.queryByRole("button", { name: "Cancel" }),
    ).not.toBeInTheDocument();
    expect(single.onComplete).not.toHaveBeenCalled();
  });
});
