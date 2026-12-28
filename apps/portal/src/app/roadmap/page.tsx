import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";

import { RichText } from "@/components/RichText";
import { REPO_URL } from "@/lib/links";
import { parseRoadmap } from "@/lib/markdown";
import { docOnGithub, readProjectDoc } from "@/lib/projectDocs";

export const dynamic = "force-static";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("roadmap");
  return { title: t("metaTitle"), description: t("lead") };
}

// Roadmap (ADR-0049): fases do ROADMAP.md publicado no GitHub, fonte única, em linha do tempo.
// A seção "Como apoiar" do arquivo não é repetida aqui: a página Apoie é a fonte das doações.
export default async function RoadmapPage() {
  const t = await getTranslations("roadmap");
  const md = await readProjectDoc("ROADMAP.md");
  const doc = md ? parseRoadmap(md) : null;
  const [tagline, ...notes] = doc?.intro ?? [];
  const github = docOnGithub(REPO_URL, "ROADMAP.md");
  return (
    <main className="page page-wide project-page">
      <section className="page-intro">
        <p className="eyebrow">{t("eyebrow")}</p>
        <h1>{t("title")}</h1>
        <p className="lead">{tagline ? <RichText text={tagline} /> : t("lead")}</p>
        {notes.map((n) => (
          <p key={n} className="project-note">
            <RichText text={n} />
          </p>
        ))}
      </section>
      {doc?.phases.length ? (
        <ol className="timeline" aria-label={t("phases")}>
          {doc.phases.map((phase, i) => (
            <li key={`${phase.period}-${phase.title}`} className="timeline-item">
              <span className="timeline-marker" aria-hidden="true">{i + 1}</span>
              <div className="timeline-card">
                <p className="timeline-date">{phase.period}</p>
                <h2>{phase.title}</h2>
                <ul>
                  {phase.items.map((item) => (
                    <li key={item}>
                      <RichText text={item} />
                    </li>
                  ))}
                </ul>
              </div>
            </li>
          ))}
        </ol>
      ) : (
        <p className="empty">{t("unavailable")}</p>
      )}
      <section className="project-cta" aria-labelledby="roadmap-apoio">
        <h2 id="roadmap-apoio">{t("supportTitle")}</h2>
        <p>{t("supportText")}</p>
        <Link className="btn-primary" href="/apoie">
          {t("supportCta")}
        </Link>
      </section>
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
