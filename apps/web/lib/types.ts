export type RunStatus =
  | "pending"
  | "running"
  | "completed"
  | "failed"
  | "cancelled";

export type RunMode = "research" | "literature_review";

export interface Run {
  id: string;
  topic: string;
  /** AI-generated one-line title; the API falls back to the topic. */
  title: string;
  pinned: boolean;
  mode: RunMode;
  status: RunStatus;
  stage: string | null;
  paper_count: number;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface RunEvent {
  id: number;
  stage: string;
  type: string;
  message: string;
  data: Record<string, unknown> | null;
  ts: string;
}

export type Quartile = "Q1" | "Q2" | "Q3" | "Q4";

export interface Paper {
  id: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string | null;
  doi: string | null;
  url: string | null;
  source: string;
  is_open_access: boolean;
  abstract: string | null;
  quartile: Quartile | null;
}

export type LlmMode = "fiberarticle_ai" | "byok" | "local";

export interface LlmConfig {
  mode: LlmMode | null;
  provider: string | null;
  model: string | null;
  base_url: string | null;
  has_key: boolean;
  caps: {
    papers_per_run: number;
  };
  reasoning: boolean;
}

/** One reviewed paper: paper details, implementation, limitations and gaps. */
export interface ReviewMatrixRow {
  n: number;
  paper_id: string;
  title: string;
  authors: string[];
  venue: string | null;
  year: number | null;
  doi: string | null;
  url: string | null;
  /** Databases the record is demonstrably indexed in. */
  indexed_in: string[];
  quartile: Quartile | null;
  cited_by_count: number;
  full_text: boolean;
  /** What the agent had to read for this paper. */
  evidence: "full_text" | "abstract" | "none" | "";
  contribution: string;
  methodology: string;
  models: string;
  dataset: string;
  tools: string;
  metrics: string;
  results: string;
  limitations: string;
  unresolved: string;
  assumptions: string;
  missing_evaluations: string;
  opportunities: string;
}

export interface ReviewFacet {
  name: string;
  /** Reference numbers of the papers this facet was drawn from. */
  papers: number[];
  note: string;
}

export interface ReviewDirection {
  title: string;
  rationale: string;
  addresses: string;
}

export interface ReviewSynthesis {
  themes: string[];
  trends: string[];
  methodologies: ReviewFacet[];
  datasets: ReviewFacet[];
  strengths: string[];
  weaknesses: string[];
  gaps: string[];
  future_work: ReviewDirection[];
}

export interface Review {
  matrix: ReviewMatrixRow[];
  synthesis: ReviewSynthesis;
}

export interface RunDetail extends Run {
  report: string | null;
  papers: Paper[];
  /** Literature reviews only. */
  review: Review | null;
}

export type DocumentTemplate =
  | "generic"
  | "ieee"
  | "apa"
  | "acm"
  | "elsevier"
  | "springer"
  | "neurips";

export interface TemplateInfo {
  id: DocumentTemplate;
  label: string;
  description: string;
  latex: boolean;
}

export interface DocumentSection {
  id: string;
  heading: string;
  content: string;
}

export interface DocumentDetail {
  id: string;
  run_id: string | null;
  title: string;
  template: DocumentTemplate;
  status: "generating" | "ready" | "failed";
  /** Planned section count while generating; written count once done. */
  total_sections: number;
  sections: DocumentSection[];
  authors: string[];
  citation_style: string | null;
  error: string | null;
  references: Paper[];
  created_at: string;
  updated_at: string;
}

export interface PaperDetail extends Paper {
  cited_by_count: number;
  full_text_parsed: boolean;
  run_id: string | null;
  created_at: string;
}

export interface Conversation {
  id: string;
  scope: "library" | "paper";
  paper_id: string | null;
  paper_title: string | null;
  title: string;
  pinned: boolean;
  created_at: string;
  updated_at: string;
}

export interface ChatCitation {
  /** null for sources found live on the web rather than among your papers. */
  paper_id: string | null;
  title: string;
  quote: string;
  url: string | null;
}

export interface ChatStep {
  type: "thought" | "action";
  /** thought steps */
  text?: string;
  /** action steps */
  tool?: string;
  input?: string;
  result?: string;
}

export interface ChatMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  citations: ChatCitation[] | null;
  steps: ChatStep[] | null;
  created_at: string;
}

export interface ExtractionColumn {
  name: string;
  description: string;
}

export interface ExtractionRow {
  paper_id: string;
  title: string;
  year: number | null;
  cells: Record<string, { value: string; quote: string | null }>;
}

export interface Extraction {
  id: string;
  name: string;
  status: "running" | "ready" | "failed";
  pinned: boolean;
  /** How many papers this extraction covers (rows grow toward this). */
  total_papers: number;
  columns: ExtractionColumn[];
  rows: ExtractionRow[];
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface DocumentListItem {
  id: string;
  title: string;
  template: DocumentTemplate;
  status: "generating" | "ready" | "failed";
  pinned: boolean;
  section_count: number;
  created_at: string;
  updated_at: string;
}

export interface Bibliography {
  style: string;
  numeric: boolean;
  entries: string[];
}

export interface DocumentChatTurn {
  role: "user" | "assistant";
  content: string;
}

export interface DocumentChatResult {
  reply: string;
  changed: boolean;
  document: DocumentDetail;
}

export interface Preferences {
  citation_style: string;
  citation_style_title: string;
  ai_language: string;
}

export interface CitationStyle {
  id: string;
  title: string;
  format: string | null;
}

export interface LanguageOption {
  value: string;
  label: string;
}

/** One row of someone's purchase and access history (payments table). */
export interface LedgerRow {
  id: string;
  /** What the row is for: lifetime access or a charge of a plan. */
  sku: "full_access" | "subscription_monthly" | "subscription_yearly";
  /** "razorpay" for a payment, "admin" for a grant or a removal by hand,
   * "microsoft" for a Microsoft Marketplace subscription event. */
  provider: "razorpay" | "admin" | "microsoft";
  status:
    | "created"
    | "paid"
    | "failed"
    | "refunded"
    | "granted"
    | "revoked"
    | "subscribed"
    | "reinstated"
    | "suspended"
    | "unsubscribed";
  /** Charged amount in paise (0 for admin rows): plan_amount + fee_amount. */
  amount: number;
  plan_amount: number;
  fee_amount: number;
  currency: string;
  order_id: string | null;
  payment_id: string | null;
  method: string | null;
  livemode: boolean;
  note: string | null;
  /** The Microsoft Marketplace subscription a "microsoft" row belongs to. */
  ref: string | null;
  paid_at: string | null;
  created_at: string;
}

/** Microsoft's states for a SaaS subscription. */
export type MarketplaceStatus =
  | "PendingFulfillmentStart"
  | "Subscribed"
  | "Suspended"
  | "Unsubscribed";

/** A Microsoft Marketplace subscription activated on the account. */
export interface MarketplaceSubscription {
  id: string;
  name: string | null;
  plan_id: string;
  status: MarketplaceStatus;
  term_start: string | null;
  term_end: string | null;
  auto_renew: boolean | null;
  is_test: boolean;
  activated_at: string | null;
}

/** What the landing page learns from a Microsoft purchase token. */
export interface MarketplacePurchase {
  id: string;
  name: string | null;
  offer_id: string;
  plan_id: string;
  status: MarketplaceStatus;
  purchaser_email: string | null;
  beneficiary_email: string | null;
  term_start: string | null;
  term_end: string | null;
  auto_renew: boolean | null;
  is_free_trial: boolean;
  is_test: boolean;
  /** Which Fiberarticle account the subscription is active on. */
  linked: "you" | "other" | "none";
  /** The account already had full access some other way. */
  account_has_full_access: boolean;
}

export interface MarketplaceActivation {
  subscription: MarketplacePurchase;
  access: "full" | "locked";
}

export type PlanId = "monthly" | "yearly";

/** The account's monthly or yearly plan, running or over. */
export interface PlanSubscription {
  plan: PlanId;
  /** active: renews on its own. past_due: a renewal failed and Razorpay is
   * trying again. cancelled: open until period_end. ended: over. */
  state: "active" | "past_due" | "cancelled" | "ended";
  price_inr: number;
  period_end: string;
  /** Null when no monthly limit applies. */
  runs_used: number | null;
  runs_limit: number | null;
  runs_reset_at: string | null;
}

export interface BillingStatus {
  access: "full" | "locked";
  /** How the account got its access: admin role, a lifetime payment, a
   * monthly or yearly plan, a Microsoft Marketplace subscription, or a
   * grant. */
  via: "admin" | "payment" | "subscription" | "microsoft" | "grant" | "none";
  /** Prices of the plans in whole rupees, everything included. */
  plans: { id: PlanId; price_inr: number }[];
  runs_per_month: number;
  subscription: PlanSubscription | null;
  /** Lifetime access. */
  price: {
    /** Whole rupees. plan: the plan price. fee: Razorpay's fee, paid by the
     * buyer on top. total: what the buyer is charged. */
    plan_inr: number;
    fee_inr: number;
    total_inr: number;
  };
  /** False until Razorpay keys are configured on the server. */
  payments_open: boolean;
  history: LedgerRow[];
  /** Microsoft Marketplace subscriptions activated on this account. */
  marketplace: MarketplaceSubscription[];
}

/** What the API returns when a checkout is started. */
export interface BillingOrder {
  key_id: string;
  order_id: string;
  /** Paise. */
  amount: number;
  currency: string;
  plan_inr: number;
  fee_inr: number;
  total_inr: number;
  name: string;
  email: string;
  description: string;
}

/** What the API returns when a subscription checkout is started. */
export interface PlanCheckout {
  key_id: string;
  subscription_id: string;
  name: string;
  email: string;
  description: string;
}
