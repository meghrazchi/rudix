import { fireEvent, screen } from "@testing-library/react";

/** Opens the action menu of a table row; without a name the first one. */
export async function openRowMenu(name?: string): Promise<void> {
  const buttons = await screen.findAllByRole("button", {
    name: name ? `Actions for ${name}` : /^Actions for /,
  });
  fireEvent.click(buttons[0]);
}

/** Opens the menu of a row and chooses one action. */
export async function chooseRowAction(
  action: string | RegExp,
  name?: string,
): Promise<void> {
  await openRowMenu(name);
  // The menu itself: a row with one action shows it as a button of its own.
  const inMenu = screen
    .getAllByRole("button", { name: action })
    .find((button) => button.closest("ul"));
  fireEvent.click(inMenu ?? screen.getByRole("button", { name: action }));
}
