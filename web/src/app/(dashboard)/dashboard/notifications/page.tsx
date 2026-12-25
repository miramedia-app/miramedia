"use client";

import * as React from "react";
import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Bell, BellOff, Check, CheckCheck, Trash2, Undo2 } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { DataList, DataListEmpty } from "@/components/data-list";
import type { BulkAction, ColumnDef, FacetDef, GroupByDef } from "@/components/data-list";
import { useFeatures, useFeaturesStatus } from "@/components/providers/features-provider";
import { useUser } from "@/components/providers/user-provider";
import { useUnreadNotifications } from "@/hooks/use-notifications";
import {
  deleteNotification,
  getAllNotifications,
  markAllNotificationsAsRead,
  markNotificationAsRead,
  markNotificationAsUnread,
} from "@/lib/api/gen/endpoints/notifications/notifications";
import type { Notification } from "@/lib/api/gen/models";
import { bulkMutate } from "@/lib/bulk-mutate";
import { NOTIFICATION_CATEGORIES, notificationCategoryLabel } from "@/lib/notification-categories";
import { qk } from "@/lib/query-keys";

const PAGE_SIZE = 100;

export default function NotificationsPage() {
  const qc = useQueryClient();
  const { notifications: notificationsEnabled } = useFeatures();
  const { isError: featuresError } = useFeaturesStatus();

  const { user } = useUser();
  const unreadCount = useUnreadNotifications(notificationsEnabled);

  const allQuery = useInfiniteQuery({
    queryKey: qk.notifications.list(),
    queryFn: ({ signal, pageParam }) =>
      getAllNotifications({ limit: PAGE_SIZE, offset: pageParam }, { signal }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) =>
      last.length === PAGE_SIZE ? pages.length * PAGE_SIZE : undefined,
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
    enabled: notificationsEnabled,
  });

  // A new message moves the rows, so two pages can have the same row.
  const notifications = React.useMemo(
    () => [...new Map((allQuery.data?.pages.flat() ?? []).map((n) => [n.id, n])).values()],
    [allQuery.data],
  );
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
    void qc.invalidateQueries({ queryKey: qk.notifications.all });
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

  async function markAllRead() {
    try {
      await markAllNotificationsAsRead();
    } catch {
      toast.error("Could not mark the notifications as read");
      return;
    }
    refresh();
  }

  const remove = React.useCallback(
    async (items: Notification[]) => {
      const { ok, failed } = await bulkMutate(items, (n) => deleteNotification(n.id));
      if (ok > 0) toast.success(`${ok} notification${ok === 1 ? "" : "s"} deleted`);
      if (failed > 0) toast.error(`${failed} notification(s) could not be deleted`);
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
                {notificationCategoryLabel(n.category)} · {new Date(n.timestamp).toLocaleString()}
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
              {notificationCategoryLabel(n.category)} · {new Date(n.timestamp).toLocaleString()}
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
      // Only administrators get more than one category.
      ...(user?.is_superuser
        ? [
            {
              id: "category",
              label: "Category",
              options: NOTIFICATION_CATEGORIES.map(({ value, label }) => ({ value, label })),
              predicate: (n: Notification, values: string[], op?: string) =>
                values.includes(n.category) !== (op === "excludes"),
            },
          ]
        : []),
    ],
    [user?.is_superuser],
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
      {
        id: "delete",
        label: "Delete",
        icon: <Trash2 className="h-3.5 w-3.5" />,
        variant: "destructive",
        onRun: remove,
      },
    ],
    [bulkMark, remove],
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
      <DataListEmpty
        icon={<BellOff />}
        title={featuresError ? "Features could not be loaded" : "Notifications disabled"}
        description={
          featuresError
            ? "The feature settings request failed. Check that the backend is reachable."
            : user?.is_superuser
              ? "Enable them in System → Settings → Notifications."
              : "An administrator turned off the notification inbox."
        }
      />
    );
  }

  return (
    <>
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
          unreadCount > 0 ? (
            <Button size="default" className="text-xs" onClick={() => void markAllRead()}>
              <CheckCheck className="mr-1 h-4 w-4" />
              Mark all read
            </Button>
          ) : null
        }
        rowActions={renderRowActions}
      />
      {allQuery.hasNextPage && (
        <Button
          variant="outline"
          size="sm"
          className="self-center"
          disabled={allQuery.isFetchingNextPage}
          onClick={() => void allQuery.fetchNextPage()}
        >
          Load more
        </Button>
      )}
    </>
  );
}
