"use client";

import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Bell, BellOff, Check, CheckCheck, Undo2 } from "lucide-react";
import { DashboardHeader } from "@/components/dashboard-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { DataList, DataListEmpty } from "@/components/data-list";
import type { BulkAction, ColumnDef, FacetDef, GroupByDef } from "@/components/data-list";
import { useFeatures, useFeaturesStatus } from "@/components/providers/features-provider";
import {
  getAllNotifications,
  markNotificationAsRead,
  markNotificationAsUnread,
} from "@/lib/api/gen/endpoints/notifications/notifications";
import type { Notification } from "@/lib/api/gen/models";
import { bulkMutate } from "@/lib/bulk-mutate";

export default function NotificationsPage() {
  const qc = useQueryClient();
  const { notifications: notificationsEnabled } = useFeatures();
  const { isError: featuresError } = useFeaturesStatus();

  const allQuery = useQuery({
    queryKey: ["notifications", "all"],
    queryFn: ({ signal }) => getAllNotifications({ signal }),
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
    enabled: notificationsEnabled,
  });

  const notifications = allQuery.data ?? [];
  const unread = notifications.filter((n) => !n.read);
  // With cached rows a read failure sits above the still-usable list; without
  // rows it replaces the list body so a failure never reads as "All caught up".
  // A retry with no rows shows the skeleton instead.
  const hasRows = notifications.length > 0;
  const readErrorInBody = allQuery.isError && !hasRows && !allQuery.isFetching;
  const readError = (
    <Alert variant="destructive">
      <AlertTitle>
        {hasRows ? "Failed to refresh notifications" : "Failed to load notifications"}
      </AlertTitle>
      <AlertDescription className="flex items-center gap-2">
        {hasRows
          ? "The list below may be out of date."
          : "Check that the backend is reachable and try again."}
        <Button
          variant="outline"
          size="sm"
          disabled={allQuery.isFetching}
          aria-busy={allQuery.isFetching}
          onClick={() => void allQuery.refetch()}
        >
          Retry
        </Button>
      </AlertDescription>
    </Alert>
  );

  const refresh = React.useCallback(() => {
    void qc.invalidateQueries({ queryKey: ["notifications"] });
  }, [qc]);

  async function setRead(id: string, read: boolean) {
    try {
      await (read ? markNotificationAsRead(id) : markNotificationAsUnread(id));
    } catch {
      toast.error(`Could not mark the notification as ${read ? "read" : "unread"}`);
      return;
    }
    refresh();
  }

  const bulkMark = React.useCallback(
    async (items: Notification[], read: boolean) => {
      const targets = items.filter((n) => n.read !== read);
      if (targets.length === 0) return;
      const verbLabel = read ? "marked as read" : "marked as unread";
      // Cap concurrency so "mark all read" with 100+ items doesn't flood
      // the backend.
      const { ok, failed } = await bulkMutate(targets, async (n) => {
        await (read ? markNotificationAsRead(n.id) : markNotificationAsUnread(n.id));
      });
      if (ok > 0) {
        toast.success(`${ok} marked as ${read ? "read" : "unread"}`);
      }
      if (failed > 0) {
        toast.error(`${failed} notification(s) could not be ${verbLabel}`);
      }
      refresh();
    },
    [refresh],
  );

  const columns = React.useMemo<ColumnDef<Notification>[]>(
    () => [
      {
        id: "state",
        header: "",
        width: "28px",
        mobile: { role: "hidden" },
        render: (n) =>
          n.read ? (
            <span className="h-2 w-2 rounded-full bg-transparent" aria-hidden />
          ) : (
            <span className="h-2 w-2 rounded-full bg-primary" aria-label="Unread" />
          ),
      },
      {
        id: "message",
        header: "Message",
        width: "minmax(0,1fr)",
        mobile: {
          role: "title",
          render: (n) => (
            <div className="flex min-w-0 flex-col gap-0.5">
              <span className={`line-clamp-3 ${n.read ? "font-normal text-muted-foreground" : ""}`}>
                {!n.read && (
                  <span
                    className="mr-1.5 inline-block h-2 w-2 -translate-y-px rounded-full bg-primary"
                    aria-label="Unread"
                  />
                )}
                {n.message}
              </span>
              <span className="text-xs font-normal text-muted-foreground tabular-nums">
                {new Date(n.timestamp).toLocaleString()}
              </span>
            </div>
          ),
        },
        render: (n) => (
          <div className="flex min-w-0 flex-col gap-0.5">
            <span
              className={`truncate text-sm ${n.read ? "text-muted-foreground" : "font-medium"}`}
            >
              {n.message}
            </span>
            <span className="truncate text-xs text-muted-foreground tabular-nums">
              {new Date(n.timestamp).toLocaleString()}
            </span>
          </div>
        ),
      },
    ],
    [],
  );

  const facets = React.useMemo<FacetDef<Notification>[]>(
    () => [
      {
        id: "state",
        label: "Status",
        options: [
          { value: "unread", label: "Unread" },
          { value: "read", label: "Read" },
        ],
        predicate: (n, values, op) => {
          const v = n.read ? "read" : "unread";
          const hit = values.includes(v);
          return op === "excludes" ? !hit : hit;
        },
      },
    ],
    [],
  );

  const groupings = React.useMemo<GroupByDef<Notification>[]>(
    () => [
      {
        id: "state",
        label: "Status",
        getGroup: (n) =>
          n.read
            ? { key: "read", label: "Read", sortOrder: 1 }
            : { key: "unread", label: "Unread", sortOrder: 0 },
      },
    ],
    [],
  );

  const bulkActions = React.useMemo<BulkAction<Notification>[]>(
    () => [
      {
        id: "read",
        label: "Mark read",
        icon: <Check className="h-3.5 w-3.5" />,
        variant: "secondary",
        onRun: (items) => bulkMark(items, true),
      },
      {
        id: "unread",
        label: "Mark unread",
        icon: <Undo2 className="h-3.5 w-3.5" />,
        variant: "secondary",
        onRun: (items) => bulkMark(items, false),
      },
    ],
    [bulkMark],
  );

  const renderRowActions = React.useCallback(
    (n: Notification) =>
      n.read ? (
        <Button
          variant="ghost"
          size="icon"
          className="h-7 w-7 text-muted-foreground"
          title="Mark as unread"
          onClick={() => void setRead(n.id, false)}
        >
          <Undo2 className="h-3.5 w-3.5" />
        </Button>
      ) : (
        <Button
          variant="ghost"
          size="icon"
          className="h-7 w-7 text-muted-foreground"
          title="Mark as read"
          onClick={() => void setRead(n.id, true)}
        >
          <Check className="h-3.5 w-3.5" />
        </Button>
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  if (!notificationsEnabled) {
    return (
      <>
        <DashboardHeader
          crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Notifications" }]}
        />
        <main className="flex w-full flex-col gap-4 p-4 pt-0">
          <DataListEmpty
            icon={<BellOff />}
            title={featuresError ? "Features could not be loaded" : "Notifications disabled"}
            description={
              featuresError
                ? "The feature settings request failed. Check that the backend is reachable."
                : "Enable them in System → Settings → Notifications."
            }
          />
        </main>
      </>
    );
  }

  return (
    <>
      <DashboardHeader
        crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Notifications" }]}
      />
      <main className="flex w-full flex-col gap-4 p-4 pt-0">
        {allQuery.isError && hasRows && readError}
        <DataList<Notification>
          data={notifications}
          getId={(n) => n.id}
          columns={columns}
          searchPlaceholder="Search or filter notifications…"
          searchMatch={(n, q) => n.message.toLowerCase().includes(q)}
          facets={facets}
          groupings={groupings}
          defaultGroupId="state"
          collapseStorageKey="notifications"
          bulkActions={bulkActions}
          loading={allQuery.isLoading || (allQuery.isError && allQuery.isFetching && !hasRows)}
          errorContent={readErrorInBody ? readError : undefined}
          emptyIcon={<Bell />}
          emptyTitle="All caught up"
          emptyDescription="No notifications."
          toolbarTrailing={
            unread.length > 0 ? (
              <Button
                size="default"
                className="text-xs"
                onClick={() => void bulkMark(notifications, true)}
              >
                <CheckCheck className="mr-1 h-4 w-4" />
                Mark all read
              </Button>
            ) : null
          }
          rowActions={renderRowActions}
        />
      </main>
    </>
  );
}
