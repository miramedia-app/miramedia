"use client";
import Link from "next/link";
import { TriangleAlert } from "lucide-react";
import { DashboardHeader } from "@/components/dashboard-header";
import { DataListEmpty } from "@/components/data-list";
import { Button } from "@/components/ui/button";

export default function DashboardError({ error, retry }: { error: unknown; retry: () => void }) {
  const message = error instanceof Error ? error.message : null;
  return (
    <>
      <DashboardHeader crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Error" }]} />
      <main className="flex w-full flex-col gap-4 p-4 pt-0">
        <DataListEmpty
          icon={<TriangleAlert />}
          title="This page could not be shown"
          description={
            <>
              Something went wrong while loading this page. Try again. If the problem continues,
              check System Logs.
              {message && <span className="mt-2 block font-mono break-words">{message}</span>}
            </>
          }
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button variant="outline" size="sm" onClick={retry}>
                Try again
              </Button>
              <Button variant="outline" size="sm" render={<Link href="/dashboard" />}>
                Go to dashboard
              </Button>
            </div>
          }
        />
      </main>
    </>
  );
}
