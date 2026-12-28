"use client";

import { useTranslations } from "next-intl";
import { useId } from "react";

export interface Endpoint {
  method: string;
  path: string;
  summary: string;
  href: string;
}

export interface EndpointGroup {
  title: string;
  routes: Endpoint[];
}

/** Rotas da API agrupadas: método, caminho com o link e resumo (DS 2.30). Os dados vêm por props. */
export function EndpointList({ groups }: { groups: EndpointGroup[] }) {
  const t = useTranslations("apiDocs");
  const id = useId();
  if (!groups.some((g) => g.routes.length)) return <p className="empty">{t("noRoutes")}</p>;
  return (
    <div className="endpoint-list">
      {groups.map((group, i) =>
        group.routes.length ? (
          <section key={group.title} aria-labelledby={`${id}-${i}`}>
            <h3 id={`${id}-${i}`}>{group.title}</h3>
            <ul>
              {group.routes.map((route) => (
                <li key={`${route.method} ${route.path}`}>
                  <span className="endpoint-method">{route.method.toUpperCase()}</span>
                  <a href={route.href}>
                    <code>{route.path}</code>
                  </a>
                  <span className="endpoint-summary">{route.summary}</span>
                </li>
              ))}
            </ul>
          </section>
        ) : null,
      )}
    </div>
  );
}
