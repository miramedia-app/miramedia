import * as React from "react";
import { DashboardHeader } from "@/components/dashboard-header";

export default function NotificationsLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      <DashboardHeader
        crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Notifications" }]}
      />
      <main className="flex w-full flex-col gap-4 p-4 pt-0">{children}</main>
    </>
  );
}
