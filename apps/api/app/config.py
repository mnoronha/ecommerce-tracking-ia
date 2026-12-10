from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="allow")

    # ── App ──────────────────────────────────────────────────────────────
    APP_NAME: str = "Ecommerce Tracking API"
    APP_VERSION: str = "2.3.1"
    DEBUG: bool = False
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000

    # ── Supabase ─────────────────────────────────────────────────────────
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_KEY: str = ""
    # JWT secret for validating Supabase Auth tokens (client_viewer auth).
    # Found in: Supabase dashboard → Settings → API → JWT Secret
    SUPABASE_JWT_SECRET: str = ""
    # Anon key (read-only, public). Required for client-side Supabase operations.
    # Scheduled for rotation in key migration plan (docs/etapa-2-key-migration-plan.md).
    SUPABASE_ANON_KEY: str = ""

    # ── Segurança / LGPD ─────────────────────────────────────────────────
    # Chave Fernet (base64) para encriptar credenciais em repouso. Gerar com:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    CREDENTIALS_KEY: str = ""
    # Janela de retenção dos eventos brutos (tracking_events), em dias.
    EVENT_RETENTION_DAYS: int = 90

    # ── Public URLs (OAuth redirects) ─────────────────────────────────────
    # Public base URL of this API (used as OAuth redirect_uri) and of the Platform.
    PUBLIC_API_URL: str = "https://ecommerce-tracking-ia-production.up.railway.app"
    PLATFORM_URL: str = "https://track.noroia.com.br"

    # ── Webhook secrets ───────────────────────────────────────────────────
    # Fallback secrets used when no per-client secret matches in the database.
    DEFAULT_WEBHOOK_SECRET: str = ""
    SHOPIFY_WEBHOOK_SECRET: str = ""

    # ── PostgreSQL / Worker Connection Pool (Supabase Pooler-safe defaults) ──
    DB_POOL_SIZE: int = 2
    DB_MAX_OVERFLOW: int = 2
    DB_POOL_TIMEOUT: int = 15
    DB_POOL_RECYCLE: int = 300

    # ── Agency OS / Hermes ingest ─────────────────────────────────────────────
    # Bearer token that Hermes uses to POST report contracts to this backend.
    # Server-side only — never expose this key to the client.
    AGENCY_OS_INGEST_KEY: str = ""

    # ── Agency API v1 — per-scope service tokens ─────────────────────────────
    # Configure in Railway / env. Never commit values.
    # Etapa 2 will replace these with full OAuth + Supabase role binding.
    AGENCY_API_ADMIN_KEY:    str = ""   # agency_admin  — full read/write
    AGENCY_API_HERMES_KEY:   str = ""   # hermes_service — reads truth_*/core_*; writes intel_*
    AGENCY_API_PLATFORM_KEY: str = ""   # platform_web  — agency view reads; action-events writes
    # AGENCY_API_CLIENT_KEY is DEPRECATED — client_viewer uses Supabase JWT (SUPABASE_JWT_SECRET).
    # Kept for Railway env-var compatibility only; auth module does NOT use it.
    AGENCY_API_CLIENT_KEY:   str = ""

    # ── Anthropic ────────────────────────────────────────────────────────
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_MODEL: str = "claude-sonnet-4-6"
    # Lightweight / cost-optimized model for daily alert triage, insights and simple classifications
    ANTHROPIC_MODEL_FAST: str = "claude-haiku-4-5-20251001"

    # ── Fireflies.ai ─────────────────────────────────────────────────────
    FIREFLIES_API_KEY: str = ""
    FIREFLIES_WEBHOOK_SECRET: str = ""

    # ── CORS ─────────────────────────────────────────────────────────────
    CORS_ORIGINS: str = (
        "https://track.noroia.com.br,"
        "https://ecommerce-tracking-ia.vercel.app,"
        "http://localhost:3000,"
        "http://127.0.0.1:3000"
    )

    # ── Resend (email preferido — fallback: SMTP) ─────────────────────────
    RESEND_API_KEY: str = ""
    RESEND_FROM:    str = ""  # e.g. relatorios@noroia.com

    # ── SMTP (relatório semanal — fallback se Resend não configurado) ─────
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASS: str = ""
    SMTP_FROM: str = ""  # defaults to SMTP_USER if empty

    # ── Branding ─────────────────────────────────────────────────────────
    AGENCY_NAME:     str = "Norolabs"
    AGENCY_LOGO_URL: str = ""   # ex: https://cdn.norolabs.com/logo-white.png
    AGENCY_WEBSITE:  str = "https://norolabs.com"
    DASHBOARD_URL:   str = "https://ecommerce-tracking-ia-dash.vercel.app"

    # ── Notificação da agência ────────────────────────────────────────────
    # Destino interno para relatórios retidos pelo gate de negatividade
    # (mês ruim não vai direto pro cliente — a agência revisa antes).
    AGENCY_NOTIFY_EMAIL: str = ""
    # WhatsApp da agência para alertas críticos (ex: 5511999999999)
    AGENCY_WHATSAPP: str = ""

    # ── Evolution API (WhatsApp) ─────────────────────────────────────────
    # Self-hosted Evolution API para envio de mensagens WhatsApp
    EVOLUTION_API_URL:      str = ""   # ex: https://evolution.suaempresa.com
    EVOLUTION_API_KEY:      str = ""   # global apikey configurada no Evolution
    EVOLUTION_INSTANCE:     str = ""   # nome da instância (ex: noroia-principal)
    # Mínima severidade para disparar WhatsApp (critical | warning | all)
    EVOLUTION_MIN_SEVERITY: str = "critical"

    # ── Meta CAPI ────────────────────────────────────────────────────────────
    # Código de teste do Events Manager — remover após validação
    META_TEST_EVENT_CODE: str = ""

    # ── Meta OAuth (Facebook Login for Business) ─────────────────────────────
    # Compartilhado entre todos os clientes — registrado uma vez no Meta App.
    META_APP_ID:     str = ""
    META_APP_SECRET: str = ""

    # ── Google Ads Conversion API ─────────────────────────────────────────
    # Agency-level credentials — shared across all clients
    GOOGLE_ADS_DEVELOPER_TOKEN:   str = ""
    GOOGLE_ADS_OAUTH_CLIENT_ID:   str = ""
    GOOGLE_ADS_OAUTH_CLIENT_SECRET: str = ""
    GOOGLE_ADS_REFRESH_TOKEN:     str = ""  # agency MCC refresh token
    GOOGLE_ADS_MANAGER_ID:        str = ""  # MCC account ID (optional)

    # ── 1Password Connect (SecretRef provider — Etapa 5 wiring) ─────────────
    # Deploy a 1Password Connect server, then set these two vars.
    # Used by secret_ref.resolve_secret() when provider = ONEPASSWORD.
    # Docs: https://developer.1password.com/docs/connect
    OP_CONNECT_URL:   str = ""  # e.g. https://op-connect.internal.norolabs.com
    OP_CONNECT_TOKEN: str = ""  # Connect API token (service account, server-side only)

    # ── RAG / Content Production ─────────────────────────────────────────
    VOYAGE_API_KEY: str = ""  # Voyage AI (embeddings)

    # ── Technical SEO ─────────────────────────────────────────────────────
    PAGESPEED_API_KEY: str = ""  # Google PageSpeed Insights API key (opcional)

    # ── DataForSEO ────────────────────────────────────────────────────────
    DATAFORSEO_LOGIN:          str  = ""     # API login (email)
    DATAFORSEO_PASSWORD:       str  = ""     # API password
    DATAFORSEO_CLAUDE_ENABLED: bool = False  # Superfície Claude desligada por padrão (opt-in por flag/cliente)

    # ── Telegram (agency ops channel & manual optimizations group) ────────────
    # Single agency-level bot → ops channel + optional dedicated optimizations supergroup/topic.
    # Set in Railway. Find chat_id via @userinfobot or getUpdates.
    # TELEGRAM_OPTIMIZATIONS_CHAT_ID accepts "-1001234567890" or "-1001234567890:42" (supergroup:topic_id).
    TELEGRAM_BOT_TOKEN:               str = ""
    TELEGRAM_CHAT_ID:                 str = ""
    TELEGRAM_OPTIMIZATIONS_CHAT_ID:   str = ""
    TELEGRAM_OPTIMIZATIONS_THREAD_ID: str = ""
    TELEGRAM_WEBHOOK_SECRET:          str = ""

    # ── Obsidian / Agency Knowledge (GitHub-backed vault) ─────────────────────
    # Optional: if set, promote_to_knowledge() writes the markdown to GitHub.
    # The GitHub repo acts as the Obsidian vault (synced via Obsidian Git plugin).
    # If not set, the knowledge is stored only in core_agency_knowledge (Supabase).
    OBSIDIAN_GITHUB_TOKEN: str = ""   # PAT with repo:write scope
    OBSIDIAN_VAULT_REPO:   str = ""   # e.g. "mnoronha/agency-knowledge-vault"
    OBSIDIAN_VAULT_BRANCH: str = "main"

    # ── Notion (task sync adapter — Phase NOTION REAL) ────────────────────────
    # Internal integration token from https://www.notion.so/my-integrations
    # Backend-only. NEVER expose to frontend or logs.
    NOTION_API_KEY:           str = ""   # secret_... internal integration token
    NOTION_TASKS_DATABASE_ID: str = ""   # Notion database ID for core_tasks sync

    # ── Event-Driven Core → Hermes Webhook (PRD §3 & §16) ────────────────────
    # Optional push notification when a report enters WAITING_FOR_HERMES_ANALYSIS.
    # If empty, Core relies safely on Hermes' 10-min polling fallback.
    HERMES_WEBHOOK_URL:             str   = ""
    HERMES_WEBHOOK_SECRET:          str   = ""   # HMAC-SHA256 signing secret (X-Noro-Signature)
    HERMES_WEBHOOK_TOKEN:           str   = ""   # Optional Bearer token
    HERMES_WEBHOOK_TIMEOUT_SECONDS: float = 5.0
    HERMES_WEBHOOK_MAX_RETRIES:     int   = 3


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
