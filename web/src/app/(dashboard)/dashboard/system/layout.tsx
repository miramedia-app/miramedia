import { AdminOnly } from "@/components/admin-only";

export default function SystemLayout({ children }: { children: React.ReactNode }) {
  return <AdminOnly title="System">{children}</AdminOnly>;
}
