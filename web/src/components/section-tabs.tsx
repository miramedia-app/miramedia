"use client";

import * as React from "react";

import { TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

// Scrolls only the strip, never the page, so the active tab is in view on a
// deep link and after every change. The vertical lg list never scrolls.
function revealActiveTab(list: HTMLDivElement | null) {
  if (!list) return;
  const reveal = () => {
    const tab = list.querySelector<HTMLElement>("[data-slot=tabs-trigger][data-active]");
    if (!tab || list.scrollWidth <= list.clientWidth) return;
    const style = getComputedStyle(list);
    const box = list.getBoundingClientRect();
    const tabBox = tab.getBoundingClientRect();
    const left = box.left + Number.parseFloat(style.paddingLeft);
    const right = box.right - Number.parseFloat(style.paddingRight);
    if (tabBox.left < left) list.scrollLeft -= left - tabBox.left;
    else if (tabBox.right > right) list.scrollLeft += tabBox.right - right;
  };
  reveal();
  const observer = new MutationObserver(reveal);
  observer.observe(list, { subtree: true, attributeFilter: ["data-active"] });
  return () => observer.disconnect();
}

// Vertical side list on large screens, horizontal scroll strip below `lg`.
// The list sizes to its tabs (`h-auto` with the base `h-8`'s variant, so
// tailwind-merge replaces it), which keeps the lg sticky range right.
export function SectionTabsList({ className, ...props }: React.ComponentProps<typeof TabsList>) {
  return (
    <TabsList
      ref={revealActiveTab}
      className={cn(
        "flex w-full min-w-0 flex-col items-stretch justify-start self-start bg-transparent p-0 group-data-horizontal/tabs:h-auto max-lg:static max-lg:snap-x max-lg:[scrollbar-width:none] max-lg:flex-row max-lg:items-center max-lg:gap-1 max-lg:overflow-x-auto max-lg:overscroll-x-contain max-lg:rounded-none max-lg:px-1 max-lg:py-2 lg:sticky lg:top-4 max-lg:[&::-webkit-scrollbar]:hidden",
        className,
      )}
      {...props}
    />
  );
}

// 32px rows on a fine-pointer desktop, like the app sidebar; 44px on touch
// and below `lg`.
export function SectionTabsTrigger({
  className,
  ...props
}: React.ComponentProps<typeof TabsTrigger>) {
  return (
    <TabsTrigger
      className={cn(
        "flex-none justify-start px-3 text-left data-[active]:border-border data-[active]:bg-muted group-data-[variant=default]/tabs-list:data-[active]:shadow-none max-lg:min-h-11 max-lg:snap-start lg:h-8 coarse:min-h-11",
        className,
      )}
      {...props}
    />
  );
}
