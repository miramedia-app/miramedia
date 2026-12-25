"use client";

import { useQuery } from "@tanstack/react-query";
import { ProviderSetupCard, SetupCard } from "@/components/auth/setup-card";
import { SignInOptionsAlert } from "@/components/auth/sign-in-options-alert";
import { PageLoader } from "@/components/ui/page-loader";
import { useSetupGate } from "@/hooks/use-setup-gate";
import { getAuthMetadata } from "@/lib/api/gen/endpoints/openid/openid";

export default function SetupPage() {
  const setupRequired = useSetupGate("setup");
  const { data, isPending, refetch } = useQuery({
    queryKey: ["auth", "metadata"],
    queryFn: ({ signal }) => getAuthMetadata({ signal }),
  });

  if (!setupRequired || isPending) return <PageLoader />;
  // Without metadata, a provider-only install would show a form that the server refuses.
  if (!data) {
    return (
      <div className="mx-auto w-full max-w-sm">
        <SignInOptionsAlert onRetry={() => void refetch()}>
          Setup needs them to continue.
        </SignInOptionsAlert>
      </div>
    );
  }
  if (data.password_login === false) {
    return <ProviderSetupCard oauthProviderNames={data.oauth_providers} />;
  }
  return <SetupCard oauthProviderNames={data.oauth_providers} />;
}
