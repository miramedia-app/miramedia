"use client";

import * as React from "react";
import { useRouter } from "next/navigation";

import { UPCOMING_BASE } from "@/components/watchlists/watchlists-routes";

export default function CalendarPage() {
  const router = useRouter();
  React.useEffect(() => {
    router.replace(UPCOMING_BASE);
  }, [router]);
  return <p className="p-4 text-sm text-muted-foreground">Redirecting...</p>;
}
