"use client";

import * as React from "react";
import { cn } from "@/lib/utils";

const SWEEP = 270;
const SIZE = 172;
const MIDDLE = SIZE / 2;
const KNOB = 45;
const RING = KNOB + 9;
const TICKS = 40;

/** A turned metal knob with a few fixed stops. Turned by dragging, by a tap on
 * a stop or its name, by the wheel, or with the arrow keys. */
export function Knob({
  stops,
  value,
  label,
  dim = false,
  onChange,
}: {
  stops: string[];
  value: number;
  label: string;
  /** Not in charge right now. */
  dim?: boolean;
  onChange: (value: number) => void;
}) {
  const face = React.useRef<HTMLDivElement>(null);
  const [turning, setTurning] = React.useState(false);
  const last = stops.length - 1;
  const angleOf = (i: number) => -SWEEP / 2 + (SWEEP * i) / last;
  const at = (degrees: number, radius: number) => {
    const a = (degrees * Math.PI) / 180;
    return [MIDDLE + Math.sin(a) * radius, MIDDLE - Math.cos(a) * radius] as const;
  };

  function set(next: number) {
    const to = Math.min(last, Math.max(0, next));
    if (to === value && !dim) return;
    // The click of a stop, where the phone can do it.
    navigator.vibrate?.(8);
    onChange(to);
  }

  function follow(e: React.PointerEvent) {
    const box = face.current!.getBoundingClientRect();
    const x = e.clientX - (box.left + box.width / 2);
    const y = e.clientY - (box.top + box.height / 2);
    if (Math.hypot(x, y) < 10) return;
    const angle = (Math.atan2(x, -y) * 180) / Math.PI;
    // The gap at the bottom belongs to the nearer end.
    const inside = Math.min(SWEEP / 2, Math.max(-SWEEP / 2, angle));
    const to = Math.round(((inside + SWEEP / 2) / SWEEP) * last);
    // From one end the knob does not jump across the gap to the other.
    if (last > 1 && Math.abs(to - value) === last && turning) return;
    set(to);
  }

  const now = angleOf(value);
  return (
    <div className={cn("relative mx-auto transition-opacity duration-200", dim && "opacity-45")} style={{ width: SIZE, height: SIZE }}>
      <svg viewBox={`0 0 ${SIZE} ${SIZE}`} className="absolute inset-0 overflow-visible" aria-hidden="true">
        {Array.from({ length: TICKS + 1 }, (_, i) => {
          const angle = -SWEEP / 2 + (SWEEP * i) / TICKS;
          const lit = angle <= now + 0.1;
          const [x1, y1] = at(angle, RING);
          const [x2, y2] = at(angle, RING + 6);
          return (
            <line
              key={i} x1={x1} y1={y1} x2={x2} y2={y2} strokeWidth="1.3" strokeLinecap="round"
              className={cn("transition-[stroke] duration-200", lit ? "stroke-[#e07a2f]" : "stroke-muted-foreground/45")}
            />
          );
        })}
        {stops.map((name, i) => {
          const [x1, y1] = at(angleOf(i), RING - 1);
          const [x2, y2] = at(angleOf(i), RING + 10);
          return (
            <line
              key={name} x1={x1} y1={y1} x2={x2} y2={y2} strokeWidth="2.4" strokeLinecap="round"
              className={cn("transition-[stroke] duration-200", i <= value ? "stroke-[#e07a2f]" : "stroke-muted-foreground/70")}
            />
          );
        })}
      </svg>

      {stops.map((name, i) => {
        const angle = angleOf(i);
        const [x, y] = at(angle, RING + 16);
        const side = Math.sin((angle * Math.PI) / 180);
        return (
          <button
            key={name}
            type="button"
            tabIndex={-1}
            aria-hidden="true"
            onClick={() => set(i)}
            style={{
              left: x,
              top: y,
              transform: `translate(${Math.abs(side) < 0.2 ? "-50%" : side < 0 ? "-100%" : "0"}, ${Math.abs(side) < 0.2 ? "-100%" : "-50%"})`,
            }}
            className={cn(
              "absolute cursor-pointer whitespace-nowrap px-1 py-1.5 text-[11.5px] leading-none transition-colors",
              i === value ? "font-semibold text-foreground" : "text-muted-foreground hover:text-foreground"
            )}
          >
            {name}
          </button>
        );
      })}

      <div
        ref={face}
        role="slider"
        tabIndex={0}
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={last}
        aria-valuenow={value}
        aria-valuetext={stops[value]}
        onPointerDown={(e) => {
          e.preventDefault();
          e.currentTarget.focus();
          e.currentTarget.setPointerCapture(e.pointerId);
          setTurning(true);
        }}
        onPointerMove={(e) => turning && follow(e)}
        onPointerUp={() => setTurning(false)}
        onPointerCancel={() => setTurning(false)}
        onKeyDown={(e) => {
          const step = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, Home: -last, End: last }[e.key];
          if (!step) return;
          e.preventDefault();
          set(value + step);
        }}
        className="ag-metal absolute touch-none cursor-grab rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-popover active:cursor-grabbing"
        style={{ inset: MIDDLE - KNOB }}
      >
        {/* Light stays where it is; only the edge and the mark turn. */}
        <span className="ag-turn absolute inset-0" style={{ transform: `rotate(${now}deg)` }}>
          <svg viewBox="0 0 90 90" className="absolute inset-0" aria-hidden="true">
            <circle cx="45" cy="45" r="42.6" fill="none" stroke="#000" strokeOpacity="0.3" strokeWidth="4" strokeDasharray="1 2.717" />
          </svg>
        </span>
        <span className="ag-metal-face absolute inset-[5px] rounded-full" />
        <span className="ag-turn absolute inset-0" style={{ transform: `rotate(${now}deg)` }}>
          <span className="absolute left-1/2 top-[11px] h-[17px] w-1 -translate-x-1/2 rounded-full bg-[#e0651c]" />
        </span>
      </div>
    </div>
  );
}
