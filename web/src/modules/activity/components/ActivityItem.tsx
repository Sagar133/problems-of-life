import { Link } from "react-router";
import { Badge } from "@/shared/design-system";
import { type Locale, localePath } from "@/shared/i18n";
import { ago } from "@/shared/time";
import { amountText, describe, type ActivityCopy, type ActivityItemData, type Described } from "../lib/describe";
import { fill } from "../lib/fill";

interface ActivityItemProps {
  item: ActivityItemData;
  sentence?: Described | null;
  copy: ActivityCopy;
  locale: Locale;
  now: number;
  /** False for the copy that only fills the width when the strip scrolls: its links are skipped by Tab. */
  tabbable: boolean;
  /** "strip": one line in the moving strip. "list": a row of the home page's list, wrapping, time on the right. */
  layout?: "strip" | "list";
  /** Arrived since the page was opened: a fading background, and a "New" badge under reduced motion. */
  arrived?: boolean;
  reduced?: boolean;
}

/** One event: the sentence with its links, a first-proof tag, and how long ago. */
export function ActivityItem({ item, copy, locale, now, tabbable, sentence = describe(item, copy, locale), layout = "strip", arrived = false, reduced = false }: ActivityItemProps) {
  if (!sentence) return null;
  const tab = tabbable ? undefined : -1;
  const actor = item.actor ? (
    <Link to={localePath(locale, `/u/${item.actor.handle}`)} tabIndex={tab} className="font-semibold hover:underline">
      @{item.actor.handle}
    </Link>
  ) : null;
  const subject = (
    <Link to={localePath(locale, sentence.subjectPath)} tabIndex={tab} className="hover:underline">
      {item.subject.title}
    </Link>
  );
  const amount = amountText(item, locale);
  const text = fill(sentence.template, { actor, subject, amount });
  const tag = item.firstProof ? <Badge variant="outline" className="text-proved">{copy.firstProof}</Badge> : null;
  const time = <time dateTime={item.at} className="shrink-0 text-muted-foreground">{ago(item.at, now, locale)}</time>;
  if (layout === "list") {
    return (
      <li data-activity={item.id} className={`flex items-baseline gap-4 py-3 text-sm ${arrived ? "arrived" : ""}`}>
        <span className="min-w-0 flex-1">
          {text}
          {tag && <> {tag}</>}
          {arrived && reduced && <> <Badge variant="outline">{copy.new}</Badge></>}
        </span>
        {time}
      </li>
    );
  }
  return (
    <li className="inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-sm">
      <span>{text}</span>
      {tag}
      {time}
    </li>
  );
}
