"use client";

import { useTranslations } from "next-intl";
import { useId, useRef, useSyncExternalStore, type KeyboardEvent } from "react";

import { CodeBlock, type CodeLanguage } from "./CodeBlock";

export interface CodeSample {
  language: Extract<CodeLanguage, "curl" | "python" | "r" | "powerquery">;
  code: string;
}

export const LANGUAGE_STORAGE_KEY = "odb-docs-linguagem";

// A escolha vale só na sessão e é a mesma para todos os grupos de abas da página. A cópia
// em memória mantém as abas funcionando quando o armazenamento é recusado.
let memory: string | null = null;
const listeners = new Set<() => void>();

function subscribe(notify: () => void) {
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
  };
}

function readChoice(): string | null {
  try {
    return window.sessionStorage.getItem(LANGUAGE_STORAGE_KEY);
  } catch {
    return memory;
  }
}

function saveChoice(language: string) {
  memory = language;
  try {
    window.sessionStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  } catch {
    // Só a cópia em memória.
  }
  for (const notify of listeners) notify();
}

/** Abas por linguagem, no padrão de abas da WAI-ARIA com ativação automática (DS 2.30). */
export function CodeTabs({ samples, label }: { samples: CodeSample[]; label: string }) {
  const t = useTranslations("apiDocs");
  const id = useId();
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const choice = useSyncExternalStore(subscribe, readChoice, () => null);
  const selected = Math.max(0, samples.findIndex((s) => s.language === choice));

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    const count = samples.length;
    const targets: Record<string, number> = {
      ArrowRight: (selected + 1) % count,
      ArrowLeft: (selected - 1 + count) % count,
      Home: 0,
      End: count - 1,
    };
    const next = targets[event.key];
    if (next === undefined) return;
    event.preventDefault();
    saveChoice(samples[next]!.language);
    tabs.current[next]?.focus();
  }

  return (
    <div className="code-tabs">
      {/* Sem JavaScript as abas não respondem: mostra todos os exemplos, cada um com o seu rótulo. */}
      <noscript
        dangerouslySetInnerHTML={{
          __html: "<style>.code-tabs [role=tablist]{display:none}.code-tabs [role=tabpanel][hidden]{display:block!important}</style>",
        }}
      />
      <div role="tablist" aria-label={label}>
        {samples.map((sample, i) => (
          <button
            key={sample.language}
            ref={(node) => {
              tabs.current[i] = node;
            }}
            type="button"
            role="tab"
            id={`${id}-tab-${sample.language}`}
            aria-controls={`${id}-panel-${sample.language}`}
            aria-selected={i === selected}
            tabIndex={i === selected ? 0 : -1}
            onClick={() => saveChoice(sample.language)}
            onKeyDown={onKeyDown}
          >
            {t(`languages.${sample.language}`)}
          </button>
        ))}
      </div>
      {samples.map((sample, i) => (
        <div
          key={sample.language}
          role="tabpanel"
          id={`${id}-panel-${sample.language}`}
          aria-labelledby={`${id}-tab-${sample.language}`}
          hidden={i !== selected}
        >
          <CodeBlock code={sample.code} language={sample.language} />
        </div>
      ))}
    </div>
  );
}
