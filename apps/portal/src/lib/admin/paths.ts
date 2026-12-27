// Telas para as quais uma ação ou a renovação da sessão podem voltar: nunca outro destino.
const SCREEN = /^\/admin(\/(uso|planos|auditoria(\?limite=200)?|contas\/[A-Za-z0-9_-]{1,64}))?$/;

export const safeReturn = (value: string | null | undefined) => (value && SCREEN.test(value) ? value : "/admin");
