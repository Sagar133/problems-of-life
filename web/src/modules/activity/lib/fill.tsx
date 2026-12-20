import type { ReactNode } from "react";

/**
 * Fills {name} placeholders in a sentence with values (text or links). Keeps the text around them as it is;
 * a placeholder with no value is left as written.
 */
export function fill(template: string, values: Record<string, ReactNode>): ReactNode[] {
  return template.split(/(\{\w+\})/).map((part, i) => {
    const match = /^\{(\w+)\}$/.exec(part);
    if (match && match[1] in values) return <span key={i}>{values[match[1]]}</span>;
    return <span key={i}>{part}</span>;
  });
}
