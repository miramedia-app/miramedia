import { AdminOnly } from "@/components/admin-only";

export default function TorrentsLayout({ children }: { children: React.ReactNode }) {
  return <AdminOnly title="Torrents">{children}</AdminOnly>;
}
