import Link from "next/link";
import { Compass } from "lucide-react";
import { DataListEmpty } from "@/components/data-list";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <main className="flex min-h-svh items-center justify-center p-4">
      <DataListEmpty
        className="w-full max-w-md"
        icon={<Compass />}
        title="Page not found"
        description="This page does not exist. Check the address, or go back to the dashboard."
        action={
          <Button variant="outline" size="sm" render={<Link href="/dashboard" />}>
            Go to dashboard
          </Button>
        }
      />
    </main>
  );
}
