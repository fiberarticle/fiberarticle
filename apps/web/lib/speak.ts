"use client";

import * as React from "react";

/* Reads an answer aloud with the voices of the user's own device. Nothing is
   sent anywhere, and it costs nothing. */

/** The words of an answer without its Markdown, as a person would read them. */
export function spoken(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?(```|$)/g, "\n")
    .replace(/\$\$[\s\S]*?\$\$/g, " ")
    .replace(/<[^>\n]+>/g, "")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\((?:[^()]|\([^)]*\))*\)/g, "$1")
    // Source numbers would be read as numbers of the text.
    .replace(/(?:[ \t,]*\[\d{1,3}(?:\s*[,-]\s*\d{1,3})*\])+/g, "")
    .replace(/https?:\/\/\S+/g, "")
    // A table is read row by row, without the line under its head.
    .replace(/^[ \t]*\|?[ \t:|-]*-{3,}[ \t:|-]*\|?[ \t]*$/gm, "")
    .replace(/^[ \t]*\|(.*)\|[ \t]*$/gm, (_, row: string) => `${row.split("|").map((c) => c.trim()).filter(Boolean).join(", ")}.`)
    .replace(/^[ \t]*(?:#{1,6}|>|[-*+]|\d+[.)])[ \t]+/gm, "")
    .replace(/^[ \t]*[-*_]{3,}[ \t]*$/gm, "")
    .replace(/[*_`~]+/g, "")
    // Every line ends with a pause.
    .replace(/([^\s.!?:;,।。？！])[ \t]*\n/g, "$1.\n")
    .replace(/[ \t]+/g, " ")
    .replace(/\n\s*\n+/g, "\n")
    .trim();
}

const SCRIPTS: [RegExp, string][] = [
  [/[\u3040-\u30ff]/g, "ja"], [/[\uac00-\ud7af]/g, "ko"], [/[\u4e00-\u9fff]/g, "zh"],
  [/[\u0900-\u097f]/g, "hi"], [/[\u0980-\u09ff]/g, "bn"], [/[\u0a00-\u0a7f]/g, "pa"], [/[\u0a80-\u0aff]/g, "gu"],
  [/[\u0b80-\u0bff]/g, "ta"], [/[\u0c00-\u0c7f]/g, "te"], [/[\u0c80-\u0cff]/g, "kn"], [/[\u0d00-\u0d7f]/g, "ml"],
  [/[\u0600-\u06ff]/g, "ar"], [/[\u0400-\u04ff]/g, "ru"], [/[\u0370-\u03ff]/g, "el"], [/[\u0590-\u05ff]/g, "he"], [/[\u0e00-\u0e7f]/g, "th"],
];
const COMMON: Record<string, RegExp> = {
  en: /\b(the|and|of|is|that|with|for|are|this)\b/gi,
  es: /\b(el|los|las|una|que|para|con|por|del)\b/gi,
  fr: /\b(le|les|des|une|est|dans|pour|avec|que)\b/gi,
  de: /\b(der|die|das|und|ist|nicht|mit|ein|eine)\b/gi,
  pt: /\b(uma|que|para|com|dos|das|não|são|os)\b/gi,
  it: /\b(il|gli|che|una|per|con|sono|della|di)\b/gi,
};

export function languageOf(text: string): string {
  const letters = text.replace(/[^\p{L}]/gu, "").length || 1;
  for (const [script, language] of SCRIPTS)
    if ((text.match(script)?.length ?? 0) / letters > 0.2) return language;
  let best = "en";
  let most = 0;
  for (const [language, words] of Object.entries(COMMON)) {
    const n = text.match(words)?.length ?? 0;
    if (n > most) [best, most] = [language, n];
  }
  return best;
}

/** Short pieces: some browsers stop by themselves after about 15 seconds. */
export function pieces(text: string): string[] {
  const out: string[] = [];
  // A point inside of 83.3 or v2.1 ends nothing.
  for (const sentence of text.match(/(?:[^.!?।。？！\n]|[.!?](?=[^\s.!?]))+[.!?।。？！]*\s*/g) ?? [text]) {
    let rest = sentence.trim();
    while (rest.length > 220) {
      const cut = Math.max(rest.lastIndexOf(", ", 220), rest.lastIndexOf(" ", 220));
      const at = cut > 60 ? cut : 220;
      out.push(rest.slice(0, at + 1).trim());
      rest = rest.slice(at + 1).trim();
    }
    if (/[\p{L}\p{N}]/u.test(rest)) out.push(rest);
  }
  return out;
}

function voiceFor(language: string): SpeechSynthesisVoice | null {
  const all = window.speechSynthesis.getVoices().filter((v) => v.lang.toLowerCase().replace("_", "-").startsWith(language));
  const mine = navigator.language.toLowerCase();
  const rank = (v: SpeechSynthesisVoice) =>
    // The newer voices sound far more like a person.
    (/natural|neural|premium|enhanced|siri/i.test(v.name) ? 8 : 0) +
    (/google/i.test(v.name) ? 4 : 0) +
    (v.lang.toLowerCase().replace("_", "-") === mine ? 2 : 0) +
    (v.default ? 1 : 0);
  return all.sort((a, b) => rank(b) - rank(a))[0] ?? null;
}

// Only one answer is read at a time, in the whole page.
let reading: string | null = null;
let round = 0;
const watchers = new Set<() => void>();
function set(key: string | null) {
  reading = key;
  watchers.forEach((tell) => tell());
}

/** For an answer that leaves the screen. Another one is read on. */
export function stopReadingOf(key: string) {
  if (reading === key) stopReading();
}

export function stopReading() {
  round += 1;
  if (typeof window !== "undefined") window.speechSynthesis?.cancel();
  if (reading !== null) set(null);
}

export function readAloud(key: string, markdown: string, onProblem: (text: string) => void) {
  stopReading();
  const text = spoken(markdown);
  const parts = pieces(text);
  if (!parts.length) return onProblem("There are no words to read in this answer.");
  const language = languageOf(text);
  const mine = round;
  let heard = false;
  set(key);
  const next = (i: number) => {
    if (mine !== round) return;
    if (i >= parts.length) {
      if (!heard) onProblem("Your device has no voice for this language. You can add one in its settings, under text to speech.");
      return set(null);
    }
    const said = new SpeechSynthesisUtterance(parts[i]);
    // Asked for with every piece: many browsers load their voices late.
    const voice = voiceFor(language);
    if (voice) said.voice = voice;
    said.lang = voice?.lang ?? language;
    said.onstart = () => (heard = true);
    said.onend = () => next(i + 1);
    said.onerror = (e) => {
      if (mine !== round) return;
      if (e.error === "interrupted" || e.error === "canceled") return set(null);
      next(i + 1);
    };
    // Kept, or some browsers forget it before it has ended.
    current = said;
    window.speechSynthesis.speak(said);
  };
  next(0);
}
let current: SpeechSynthesisUtterance | null = null;
export const nowSaying = () => current?.text ?? null;

const watch = (tell: () => void) => {
  watchers.add(tell);
  return () => void watchers.delete(tell);
};

/** Whether this answer is being read, and whether the device can read at all. */
export function useReading(key: string): { on: boolean; able: boolean } {
  const on = React.useSyncExternalStore(watch, () => reading === key, () => false);
  const [able, setAble] = React.useState(false);
  React.useEffect(() => setAble("speechSynthesis" in window && "SpeechSynthesisUtterance" in window), []);
  return { on, able };
}
