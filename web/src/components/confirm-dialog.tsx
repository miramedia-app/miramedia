"use client";

import * as React from "react";

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";

interface ConfirmOptions {
  title: string;
  description?: string;
  confirmLabel: string;
  destructive?: boolean;
}

type ConfirmRequest = ConfirmOptions & { answer: (confirmed: boolean) => void };

let ask: ((request: ConfirmRequest) => void) | null = null;

/** Asks in an app dialog. Cancel, Escape, and a missing `ConfirmHost` give `false`. */
export function confirmAction(options: ConfirmOptions): Promise<boolean> {
  return new Promise((answer) => {
    if (ask) ask({ ...options, answer });
    else answer(false);
  });
}

/** Shows the question of `confirmAction`. The dashboard layout has the only one. */
export function ConfirmHost() {
  const [request, setRequest] = React.useState<ConfirmRequest | null>(null);
  const waiting = React.useRef<ConfirmRequest | null>(null);
  const [open, setOpen] = React.useState(false);

  React.useEffect(() => {
    ask = (next) => {
      waiting.current?.answer(false);
      waiting.current = next;
      setRequest(next);
      setOpen(true);
    };
    return () => {
      ask = null;
      waiting.current?.answer(false);
    };
  }, []);

  const close = (confirmed: boolean) => {
    waiting.current?.answer(confirmed);
    waiting.current = null;
    setOpen(false);
  };

  return (
    <AlertDialog open={open} onOpenChange={(next) => !next && close(false)}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{request?.title}</AlertDialogTitle>
          {request?.description && (
            <AlertDialogDescription>{request.description}</AlertDialogDescription>
          )}
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <Button
            variant={request?.destructive ? "destructive" : "default"}
            onClick={() => close(true)}
          >
            {request?.confirmLabel}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
