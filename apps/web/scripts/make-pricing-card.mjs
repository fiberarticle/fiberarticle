/**
 * Draws public/email/pricing-card.png, the picture the research pricing card
 * email (lib/emails/pricing-card.ts) is made of.
 *
 * The card goes out as a picture rather than as mail markup because it has to
 * look the same on every screen. Mail markup reflows on a phone, so the
 * columns and line breaks of the card cannot survive there; a picture simply
 * scales down. The one line under the card (APC and the contact address) is
 * left out here and written as real text in the mail, so the address stays
 * clickable.
 *
 * To change a price or a line: edit it below, run this from apps/web, and
 * commit the new PNG. Needs Playwright with its Chromium, which is not a
 * dependency of the app:
 *
 *   NODE_PATH=$(npm root -g) node scripts/make-pricing-card.mjs
 */
import { createRequire } from "module";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const { chromium } = createRequire(import.meta.url)("playwright");

const here = path.dirname(fileURLToPath(import.meta.url));
const pub = path.join(here, "..", "public");
const OUT = path.join(pub, "email", "pricing-card.png");
/** 2x the card's 760px layout, for sharp text on phones and retina screens. */
const SCALE = 2;

const logo = fs
  .readFileSync(path.join(pub, "Fiberarticle_Logo_Without_Background.svg"), "utf8")
  .replace(/width="512" height="512"/, 'width="100%" height="100%"');

const icon = (g1, g2, inner) =>
  `<div style="width:78px;height:78px;border-radius:20px;flex:none;background:linear-gradient(160deg,${g1},${g2});box-shadow:inset 0 2px 0 rgba(255,255,255,.55),inset 0 -3px 6px rgba(0,0,0,.08),0 4px 10px rgba(0,0,0,.08);display:flex;align-items:center;justify-content:center">${inner}</div>`;
const doc = (c) =>
  `<svg width="40" height="46" viewBox="0 0 40 46"><path d="M5 3h20l10 10v30H5z" fill="rgba(255,255,255,.9)"/><path d="M25 3v10h10" fill="rgba(255,255,255,.55)"/><rect x="11" y="20" width="18" height="4" rx="2" fill="${c}"/><rect x="11" y="28" width="18" height="4" rx="2" fill="${c}" opacity=".7"/><rect x="11" y="36" width="12" height="4" rx="2" fill="${c}" opacity=".5"/></svg>`;
const lens = `<svg width="44" height="44" viewBox="0 0 44 44"><circle cx="19" cy="19" r="12" fill="rgba(255,255,255,.35)" stroke="#fff" stroke-width="5"/><path d="M28 28l10 10" stroke="#fff" stroke-width="6" stroke-linecap="round"/></svg>`;

const row = (ic, title, sub, price, extra = "", last = false) => `
  <div style="display:flex;align-items:center;gap:30px;padding:28px 32px;${last ? "" : "border-bottom:1.5px solid #e6e6e8;"}">
    ${ic}
    <div style="flex:1;min-width:0">
      <div style="font-size:23px;font-weight:600;color:#1c1c1e;letter-spacing:-.01em">${title}</div>
      <div style="margin-top:6px;font-size:19px;color:#6e6e73;line-height:1.35;text-wrap:balance">${sub}</div>
      ${extra}
    </div>
    <div style="font-size:25px;font-weight:700;color:#1c1c1e;letter-spacing:-.02em;white-space:nowrap">${price}</div>
  </div>`;
const ppt = `<div style="margin-top:10px;display:inline-block;padding:4px 12px;border-radius:999px;background:#f0f0f2;font-size:16px;font-weight:500;color:#6e6e73">+ ₹2,000 PPT for presentation</div>`;
const chip = (bg1, bg2, fg, badge, label) =>
  `<div style="flex:none;display:flex;align-items:center;gap:10px;height:54px;padding:0 20px 0 7px;border-radius:999px;background:linear-gradient(180deg,${bg1},${bg2});box-shadow:inset 0 1.5px 0 rgba(255,255,255,.6),0 3px 8px rgba(0,0,0,.08);font-size:19px;font-weight:500;color:${fg}"><span style="width:38px;height:38px;border-radius:50%;background:rgba(255,255,255,.75);display:flex;align-items:center;justify-content:center;font-size:18px;font-weight:600">${badge}</span>${label}</div>`;

const OBJECTIVE =
  "Dataset, implementation, figures and tables, manuscript preparation, finding journal and reviewer corrections.";

const CARD = `<div id="card" style="width:760px;background:#f2f2f3;padding:30px 30px 12px">
  <div style="display:flex;align-items:center;gap:8px;padding:8px 8px 28px 22px">
    <div style="width:58px;height:58px;flex:none">${logo}</div>
    <div style="display:flex;align-items:center;gap:18px;white-space:nowrap">
      <span style="font-size:30px;font-weight:600;letter-spacing:-.02em;background:linear-gradient(90deg,#b3782d 0%,#c2842b 62%,#fca91e 100%);-webkit-background-clip:text;background-clip:text;color:transparent">Fiberarticle</span>
      <span style="width:2px;height:30px;background:#c7c7cc;border-radius:2px"></span>
      <span style="font-size:24px;font-weight:500;color:#6e6e73">Research Work Pricing</span>
    </div>
  </div>
  <div style="background:#f7f7f8;border:1.5px solid #e6e6e8;border-radius:30px">
    <div style="display:flex;justify-content:space-between;padding:24px 32px 18px;font-size:19px;border-bottom:1.5px solid #e6e6e8"><span style="color:#b3782d;font-weight:600">Deliverables</span><span style="color:#b3782d;font-weight:600">Amount</span></div>
    ${row(icon("#ffb37a", "#f07b3f", lens), "Problem Identification", "Literature review, objectives and PPT included.", "₹10,000")}
    ${row(icon("#e2b6ff", "#a65cf2", doc("#a65cf2")), "Research, First Objective", OBJECTIVE, "₹20,000", ppt)}
    ${row(icon("#9fd0ff", "#2f7ff0", doc("#2f7ff0")), "Research, Second Objective", OBJECTIVE, "₹20,000", ppt)}
    ${row(icon("#9ff0a6", "#2fb64a", doc("#2fb64a")), "Research, Third Objective", OBJECTIVE, "₹20,000", ppt, true)}
  </div>
  <div style="margin-top:28px;display:flex;flex-wrap:wrap;gap:14px">
    ${chip("#ffc7df", "#f59cc4", "#4a0f2b", "₹", "50% advance before work")}
    ${chip("#ffe0a3", "#f5c56b", "#4a3200", "✓", "50% after acceptance in journal")}
  </div>
</div>`;

const html = `<!doctype html><html><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Google+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>*{margin:0;padding:0;box-sizing:border-box}body{background:#f2f2f3;font-family:'Google Sans',sans-serif;-webkit-font-smoothing:antialiased}</style>
</head><body>${CARD}</body></html>`;

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 900, height: 1000 }, deviceScaleFactor: SCALE });
await page.setContent(html, { waitUntil: "networkidle" });
await page.evaluate(() => document.fonts.ready);
await page.locator("#card").screenshot({ path: OUT });
await browser.close();
console.log(`Wrote ${path.relative(process.cwd(), OUT)}`);
