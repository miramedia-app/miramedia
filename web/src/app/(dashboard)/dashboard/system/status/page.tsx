"use client";

import * as React from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { DashboardHeader } from "@/components/dashboard-header";
import { SectionTabsList, SectionTabsTrigger } from "@/components/section-tabs";
import { Tabs, TabsContent } from "@/components/ui/tabs";
import { useUser } from "@/components/providers/user-provider";
import { parseStatusTab, type StatusTab } from "@/lib/status";

import { StatusBlockedReleasesPanel } from "./blocked-releases-panel";
import { StatusDatabasePanel } from "./database-panel";
import { StatusIgnoredImportsPanel } from "./ignored-imports-panel";
import { StatusNotificationsPanel } from "./notifications-panel";
import { StatusSchedulerPanel } from "./scheduler-panel";
import { StatusStoragePanel } from "./storage-panel";

const StatusEncodePanel = React.lazy(() =>
  import("./encode-panel").then((m) => ({ default: m.StatusEncodePanel })),
);

const TAB_DEFS: ReadonlyArray<{ value: StatusTab; label: string }> = [
  { value: "storage", label: "Storage" },
  { value: "database", label: "Database" },
  { value: "scheduler", label: "Scheduled Tasks" },
  { value: "notifications", label: "Notifications" },
  { value: "encode", label: "Encodes" },
  { value: "blocked", label: "Blocked Releases" },
  { value: "ignored", label: "Ignored Imports" },
];

export default function StatusPage() {
  const { user } = useUser();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const activeTab = parseStatusTab(searchParams);
  const setActiveTab = React.useCallback(
    (tab: string) => {
      const next = new URLSearchParams(searchParams.toString());
      if (tab === "storage") next.delete("tab");
      else next.set("tab", tab);
      const qs = next.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [pathname, router, searchParams],
  );

  const crumbs = [
    { label: "Dashboard", href: "/dashboard" },
    { label: "System", href: "/dashboard/system/users" },
    { label: "Status" },
  ];

  if (!user?.is_superuser) {
    return (
      <>
        <DashboardHeader crumbs={crumbs} />
        <main className="flex w-full flex-col gap-4 p-4 pt-0">
          <p className="text-sm text-muted-foreground">Admin access required.</p>
        </main>
      </>
    );
  }

  return (
    <>
      <DashboardHeader crumbs={crumbs} />
      <main className="flex w-full min-w-0 flex-col gap-4 p-4 pt-0">
        <Tabs value={activeTab} onValueChange={setActiveTab} className="w-full min-w-0">
          <div className="grid min-w-0 gap-6 lg:grid-cols-[220px_minmax(0,1fr)]">
            <SectionTabsList>
              {TAB_DEFS.map(({ value, label }) => (
                <SectionTabsTrigger key={value} value={value}>
                  {label}
                </SectionTabsTrigger>
              ))}
            </SectionTabsList>
            <div className="min-w-0">
              <TabsContent value="storage" className="flex flex-col gap-4">
                <StatusStoragePanel />
              </TabsContent>
              <TabsContent value="database" className="flex flex-col gap-4">
                <StatusDatabasePanel enabled={activeTab === "database"} />
              </TabsContent>
              <TabsContent value="scheduler" className="flex flex-col gap-4">
                <StatusSchedulerPanel enabled={activeTab === "scheduler"} />
              </TabsContent>
              <TabsContent value="notifications" className="flex flex-col gap-4">
                <StatusNotificationsPanel enabled={activeTab === "notifications"} />
              </TabsContent>
              <TabsContent value="encode" className="flex flex-col gap-4">
                <React.Suspense fallback={<p>Loading encode status…</p>}>
                  <StatusEncodePanel enabled={activeTab === "encode"} />
                </React.Suspense>
              </TabsContent>
              <TabsContent value="blocked" className="flex flex-col gap-4">
                <StatusBlockedReleasesPanel enabled={activeTab === "blocked"} />
              </TabsContent>
              <TabsContent value="ignored" className="flex flex-col gap-4">
                <StatusIgnoredImportsPanel enabled={activeTab === "ignored"} />
              </TabsContent>
            </div>
          </div>
        </Tabs>
      </main>
    </>
  );
}
