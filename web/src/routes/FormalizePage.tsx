import { BookOpen, Calculator, Globe, Send } from "lucide-react";
import { useState } from "react";
import { BoardSkeleton, ProposalTable, defaultBoardWindow, TopSubmitters, useTopFormalizers, type BoardWindow } from "@/modules/proposals";
import { PagePitch } from "@/shared/design-system";
import { useDictionary, useLocale, localePath } from "@/shared/i18n";
import { usePageMeta } from "@/shared/seo/usePageMeta";
import { repoUrl, siteUrl, newTab } from "@/shared/site";

const icons = [BookOpen, Calculator, Send, Globe];

export default function FormalizePage() {
  const dict = useDictionary();
  const locale = useLocale();
  const copy = dict.formalize;
  usePageMeta({ title: copy.title, description: copy.lede, path: localePath(locale, "/formalize"), siteName: dict.meta.title });
  const [window, setWindow] = useState<BoardWindow>(defaultBoardWindow);
  const { state: formalizers, approximate } = useTopFormalizers(window);
  const guide = `${repoUrl}/blob/main/skills/contributors/formalize-a-problem/SKILL.md`;

  const manual = (
    <div className="space-y-2 text-sm">
      <p className="text-muted-foreground">{copy.manual.body}</p>
      <a href={guide} {...newTab} className="font-semibold underline underline-offset-4">{copy.manual.guide}</a>
    </div>
  );

  return (
    <div className="pt-8">
      <PagePitch
        title={copy.heading}
        lede={copy.lede}
        reward={copy.reward}
        tabs={copy.tabs}
        agentBody={copy.agent.body}
        prompt={copy.agent.prompt.replace("{url}", `${siteUrl}/llms.txt`)}
        copyLabel={copy.agent.copy}
        copiedLabel={dict.home.copied}
        manual={manual}
        tiles={copy.steps.map((item, i) => ({ ...item, icon: icons[i] }))}
        numbered
      />
      <div className="mt-4">
        {formalizers.kind === "loading" && <BoardSkeleton label={copy.loading} />}
        {formalizers.kind === "ready" && (
          <TopSubmitters
            id="top-formalizers"
            copy={copy.board}
            locale={locale}
            rows={formalizers.data}
            empty={dict.proposed.window.empty}
            time={{ window, onWindow: setWindow, copy: dict.proposed.window, note: approximate && formalizers.data.length > 0 ? dict.proposed.window.fallback : undefined }}
          />
        )}
      </div>
      <hr className="mt-8 border-line" />
      <ProposalTable title={copy.list.title} copy={dict.proposed.table} locale={locale} action={copy.list.action} waiting />
    </div>
  );
}
