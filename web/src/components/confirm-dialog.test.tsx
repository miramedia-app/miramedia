// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import { ConfirmHost, confirmAction } from "./confirm-dialog";

afterEach(cleanup);

const ask = (title: string) => confirmAction({ title, confirmLabel: "Delete" });

it("answers with the button that the user presses", async () => {
  render(<ConfirmHost />);
  const yes = ask("First?");
  fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
  await expect(yes).resolves.toBe(true);

  const no = ask("Second?");
  await screen.findByText("Second?");
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await expect(no).resolves.toBe(false);
});

it("never confirms a question that nobody answers", async () => {
  await expect(ask("No host")).resolves.toBe(false);

  const { unmount } = render(<ConfirmHost />);
  const replaced = ask("Old?");
  const open = ask("New?");
  await expect(replaced).resolves.toBe(false);
  unmount();
  await expect(open).resolves.toBe(false);
});
