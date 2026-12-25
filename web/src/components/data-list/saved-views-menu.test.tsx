// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ConfirmHost } from "@/components/confirm-dialog";
import { stubApiFetch } from "@/test-utils/api-fetch";
import { SavedViewsMenu } from "./saved-views-menu";
import { useListFilters } from "./use-list-filters";

vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/list",
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const VIEWS = "/api/v1/saved-views";
const western = { id: "a", name: "Westerns", query: "f=genre%3AWestern&s=year-asc" };

function List() {
  const list = useListFilters({ urlSync: false, defaultSort: "name-asc" });
  return (
    <>
      <output>{JSON.stringify([list.filters, list.sort, list.page])}</output>
      <button onClick={() => list.setPage(4)}>Page 4</button>
      <button onClick={() => list.setSort("year-desc")}>Newest</button>
      <SavedViewsMenu list="movies" state={list} />
    </>
  );
}

function open(rows: object[]) {
  const api = stubApiFetch({ [`GET ${VIEWS}`]: () => ({ body: rows }) });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <List />
      <ConfirmHost />
    </QueryClientProvider>,
  );
  return api;
}

const menu = () => fireEvent.click(screen.getByRole("button", { name: "Views" }));
const state = () => JSON.parse(screen.getByRole("status").textContent!);

it("applies a view from page 1 and goes back to the defaults", async () => {
  open([western]);
  fireEvent.click(screen.getByText("Page 4"));
  menu();
  fireEvent.click(await screen.findByRole("menuitemradio", { name: "Westerns" }));
  await waitFor(() =>
    expect(state()).toEqual([
      [{ facetId: "genre", operator: "includes", values: ["Western"] }],
      "year-asc",
      1,
    ]),
  );
  menu();
  fireEvent.click(await screen.findByRole("menuitemradio", { name: "Default" }));
  await waitFor(() => expect(state()).toEqual([[], "name-asc", 1]));
});

it("asks before it replaces a view with the same name", async () => {
  const api = open([western]);
  api.routes[`POST ${VIEWS}`] = ({ body }) =>
    (body as { replace?: boolean }).replace
      ? { status: 201, body: { ...western, query: "s=year-desc" } }
      : { status: 409, body: { detail: "taken" } };
  fireEvent.click(screen.getByText("Page 4"));
  fireEvent.click(screen.getByText("Newest"));
  menu();
  await screen.findByRole("menuitemradio", { name: "Westerns" });
  fireEvent.click(screen.getByRole("menuitem", { name: "Save current view…" }));
  fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "westerns" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  fireEvent.click(await screen.findByRole("button", { name: "Replace" }));
  await waitFor(() => expect(screen.queryByLabelText("Name")).toBeNull());
  expect(api.callsTo(`POST ${VIEWS}`).map((call) => call.body)).toEqual([
    { list_name: "movies", name: "westerns", query: "s=year-desc" },
    { list_name: "movies", name: "westerns", query: "s=year-desc", replace: true },
  ]);
});
