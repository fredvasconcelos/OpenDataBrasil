import { useTranslations } from "next-intl";

import type { AdminAccount } from "@/lib/admin/api";

import { Confirm } from "./Confirm";

/** Suspender ou reativar, conforme a situação atual; os dois pedem motivo. */
export function StatusConfirm({ account, back }: { account: AdminAccount; back: string }) {
  const t = useTranslations("admin");
  const suspend = account.status === "ativa";
  const copy = suspend ? "suspend" : "reactivate";
  return (
    <Confirm
      id={`situacao-${account.account_id}`}
      action="/admin/acoes/situacao"
      hidden={{ email: account.email, status: suspend ? "suspensa" : "ativa", volta: back }}
      open={t(`${copy}.open`)}
      context={t(`${copy}.context`, { email: account.email })}
      warning={t(`${copy}.warning`)}
      submit={t(`${copy}.submit`)}
    />
  );
}
