import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import en from "@/shared/i18n/dictionaries/en.json";
import { type ActivityItemData, describe as sentence } from "./describe";
import { fill } from "./fill";

const copy = en.activity;
const base: ActivityItemData = {
  id: "proved:1", kind: "proved", at: "2026-12-18T10:00:00.000Z", actor: { handle: "ravi", avatarUrl: null },
  subject: { kind: "problem", id: "kepler", title: "Kepler's third law" }, count: 1, countAtLeast: false,
  firstProof: false, byPipeline: false, amountCents: null,
} as ActivityItemData;

describe("describe", () => {
  it("a single proof reads as one sentence with its problem path", () => {
    expect(sentence(base, copy, "en")).toEqual({ template: "{actor} proved {subject}", subjectPath: "/problems/kepler" });
  });

  it("a burst says how many, and a burst past the read says so with a plus", () => {
    expect(sentence({ ...base, kind: "proposed", count: 7, subject: { kind: "proposal", id: "c-1", title: "X" } } as ActivityItemData, copy, "en")?.template)
      .toBe("{actor} proposed 7 problems, latest {subject}");
    expect(sentence({ ...base, kind: "proposed", count: 200, countAtLeast: true, subject: { kind: "proposal", id: "c-1", title: "X" } } as ActivityItemData, copy, "en")?.template)
      .toBe("{actor} proposed 200+ problems, latest {subject}");
  });

  it("a formalization by the pipeline has no person in its sentence", () => {
    const out = sentence({ ...base, kind: "formalized", byPipeline: true, count: 3 } as ActivityItemData, copy, "en");
    expect(out?.template).toBe("The pipeline stated 3 problems in totum, latest {subject}");
    expect(out?.template).not.toContain("{actor}");
  });

  it("a sponsor links to the sponsor page", () => {
    expect(sentence({ ...base, kind: "sponsored", subject: { kind: "sponsor", id: "", title: "Acme" }, actor: null } as ActivityItemData, copy, "en"))
      .toEqual({ template: copy.sponsored, subjectPath: "/sponsor" });
  });

  it("an unknown kind is skipped", () => {
    expect(sentence({ ...base, kind: "something-new" } as ActivityItemData, copy, "en")).toBeNull();
  });
});

describe("fill", () => {
  it("puts values in place and keeps the text around them", () => {
    expect(textOf(fill("{actor} proved {subject}.", { actor: "A", subject: "B" }))).toBe("A proved B.");
  });

  it("leaves a placeholder with no value as written", () => {
    expect(textOf(fill("{actor} x {amount}", { actor: "A" }))).toBe("A x {amount}");
  });
});

// The text of some React nodes, as the reader sees it (tags dropped).
function textOf(nodes: unknown): string {
  return renderToStaticMarkup(createElement("div", null, nodes as never)).replace(/<[^>]+>/g, "");
}
