import * as React from "react";

/**
 * Test double for `next/navigation` that commits like the App Router: every
 * navigation sets router state inside a Transition. While `nav.hold` is set, a
 * `replace` stays pending (a promise read with `use`) until `deliver`. A newer
 * navigation supersedes a pending one, which then never commits or touches
 * history, as Next discards superseded navigations.
 *
 * Use with `vi.mock("next/navigation", async () =>
 * (await import("@/test-utils/next-router")).navigationMock)`.
 */
type RouterState = string | Promise<string>;

interface HeldReplace {
  href: string;
  search: string;
  resolve: (search: string) => void;
  superseded: boolean;
}

const listeners = new Set<(state: RouterState) => void>();

export const nav = {
  pathname: "/list",
  entries: [""],
  index: 0,
  hold: false,
  replaces: [] as string[],
  held: [] as HeldReplace[],
  get search() {
    return nav.entries[nav.index];
  },
};

function searchOf(href: string) {
  return new URL(href, "http://localhost").search.slice(1);
}

function publish(state: RouterState, urgent = false) {
  const notify = () => {
    for (const listener of listeners) listener(state);
  };
  if (urgent) notify();
  else React.startTransition(notify);
}

function supersedeHeld() {
  for (const held of nav.held) held.superseded = true;
}

export function resetNav(entries: string[], pathname = "/list") {
  nav.pathname = pathname;
  nav.entries = [...entries];
  nav.index = entries.length - 1;
  nav.hold = false;
  nav.replaces = [];
  nav.held = [];
}

/** Commits held replace `i` unless a newer navigation superseded it. */
export function deliver(i: number) {
  const held = nav.held[i];
  if (!held.superseded) nav.entries[nav.index] = held.search;
  held.resolve(held.search);
}

/**
 * A navigation the list did not make (link, other component). `urgent`
 * commits it outside a Transition, which Next itself never does.
 */
export function navigateExternal(search: string, { urgent = false } = {}) {
  supersedeHeld();
  nav.entries[nav.index] = search;
  publish(search, urgent);
}

export function back() {
  supersedeHeld();
  // A browser fires popstate for history traversal before the router renders it.
  window.dispatchEvent(new PopStateEvent("popstate"));
  nav.index -= 1;
  publish(nav.search);
}

export function forward() {
  supersedeHeld();
  // A browser fires popstate for history traversal before the router renders it.
  window.dispatchEvent(new PopStateEvent("popstate"));
  nav.index += 1;
  publish(nav.search);
}

export const router = {
  replace(href: string) {
    nav.replaces.push(href);
    supersedeHeld();
    const search = searchOf(href);
    if (!nav.hold) {
      nav.entries[nav.index] = search;
      publish(search);
      return;
    }
    let resolve!: (search: string) => void;
    const promise = new Promise<string>((r) => {
      resolve = r;
    });
    nav.held.push({ href, search, resolve, superseded: false });
    publish(promise);
  },
  push(href: string) {
    supersedeHeld();
    nav.entries = [...nav.entries.slice(0, nav.index + 1), searchOf(href)];
    nav.index = nav.entries.length - 1;
    publish(nav.search);
  },
  prefetch() {},
};

function useSearchParams() {
  const [state, setState] = React.useState<RouterState>(() => nav.search);
  React.useLayoutEffect(() => {
    listeners.add(setState);
    return () => {
      listeners.delete(setState);
    };
  }, []);
  const search = typeof state === "string" ? state : React.use(state);
  return React.useMemo(() => new URLSearchParams(search), [search]);
}

export const navigationMock = {
  useRouter: () => router,
  usePathname: () => nav.pathname,
  useSearchParams,
};
