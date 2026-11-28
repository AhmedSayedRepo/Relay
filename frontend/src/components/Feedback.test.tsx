import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n";
import { ToastProvider, useConfirm, useToast } from "./Feedback";

afterEach(cleanup);

function Asker({ done }: { done: (answer: unknown) => void }) {
  const { confirm, prompt, dialog } = useConfirm(); const toast = useToast(); const [label] = useState("Delete it");
  return <>
    <button type="button" onClick={() => void confirm({ message: "Delete this?", confirm: label, danger: true }).then(done)}>ask</button>
    <button type="button" onClick={() => void prompt({ message: "New password for a@b.c", input: { label: "New password", type: "password", minLength: 12 } }).then(done)}>prompt</button>
    <button type="button" onClick={() => toast("Saved.")}>toast</button>
    {dialog}
  </>;
}
const mount = (done: (answer: unknown) => void) => render(<I18nProvider><ToastProvider><Asker done={done} /></ToastProvider></I18nProvider>);

describe("confirm window", () => {
  it("never uses the browser's confirm and answers yes or no from its own buttons", async () => {
    const native = vi.spyOn(window, "confirm");
    const done = vi.fn(); mount(done);
    fireEvent.click(screen.getByRole("button", { name: "ask" }));
    expect(screen.getByRole("alertdialog")).toHaveTextContent("Delete this?");
    fireEvent.click(screen.getByRole("button", { name: "Delete it" }));
    await waitFor(() => expect(done).toHaveBeenCalledWith(true));
    fireEvent.click(screen.getByRole("button", { name: "ask" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(done).toHaveBeenLastCalledWith(false));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(native).not.toHaveBeenCalled();
  });
  it("asks for a value and gives back what was typed", async () => {
    const done = vi.fn(); mount(done);
    fireEvent.click(screen.getByRole("button", { name: "prompt" }));
    fireEvent.change(screen.getByLabelText("New password"), { target: { value: "a-long-new-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(done).toHaveBeenCalledWith("a-long-new-password"));
  });
  it("shows a toast that says the action was done", () => {
    mount(vi.fn());
    fireEvent.click(screen.getByRole("button", { name: "toast" }));
    expect(screen.getByRole("status")).toHaveTextContent("Saved.");
  });
});
