import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { RichText } from "@/components/RichText";
import { REPO_URL } from "@/lib/links";
import { parseBlocks } from "@/lib/markdown";
import { docOnGithub, readProjectDoc, type ProjectDoc } from "@/lib/projectDocs";

export const dynamic = "force-static";

const POLICY: ProjectDoc = "POLITICA-DE-PRIVACIDADE.md";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("privacidade");
  return { title: t("metaTitle"), description: t("description") };
}

// A política de privacidade é publicada a partir do Markdown da raiz do repositório.
export default async function PrivacidadePage() {
  const t = await getTranslations("privacidade");
  const md = await readProjectDoc(POLICY);
  const blocks = md ? parseBlocks(md) : [];
  const title = blocks.find((b) => b.kind === "heading" && b.level === 1);
  const github = md ? docOnGithub(REPO_URL, POLICY) : null;
  return (
    <main className="page page-wide project-page terms-page">
      <section className="page-intro">
        <h1>{title?.kind === "heading" ? title.text : t("title")}</h1>
      </section>
      {md ? (
        <article className="terms-text">
          {blocks.map((block, i) => {
            if (block === title) return null;
            if (block.kind === "heading") {
              const Heading = block.level <= 2 ? "h2" : "h3";
              return (
                <Heading key={i}>
                  <RichText text={block.text} />
                </Heading>
              );
            }
            if (block.kind === "paragraph") {
              return (
                <p key={i}>
                  <RichText text={block.text} />
                </p>
              );
            }
            return (
              <ul key={i}>
                {block.items.map((item, j) => (
                  <li key={j}>
                    <RichText text={item.text} />
                    {item.children.length ? (
                      <ul>
                        {item.children.map((child, k) => (
                          <li key={k}>
                            <RichText text={child} />
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </li>
                ))}
              </ul>
            );
          })}
        </article>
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
