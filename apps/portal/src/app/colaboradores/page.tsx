import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";

import { RichText } from "@/components/RichText";
import { REPO_URL } from "@/lib/links";
import { parseSections } from "@/lib/markdown";
import { docOnGithub, readProjectDoc } from "@/lib/projectDocs";

export const dynamic = "force-static";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("contributors");
  return { title: t("metaTitle"), description: t("lead") };
}

// Colaboradores (ADR-0049): o conteúdo vem do COLABORADORES.md do repositório, fonte única.
// Ninguém entra na página sem estar no arquivo.
export default async function ContributorsPage() {
  const t = await getTranslations("contributors");
  const md = await readProjectDoc("COLABORADORES.md");
  const doc = md ? parseSections(md) : null;
  const github = docOnGithub(REPO_URL, "COLABORADORES.md");
  return (
    <main className="page page-wide project-page">
      <section className="page-intro">
        <p className="eyebrow">{t("eyebrow")}</p>
        <h1>{t("title")}</h1>
        {(doc?.intro.length ? doc.intro : [t("lead")]).map((p) => (
          <p key={p} className="lead">
            <RichText text={p} />
          </p>
        ))}
      </section>
      {doc?.sections.length ? (
        <div className="project-sections">
          {doc.sections.map((s, i) => (
            <section key={s.heading} className="project-section" aria-labelledby={`colaboradores-${i}`}>
              <h2 id={`colaboradores-${i}`}>{s.heading}</h2>
              {s.paragraphs.map((p) => (
                <p key={p}>
                  <RichText text={p} />
                </p>
              ))}
              {s.items.length ? (
                <ul>
                  {s.items.map((item) => (
                    <li key={item}>
                      <RichText text={item} />
                    </li>
                  ))}
                </ul>
              ) : null}
            </section>
          ))}
        </div>
      ) : (
        <p className="empty">{t("unavailable")}</p>
      )}
      <section className="project-cta" aria-labelledby="colaborar">
        <h2 id="colaborar">{t("joinTitle")}</h2>
        <p>{t("joinText")}</p>
        <Link className="btn-primary" href="/apoie">
          {t("joinCta")}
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
