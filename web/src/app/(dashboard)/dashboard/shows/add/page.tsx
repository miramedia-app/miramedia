"use client";

import * as React from "react";
import { DashboardHeader } from "@/components/dashboard-header";
import { AddMediaSearch } from "@/components/add-media-search";

export default function ShowsAddPage() {
  const [query, setQuery] = React.useState("");

  return (
    <>
      <DashboardHeader
        crumbs={[
          { label: "Dashboard", href: "/dashboard" },
          { label: "Shows", href: "/dashboard/shows" },
          { label: "Add" },
        ]}
      />
      <main className="flex w-full flex-1 flex-col gap-4 p-4 pt-0">
        <AddMediaSearch mediaType="show" query={query} onQueryChange={setQuery} />
      </main>
    </>
  );
}
