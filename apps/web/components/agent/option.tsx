import * as React from "react";
import Link from "next/link";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import { cn } from "@/lib/utils";

/* The button inside a chat. The app's thick classic button is for what a page
   is about; next to words it would be louder than the words. */

const LOOKS = {
  /** Only a word or an icon, until the pointer is on it. */
  plain: "text-muted-foreground hover:bg-accent hover:text-foreground aria-pressed:bg-accent aria-pressed:text-foreground",
  /** One of the things that can be done here. */
  line: "border border-border text-foreground hover:bg-accent",
  /** The one thing most people will do next. */
  main: "bg-primary text-primary-foreground hover:bg-primary-hover",
} as const;

type Props = {
  look?: keyof typeof LOOKS;
  /** Square, for an icon alone. */
  icon?: boolean;
  busy?: boolean;
  /** Makes it a link. */
  href?: string;
} & React.ComponentProps<"button">;

export function Option({ look = "plain", icon, busy, href, className, children, disabled, ...rest }: Props) {
  const classes = cn(
    "inline-flex h-8 shrink-0 cursor-pointer select-none items-center justify-center gap-1.5 whitespace-nowrap rounded-lg text-sm font-medium outline-none transition-colors",
    "focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default [&_svg]:size-4 [&_svg]:shrink-0",
    icon ? "w-8" : look === "plain" ? "px-2.5" : "px-3",
    LOOKS[look],
    disabled && !busy && "opacity-50",
    className
  );
  if (href) return <Link href={href} className={classes}>{children}</Link>;
  return (
    <button type="button" disabled={disabled || busy} aria-busy={busy || undefined} {...rest} className={classes}>
      {busy ? (
        // The words keep their place, so that nothing beside it moves.
        <span className="grid place-items-center">
          <span className="invisible col-start-1 row-start-1 inline-flex items-center gap-1.5">{children}</span>
          <MatrixLoader className="col-start-1 row-start-1" />
        </span>
      ) : (
        children
      )}
    </button>
  );
}
