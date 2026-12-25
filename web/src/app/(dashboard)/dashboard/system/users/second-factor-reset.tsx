"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { confirmAction } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { getUserSecondFactor, removeUserSecondFactor } from "@/lib/api/gen/endpoints/users/users";

/** Turn off the second factor of a user who lost the app and the recovery codes. */
export function SecondFactorReset({ userId }: { userId: string }) {
  const qc = useQueryClient();
  const queryKey = ["users", userId, "second-factor"];
  const factor = useQuery({
    queryKey,
    queryFn: ({ signal }) => getUserSecondFactor(userId, { signal }),
  });
  const remove = useMutation({
    mutationFn: () => removeUserSecondFactor(userId),
    onSuccess: () => toast.success("Two-factor authentication is off for this user."),
    onError: (error) =>
      toast.error(apiErrorDetail(error, "Two-factor authentication could not be turned off.")),
    onSettled: () => qc.invalidateQueries({ queryKey }),
  });

  if (!factor.data?.enabled) return null;
  return (
    <div className="flex items-center justify-between gap-4 rounded-lg border bg-muted/30 p-4">
      <div className="space-y-0.5">
        <p className="text-sm font-medium">Two-factor authentication is on</p>
        <p className="text-xs text-muted-foreground">
          Turn it off only when the user lost the app and the recovery codes.
        </p>
      </div>
      <Button
        variant="outline"
        size="sm"
        disabled={remove.isPending}
        onClick={async () => {
          const confirmed = await confirmAction({
            title: "Turn off two-factor authentication?",
            description: "The user can then log in with only the password.",
            confirmLabel: "Turn off",
            destructive: true,
          });
          if (confirmed) remove.mutate();
        }}
      >
        Turn off
      </Button>
    </div>
  );
}
