import Link from "next/link";
import { ShieldAlert } from "lucide-react";
import { DataListEmpty } from "@/components/data-list";
import { Button } from "@/components/ui/button";

export function AdminAccessRequired() {
  return (
    <DataListEmpty
      icon={<ShieldAlert />}
      title="Admin access required"
      description="Only an administrator can open this page. Ask an administrator if you need access."
      action={
        <Button variant="outline" size="sm" render={<Link href="/dashboard" />}>
          Go to dashboard
        </Button>
      }
    />
  );
}
