import type { NotificationCategory } from "@/lib/api/gen/models";

export const NOTIFICATION_CATEGORIES: {
  value: NotificationCategory;
  label: string;
  description: string;
  adminOnly: boolean;
}[] = [
  {
    value: "requests",
    label: "Requests",
    description: "Your request was approved or rejected, or the title is ready to watch.",
    adminOnly: false,
  },
  {
    value: "library",
    label: "Library",
    description: "Downloads, imports, and titles that could not be added.",
    adminOnly: true,
  },
  {
    value: "system",
    label: "System",
    description: "Updates and problems with a service that MiraMedia uses.",
    adminOnly: true,
  },
];

export function notificationCategoryLabel(value: NotificationCategory): string {
  return NOTIFICATION_CATEGORIES.find((c) => c.value === value)?.label ?? value;
}
