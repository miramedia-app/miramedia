"use client";

import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { handleOauth } from "@/lib/auth";

export function OauthButton({ name }: { name: string }) {
  const qc = useQueryClient();
  return (
    <Button
      className="mt-2 w-full"
      variant="outline"
      onClick={() => void handleOauth(qc, (msg) => toast.error(msg))}
    >
      Login with {name}
    </Button>
  );
}
