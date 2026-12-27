import { useTranslations } from "next-intl";

// Formulário simples: funciona sem JavaScript e o navegador envia a origem, que a rota confere.
export function SignOutButton() {
  const t = useTranslations("conta");
  return (
    <form method="post" action="/conta/sair">
      <button type="submit">{t("signOut")}</button>
    </form>
  );
}
