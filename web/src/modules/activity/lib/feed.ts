import type { UseQueryOptions } from "@/shared/graphql";

// The strip and the home page's list ask the same question with the same variables, so one cached answer
// feeds both. The ticker owns polling.
export const feedVariables = { limit: 20 } as const;
export const feedOptions: UseQueryOptions = { ttl: "max-age" };
