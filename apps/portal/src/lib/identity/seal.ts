// Cookies cifrados (AES-GCM, chave derivada do segredo do portal por HKDF). Cada finalidade
// tem a própria chave e o próprio dado autenticado: um cookie de fluxo não abre como sessão.
// O prazo vai dentro do texto cifrado; o maxAge do navegador não é confiável.

export type Purpose = "fluxo" | "sessao" | "admin-fluxo" | "admin-sessao";

const encoder = new TextEncoder();
const decoder = new TextDecoder();
const IV_BYTES = 12;

async function cookieKey(secret: string, purpose: Purpose): Promise<CryptoKey> {
  const base = await crypto.subtle.importKey("raw", encoder.encode(secret), "HKDF", false, ["deriveKey"]);
  return crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: encoder.encode("odb-portal"), info: encoder.encode(`cookie:${purpose}`) },
    base,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

/** Cifra `data`, que precisa trazer o prazo `exp` (milissegundos desde 1970). */
export async function seal<T extends { exp: number }>(data: T, purpose: Purpose, secret: string): Promise<string> {
  const iv = crypto.getRandomValues(new Uint8Array(IV_BYTES));
  const encrypted = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv, additionalData: encoder.encode(purpose) },
    await cookieKey(secret, purpose),
    encoder.encode(JSON.stringify(data)),
  );
  return `${Buffer.from(iv).toString("base64url")}.${Buffer.from(encrypted).toString("base64url")}`;
}

/** Devolve o conteúdo, ou null se o cookie foi adulterado, é de outra finalidade ou venceu. */
export async function unseal<T extends { exp: number }>(
  value: string | undefined,
  purpose: Purpose,
  secret: string,
): Promise<T | null> {
  if (!value) return null;
  const parts = value.split(".");
  if (parts.length !== 2) return null;
  try {
    const [iv, encrypted] = parts.map((p) => new Uint8Array(Buffer.from(p, "base64url")));
    if (!iv || !encrypted || iv.length !== IV_BYTES) return null;
    const plain = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv, additionalData: encoder.encode(purpose) },
      await cookieKey(secret, purpose),
      encrypted,
    );
    const data = JSON.parse(decoder.decode(plain)) as T;
    return typeof data.exp === "number" && data.exp > Date.now() ? data : null;
  } catch {
    return null;
  }
}
