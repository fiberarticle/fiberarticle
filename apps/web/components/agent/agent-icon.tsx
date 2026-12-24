import * as React from "react";

/** The Agent's own icon: a person, in blue. */
export function AgentIcon({ className }: { className?: string }) {
  // Its own name each time: a gradient inside a hidden copy (the closed menu
  // on phones) would leave the visible one without colour.
  const id = React.useId();
  return (
    <svg viewBox="0 0 512 512" className={className} aria-hidden="true">
      <defs>
        <linearGradient id={id} gradientUnits="userSpaceOnUse" x1="90" y1="50" x2="456" y2="516">
          <stop offset="0" stopColor="#64b5f6" />
          <stop offset="1" stopColor="#1976d2" />
        </linearGradient>
      </defs>
      <g fill={`url(#${id})`}>
        <circle cx="256" cy="124" r="124" />
        <path d="M167 266C142 253 121 260 106 273C62 315 36 372 36 435V462C36 490 58 512 86 512H426C454 512 476 490 476 462V435C476 372 450 315 406 273C391 260 370 253 345 266C318 283 288 292 256 292C224 292 194 283 167 266Z" />
      </g>
    </svg>
  );
}
