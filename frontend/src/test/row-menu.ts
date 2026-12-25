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
  fireEvent.click(screen.getByRole("button", { name: action }));
}
