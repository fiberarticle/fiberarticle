import type { RenderedEmail } from "./shell";

/**
 * The research work pricing card, sent by hand from Admin -> Send emails.
 *
 * The same prices as the quotation in pricing.ts, as the light card with one
 * row per deliverable, the two payment halves, and the APC line.
 *
 * The card itself is a picture, public/email/pricing-card.png, drawn by
 * scripts/make-pricing-card.mjs. Built from mail markup it could not keep its
 * columns on a phone: the text has to reflow there, and the card stops looking
 * like the card. A picture scales down and stays exactly as designed in every
 * client. It is served from the app rather than attached, for the reason given
 * in pricing.ts: an attached picture shows up as an attachment in Gmail.
 *
 * What the picture cannot do is carry a link or be read aloud, so the line
 * under it is real text with a working address, the alt text spells out every
 * price for a client that blocks pictures, and the plain-text copy below says
 * all of it again.
 */

const SANS =
  "'Google Sans',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Helvetica,Arial,sans-serif";

/** The card's own page colour, so the picture sits seamlessly on the mail. */
const PAGE = "#f2f2f3";
const SOFT = "#8e8e93";
const LINK = "#0a72d6";

const REPLY_TO = "admin@fiberarticle.com";

const ASSET_BASE = (
  process.env.EMAIL_ASSET_BASE ?? "https://app.fiberarticle.com"
).replace(/\/$/, "");
const CARD_SRC = `${ASSET_BASE}/email/pricing-card.png`;
/** The file is 1520 x 2082, 2x for sharp text; shown at 600 wide. */
const CARD_W = 600;
const CARD_H = 822;

const ALT =
  "Fiberarticle, Research Work Pricing. " +
  "Problem Identification: 10,000 rupees, literature review, objectives and PPT included. " +
  "Research, First Objective: 20,000 rupees. Research, Second Objective: 20,000 rupees. " +
  "Research, Third Objective: 20,000 rupees. Each objective covers dataset, implementation, " +
  "figures and tables, manuscript preparation, finding journal and reviewer corrections, " +
  "plus 2,000 rupees for the presentation PPT. " +
  "Payment: 50% advance before work, 50% after acceptance in journal.";

const HTML = `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>Research Work Pricing</title>
<style>
  :root { color-scheme: light only; supported-color-schemes: light; }
  body { margin:0; padding:0; background-color:${PAGE}; -webkit-text-size-adjust:100%; }
  table { border-collapse:collapse; }
  img { border:0; outline:none; text-decoration:none; -ms-interpolation-mode:bicubic; }
  @media only screen and (max-width:620px) {
    .w600 { width:100% !important; max-width:100% !important; }
    .card { width:100% !important; height:auto !important; }
    /* The card shrinks to the screen, so the line under it does too, or it
       reads larger than the card it belongs to. */
    .s-foot { padding:4px 5% 0 !important; font-size:11.5px !important; line-height:17px !important; }
  }
  /* The picture cannot be repainted for dark mode, so neither may the page
     around it, or the card would sit on a dark frame. */
  @media (prefers-color-scheme: dark) {
    .page { background-color:${PAGE} !important; }
    .soft { color:${SOFT} !important; }
    .lnk { color:${LINK} !important; }
  }
  [data-ogsc] .page, [data-ogsb] .page { background-color:${PAGE} !important; }
  [data-ogsc] .soft { color:${SOFT} !important; }
  [data-ogsc] .lnk { color:${LINK} !important; }
</style>
</head>
<body class="page" style="margin:0; padding:0; background-color:${PAGE}">
<span style="display:none;font-size:1px;color:${PAGE};line-height:1px;max-height:0;max-width:0;opacity:0;overflow:hidden">Thank you for your interest in Fiberarticle. Here is our research work pricing, in Indian rupees.</span>
<table role="presentation" class="page" cellpadding="0" cellspacing="0" border="0" width="100%" bgcolor="${PAGE}" style="width:100%;background-color:${PAGE};margin:0;padding:0">
<tr>
<td align="center" valign="top" style="padding:12px 0 28px">

<!--[if mso]><table role="presentation" width="${CARD_W}" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->
<table role="presentation" class="w600" cellpadding="0" cellspacing="0" border="0" width="${CARD_W}" style="width:${CARD_W}px;max-width:${CARD_W}px">
  <tr>
    <td><img class="card" src="${CARD_SRC}" width="${CARD_W}" height="${CARD_H}" alt="${ALT}" style="display:block;width:100%;max-width:${CARD_W}px;height:auto;border:0;font-family:${SANS};font-size:14px;line-height:20px;color:#3a3a3c"></td>
  </tr>
  <tr>
    <td class="soft s-foot" style="padding:6px 28px 0;font-family:${SANS};font-size:13.5px;line-height:20px;mso-line-height-rule:exactly;color:${SOFT}">APC is paid by the scholar &nbsp;&middot;&nbsp; Questions? <a class="lnk" href="mailto:${REPLY_TO}" style="color:${LINK};text-decoration:none;font-weight:500">${REPLY_TO}</a></td>
  </tr>
</table>
<!--[if mso]></td></tr></table><![endif]-->

</td>
</tr>
</table>
</body>
</html>
`;

/** The plain-text copy, for spam filters, screen readers and the preview line
 * an inbox prints beside the subject. It matters more here than anywhere:
 * the designed copy is a picture. */
const TEXT = [
  "Thank you for your interest in Fiberarticle. Here is our research work pricing, in Indian rupees.",
  "",
  "PROBLEM IDENTIFICATION, Rs 10,000",
  "Literature review, objectives and PPT included.",
  "",
  "RESEARCH, FIRST OBJECTIVE, Rs 20,000",
  "Dataset, implementation, figures and tables, manuscript preparation,",
  "finding journal and reviewer corrections.",
  "Add Rs 2,000 for the PPT for presentation.",
  "",
  "RESEARCH, SECOND OBJECTIVE, Rs 20,000",
  "Dataset, implementation, figures and tables, manuscript preparation,",
  "finding journal and reviewer corrections.",
  "Add Rs 2,000 for the PPT for presentation.",
  "",
  "RESEARCH, THIRD OBJECTIVE, Rs 20,000",
  "Dataset, implementation, figures and tables, manuscript preparation,",
  "finding journal and reviewer corrections.",
  "Add Rs 2,000 for the PPT for presentation.",
  "",
  "PAYMENT",
  "50% advance before work, and 50% after acceptance in the journal.",
  "",
  "PLEASE NOTE",
  "The APC (Article Processing Charges) is paid by the scholar.",
  "",
  "If you have any questions, simply reply to this mail or write to",
  "admin@fiberarticle.com.",
].join("\n");

export function researchPricingCardEmail(): RenderedEmail {
  return {
    subject: "Research Work Pricing",
    html: HTML,
    text: TEXT,
  };
}
