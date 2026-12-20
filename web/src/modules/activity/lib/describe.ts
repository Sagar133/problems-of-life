import { formatCents } from "@/shared/api/money";
import { type Locale, plural } from "@/shared/i18n";
import type { Dictionary } from "@/shared/i18n/dictionaries";
import type { ActivityQuery } from "@/shared/graphql";

// Turns one feed item into a sentence template and the values for it. No JSX: the component and the tests
// read the same rules. Templates keep {actor}, {subject} and {amount} for the component to fill with links.

export type ActivityCopy = Dictionary["activity"];
export type ActivityItemData = NonNullable<ActivityQuery["activity"]>["items"][number];

export interface Described {
  /** The sentence, with {actor}, {subject} and {amount} still in it. {count} is already filled. */
  template: string;
  /** Where the subject links, without the locale (localePath adds it). */
  subjectPath: string;
}

/** A form with no plural category (the "at least" sentences): {count} filled in the reader's locale. */
function counted(template: string, count: number, locale: Locale): string {
  return template.replace("{count}", new Intl.NumberFormat(locale).format(count));
}

/** Where an item's subject lives on the site. */
export function subjectPath(item: ActivityItemData): string {
  const id = item.subject.id;
  switch (item.subject.kind) {
    case "problem":
      return `/problems/${id}`;
    case "proposal":
      return `/problems/proposed/${id}`;
    case "sponsor":
      return "/sponsor";
    default:
      return "/";
  }
}

/** The sentence for one item, or null for a kind this site does not know (a newer server): the strip skips it. */
export function describe(item: ActivityItemData, copy: ActivityCopy, locale: Locale): Described | null {
  const path = subjectPath(item);
  switch (item.kind) {
    case "proposed":
      return { template: item.countAtLeast ? counted(copy.proposedAtLeast, item.count, locale) : plural(locale, copy.proposed, item.count), subjectPath: path };
    case "formalized":
      if (item.byPipeline) {
        return { template: item.countAtLeast ? counted(copy.formalizedByPipelineAtLeast, item.count, locale) : plural(locale, copy.formalizedByPipeline, item.count), subjectPath: path };
      }
      return { template: item.countAtLeast ? counted(copy.formalizedAtLeast, item.count, locale) : plural(locale, copy.formalized, item.count), subjectPath: path };
    case "proved":
      return { template: item.countAtLeast ? counted(copy.provedAtLeast, item.count, locale) : plural(locale, copy.proved, item.count), subjectPath: path };
    case "funded":
      return { template: copy.funded, subjectPath: path };
    case "sponsored":
      return { template: copy.sponsored, subjectPath: path };
    default:
      return null;
  }
}

/** The money for a funded item, in the reader's locale ("$25"). */
export function amountText(item: ActivityItemData, locale: Locale): string | null {
  return item.amountCents == null ? null : formatCents(item.amountCents, locale);
}
