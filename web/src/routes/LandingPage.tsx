import { ActivityList } from "@/modules/activity";
import { AgentPrompt, HomeLeaders, HomeNumbers, HomeProblems, Typewriter, useHomeGrandBounties } from "@/modules/landing";
import { GrandBounties } from "@/modules/problems";
import { HomeTitleSponsor } from "@/modules/sponsors";
import { getHome } from "@/shared/graphql";
import { useDictionary, useLocale } from "@/shared/i18n";
import { usePageMeta } from "@/shared/seo/usePageMeta";
import { siteUrl } from "@/shared/site";
import { localePath } from "@/shared/i18n";

export default function LandingPage() {
  const dict = useDictionary();
  const locale = useLocale();
  usePageMeta({ title: dict.meta.title, description: dict.home.lede, path: localePath(locale, "/"), siteName: dict.meta.title, imageAlt: dict.meta.shareTitle });
  // Every section below reads its piece of one request (shared/graphql/home.ts).
  const grand = useHomeGrandBounties();
  return (
    <>
      <div className="grid grid-cols-1 items-start gap-10 pt-14 sm:pt-20 lg:grid-cols-12 lg:gap-12 lg:pt-28">
        <section className="lg:col-span-7">
          <h1 className="font-display text-5xl leading-[1.02] font-bold tracking-tight sm:text-6xl lg:text-7xl">
            <Typewriter lead={dict.home.title} phrases={dict.home.typewriter} label={dict.home.typewriterLabel} phraseClassName="text-litmus" />
          </h1>
          <p className="mt-8 max-w-2xl text-xl font-semibold text-balance">{dict.home.pitch}</p>
          <p className="mt-3 max-w-2xl text-lg text-muted-foreground">{dict.home.lede}</p>
        </section>
        <div className="lg:col-span-5">
          <AgentPrompt copy={dict.home} llmsUrl={`${siteUrl}/llms.txt`} />
        </div>
      </div>
      <HomeTitleSponsor copy={dict.sponsorStrip} locale={locale} />
      <HomeLeaders copy={dict.home.live} locale={locale} />
      <GrandBounties state={grand.state} reload={() => void getHome()} pools={grand.pools} dict={dict} locale={locale} featured={4} />
      <HomeNumbers copy={dict.home.live} locale={locale} />
      <ActivityList copy={dict.activity} locale={locale} />
      <HomeProblems copy={dict.home.live} locale={locale} />
    </>
  );
}
