"use client";

import { useTranslations } from "next-intl";
import { useId, type ReactNode } from "react";

import { FaIcon } from "@/components/FaIcon";
import { FA } from "@/lib/faIcons";

const ICONS = { note: FA.nota, warning: FA.atencao, danger: FA.perigo } as const;

/** Destaque de nota, atenção ou perigo: ícone e nome do tipo em texto, não só a cor (DS 2.30). */
export function Callout({ kind = "note", children }: { kind?: keyof typeof ICONS; children: ReactNode }) {
  const t = useTranslations("apiDocs");
  const id = useId();
  return (
    <div className={`callout is-${kind}`} role="note" aria-labelledby={id}>
      <p className="callout-title" id={id}>
        <FaIcon icon={ICONS[kind]} />
        {t(`callouts.${kind}`)}
      </p>
      <div>{children}</div>
    </div>
  );
}
