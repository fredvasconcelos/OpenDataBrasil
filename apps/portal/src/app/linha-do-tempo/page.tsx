import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { RichText } from "@/components/RichText";
import { REPO_URL } from "@/lib/links";
import { parseDevlog } from "@/lib/markdown";
import { docOnGithub, readProjectDoc } from "@/lib/projectDocs";

export const dynamic = "force-static";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("timeline");
  return { title: t("metaTitle"), description: t("lead") };
}

// Linha do tempo (ADR-0049): o histórico das mudanças vem do DEVLOG.md publicado no GitHub,
// fonte única. Cada entrada mostra a data, a situação daquela data e o que mudou; só o que foi
// publicado aparece como disponível ao público.
export default async function TimelinePage() {
  const t = await getTranslations("timeline");
  const md = await readProjectDoc("DEVLOG.md");
  const doc = md ? parseDevlog(md) : null;
  const github = docOnGithub(REPO_URL, "DEVLOG.md");
  return (
    <main className="page page-wide project-page">
      <section className="page-intro">
        <p className="eyebrow">{t("eyebrow")}</p>
        <h1>{t("title")}</h1>
        <p className="lead">{t("lead")}</p>
        {doc?.intro.map((p) => (
          <p key={p} className="project-note">
            <RichText text={p} />
          </p>
        ))}
        <ul className="timeline-legend" aria-label={t("legend")}>
          <li>
            <span className="status ok">{t("published")}</span> {t("publishedHint")}
          </li>
          <li>
            <span className="status pending">{t("development")}</span> {t("developmentHint")}
          </li>
        </ul>
      </section>
      {doc?.entries.length ? (
        <ol className="timeline" aria-label={t("entries", { count: doc.entries.length })}>
          {doc.entries.map((e) => (
            <li key={`${e.iso}-${e.title}`} className="timeline-item">
              <span className={e.kind === "published" ? "timeline-marker done" : "timeline-marker"} aria-hidden="true" />
              <article className="timeline-card">
                <p className="timeline-date">
                  <time dateTime={e.iso}>{e.date}</time>
                  <span className={e.kind === "published" ? "status ok" : "status pending"}>
                    {e.kind === "published" ? t("published") : t("development")}
                  </span>
                </p>
                <h2>{e.title}</h2>
                {e.status ? <p className="timeline-situation">{t("situation", { date: e.date, status: e.status })}</p> : null}
                {e.publication ? <p className="timeline-situation">{e.publication}.</p> : null}
                {e.notes.map((n) => (
                  <p key={n}>
                    <RichText text={n} />
                  </p>
                ))}
                {e.items.length ? (
                  <ul>
                    {e.items.map((item) => (
                      <li key={item}>
                        <RichText text={item} />
                      </li>
                    ))}
                  </ul>
                ) : null}
              </article>
            </li>
          ))}
        </ol>
      ) : (
        <p className="empty">{t("unavailable")}</p>
      )}
      {github ? (
        <p className="project-source">
          <a href={github} target="_blank" rel="noopener noreferrer">
            {t("source")}
          </a>
        </p>
      ) : null}
    </main>
  );
}
