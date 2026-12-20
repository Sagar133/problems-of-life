import { Skeleton } from "@/shared/design-system";

/**
 * The first paint while the page's code and the root layout load (react-router's HydrateFallback).
 * It replaces the whole frame, so it keeps the header's place (one row, plus the nav row below md, as in
 * SiteHeader) and puts the heading where the page puts its own (the header's column, then pt-12). The
 * page then arrives without a jump. It has no words: the shape is enough, and the real page sets the language.
 */
export default function RouteLoading() {
  // The live strip (ActivityTicker) is on every page but these two, so keep its row and border for the rest.
  const strip = typeof window === "undefined" || !["/login", "/welcome"].includes(window.location.pathname);
  return (
    <div aria-busy="true" className="w-full">
      <div className="border-b border-line">
        <div className="h-14" />
        <div className="h-10 md:hidden" />
      </div>
      {strip ? <div className="border-b border-line"><div className="h-9" /></div> : null}
      <div className="mx-auto w-full max-w-site px-5 pt-12 sm:px-8">
        <Skeleton className="h-10 w-2/3 max-w-xl" />
        <Skeleton className="mt-6 h-4 w-full max-w-3xl" />
        <Skeleton className="mt-3 h-4 w-5/6 max-w-2xl" />
      </div>
    </div>
  );
}
