"use client";

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, Trash2 } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { useUser } from "@/components/providers/user-provider";
import { useClearViewingActivity } from "@/hooks/use-watched-state";
import { knownErrorText } from "@/lib/api/error-detail";
import { usersPatchCurrentUser } from "@/lib/api/gen/endpoints/users/users";

export function UserSettings() {
  const { user } = useUser();
  const qc = useQueryClient();
  const clearViewingActivity = useClearViewingActivity();

  const [newPassword, setNewPassword] = React.useState("");
  const [confirmPassword, setConfirmPassword] = React.useState("");
  const [newEmail, setNewEmail] = React.useState("");
  const [currentPassword, setCurrentPassword] = React.useState("");
  const [clearOpen, setClearOpen] = React.useState(false);
  const [isPending, startTransition] = React.useTransition();

  const passwordMismatch = confirmPassword !== "" && newPassword !== confirmPassword;
  const passwordConfirmed = newPassword === "" || newPassword === confirmPassword;
  const hasChange = newEmail !== "" || newPassword !== "";
  const canSave = hasChange && currentPassword !== "" && passwordConfirmed && !isPending;

  function saveUser() {
    if (!canSave) return;
    startTransition(async () => {
      let failure: string | undefined;
      try {
        await usersPatchCurrentUser({
          current_password: currentPassword,
          ...(newPassword !== "" && { password: newPassword }),
          ...(newEmail !== "" && { email: newEmail }),
        });
      } catch (error) {
        failure = knownErrorText(error) ?? "Failed to update account";
      }
      if (failure !== undefined) {
        toast.error(failure);
      } else {
        toast.success("Account updated successfully.");
        setNewPassword("");
        setConfirmPassword("");
        setNewEmail("");
        setCurrentPassword("");
      }
      try {
        await qc.invalidateQueries({ queryKey: ["users", "me"] });
      } catch {
        // The account update already finished. A failed refresh is a separate fault.
      }
    });
  }

  return (
    <Card>
      <CardHeader className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1.5">
          <CardTitle>Account</CardTitle>
          <CardDescription>Update your account email and password</CardDescription>
        </div>
        <Button onClick={saveUser} disabled={!canSave} size="sm" className="gap-1 sm:shrink-0">
          <Check className="h-4 w-4" />
          Save
        </Button>
      </CardHeader>
      <CardContent className="space-y-8">
        <div className="space-y-4 rounded-lg border p-4">
          <div>
            <h3 className="text-sm font-medium">Email</h3>
            <p className="text-sm text-muted-foreground">Update your account email address</p>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label>Current Email</Label>
              <Input aria-label="Current Email" value={user?.email ?? ""} disabled />
            </div>
            <div className="space-y-2">
              <Label>New Email</Label>
              <Input
                aria-label="New Email"
                value={newEmail}
                onChange={(e) => setNewEmail(e.target.value)}
                placeholder="Leave empty to keep current email"
                type="email"
                disabled={isPending}
              />
            </div>
          </div>
        </div>

        <div className="space-y-4 rounded-lg border p-4">
          <div>
            <h3 className="text-sm font-medium">Password</h3>
            <p className="text-sm text-muted-foreground">Update your account password</p>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label>New Password</Label>
              <Input
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="Enter new password"
                type="password"
                disabled={isPending}
              />
            </div>
            <div className="space-y-2">
              <Label>Confirm Password</Label>
              <Input
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Confirm new password"
                type="password"
                disabled={isPending}
                className={passwordMismatch ? "border-destructive" : undefined}
              />
              {passwordMismatch && (
                <p className="text-xs text-destructive">Passwords do not match</p>
              )}
            </div>
          </div>
        </div>

        <div className="space-y-4 rounded-lg border p-4">
          <div>
            <h3 className="text-sm font-medium">Confirm the change</h3>
            <p className="text-sm text-muted-foreground">
              A new email or password needs your current password.
            </p>
          </div>
          <div className="space-y-2 md:max-w-[calc(50%-0.5rem)]">
            <Label htmlFor="current-password">Current Password</Label>
            <Input
              id="current-password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              placeholder="Enter current password"
              type="password"
              autoComplete="current-password"
              disabled={isPending}
            />
          </div>
        </div>

        <div className="space-y-4 rounded-lg border p-4">
          <div>
            <h3 className="text-sm font-medium">Viewing activity</h3>
            <p className="text-sm text-muted-foreground">
              Clear watched status and playback progress. Your custom watchlists are not removed.
            </p>
          </div>
          <AlertDialog open={clearOpen} onOpenChange={setClearOpen}>
            <Button variant="destructive" size="sm" onClick={() => setClearOpen(true)}>
              <Trash2 className="mr-1.5 h-4 w-4" />
              Delete
            </Button>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Clear viewing activity?</AlertDialogTitle>
                <AlertDialogDescription>
                  This removes watched status and resume positions for all movies and episodes.
                  Custom watchlists and their items stay intact.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <Button
                  variant="destructive"
                  className="border border-destructive/30"
                  disabled={clearViewingActivity.isPending}
                  onClick={() => {
                    clearViewingActivity.mutate(undefined, {
                      onSuccess: () => setClearOpen(false),
                    });
                  }}
                >
                  Delete
                </Button>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>
      </CardContent>
    </Card>
  );
}
