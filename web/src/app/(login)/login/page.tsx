"use client";

import { useQuery } from "@tanstack/react-query";
import { getAuthMetadata } from "@/lib/api/gen/endpoints/openid/openid";
import { LoginCard } from "@/components/auth/login-card";
import { SignInOptionsAlert } from "@/components/auth/sign-in-options-alert";
import { PageLoader } from "@/components/ui/page-loader";
import { useSetupGate } from "@/hooks/use-setup-gate";

export default function LoginPage() {
  const ready = useSetupGate("sign-in");
  const metadataQuery = useQuery({
    queryKey: ["auth", "metadata"],
    queryFn: ({ signal }) => getAuthMetadata({ signal }),
  });

  if (!ready) return <PageLoader />;

  return (
    <div className="mx-auto flex w-full max-w-sm flex-col gap-4">
      {metadataQuery.isError && (
        <SignInOptionsAlert onRetry={() => void metadataQuery.refetch()}>
          Single sign-on and registration may be hidden.
        </SignInOptionsAlert>
      )}
      <LoginCard
        oauthProviderNames={metadataQuery.data?.oauth_providers ?? []}
        allowRegistration={metadataQuery.data?.allow_registration ?? false}
        passwordLogin={metadataQuery.data?.password_login ?? true}
        passwordReset={metadataQuery.data?.password_reset ?? false}
      />
    </div>
  );
}
