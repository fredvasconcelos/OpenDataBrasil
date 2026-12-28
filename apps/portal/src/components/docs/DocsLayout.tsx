"use client";

import { useTranslations } from "next-intl";
import { useCallback, useRef, useSyncExternalStore, type ReactNode } from "react";

export interface DocsSection {
  /** Id estável da seção na página: vira a âncora do índice. */
  id: string;
  title: string;
}

// Distância do topo da janela a partir da qual a seção passa a ser a atual (cobre o
// cabeçalho fixo do celular e o scroll-margin das âncoras).
const OFFSET = 120;
const EVENTS = ["scroll", "resize", "hashchange"] as const;

function currentSection(ids: string[]): string {
  const found = ids.flatMap((id) => {
    const node = document.getElementById(id);
    return node ? [{ id, top: node.getBoundingClientRect().top }] : [];
  });
  const first = found[0];
  if (!first) return "";
  const root = document.documentElement;
  if (window.scrollY > 0 && window.innerHeight + window.scrollY >= root.scrollHeight - 2) {
    // No fim da página as últimas seções não chegam ao topo: vale a âncora aberta, se visível.
    const hash = window.location.hash.slice(1);
    const target = found.find((s) => s.id === hash && s.top < window.innerHeight);
    return (target ?? found[found.length - 1]!).id;
  }
  return found.reduce((current, s) => (s.top <= OFFSET ? s.id : current), first.id);
}

/**
 * Página de documentação (DS 2.30): índice com âncoras ao lado do conteúdo e, no celular,
 * um sumário recolhível no topo. Os links são âncoras comuns; sem JavaScript, o destaque
 * acompanha a âncora aberta (:target). Com JavaScript, acompanha a rolagem.
 */
export function DocsLayout({ sections, children }: { sections: DocsSection[]; children: ReactNode }) {
  const t = useTranslations("apiDocs");
  const summary = useRef<HTMLDetailsElement>(null);
  const subscribe = useCallback((notify: () => void) => {
    for (const event of EVENTS) window.addEventListener(event, notify, { passive: true });
    return () => {
      for (const event of EVENTS) window.removeEventListener(event, notify);
    };
  }, []);
  const current = useSyncExternalStore(
    subscribe,
    () => currentSection(sections.map((s) => s.id)),
    () => "",
  );
  const fallback = sections
    .map((s) => `.docs-layout:not([data-spy]):has(#${s.id}:target) .docs-toc-list a[href="#${s.id}"]`)
    .join(",");

  const list = (
    <ol className="docs-toc-list">
      {sections.map((section) => (
        <li key={section.id}>
          <a
            href={`#${section.id}`}
            aria-current={current === section.id ? "location" : undefined}
            onClick={() => {
              if (summary.current) summary.current.open = false;
            }}
          >
            {section.title}
          </a>
        </li>
      ))}
    </ol>
  );

  return (
    <div className="docs-layout" data-spy={current ? "" : undefined}>
      <style
        dangerouslySetInnerHTML={{
          __html: `${fallback}{background:var(--odbr-bg-selected);border-left-color:var(--odbr-indicator);color:var(--odbr-text-active)}`,
        }}
      />
      <details className="docs-toc-mobile" ref={summary}>
        <summary>{t("toc")}</summary>
        <nav aria-label={t("toc")}>{list}</nav>
      </details>
      <nav className="docs-toc" aria-label={t("toc")}>
        <p className="eyebrow" aria-hidden="true">
          {t("toc")}
        </p>
        {list}
      </nav>
      <div className="docs-content">{children}</div>
    </div>
  );
}
