// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { DataList } from "./data-list";
import type { ColumnDef } from "./types";

vi.mock("next/navigation", () => ({
  usePathname: () => "/list",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

type Row = { id: string; name: string };

const columns: ColumnDef<Row>[] = [
  {
    id: "name",
    header: "Name",
    width: "1fr",
    mobile: { role: "title" },
    render: (row) => row.name,
  },
];

function List({ data, errorContent }: { data: Row[]; errorContent?: React.ReactNode }) {
  return (
    <DataList<Row>
      data={data}
      getId={(row) => row.id}
      columns={columns}
      disableSelection
      searchPlaceholder="Search…"
      searchMatch={(row, q) => row.name.toLowerCase().includes(q)}
      emptyTitle="Nothing here"
      errorContent={errorContent}
    />
  );
}

function searchFor(text: string) {
  act(() => {
    fireEvent.change(screen.getByPlaceholderText("Search…"), { target: { value: text } });
  });
}

afterEach(cleanup);

describe("DataList errorContent", () => {
  it("without errorContent a search with no matches shows the filtered empty state", () => {
    render(<List data={[{ id: "1", name: "Alpha" }]} />);
    searchFor("needle");
    expect(screen.getByText("No matches")).toBeTruthy();
    expect(screen.queryByText("Alpha")).toBeNull();
  });

  it("replaces the no-match body and keeps search text until data recovers", () => {
    const { rerender } = render(<List data={[]} />);
    searchFor("needle");
    expect(screen.getByText("No matches")).toBeTruthy();

    rerender(<List data={[]} errorContent={<p>Load failed</p>} />);
    expect(screen.getByText("Load failed")).toBeTruthy();
    expect(screen.queryByText("No matches")).toBeNull();
    expect((screen.getByPlaceholderText("Search…") as HTMLInputElement).value).toBe("needle");

    rerender(
      <List
        data={[
          { id: "1", name: "Alpha" },
          { id: "2", name: "Needle row" },
        ]}
      />,
    );
    expect(screen.queryByText("Load failed")).toBeNull();
    expect(screen.getByText("Needle row")).toBeTruthy();
    expect(screen.queryByText("Alpha")).toBeNull();
    expect((screen.getByPlaceholderText("Search…") as HTMLInputElement).value).toBe("needle");
  });
});
