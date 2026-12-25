"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { DashboardHeader } from "@/components/dashboard-header";
import { AddMediaSearch } from "@/components/add-media-search";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

export default function DiscoverPage() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const tab = searchParams.get("tab") === "movies" ? "movies" : "shows";
  const query = searchParams.get("q") ?? "";

  function show(nextTab: string, nextQuery: string) {
    const next = new URLSearchParams();
    if (nextTab === "movies") next.set("tab", "movies");
    if (nextQuery) next.set("q", nextQuery);
    router.replace(next.size > 0 ? `${pathname}?${next}` : pathname, { scroll: false });
  }

  return (
    <>
      <DashboardHeader
        crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Discover" }]}
      />
      <main className="flex w-full flex-1 flex-col gap-4 p-4 pt-0">
        <Tabs value={tab} onValueChange={(value) => show(String(value), query)}>
          <TabsList className="coarse:h-12!">
            <TabsTrigger value="shows" className="px-4">
              Shows
            </TabsTrigger>
            <TabsTrigger value="movies" className="px-4">
              Movies
            </TabsTrigger>
          </TabsList>
        </Tabs>
        <AddMediaSearch
          key={tab}
          mediaType={tab === "movies" ? "movie" : "show"}
          query={query}
          onQueryChange={(value) => show(tab, value)}
        />
      </main>
    </>
  );
}
