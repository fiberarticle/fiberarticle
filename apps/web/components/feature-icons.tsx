import * as React from "react";

/* The icons of the four features and of New Task: solid shapes with gaps
   between their parts, each in one gradient from light to deep. */

type IconProps = { className?: string; style?: React.CSSProperties };

function Solid({
  from,
  to,
  body,
  cut,
  top,
  className,
}: {
  from: string;
  to: string;
  body: React.ReactNode;
  /** Drawn in black: what is taken out of the body. */
  cut?: React.ReactNode;
  /** Parts that lie in the gaps, whole. */
  top?: React.ReactNode;
  className?: string;
}) {
  // Its own name each time: a gradient inside a hidden copy (the closed menu
  // on phones) would leave the visible one without colour.
  const id = React.useId();
  return (
    <svg viewBox="0 0 512 512" className={className} aria-hidden="true">
      <defs>
        <linearGradient id={id} gradientUnits="userSpaceOnUse" x1="80" y1="40" x2="450" y2="500">
          <stop offset="0" stopColor={from} />
          <stop offset="1" stopColor={to} />
        </linearGradient>
        {cut && (
          <mask id={`${id}-cut`} maskUnits="userSpaceOnUse" x="0" y="0" width="512" height="512">
            <rect width="512" height="512" fill="#fff" />
            {cut}
          </mask>
        )}
      </defs>
      <g fill={`url(#${id})`} mask={cut ? `url(#${id}-cut)` : undefined}>{body}</g>
      {top && <g fill={`url(#${id})`}>{top}</g>}
    </svg>
  );
}

const line = { fill: "none", stroke: "#000", strokeLinecap: "round", strokeLinejoin: "round" } as const;

/** A magnifying glass that finds words. */
export function ResearcherIcon({ className }: IconProps) {
  return (
    <Solid
      className={className}
      from="#ffcf5c"
      to="#f28a00"
      body={<circle cx="206" cy="206" r="198" />}
      cut={<path d="M122 164H290M122 248H232" {...line} strokeWidth="42" />}
      top={<path d="M344 397C338 391 338 382 344 376L376 344C382 338 391 338 397 344L496 443A37.5 37.5 0 0 1 443 496Z" />}
    />
  );
}

/** A clipboard with a tick. */
export function ReviewerIcon({ className }: IconProps) {
  return (
    <Solid
      className={className}
      from="#7fdc8c"
      to="#2a9a45"
      body={<path d="M118 60H394A72 72 0 0 1 466 132V440A72 72 0 0 1 394 512H118A72 72 0 0 1 46 440V132A72 72 0 0 1 118 60Z" />}
      cut={
        <>
          <rect x="132" y="-34" width="248" height="170" rx="66" />
          <path d="M160 318L232 390L356 250" {...line} strokeWidth="52" />
        </>
      }
      top={<rect x="164" y="0" width="184" height="104" rx="44" />}
    />
  );
}

/** A pen and the line it draws. */
export function WriterIcon({ className }: IconProps) {
  return (
    <Solid
      className={className}
      from="#ffa6ca"
      to="#e63e7e"
      body={<path d="M332 62L450 180L188 442C180 450 170 456 159 459L48 489A21 21 0 0 1 23 464L53 353C56 342 62 332 70 324Z" />}
      cut={<path d="M280 114L398 232" fill="none" stroke="#000" strokeWidth="34" />}
      top={<rect x="280" y="446" width="214" height="54" rx="27" />}
    />
  );
}

/** A new card on top of the last one. For the brown button. */
export function NewTaskIcon({ className }: IconProps) {
  return (
    <Solid
      className={className}
      from="#ffffff"
      to="#f1d8b8"
      body={<path d="M196 0H412A100 100 0 0 1 512 100V316A100 100 0 0 1 412 416H196A100 100 0 0 1 96 316V100A100 100 0 0 1 196 0Z" />}
      cut={<path d="M96 62H354A96 96 0 0 1 450 158V416A96 96 0 0 1 354 512H96A96 96 0 0 1 -20 416V158A96 96 0 0 1 96 62Z" />}
      top={
        <path
          fillRule="evenodd"
          d="M100 100H316A100 100 0 0 1 412 200V412A100 100 0 0 1 312 512H100A100 100 0 0 1 0 412V200A100 100 0 0 1 100 100ZM206 190A26 26 0 0 0 180 216V280H116A26 26 0 0 0 116 332H180V396A26 26 0 0 0 232 396V332H296A26 26 0 0 0 296 280H232V216A26 26 0 0 0 206 190Z"
        />
      }
    />
  );
}
