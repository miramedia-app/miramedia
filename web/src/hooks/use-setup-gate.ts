import * as React from "react";
import { useRouter } from "next/navigation";
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { setupStatus } from "@/lib/api/gen/endpoints/auth/auth";

const SETUP_QUERY_KEY = ["auth", "setup"];

/** Record that an administrator exists. A mounted setup page then goes to sign-in. */
export function markSetupComplete(queryClient: QueryClient) {
  queryClient.setQueryData(SETUP_QUERY_KEY, { setup_required: false });
}

/**
 * Send a visitor to the setup page while no account exists, and away from it
 * afterwards. Returns true once `page` is the right one, so render its form only then.
 */
export function useSetupGate(page: "setup" | "sign-in"): boolean {
  const router = useRouter();
  const { data } = useQuery({
    queryKey: SETUP_QUERY_KEY,
    queryFn: async ({ signal }) => {
      try {
        return await setupStatus({ signal });
      } catch (err) {
        if (signal.aborted) throw err;
        // Fail open: an existing install must stay reachable.
        return { setup_required: false };
      }
    },
  });

  const target = data && (data.setup_required ? "setup" : "sign-in");
  React.useEffect(() => {
    if (target && target !== page) router.replace(target === "setup" ? "/login/setup" : "/login");
  }, [target, page, router]);

  return target === page;
}
