"use client";

import * as React from "react";
import { AdminAccessRequired } from "@/components/admin-access-required";
import { DashboardHeader } from "@/components/dashboard-header";
import { useUser } from "@/components/providers/user-provider";

export default function NotificationsLayout({ children }: { children: React.ReactNode }) {
  const { user } = useUser();
  if (user?.is_superuser) return children;
  return (
    <>
      <DashboardHeader
        crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Notifications" }]}
      />
      <main className="p-4 pt-0">
        <AdminAccessRequired />
      </main>
    </>
  );
}
