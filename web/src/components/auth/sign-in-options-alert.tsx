import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

/** Shown when the auth metadata did not load. `children` says what that means for the page. */
export function SignInOptionsAlert({
  children,
  onRetry,
}: {
  children: string;
  onRetry: () => void;
}) {
  return (
    <Alert variant="destructive">
      <AlertTitle>Couldn&apos;t load sign-in options</AlertTitle>
      <AlertDescription className="flex items-center gap-2">
        {children}
        <Button variant="outline" size="sm" onClick={onRetry}>
          Retry
        </Button>
      </AlertDescription>
    </Alert>
  );
}
