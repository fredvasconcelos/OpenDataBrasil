import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { adminEnabled } from "@/lib/admin/config";

export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  if (!adminEnabled()) return {};
  const t = await getTranslations("admin");
  return { title: t("metaTitle"), robots: { index: false, follow: false } };
}

// Acima do limite de carregamento: com a administração desligada, o 404 sai antes de
// qualquer parte da página ser enviada.
export default function AdminLayout({ children }: { children: React.ReactNode }) {
  if (!adminEnabled()) notFound();
  return children;
}
