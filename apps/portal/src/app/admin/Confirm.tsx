import { useTranslations } from "next-intl";

import { REASON_MAX } from "@/lib/admin/api";

import { PostForm } from "./PostForm";

/**
 * Confirmação na própria linha, sem modal e sem JavaScript: o resumo abre o aviso, o motivo
 * e o botão de confirmar; aberto, o mesmo resumo cancela.
 */
export function Confirm({
  id,
  action,
  hidden,
  open,
  context,
  warning,
  submit,
}: {
  id: string;
  action: string;
  hidden: Record<string, string>;
  /** Texto do controle que abre a confirmação. */
  open: string;
  /** Completa o nome acessível ("a conta de …"), para linhas com o mesmo texto. */
  context: string;
  warning: string;
  submit: string;
}) {
  const t = useTranslations("admin");
  return (
    <details className="admin-confirm">
      <summary className="btn-outline">
        <span className="admin-confirm-open">
          {open}
          <span className="sr-only"> {context}</span>
        </span>
        <span className="admin-confirm-close">
          {t("cancel")}
          <span className="sr-only"> {context}</span>
        </span>
      </summary>
      <PostForm action={action} className="conta-confirm admin-confirm-body">
        {Object.entries(hidden).map(([name, value]) => (
          <input key={name} type="hidden" name={name} value={value} />
        ))}
        <p id={`${id}-aviso`}>{warning}</p>
        <label className="conta-field">
          {t("reason")}
          <input type="text" name="reason" required pattern=".*\S.*" maxLength={REASON_MAX} aria-describedby={`${id}-aviso`} />
        </label>
        <button type="submit" className="primary">
          {submit}
          <span className="sr-only"> {context}</span>
        </button>
      </PostForm>
    </details>
  );
}
