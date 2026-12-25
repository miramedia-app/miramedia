"use client";

import * as React from "react";
import { DashboardHeader } from "@/components/dashboard-header";
import { AddMediaSearch } from "@/components/add-media-search";

export default function MoviesAddPage() {
  const [query, setQuery] = React.useState("");

  return (
    <>
      <DashboardHeader
        crumbs={[
          { label: "Dashboard", href: "/dashboard" },
          { label: "Movies", href: "/dashboard/movies" },
          { label: "Add" },
        ]}
      />
      <main className="flex w-full flex-1 flex-col gap-4 p-4 pt-0">
        <AddMediaSearch mediaType="movie" query={query} onQueryChange={setQuery} />
      </main>
    </>
  );
}
