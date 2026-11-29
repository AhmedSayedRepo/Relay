import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";
import { I18nProvider } from "../i18n";
import { SearchBar, plainDigits, type SearchField } from "./SearchBar";

afterEach(cleanup);

function Harness({ seen }: { seen: (value: string, field: SearchField) => void }) {
  const [value, setValue] = useState(""); const [field, setField] = useState<SearchField>("all");
  seen(value, field);
  return <SearchBar value={value} onChange={setValue} field={field} onField={setField} fields={["amount", "reference"]} />;
}

describe("search bar", () => {
  it("offers All fields first, then the page's fields, and clears", () => {
    const calls: [string, SearchField][] = [];
    render(<I18nProvider><Harness seen={(value, field) => calls.push([value, field])} /></I18nProvider>);
    const select = screen.getByLabelText("Search in");
    expect([...(select as HTMLSelectElement).options].map((option) => option.textContent)).toEqual(["All fields", "Amount", "Reference"]);
    fireEvent.change(select, { target: { value: "amount" } });
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "٥٠٠" } });
    expect(calls.at(-1)).toEqual(["٥٠٠", "amount"]);
    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
    expect(calls.at(-1)).toEqual(["", "amount"]);
  });

  it("reads Arabic and Persian digits as English ones", () => {
    expect(plainDigits("٥٠٠")).toBe("500");
    expect(plainDigits("۱۲۳")).toBe("123");
    expect(plainDigits("١٬٥٠٠٫٥")).toBe("1,500.5");
  });
});
