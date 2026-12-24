import * as React from "react";
import { cn } from "@/lib/utils";

/*
 * The app's one loading sign: "Matrix dot loader" from Transitions.dev (MIT).
 * Sixteen dots share one colour pulse (.t-matrix in globals.css); a pattern is
 * only a table of delays into that pulse.
 *
 *   scan     something is being read or fetched
 *   twinkle  something is being written or worked out
 *   orbit    a button is busy, or something opens
 *   pulse    something is being saved or confirmed
 */
export type MatrixVariant = "scan" | "twinkle" | "orbit" | "pulse";

// Must match --matrix-cycle in globals.css.
const CYCLE = 1200;
const CORNERS = [0, 3, 12, 15];
// Clockwise round the edge without the corners, then the four in the middle.
const RING = [1, 2, 7, 11, 14, 13, 8, 4];
const INNER = [5, 6, 9, 10];
const TWINKLE = [7, 2, 11, 5, 14, 9, 0, 12, 3, 15, 6, 10, 13, 1, 8, 4];

function delay(variant: MatrixVariant, dot: number): number | null {
  if (variant === "scan") return Math.round((dot % 4) * (CYCLE / 10));
  if (variant === "twinkle") return Math.round(TWINKLE[dot] * (CYCLE / 16));
  if (variant === "pulse") return INNER.includes(dot) ? 0 : Math.round(CYCLE * 0.16);
  const place = RING.indexOf(dot);
  // The middle holds steady while the light goes round it.
  return place === -1 ? null : Math.round(place * (CYCLE / 8));
}

const SIZES = { sm: "t-matrix-sm", default: "", lg: "t-matrix-lg" } as const;

export function MatrixLoader({
  variant = "scan",
  size = "default",
  label,
  className,
}: {
  variant?: MatrixVariant;
  size?: keyof typeof SIZES;
  /** Read out by screen readers. Leave out when words stand beside it. */
  label?: string;
  className?: string;
}) {
  const rounded = variant === "orbit" || variant === "pulse";
  return (
    <span
      className={cn("t-matrix", SIZES[size], className)}
      {...(label ? { role: "status", "aria-label": label } : { "aria-hidden": true })}
    >
      {Array.from({ length: 16 }, (_, dot) => {
        if (rounded && CORNERS.includes(dot)) return <i key={dot} className="is-gap" />;
        const wait = delay(variant, dot);
        return (
          <i
            key={dot}
            style={
              wait === null
                ? { animation: "none" }
                : ({ "--d": wait } as React.CSSProperties)
            }
          />
        );
      })}
    </span>
  );
}

/** A part of the page that is still on its way, with the loader in its middle.
 * Give it about the height of what comes, so nothing jumps. */
export function Loading({
  label,
  className,
}: {
  label: string;
  className?: string;
}) {
  return (
    <div
      role="status"
      className={cn(
        "t-loading flex w-full items-center justify-center gap-2.5 px-4 text-center text-sm text-muted-foreground",
        className
      )}
    >
      <MatrixLoader />
      <span>{label}</span>
    </div>
  );
}
