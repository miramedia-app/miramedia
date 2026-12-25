"use client";

import Link from "next/link";
import { Bell } from "lucide-react";
import { SidebarMenuAction } from "@/components/ui/sidebar";
import { useNotificationUpdates, useUnreadNotifications } from "@/hooks/use-notifications";

export function NotificationsBell() {
  const unread = useUnreadNotifications(true);
  useNotificationUpdates(true);
  return (
    <SidebarMenuAction
      render={<Link href="/dashboard/notifications" />}
      className="top-1/2 right-0 size-7 -translate-y-1/2 peer-data-[size=lg]/menu-button:top-1/2"
    >
      <Bell />
      {unread > 0 && (
        <span
          aria-hidden
          className="absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] leading-none font-medium text-primary-foreground tabular-nums"
        >
          {unread > 99 ? "99+" : unread}
        </span>
      )}
      <span className="sr-only">Notifications{unread > 0 ? `, ${unread} unread` : ""}</span>
    </SidebarMenuAction>
  );
}
