"""Configuration from environment variables. Secrets live only in .env (never in git)."""
import os
from dataclasses import dataclass, field


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Settings:
    base_url: str = field(default_factory=lambda: _env("BASE_URL", "http://localhost:8000").rstrip("/"))
    secret_key: str = field(default_factory=lambda: _env("SECRET_KEY"))
    # Fernet key used to encrypt OAuth tokens at rest
    token_key: str = field(default_factory=lambda: _env("TOKEN_ENCRYPTION_KEY"))
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "sqlite:///./felix.db"))
    cookie_secure: bool = field(default_factory=lambda: _env("COOKIE_SECURE", "true").lower() == "true")

    # Owner / Impressum data (shown on public pages)
    owner_name: str = field(default_factory=lambda: _env("OWNER_NAME", "Andrii Pylypchuk"))
    owner_street: str = field(default_factory=lambda: _env("OWNER_STREET", "Bergmannweg 16"))
    owner_city: str = field(default_factory=lambda: _env("OWNER_CITY", "65934 Frankfurt am Main"))
    # Optional: Meta domain verification code (Business settings > Brand safety > Domains); empty = no tag
    # Meta Pixel (numeric ID from Events Manager). Empty = no pixel and no cookie banner. Loaded only after consent.
    meta_pixel_id: str = field(default_factory=lambda: (_env("META_PIXEL_ID", "") if _env("META_PIXEL_ID", "").isdigit() else ""))
    meta_domain_verification: str = field(default_factory=lambda: _env("META_DOMAIN_VERIFICATION", ""))
    owner_email: str = field(default_factory=lambda: _env("OWNER_EMAIL", "info@andrii-it.de"))
    owner_phone: str = field(default_factory=lambda: _env("OWNER_PHONE", "+49 160 95030120"))
    hosting_provider: str = field(default_factory=lambda: _env("HOSTING_PROVIDER", "[Hosting-Anbieter in .env eintragen]"))
    owner_vat_id: str = field(default_factory=lambda: _env("OWNER_VAT_ID", "DE456902445"))

    # Savings goal for Felix's colleague Frieda, shown on the home page (EUR, whole numbers)
    # Who the blogger is: persona/<PERSONA>/persona.md (or a mounted folder in PERSONA_DIR), see persona/README.md
    persona: str = field(default_factory=lambda: _env("PERSONA", "felix"))
    persona_dir: str = field(default_factory=lambda: _env("PERSONA_DIR"))
    # Services switched off (comma-separated keys): gone from site, order form and the bot's knowledge
    services_off: tuple = field(default_factory=lambda: tuple(
        k.strip() for k in _env("SERVICES_OFF").split(",") if k.strip()))
    frieda_goal_eur: int = field(default_factory=lambda: int(_env("FRIEDA_GOAL_EUR", "1000") or 1000))
    frieda_saved_eur: int = field(default_factory=lambda: int(_env("FRIEDA_SAVED_EUR", "0") or 0))

    # Public profile links shown in the "Mitmachen" section (only those that are set)
    instagram_url: str = field(default_factory=lambda: _env("INSTAGRAM_URL"))
    threads_url: str = field(default_factory=lambda: _env("THREADS_URL"))
    x_url: str = field(default_factory=lambda: _env("X_URL"))
    facebook_url: str = field(default_factory=lambda: _env("FACEBOOK_URL"))
    linkedin_url: str = field(default_factory=lambda: _env("LINKEDIN_URL"))
    whatsapp_url: str = field(default_factory=lambda: _env("WHATSAPP_URL"))

    @property
    def socials(self) -> list[dict]:
        """All channels Felix will use. Links come from .env; a channel without a link shows as 'bald'."""
        pairs = [("instagram", "Instagram", self.instagram_url), ("threads", "Threads", self.threads_url),
                 ("x", "X", self.x_url), ("facebook", "Facebook", self.facebook_url),
                 ("linkedin", "LinkedIn", self.linkedin_url), ("whatsapp", "WhatsApp", self.whatsapp_url)]
        return [{"icon": i, "name": n, "url": u if u.startswith("https://") else ""} for i, n, u in pairs]

    @property
    def social_links(self) -> list[tuple[str, str]]:
        return [(c["name"], c["url"]) for c in self.socials if c["url"]]

    # Meta (Facebook Pages + Instagram via Facebook Login)
    meta_app_id: str = field(default_factory=lambda: _env("META_APP_ID"))
    meta_app_secret: str = field(default_factory=lambda: _env("META_APP_SECRET"))
    meta_graph_version: str = field(default_factory=lambda: _env("META_GRAPH_VERSION", "v26.0"))

    # Threads (separate app id/secret in the Meta app dashboard)
    threads_app_id: str = field(default_factory=lambda: _env("THREADS_APP_ID"))
    threads_app_secret: str = field(default_factory=lambda: _env("THREADS_APP_SECRET"))

    # X (OAuth 2.0 confidential client)
    x_client_id: str = field(default_factory=lambda: _env("X_CLIENT_ID"))
    x_client_secret: str = field(default_factory=lambda: _env("X_CLIENT_SECRET"))

    # LinkedIn (Community Management API, posting as a company page)
    linkedin_client_id: str = field(default_factory=lambda: _env("LINKEDIN_CLIENT_ID"))
    linkedin_client_secret: str = field(default_factory=lambda: _env("LINKEDIN_CLIENT_SECRET"))
    linkedin_api_version: str = field(default_factory=lambda: _env("LINKEDIN_API_VERSION", "202611"))

    # Bearer token the agent uses to propose drafts (it can never publish)
    agent_api_token: str = field(default_factory=lambda: _env("AGENT_API_TOKEN"))

    # ---- Client orders (phase 2) ----
    # Orders stay closed on the public site until the owner sets ORDERS_ENABLED=true
    felix_partners: str = field(default_factory=lambda: _env("FELIX_PARTNERS", "kichatpro,smartshop"))
    orders_enabled: bool = field(default_factory=lambda: _env("ORDERS_ENABLED", "false").lower() == "true")
    watch_scheduler: bool = field(default_factory=lambda: _env("WATCH_SCHEDULER", "true").lower() == "true")
    # Uploaded client images (Docker volume)
    data_dir: str = field(default_factory=lambda: _env("DATA_DIR", "/srv/data"))
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    # Spending ceiling for all paid API calls (EUR, estimates from the ledger in api_usage). 0 = no ceiling.
    # At 80 % the owner gets an e-mail, at 100 % new paid calls are refused until the next day / month.
    api_daily_cap_eur: float = field(default_factory=lambda: float(_env("API_DAILY_CAP_EUR", "25") or 0))
    api_monthly_cap_eur: float = field(default_factory=lambda: float(_env("API_MONTHLY_CAP_EUR", "150") or 0))
    claude_model: str = field(default_factory=lambda: _env("CLAUDE_MODEL", "claude-opus-5-5"))
    # Stripe: use a restricted key that may only create Checkout Sessions (no refunds/payouts)
    stripe_secret_key: str = field(default_factory=lambda: _env("STRIPE_SECRET_KEY"))
    stripe_webhook_secret: str = field(default_factory=lambda: _env("STRIPE_WEBHOOK_SECRET"))
    # Optional Stripe Tax Rate (19 %, inclusive) so the Stripe invoice shows the VAT line
    stripe_tax_rate_id: str = field(default_factory=lambda: _env("STRIPE_TAX_RATE_ID"))
    # Pricing inputs (EUR unless noted); the formula lives in app/orders/pricing.py
    usd_eur: float = field(default_factory=lambda: float(_env("USD_EUR", "0.92") or 0.92))
    review_hourly_eur: float = field(default_factory=lambda: float(_env("REVIEW_HOURLY_EUR", "60") or 60))
    margin_pct: float = field(default_factory=lambda: float(_env("MARGIN_PCT", "30") or 30))
    vat_pct: float = field(default_factory=lambda: float(_env("VAT_PCT", "19") or 19))
    # Kleinunternehmer (§ 19 UStG): no VAT is charged or shown anywhere; prices and invoices carry the § 19 note
    kleinunternehmer: bool = field(default_factory=lambda: _env("KLEINUNTERNEHMER", "false").lower() == "true")

    @property
    def vat_rate(self) -> float:
        """The VAT percentage actually charged: 0 for a Kleinunternehmer."""
        return 0.0 if self.kleinunternehmer else self.vat_pct

    @property
    def price_note(self) -> str:
        """Short note after every price."""
        if self.kleinunternehmer:
            return "Endpreis, keine Umsatzsteuer (Kleinunternehmer, § 19 UStG)."
        return f"inkl. {self.vat_pct:g} % USt."

    @property
    def vat_clause(self) -> str:
        """Full sentence for terms and invoices."""
        if self.kleinunternehmer:
            return ("Alle Preise sind Endpreise in Euro. Gemäß § 19 UStG wird keine Umsatzsteuer berechnet "
                    "und ausgewiesen (Kleinunternehmerregelung).")
        return f"Alle Preise sind Endpreise in Euro inklusive {self.vat_pct:g} % Umsatzsteuer."
    # SmartShop platform: Felix only talks to shops on <slug>.<SMARTSHOP_DOMAIN> (service "shop-einrichtung")
    # Gemini API (Nano Banana) for carousel backgrounds. Paid tier only: Google does not train on paid-tier data.
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY"))
    gemini_image_model: str = field(default_factory=lambda: _env("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image"))
    gemini_api_revision: str = field(default_factory=lambda: _env("GEMINI_API_REVISION", "2026-05-20"))
    # Estimated price per generated 1K image in USD (for the cost note; check Google's pricing page)
    gemini_image_usd: float = field(default_factory=lambda: float(_env("GEMINI_IMAGE_USD", "0.07") or 0.07))
    # Inbox (Meta webhook): Felix answers DMs and comments on his own page / IG account, never writes first.
    meta_webhook_verify_token: str = field(default_factory=lambda: _env("META_WEBHOOK_VERIFY_TOKEN"))
    # Answer simple questions (services, prices, how to order) without the owner; everything else waits for review
    inbox_autoreply: bool = field(default_factory=lambda: _env("INBOX_AUTOREPLY", "false").lower() == "true")
    # Editorial desk (app/redaktion.py): suggested times (Berlin) and how many unreviewed posts make Felix pause
    redaktion_slots: str = field(default_factory=lambda: _env("REDAKTION_SLOTS", "09:00,13:00,18:00"))
    redaktion_max_waiting: int = field(default_factory=lambda: int(_env("REDAKTION_MAX_WAITING", "6") or 6))
    video_max_mb: int = field(default_factory=lambda: int(_env("VIDEO_MAX_MB", "90") or 90))
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY", ""))
    openai_transcribe_model: str = field(default_factory=lambda: _env("OPENAI_TRANSCRIBE_MODEL", "whisper-1") or "whisper-1")
    # Estimated cost of one transcribed voice message in USD (whisper-1: 0.006 per minute, ~30 s per clip)
    voice_usd_per_clip: float = field(default_factory=lambda: float(_env("VOICE_USD_PER_CLIP", "0.003") or 0.003))
    voice_max_mb: int = field(default_factory=lambda: int(_env("VOICE_MAX_MB", "10") or 10))
    voice_per_hour: int = field(default_factory=lambda: int(_env("VOICE_PER_HOUR", "30") or 30))
    inbox_auto_max_per_hour: int = field(default_factory=lambda: int(_env("INBOX_AUTO_MAX_PER_HOUR", "20") or 20))
    inbox_retention_days: int = field(default_factory=lambda: int(_env("INBOX_RETENTION_DAYS", "90") or 90))
    # Telegram: Felix writes first ONLY to the owner (notifications), never to anyone else
    telegram_bot_token: str = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN"))
    telegram_owner_chat_id: str = field(default_factory=lambda: _env("TELEGRAM_OWNER_CHAT_ID"))
    smartshop_domain: str = field(default_factory=lambda: _env("SMARTSHOP_DOMAIN", "shop.andrii-it.de").lower())
    # Felix' own showcase shop on SmartShop (app/shop_demo.py): API token with catalog:write + content:write
    # (+ automation:write is NOT needed). Empty = the "Schaufenster" admin page is off.
    felix_shop_url: str = field(default_factory=lambda: _env("FELIX_SHOP_URL", "https://felix.shop.andrii-it.de").rstrip("/"))
    felix_shop_token: str = field(default_factory=lambda: _env("FELIX_SHOP_TOKEN"))
    # Separate demo shop for showing clients "your shop in SmartShop" (same page, own default look)
    felix_demo_shop_url: str = field(default_factory=lambda: _env("FELIX_DEMO_SHOP_URL", "https://demo.shop.andrii-it.de").rstrip("/"))
    felix_demo_shop_token: str = field(default_factory=lambda: _env("FELIX_DEMO_SHOP_TOKEN"))
    # Horoscope (Lal Kitab / Jyotish): calculation, text and PDF come from the owner's Astrolog service
    # over a private API (bearer token). Public sale stays closed until HOROSKOP_ENABLED=true (the owner can test).
    astrolog_api_url: str = field(default_factory=lambda: _env("ASTROLOG_API_URL").rstrip("/"))
    astrolog_api_token: str = field(default_factory=lambda: _env("ASTROLOG_API_TOKEN"))
    horoskop_enabled: bool = field(default_factory=lambda: _env("HOROSKOP_ENABLED", "false").lower() == "true")
    horoskop_price_cents: int = field(default_factory=lambda: int(_env("HOROSKOP_PRICE_CENTS", "999") or 999))
    # false (default): the owner looks at every PDF before the client gets it
    # Law preparation for private customers (app/gesetze): the internal laws service (laws_pipeline, Docker network laws_net)
    laws_api_url: str = field(default_factory=lambda: _env("LAWS_API_URL").rstrip("/"))
    gesetze_enabled: bool = field(default_factory=lambda: _env("GESETZE_ENABLED", "false").lower() == "true")
    gesetze_price_cents: int = field(default_factory=lambda: int(_env("GESETZE_PRICE_CENTS", "1499") or 1499))
    # Sponsored posts on Felix's own accounts (app/sponsor). Closed until SPONSOR_ENABLED=true; prices in cents, adjustable here.
    sponsor_enabled: bool = field(default_factory=lambda: _env("SPONSOR_ENABLED", "false").lower() == "true")
    sponsor_price_own_cents: int = field(default_factory=lambda: int(_env("SPONSOR_PRICE_OWN_CENTS", "1900") or 1900))
    sponsor_price_felix_cents: int = field(default_factory=lambda: int(_env("SPONSOR_PRICE_FELIX_CENTS", "2900") or 2900))
    # Instagram answers a carousel publish with "code 4 / subcode 2207051" (spam protection) although the post usually
    # goes out anyway: Felix then checks the account's recent posts and counts it as published. INSTAGRAM_CAROUSELS=false
    # switches carousels to Instagram off; INSTAGRAM_CAROUSELS_PER_DAY caps them per 24 hours (0 = no cap).
    instagram_carousels: bool = field(default_factory=lambda: _env("INSTAGRAM_CAROUSELS", "true").lower() == "true")
    instagram_carousels_per_day: int = field(default_factory=lambda: int(_env("INSTAGRAM_CAROUSELS_PER_DAY", "0") or 0))
    # Songs on order (app/songs): the music comes from a replaceable generator (SONGS_PROVIDER, now only "elevenlabs").
    # Closed on the public site until SONGS_ENABLED=true (the owner can test). Length in seconds = cost and monthly quota.
    songs_enabled: bool = field(default_factory=lambda: _env("SONGS_ENABLED", "false").lower() == "true")
    songs_price_cents: int = field(default_factory=lambda: int(_env("SONGS_PRICE_CENTS", "1499") or 1499))
    songs_video_price_cents: int = field(default_factory=lambda: int(_env("SONGS_VIDEO_PRICE_CENTS", "2499") or 2499))
    songs_video_lyrics: bool = field(default_factory=lambda: _env("SONGS_VIDEO_LYRICS", "false").lower() == "true")
    songs_quota_minutes: int = field(default_factory=lambda: int(_env("SONGS_QUOTA_MINUTES", "17") or 17))  # music minutes per month in the plan (Starter: 17)
    songs_provider: str = field(default_factory=lambda: _env("SONGS_PROVIDER", "elevenlabs").lower())
    songs_seconds: int = field(default_factory=lambda: int(_env("SONGS_SECONDS", "120") or 120))
    songs_auto_deliver: bool = field(default_factory=lambda: _env("SONGS_AUTO_DELIVER", "false").lower() == "true")
    elevenlabs_api_key: str = field(default_factory=lambda: _env("ELEVENLABS_API_KEY"))
    elevenlabs_music_model: str = field(default_factory=lambda: _env("ELEVENLABS_MUSIC_MODEL", "music_v2_5"))
    horoskop_auto_deliver: bool = field(default_factory=lambda: _env("HOROSKOP_AUTO_DELIVER", "false").lower() == "true")

    def validate(self) -> None:
        missing = [n for n, v in (("SECRET_KEY", self.secret_key), ("TOKEN_ENCRYPTION_KEY", self.token_key)) if not v]
        if missing:
            raise RuntimeError(f"Missing required settings: {', '.join(missing)}")


settings = Settings()
