from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://fiberarticle:fiberarticle@localhost:5432/fiberarticle"
    web_url: str = "http://localhost:3000"
    allowed_origins: str = "http://localhost:3000"
    key_encryption_secret: str = "change-me-long-random-string"

    fiberarticle_ai_api_key: str = ""
    fiberarticle_ai_base_url: str = "https://opencode.ai/zen/v1"
    fiberarticle_ai_model: str = ""
    # Fast, non-reasoning model used when the user turns max reasoning off.
    fiberarticle_ai_fast_model: str = ""

    # Lets people type a model address on this machine or its private network,
    # such as Ollama on localhost. Only for a copy of the app you run for
    # yourself. Never on a server other people use: they could reach whatever
    # else runs there.
    allow_private_model_addresses: bool = False

    contact_email: str = "admin@fiberarticle.com"

    # Razorpay. The key pair decides test or live mode by its prefix
    # (rzp_test_ / rzp_live_); the webhook secret is the one typed into the
    # Razorpay dashboard for /v1/billing/webhook. With no key set, the paywall
    # still shows but says payments are not open yet.
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""

    # Full access is one SKU, priced and charged in Indian rupees (whole
    # rupees). Razorpay's fee is added on top of it, see billing.quote().
    full_access_price_inr: int = 19999

    # The monthly and yearly plans, in whole rupees. These are what the buyer
    # is charged: Razorpay's fee is inside them, not added on top. A new price
    # applies to new subscribers only. The run limit counts research and
    # literature review runs per subscription month, on both plans; lifetime
    # access has no limit.
    subscription_monthly_inr: int = 999
    subscription_yearly_inr: int = 4799
    subscription_runs_per_month: int = 30

    # Razorpay takes its fee out of every payment. The buyer pays it on top
    # of the plan price, so the full plan price reaches the account: 2%
    # platform fee plus 18% GST on that fee, the standard rate for Indian
    # cards, UPI, netbanking and wallets. Change these if Razorpay's pricing
    # for the account changes.
    razorpay_fee_percent: float = 2.0
    razorpay_fee_gst_percent: float = 18.0

    # Shared with the web app (INTERNAL_API_SECRET there too). The API uses it
    # to ask the web app to send the "full access" email, since the email
    # templates and the Resend key live on the web side.
    internal_api_secret: str = ""

    # PostHog (US Cloud): product events, error tracking, AI monitoring and
    # logs, see telemetry.py. The project token (phc_...) is public by design,
    # the same one the browser uses. Blank turns all of it off.
    posthog_api_key: str = ""
    posthog_host: str = "https://us.i.posthog.com"

    # Microsoft Marketplace ("Sell through Microsoft" SaaS offer). These are
    # the single-tenant Entra app named in the offer's technical
    # configuration: the API signs in with it to call the SaaS Fulfillment
    # API, and Microsoft addresses every webhook call to it. With them blank
    # the marketplace routes answer 503 and nothing else changes.
    marketplace_tenant_id: str = ""
    marketplace_client_id: str = ""
    marketplace_client_secret: str = ""
    # The offer id in Partner Center. When set, purchases of any other offer
    # are refused, so a token for someone else's offer can never unlock this
    # app.
    marketplace_offer_id: str = ""
    # Only changed to point at Microsoft's SaaS API emulator in development.
    marketplace_api_base: str = "https://marketplaceapi.microsoft.com/api"
    # Comma-separated app ids allowed to call the webhook. Microsoft's own
    # marketplace service is the only production caller; the emulator used
    # in development signs its calls as our own app, so a dev machine adds
    # MARKETPLACE_CLIENT_ID here. Never add anything in production.
    marketplace_webhook_extra_app_ids: str = ""

    # The agent (harness/). What people attach is kept in this folder, which is
    # never committed; a relative path starts at apps/api. Speech is written
    # down on this server by a Whisper model of this size (tiny, base, small).
    files_dir: str = "data/files"
    speech_model: str = "base"
    # The box where the agent's code runs (harness/sandbox.py). It needs
    # bubblewrap on the server; without it no code runs. These folders hold the
    # Python (a venv) and the Node the box offers, made by scripts/setup_box.sh.
    # Where they are missing, the system's own are used.
    sandbox_python: str = "/opt/fiberarticle-box/python"
    sandbox_node: str = "/opt/fiberarticle-box/node"
    # Only where the server itself reaches the internet through a proxy.
    sandbox_proxy: str = ""
    sandbox_certificates: str = ""
    # One message may take this many steps, and with the managed model this many
    # tokens, sent and received.
    # Chats of all accounts together that may work at the same time.
    agent_at_once: int = 20
    agent_steps: int = 60
    agent_tokens: int = 2_000_000
    # What the managed model can do, when LiteLLM does not know it: how many
    # tokens it holds, and whether it can see pictures.
    fiberarticle_ai_context: int = 0
    fiberarticle_ai_sees_images: bool | None = None
    # Its levels of thinking, for example "low,medium,high".
    fiberarticle_ai_efforts: str = ""

    # The journal finder (routers/journals.py). The folder is filled by
    # scripts/build_journal_index.py and never committed; a relative path
    # starts at apps/api. The origins are the public pages allowed to call it.
    journal_index_dir: str = "data/journals"
    finder_origins: str = "https://fiberarticle.com,https://www.fiberarticle.com"

    @property
    def finder_origins_list(self) -> list[str]:
        return [o.strip() for o in self.finder_origins.split(",") if o.strip()]

    @property
    def jwks_url(self) -> str:
        return f"{self.web_url}/api/auth/jwks"

    @property
    def marketplace_configured(self) -> bool:
        return bool(
            self.marketplace_tenant_id
            and self.marketplace_client_id
            and self.marketplace_client_secret
        )

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
