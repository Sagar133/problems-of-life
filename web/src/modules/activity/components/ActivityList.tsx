import { useState } from "react";
import { ArrowRight } from "lucide-react";
import { Link } from "react-router";
import { Skeleton } from "@/shared/design-system";
import { ActivityDocument, fieldState, useQuery } from "@/shared/graphql";
import { type Locale, localePath } from "@/shared/i18n";
import { useArrivals, useNow, useReducedMotion } from "@/shared/time";
import { describe, type ActivityCopy, type ActivityItemData } from "../lib/describe";
import { feedOptions, feedVariables } from "../lib/feed";
import { ActivityItem } from "./ActivityItem";

/** How many events the list shows. */
export const listSize = 5;

const widths = ["w-4/5", "w-3/5", "w-11/12", "w-2/3", "w-3/4"];

/**
 * "Latest" on the home page: the five newest events as rows, from the strip's own query (no extra request).
 * Rows that arrive while the page is open are marked for a moment. Hidden when the feed is off or initially fails.
 */
export function ActivityList({ copy, locale }: { copy: ActivityCopy; locale: Locale }) {
  const query = useQuery(ActivityDocument, feedVariables, feedOptions);
  const state = fieldState(query, (data) => data.activity, "activity");
  const [lastItems, setLastItems] = useState<ActivityItemData[] | null>(null);
  const items = state.kind === "ready" ? state.data.items : lastItems;
  if (items !== lastItems) setLastItems(items);
  const rows = items?.flatMap((item) => {
    const sentence = describe(item, copy, locale);
    return sentence ? [{ item, sentence }] : [];
  }).slice(0, listSize) ?? null;
  const arrived = useArrivals(rows?.map(({ item }) => item.id) ?? null);
  const now = useNow();
  const reduced = useReducedMotion();
  if (state.kind === "off" || (state.kind === "error" && items === null)) return null;

  return (
    <section aria-labelledby="home-latest" className="mt-16">
      <h2 id="home-latest" className="font-display text-2xl font-bold">{copy.latest.title}</h2>
      <p className="mt-1 text-muted-foreground">{copy.latest.body}</p>
      {rows === null ? (
        <ol className="mt-5 divide-y divide-line border-y border-line" aria-busy>
          {widths.map((width) => (
            <li key={width} className="flex items-baseline gap-4 py-3">
              <span className="flex-1"><Skeleton inline className={`h-4 ${width}`} /></span>
              <Skeleton inline className="h-3 w-12" />
            </li>
          ))}
        </ol>
      ) : rows.length === 0 ? (
        <p className="mt-5 border-y border-line py-6 text-muted-foreground">{copy.empty}</p>
      ) : (
        <ol className="mt-5 divide-y divide-line border-y border-line">
          {rows.map(({ item, sentence }) => (
            <ActivityItem key={item.id} item={item} sentence={sentence} copy={copy} locale={locale} now={now} tabbable layout="list" arrived={arrived.has(item.id)} reduced={reduced} />
          ))}
        </ol>
      )}
      <Link to={localePath(locale, "/queue")} className="mt-4 inline-flex min-h-11 items-center gap-1.5 text-sm font-semibold text-proved underline-offset-4 hover:underline">
        {copy.latest.queue}
        <ArrowRight aria-hidden className="size-4 rtl:rotate-180" />
      </Link>
    </section>
  );
}
