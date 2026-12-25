import { AdminOnly } from "@/components/admin-only";

export default function ImportsLayout({ children }: { children: React.ReactNode }) {
  return <AdminOnly title="Imports">{children}</AdminOnly>;
}
