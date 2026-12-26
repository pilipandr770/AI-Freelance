from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Owner(Base):
    __tablename__ = "owners"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    totp_secret_enc: Mapped[str] = mapped_column(Text)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Connection(Base):
    """A connected social account. Tokens are stored encrypted."""

    __tablename__ = "connections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    platform: Mapped[str] = mapped_column(String(32))  # facebook | instagram | threads | x
    external_id: Mapped[str] = mapped_column(String(128))
    display_name: Mapped[str] = mapped_column(String(255), default="")
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scopes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Draft(Base):
    __tablename__ = "drafts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    image_url: Mapped[str] = mapped_column(String(1024), default="")
    ai_generated_media: Mapped[bool] = mapped_column(Boolean, default=False)
    targets: Mapped[str] = mapped_column(String(255), default="")  # comma separated connection ids
    status: Mapped[str] = mapped_column(String(32), default="draft")  # draft|approved|published|failed|rejected
    created_by: Mapped[str] = mapped_column(String(64), default="owner")  # owner | agent
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DraftVideo(Base):
    """A finished video (e.g. a Flow/Veo clip) attached to one draft. Stored on the data volume, delivered publicly
    under /media/v<id>/<random>.mp4 so that Meta/Threads can fetch it by URL. New table: create_all adds it."""
    __tablename__ = "draft_videos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("drafts.id"), unique=True)
    file: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DraftSchedule(Base):
    """Planned publication time of one approved draft (UTC). Side table: create_all adds it, no ALTER needed.
    The row is removed when the draft is published, fails, is rejected or its targets change."""
    __tablename__ = "draft_schedules"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("drafts.id"), unique=True)
    publish_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InboxAudio(Base):
    """Download URL of a voice message until it is transcribed (then the row is deleted; the audio itself is never
    stored). Separate table so that create_all adds it without touching inbox_items."""
    __tablename__ = "inbox_audio"
    item_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Publication(Base):
    __tablename__ = "publications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("drafts.id"))
    connection_id: Mapped[int] = mapped_column(Integer)
    platform: Mapped[str] = mapped_column(String(32))
    ok: Mapped[bool] = mapped_column(Boolean)
    external_post_id: Mapped[str] = mapped_column(String(255), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class DeletionRequest(Base):
    """Data deletion requests (Meta data deletion callback or manual)."""

    __tablename__ = "deletion_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    confirmation_code: Mapped[str] = mapped_column(String(64), unique=True)
    platform: Mapped[str] = mapped_column(String(32))
    external_user_id: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), default="completed")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Order(Base):
    """A client order. Price is computed by code, approved by the owner, paid via Stripe;
    the result is reviewed by the owner before the client sees it."""

    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)  # secret link for the client
    service: Mapped[str] = mapped_column(String(64))
    # new|quoted|paid|running|review|delivered|rejected|failed
    status: Mapped[str] = mapped_column(String(32), default="new")
    customer_name: Mapped[str] = mapped_column(String(255))
    customer_email: Mapped[str] = mapped_column(String(255))
    company: Mapped[str] = mapped_column(String(255), default="")
    inputs_json: Mapped[str] = mapped_column(Text, default="{}")  # service-specific form fields
    consents: Mapped[str] = mapped_column(String(255), default="")  # agb,datenschutz,ki,unternehmer,case_study
    # prices in euro cents
    est_api_cents: Mapped[int] = mapped_column(Integer, default=0)
    net_cents: Mapped[int] = mapped_column(Integer, default=0)
    vat_cents: Mapped[int] = mapped_column(Integer, default=0)
    gross_cents: Mapped[int] = mapped_column(Integer, default=0)
    price_breakdown: Mapped[str] = mapped_column(Text, default="{}")
    quoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_note: Mapped[str] = mapped_column(Text, default="")  # shown to the client (e.g. reason for rejection)
    stripe_session_id: Mapped[str] = mapped_column(String(255), default="")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_ref: Mapped[str] = mapped_column(String(255), default="")  # Stripe payment intent or "manuell"
    result_md: Mapped[str] = mapped_column(Text, default="")  # draft by Felix, edited by the owner
    usage_json: Mapped[str] = mapped_column(Text, default="{}")  # models, tokens, real API cost
    error: Mapped[str] = mapped_column(Text, default="")
    review_minutes: Mapped[int] = mapped_column(Integer, default=0)
    files_json: Mapped[str] = mapped_column(Text, default="{}")  # generated files (landing page: name -> html)
    revision_note: Mapped[str] = mapped_column(Text, default="")  # client's change request after delivery
    revisions_used: Mapped[int] = mapped_column(Integer, default=0)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # SmartShop setup: client's API token (Fernet-encrypted, deleted on delivery), plan JSON, time it was applied
    secret_enc: Mapped[str] = mapped_column(Text, default="")
    plan_json: Mapped[str] = mapped_column(Text, default="")
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CustomerLogin(Base):
    """One-time login link for the customer account. Only the hash of the code is stored; rows go after a day."""

    __tablename__ = "customer_logins"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Watch(Base):
    """Website-Wächter: a prepaid number of monthly passive checks for one website, created when the first
    (baseline) report of a "website-waechter" order is delivered."""

    __tablename__ = "watches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True)
    url: Mapped[str] = mapped_column(String(500))
    checks_total: Mapped[int] = mapped_column(Integer, default=6)
    checks_done: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WatchReport(Base):
    """One monthly check. The owner reviews it (status review) and sends it to the client (sent) or skips it."""

    __tablename__ = "watch_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    watch_id: Mapped[int] = mapped_column(ForeignKey("watches.id"))
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="review")  # review | sent | skipped
    alerts: Mapped[int] = mapped_column(Integer, default=0)
    report_md: Mapped[str] = mapped_column(Text, default="")
    snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Carousel(Base):
    """Social-media carousel for Felix's own posts: Claude writes the slides, Nano Banana (Gemini API) paints
    the backgrounds, Felix sets the text himself. When ready it becomes a normal Draft (owner approves)."""

    __tablename__ = "carousels"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic: Mapped[str] = mapped_column(String(500))
    notes: Mapped[str] = mapped_column(Text, default="")
    slide_count: Mapped[int] = mapped_column(Integer, default=6)
    image_count: Mapped[int] = mapped_column(Integer, default=2)
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued | running | ready | failed
    slides_json: Mapped[str] = mapped_column(Text, default="[]")  # [{headline, body, image_prompt, file}]
    caption: Mapped[str] = mapped_column(Text, default="")
    cost_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    draft_id: Mapped[int | None] = mapped_column(ForeignKey("drafts.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EditorialPost(Base):
    """One post of the editorial desk (app/redaktion.py): which topic, for which slot, built as which carousel.
    publish_at is unique (one post per slot) and empty when the owner asked for another topic."""

    __tablename__ = "editorial_posts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    publish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, unique=True)
    rubric: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(128), default="")
    topic: Mapped[str] = mapped_column(String(500))
    tag: Mapped[str] = mapped_column(String(64), default="")
    carousel_id: Mapped[int] = mapped_column(ForeignKey("carousels.id"))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NewsItem(Base):
    """A news page the editorial desk has used (app/ki_news.py), so that it is not taken twice."""

    __tablename__ = "news_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(String(500), unique=True)
    source: Mapped[str] = mapped_column(String(64))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    post_id: Mapped[int] = mapped_column(ForeignKey("editorial_posts.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProjectRequest(Base):
    """A project brief for the operator himself, sent from /entwickler (app/entwickler.py)."""

    __tablename__ = "project_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    brief_json: Mapped[str] = mapped_column(Text, default="{}")
    name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255))
    company: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(60), default="")
    status: Mapped[str] = mapped_column(String(16), default="new")  # see entwickler.STATUS
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Avatar(Base):
    """Profile picture candidates painted by Nano Banana from Felix's logo. The owner picks one; Felix sets it on the
    website, the Facebook page and X (Instagram, Threads and LinkedIn have no API for this: download for manual upload)."""

    __tablename__ = "avatars"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occasion: Mapped[str] = mapped_column(String(300), default="")
    file: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | candidate | chosen | failed
    error: Mapped[str] = mapped_column(Text, default="")
    applied_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InboxItem(Base):
    """An incoming direct message or comment on Felix's own Facebook page / Instagram account (Meta webhook).
    Felix only ever answers such an item; there is no way to start a conversation. He answers on his own
    (INBOX_AUTOREPLY); what only the owner may decide is handed off (status handoff), the rest waits for the owner."""

    __tablename__ = "inbox_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    platform: Mapped[str] = mapped_column(String(32))  # facebook | instagram
    kind: Mapped[str] = mapped_column(String(16))  # dm | comment
    account_id: Mapped[str] = mapped_column(String(128))  # our page / IG account id (= Connection.external_id)
    external_id: Mapped[str] = mapped_column(String(255), unique=True)  # platform:message id or comment id
    sender_id: Mapped[str] = mapped_column(String(128), default="")
    sender_name: Mapped[str] = mapped_column(String(255), default="")
    ref_id: Mapped[str] = mapped_column(String(255), default="")  # post / media id of a comment
    text: Mapped[str] = mapped_column(Text, default="")
    # new | drafting | review | sending | auto_sent | handoff | sent | ignored | failed | unclear (maybe delivered)
    status: Mapped[str] = mapped_column(String(16), default="new")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replied_by: Mapped[str] = mapped_column(String(255), default="")  # agent | owner e-mail
    category: Mapped[str] = mapped_column(String(16), default="")  # simple | handoff | human | ignore
    reason: Mapped[str] = mapped_column(Text, default="")  # why Felix routed it this way (for the owner)
    reply_text: Mapped[str] = mapped_column(Text, default="")
    reply_id: Mapped[str] = mapped_column(String(255), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    cost_json: Mapped[str] = mapped_column(Text, default="{}")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class HoroskopOrder(Base):
    """A horoscope order from a private customer (B2C). Fixed price, paid in advance, calculated by the Astrolog
    service, looked at by the owner (unless auto-delivery is on), then shown to the customer on a secret link."""

    __tablename__ = "horoskop_orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    ref: Mapped[str] = mapped_column(String(64), unique=True)  # reference on the Astrolog side
    # new (waiting for payment)|paid|running|review|delivered|failed|rejected
    status: Mapped[str] = mapped_column(String(32), default="new")
    customer_name: Mapped[str] = mapped_column(String(255))
    customer_email: Mapped[str] = mapped_column(String(255))
    inputs_json: Mapped[str] = mapped_column(Text, default="{}")  # method, birth data, wish text, style
    consents: Mapped[str] = mapped_column(String(255), default="")
    consent_text_version: Mapped[str] = mapped_column(String(32), default="")
    net_cents: Mapped[int] = mapped_column(Integer, default=0)
    vat_cents: Mapped[int] = mapped_column(Integer, default=0)
    gross_cents: Mapped[int] = mapped_column(Integer, default=0)
    stripe_session_id: Mapped[str] = mapped_column(String(255), default="")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_ref: Mapped[str] = mapped_column(String(255), default="")
    interpretation_md: Mapped[str] = mapped_column(Text, default="")
    has_pdf: Mapped[bool] = mapped_column(Boolean, default=False)
    calendar_end_date: Mapped[str] = mapped_column(String(16), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    owner_note: Mapped[str] = mapped_column(Text, default="")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SponsorOrder(Base):
    """A sponsored post on Felix's accounts, bought by a business. Paid in advance, checked by the owner, then
    turned into approved drafts (labelled as advertising) that the owner schedules like any other draft."""

    __tablename__ = "sponsor_orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    # new (waiting for payment)|paid|running|review|approved|failed|rejected
    status: Mapped[str] = mapped_column(String(32), default="new")
    mode: Mapped[str] = mapped_column(String(16), default="own")  # own (client text) | felix (Felix writes)
    customer_name: Mapped[str] = mapped_column(String(255))
    customer_email: Mapped[str] = mapped_column(String(255))
    company: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    networks: Mapped[str] = mapped_column(String(255), default="")  # comma separated: facebook,instagram,threads,x,linkedin
    brief: Mapped[str] = mapped_column(Text, default="")  # client text (own) or the brief for Felix
    link_url: Mapped[str] = mapped_column(String(500), default="")
    final_text: Mapped[str] = mapped_column(Text, default="")  # without the advertising label
    images_json: Mapped[str] = mapped_column(Text, default="[]")
    consents: Mapped[str] = mapped_column(String(255), default="")
    consent_text_version: Mapped[str] = mapped_column(String(32), default="")
    net_cents: Mapped[int] = mapped_column(Integer, default=0)
    vat_cents: Mapped[int] = mapped_column(Integer, default=0)
    gross_cents: Mapped[int] = mapped_column(Integer, default=0)
    stripe_session_id: Mapped[str] = mapped_column(String(255), default="")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_ref: Mapped[str] = mapped_column(String(255), default="")
    draft_ids: Mapped[str] = mapped_column(String(255), default="")
    cost_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    owner_note: Mapped[str] = mapped_column(Text, default="")
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SongOrder(Base):
    """A personalised song for a private customer. The customer fills in a form, gets the lyrics for free, may ask for a
    rewrite, and pays only for the finished song. Paid in advance, generated by the music provider, looked at by the
    owner (unless auto-delivery is on), then played and downloaded on a secret link."""

    __tablename__ = "song_orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    # writing (lyrics being written)|draft (lyrics ready, not paid)|new (waiting for payment)|paid|running|review|delivered|failed|rejected
    status: Mapped[str] = mapped_column(String(32), default="draft")
    occasion: Mapped[str] = mapped_column(String(24), default="birthday")  # birthday|wedding|own
    language: Mapped[str] = mapped_column(String(8), default="de")
    style: Mapped[str] = mapped_column(String(24), default="pop")
    voice: Mapped[str] = mapped_column(String(16), default="female")
    customer_name: Mapped[str] = mapped_column(String(255))
    customer_email: Mapped[str] = mapped_column(String(255))
    inputs_json: Mapped[str] = mapped_column(Text, default="{}")  # the answers of the occasion's questions
    lyrics: Mapped[str] = mapped_column(Text, default="")  # the current text; the customer may edit it before paying
    rewrites: Mapped[int] = mapped_column(Integer, default=0)
    consents: Mapped[str] = mapped_column(String(255), default="")
    consent_text_version: Mapped[str] = mapped_column(String(32), default="")
    net_cents: Mapped[int] = mapped_column(Integer, default=0)
    vat_cents: Mapped[int] = mapped_column(Integer, default=0)
    gross_cents: Mapped[int] = mapped_column(Integer, default=0)
    stripe_session_id: Mapped[str] = mapped_column(String(255), default="")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_ref: Mapped[str] = mapped_column(String(255), default="")
    provider: Mapped[str] = mapped_column(String(32), default="")  # which music generator made the audio
    has_audio: Mapped[bool] = mapped_column(Boolean, default=False)
    want_video: Mapped[bool] = mapped_column(Boolean, default=False)  # package "Lied + Video" (photo slideshow)
    photo_count: Mapped[int] = mapped_column(Integer, default=0)
    photo_consent_name: Mapped[str] = mapped_column(String(120), default="")  # typed signature for the photo rights
    photo_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    has_video: Mapped[bool] = mapped_column(Boolean, default=False)
    singer: Mapped[str] = mapped_column(String(8), default="felix")  # felix | hero (comic figure made from a photo)
    ip_hash: Mapped[str] = mapped_column(String(24), default="", index=True)  # for the per-visitor limit only
    cost_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    owner_note: Mapped[str] = mapped_column(Text, default="")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class HoroskopMessage(Base):
    """Follow-up questions of the customer and the answers of Felix (AI) about the delivered report."""

    __tablename__ = "horoskop_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("horoskop_orders.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # customer|felix
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GesetzeOrder(Base):
    """'Vorbereitung aufs Anwaltsgespräch' for private customers: the customer describes a situation, Felix finds the
    matching federal law sections (verbatim, from the laws service) and explains in general terms what they say,
    plus documents and questions for the lawyer. No assessment of the individual case (RDG). Owner looks at each
    report before the customer sees it."""

    __tablename__ = "gesetze_orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    # new (waiting for payment)|paid|running|review|delivered|failed|rejected
    status: Mapped[str] = mapped_column(String(32), default="new")
    customer_name: Mapped[str] = mapped_column(String(255))
    customer_email: Mapped[str] = mapped_column(String(255))
    situation: Mapped[str] = mapped_column(Text, default="")
    consents: Mapped[str] = mapped_column(String(255), default="")
    consent_text_version: Mapped[str] = mapped_column(String(32), default="")
    net_cents: Mapped[int] = mapped_column(Integer, default=0)
    vat_cents: Mapped[int] = mapped_column(Integer, default=0)
    gross_cents: Mapped[int] = mapped_column(Integer, default=0)
    stripe_session_id: Mapped[str] = mapped_column(String(255), default="")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_ref: Mapped[str] = mapped_column(String(255), default="")
    hits_json: Mapped[str] = mapped_column(Text, default="[]")  # law sections, verbatim from the laws service
    report_json: Mapped[str] = mapped_column(Text, default="{}")  # Felix' explanations, glossary, documents, questions
    error: Mapped[str] = mapped_column(Text, default="")
    owner_note: Mapped[str] = mapped_column(Text, default="")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApiUsage(Base):
    """One paid API call (or a manual booking): the admin cost statistics read this table. New table: create_all adds it.
    Costs are estimates from list prices (app/orders/pricing.py), not invoices. Never holds message texts."""
    __tablename__ = "api_usage"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)  # anthropic, gemini, openai, manual
    task: Mapped[str] = mapped_column(String(48), index=True)       # what for, e.g. inbox_reply, report, carousel_image
    model: Mapped[str] = mapped_column(String(64), default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_tokens: Mapped[int] = mapped_column(Integer, default=0)   # cache reads + writes
    units: Mapped[int] = mapped_column(Integer, default=0)          # web searches, images, audio clips
    cost_eur: Mapped[float] = mapped_column(Float, default=0.0)
    note: Mapped[str] = mapped_column(String(200), default="")


class WaitlistEntry(Base):
    """Someone who wants to hear when Felix opens (double opt-in). Only confirmed rows may be mailed. Unconfirmed rows
    are deleted after a week; the token (random, also in the mail links) confirms or removes the entry."""
    __tablename__ = "waitlist"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    interest: Mapped[str] = mapped_column(String(32), default="")
    token: Mapped[str] = mapped_column(String(64), unique=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_mail_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
