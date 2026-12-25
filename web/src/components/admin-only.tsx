"use client";

import type * as React from "react";
import { AdminAccessRequired } from "@/components/admin-access-required";
import { DashboardHeader } from "@/components/dashboard-header";
import { useUser } from "@/components/providers/user-provider";

/** The body of a route layout that only administrators can use. The server also checks. */
export function AdminOnly({ title, children }: { title: string; children: React.ReactNode }) {
  const { user } = useUser();
  if (user?.is_superuser) return children;
  return (
    <>
      <DashboardHeader crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: title }]} />
      <main className="p-4 pt-0">
        <AdminAccessRequired />
      </main>
    </>
  );
}
