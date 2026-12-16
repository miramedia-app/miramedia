// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard/imports",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

import { DataList } from "./data-list";
import type { BulkAction, ColumnDef } from "./types";

type Row = { id: string; name: string };

const COLUMNS: ColumnDef<Row>[] = [
  { id: "name", header: "Name", width: "1fr", render: (r) => r.name },
];

const PAGE: Row[] = [
  { id: "a", name: "Alpha" },
  { id: "b", name: "Beta" },
];

function renderList(props: {
  onRun?: BulkAction<Row>["onRun"];
  selectionResetKey?: string;
  data?: Row[];
}) {
  const actions: BulkAction<Row>[] = [{ id: "run", label: "Run", onRun: props.onRun ?? vi.fn() }];
  return (
    <DataList<Row>
      data={props.data ?? PAGE}
      getId={(r) => r.id}
      columns={COLUMNS}
      bulkActions={actions}
      totalCount={120}
      onPaginationChange={() => {}}
      selectAllLabel="Select page"
      selectionResetKey={props.selectionResetKey}
    />
  );
}

function selectRow(index: number) {
  fireEvent.click(screen.getAllByRole("checkbox", { name: "Select row" })[index]);
}

afterEach(cleanup);

describe("DataList search selection scope", () => {
  it("clears the selection when the reset key changes, even if the rows stay", () => {
    const { rerender } = render(renderList({ selectionResetKey: "al" }));
    selectRow(0);
    expect(screen.getByText("1 selected")).toBeTruthy();

    // A refetch of the same search keeps the selection.
    rerender(renderList({ selectionResetKey: "al", data: [...PAGE] }));
    expect(screen.getByText("1 selected")).toBeTruthy();

    rerender(renderList({ selectionResetKey: "alp" }));
    expect(screen.queryByText("1 selected")).toBeNull();
  });

  it("keeps the selection across data changes when no reset key is supplied", () => {
    const { rerender } = render(renderList({}));
    selectRow(1);
    rerender(renderList({ data: [...PAGE, { id: "c", name: "Gamma" }] }));
    expect(screen.getByText("1 selected")).toBeTruthy();
  });

  it("runs bulk actions on the loaded page rows only", () => {
    const onRun = vi.fn();
    render(renderList({ onRun, selectionResetKey: "a" }));
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Select all" })[0]);
    fireEvent.click(screen.getByRole("button", { name: /Run/ }));
    expect(onRun).toHaveBeenCalledTimes(1);
    expect(onRun.mock.calls[0][0].map((r: Row) => r.id)).toEqual(["a", "b"]);
  });
});
