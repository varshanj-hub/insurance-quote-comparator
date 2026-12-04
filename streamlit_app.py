"""Quote Comparator - public live demo for Streamlit Community Cloud.

One page, no separate API process: it calls the application layer directly (quote_comparator.application and
bootstrap), like the CLI does. Run locally with `uv run streamlit run streamlit_app.py`.

Configuration comes from st.secrets on Cloud (root-level keys) and falls back to environment variables and .env
locally. Secrets are never displayed: error text is redacted before it is shown.

Two containers, each with its own data folder: "samples" always uses the offline demo model (the bundled quotes
never cost a Gemini call), "live" uses the configured provider for uploads. Data lives in a fresh temporary folder
per server process unless DATA_DIR is set in secrets or the environment, so it resets when the app restarts.
"""

from __future__ import annotations

import hashlib
import html
import io
import logging
import os
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import SecretStr

ROOT = Path(__file__).resolve().parent
try:  # installed by uv from uv.lock (editable); fall back to the source tree if the project itself was not installed
    import quote_comparator  # noqa: F401
except ImportError:  # pragma: no cover - depends on how the host installed the project
    sys.path.insert(0, str(ROOT / "src"))

import streamlit as st  # noqa: E402

from quote_comparator import application  # noqa: E402
from quote_comparator.bootstrap import Container, build_container  # noqa: E402
from quote_comparator.domain.models import AuditEvent, ClientRequirements, Submission  # noqa: E402
from quote_comparator.settings import Settings  # noqa: E402

# --------------------------------------------------------------------------- limits for the public demo
GEMINI_SUBMISSIONS_PER_SESSION = 3
CHAT_QUESTIONS_PER_SESSION = 20
DEMO_DAILY_LLM_CALLS = 60  # used unless MAX_LLM_CALLS_PER_DAY is set in secrets or the environment
MIN_FILES, MAX_FILES = 2, 6

ACTOR = "streamlit.demo"
SECRET_KEYS = ("GOOGLE_API_KEY", "LLM_PROVIDER", "EXTRACT_MODEL", "CHAT_MODEL", "MAX_LLM_CALLS_PER_DAY", "DATA_DIR")
SAMPLE_FILES = ("B1_falcon.pdf", "B1_dune.pdf", "B1_oasis.pdf", "B1_saffron.pdf")
SAMPLE_CLIENT = "Al Noor Trading & Logistics LLC"
SAMPLE_BUILDING = "Building 1 - Al Quoz Warehouse & Showroom"
MUST_HAVE_OPTIONS = ["Terrorism", "Expediting Expenses", "Stock Seasonal Increase"]
EXAMPLE_QUESTIONS = (
    "Which quote is cheapest?",
    "What is the flood deductible for Dune Line?",
    "Which insurers cover terrorism?",
)
STEPS = ("Uploading", "Reading PDFs", "Extracting", "Checking", "Building report")
log = logging.getLogger("quote_comparator.streamlit_app")
BANNER = "Live demo - upload synthetic quotes only, never real client documents. Data resets when the app restarts."


# --------------------------------------------------------------------------- configuration
def secret_values() -> dict[str, str]:
    """Root-level secrets we use, as stripped strings (key names matched case-insensitively).

    Read on every script run, never cached: Streamlit reloads st.secrets when they change, and the live container is
    keyed on the resulting configuration (see live_container). Empty when there is no secrets file (local runs); any
    other problem reading them is logged (never the values) instead of silently falling back to offline.
    """
    try:
        raw = st.secrets.to_dict()
    except FileNotFoundError:  # StreamlitSecretNotFoundError: no secrets.toml
        return {}
    except Exception as exc:
        log.warning("streamlit_secrets_unreadable: %s", type(exc).__name__)
        return {}
    wanted = set(SECRET_KEYS)
    return {
        str(k).upper(): str(v).strip()
        for k, v in raw.items()
        if str(k).upper() in wanted and not isinstance(v, dict) and str(v).strip()
    }


def configured(key: str) -> str | None:
    """st.secrets first, then a real environment variable."""
    return secret_values().get(key) or (os.environ.get(key) or "").strip() or None


def live_settings() -> Settings:
    """Settings for uploads, every key applied explicitly with its type.

    Keys missing from st.secrets and the environment fall back to .env and the Settings defaults (pydantic-settings).
    """
    kwargs: dict[str, Any] = {"database_url": ""}
    provider = configured("LLM_PROVIDER")
    if provider:
        kwargs["llm_provider"] = provider.lower()
    key = configured("GOOGLE_API_KEY")
    if key:
        kwargs["google_api_key"] = SecretStr(key)
    for name in ("EXTRACT_MODEL", "CHAT_MODEL"):
        value = configured(name)
        if value:
            kwargs[name.lower()] = value
    cap = configured("MAX_LLM_CALLS_PER_DAY")
    kwargs["max_llm_calls_per_day"] = int(float(cap)) if cap else DEMO_DAILY_LLM_CALLS
    return Settings(**kwargs)


def config_fingerprint(settings: Settings) -> str:
    """Identifies the effective upload configuration. The key enters only as a hash; nothing here is displayed."""
    key = settings.google_api_key.get_secret_value() if settings.google_api_key else ""
    parts = (
        settings.llm_provider,
        settings.extract_model,
        settings.chat_model,
        str(settings.max_llm_calls_per_day),
        hashlib.sha256(key.encode()).hexdigest(),
    )
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def redact(text: object) -> str:
    """Error text for the page: never let the API key through, whatever an upstream library put in a message."""
    out = str(text)
    keys = {configured("GOOGLE_API_KEY") or ""}
    try:  # a key that only .env provides (pydantic-settings reads it, os.environ does not have it)
        from_env_file = Settings().google_api_key
        keys.add(from_env_file.get_secret_value() if from_env_file else "")
    except Exception:
        pass
    for key in keys:
        if len(key) >= 8:
            out = out.replace(key, "[redacted]")
    return out


@st.cache_resource(show_spinner=False)
def data_root() -> Path:
    """DATA_DIR from secrets or the environment; otherwise a fresh temporary folder for this server process."""
    explicit = configured("DATA_DIR")
    if explicit:
        root = Path(explicit) / "streamlit-demo"
        root.mkdir(parents=True, exist_ok=True)
        return root
    return Path(tempfile.mkdtemp(prefix="quote-comparator-demo-"))


@st.cache_resource(show_spinner=False)
def sample_container() -> Container:
    """Offline model only: the bundled sample quotes never use Gemini. Database set up at start-up."""
    settings = Settings(data_dir=data_root() / "samples", llm_provider="offline", database_url="")
    return build_container(settings)


def live_container() -> tuple[Container | None, str | None]:
    """The configured provider for uploads, or (None, reason) if it cannot start (e.g. Gemini without a key).

    The settings are read from st.secrets on every run and the container is cached per configuration, so a secrets
    change takes effect on the next run instead of a container built from older (or missing) secrets being reused.
    """
    try:
        settings = live_settings()
    except Exception as exc:
        return None, redact(exc)
    return _live_container(config_fingerprint(settings), settings)


@st.cache_resource(show_spinner=False)
def _live_container(fingerprint: str, _settings: Settings) -> tuple[Container | None, str | None]:
    """Cached by fingerprint; _settings is not hashed (leading underscore), the fingerprint stands for it."""
    if _settings.llm_provider == "offline":
        log.info("streamlit_live_container provider=offline")
        return sample_container(), None  # same model: share the samples container
    try:
        settings = _settings.model_copy(update={"data_dir": data_root() / f"live-{fingerprint[:8]}"})
        container = build_container(settings)
    except Exception as exc:
        return None, redact(exc)
    log.info("streamlit_live_container provider=%s model=%s", settings.llm_provider, settings.extract_model)
    return container, None


def provider_status(live: Container | None) -> str:
    """Non-secret footer line: the model that reads uploads (the sample quotes always use the offline model)."""
    return f"AI provider: {live.deps.llm.name if live is not None else 'offline'}"


def uses_gemini(c: Container | None) -> bool:
    return c is not None and c.settings.llm_provider == "gemini"


# --------------------------------------------------------------------------- styling
CSS = """
<style>
#MainMenu, footer, header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"],
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stAppDeployButton"],
.stDeployButton { display: none !important; }
[data-testid="stAppViewContainer"] {
  background: radial-gradient(900px 500px at 12% -10%, rgba(45,212,191,.16), transparent 60%),
              radial-gradient(700px 480px at 100% 0%, rgba(56,189,248,.08), transparent 60%), #080b13;
}
[data-testid="stMainBlockContainer"], .block-container { max-width: 1080px; padding-top: 2.5rem; }
h1.qc-title { font-size: 2.25rem; font-weight: 700; letter-spacing: -.025em; margin: 0; padding: 0; line-height: 1.15; }
.qc-brand { display: flex; align-items: center; gap: 12px; }
.qc-mark { display: grid; place-items: center; width: 38px; height: 38px; border-radius: 11px; color: #032420;
  background: linear-gradient(140deg, #5eead4, #14b8a6); font-weight: 800; box-shadow: 0 8px 24px -8px rgba(45,212,191,.6); }
.qc-tagline { color: #c6cdda; font-size: 1.15rem; margin: .5rem 0 1.25rem; max-width: 52ch; }
.qc-banner { border: 1px solid rgba(251,191,36,.45); background: rgba(251,191,36,.10); color: #fde68a;
  border-radius: 12px; padding: 10px 14px; font-size: .9rem; margin-bottom: 1.25rem; }
.qc-muted { color: #aab3c5; font-size: .875rem; }
.qc-section { font-size: 1.25rem; font-weight: 650; margin: .25rem 0 .5rem; }
[data-testid="stVerticalBlockBorderWrapper"] { border-radius: 18px !important; background: rgba(255,255,255,.035);
  border-color: rgba(255,255,255,.09) !important; }
.stButton button, .stDownloadButton button { border-radius: 12px; font-weight: 600; }
.stButton button[kind="primary"], .stDownloadButton button[kind="primary"] {
  background: linear-gradient(140deg, #5eead4, #2dd4bf); color: #032420; border: 0; }
.st-key-dl_excel button, .st-key-dl_word button { min-height: 58px; font-size: 1.05rem; font-weight: 700; }
.st-key-ex0 button, .st-key-ex1 button, .st-key-ex2 button { border-radius: 999px; font-weight: 500; font-size: .85rem; }
/* steps */
.qc-steps { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; list-style: none; padding: 0; margin: .5rem 0 0; }
.qc-step { display: flex; flex-direction: column; align-items: center; gap: 8px; color: #aab3c5; font-size: .85rem; text-align: center; }
.qc-dot { width: 26px; height: 26px; border-radius: 50%; border: 2px solid rgba(255,255,255,.16); display: grid; place-items: center; }
.qc-step.done .qc-dot { background: #2dd4bf; border-color: #2dd4bf; color: #032420; font-weight: 800; }
.qc-step.active { color: #e8ecf4; font-weight: 600; }
.qc-step.active .qc-dot { border-color: #2dd4bf; box-shadow: 0 0 0 4px rgba(45,212,191,.18); }
.qc-step.active .qc-dot::after { content: ""; width: 9px; height: 9px; border-radius: 50%; background: #2dd4bf; animation: qcpulse 1.2s infinite; }
@keyframes qcpulse { 50% { opacity: .45; transform: scale(.8); } }
.qc-track { height: 4px; border-radius: 99px; background: rgba(255,255,255,.08); margin-top: 16px; overflow: hidden; }
.qc-fill { height: 100%; background: linear-gradient(90deg, #14b8a6, #5eead4); transition: width .5s; }
.qc-status { text-align: center; color: #c6cdda; margin-top: 10px; }
/* results */
.qc-head { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; flex-wrap: wrap; }
.qc-pill { padding: 4px 12px; border-radius: 99px; font-size: .72rem; font-weight: 650; letter-spacing: .05em;
  text-transform: uppercase; border: 1px solid rgba(251,191,36,.45); color: #fbbf24; background: rgba(251,191,36,.1); }
.qc-rec { border: 1px solid rgba(45,212,191,.35); border-radius: 18px; padding: 18px 20px; margin: 14px 0;
  background: linear-gradient(140deg, rgba(45,212,191,.12), rgba(255,255,255,.03)); }
.qc-eyebrow { font-size: .72rem; font-weight: 650; letter-spacing: .08em; text-transform: uppercase; color: #5eead4; }
.qc-rec-name { font-size: 1.2rem; font-weight: 700; margin: 2px 0 4px; }
.qc-rec p { color: #c6cdda; font-size: .9rem; margin: 0; }
.qc-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 14px; margin: 6px 0 16px; }
.qc-card { border: 1px solid rgba(255,255,255,.09); border-radius: 18px; padding: 18px; background: rgba(255,255,255,.04);
  display: flex; flex-direction: column; gap: 10px; }
.qc-card.rec { border-color: rgba(45,212,191,.7); background: linear-gradient(160deg, rgba(45,212,191,.1), rgba(255,255,255,.035) 55%);
  box-shadow: 0 0 0 1px rgba(45,212,191,.25), 0 22px 48px -20px rgba(45,212,191,.45); }
.qc-card.declined { opacity: .8; }
.qc-name { font-weight: 650; font-size: 1rem; line-height: 1.3; }
.qc-badges { display: flex; flex-wrap: wrap; gap: 6px; min-height: 22px; }
.qc-badge { font-size: .72rem; font-weight: 650; padding: 2px 9px; border-radius: 99px; border: 1px solid rgba(255,255,255,.16); }
.qc-badge.rec { background: #2dd4bf; border-color: #2dd4bf; color: #032420; }
.qc-badge.cheap { border-color: rgba(94,234,212,.5); color: #5eead4; }
.qc-badge.declined { border-color: rgba(252,165,165,.5); color: #fca5a5; background: rgba(248,113,113,.13); }
.qc-label { font-size: .72rem; color: #aab3c5; text-transform: uppercase; letter-spacing: .06em; font-weight: 600; }
.qc-amount { font-size: 1.55rem; font-weight: 700; letter-spacing: -.02em; font-variant-numeric: tabular-nums; }
.qc-amount small { font-size: .85rem; color: #c6cdda; margin-right: 4px; }
.qc-note { font-size: .75rem; color: #fbbf24; }
.qc-fact { font-size: .875rem; } .qc-fact span { display: block; font-size: .75rem; color: #aab3c5; }
.qc-meter { height: 6px; border-radius: 99px; background: rgba(255,255,255,.08); margin-top: 4px; overflow: hidden; }
.qc-meter i { display: block; height: 100%; background: #2dd4bf; }
.qc-yes { color: #4ade80; font-weight: 600; }
.qc-flags { display: flex; flex-wrap: wrap; gap: 6px; }
details.qc-chip { font-size: .75rem; }
details.qc-chip summary { list-style: none; cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
  padding: 3px 10px; border-radius: 99px; border: 1px solid; font-weight: 600; }
details.qc-chip summary::-webkit-details-marker { display: none; }
details.qc-chip summary::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
details.qc-chip.critical summary { color: #fca5a5; border-color: rgba(252,165,165,.5); }
details.qc-chip.warning summary { color: #fbbf24; border-color: rgba(251,191,36,.5); }
details.qc-chip[open] { flex-basis: 100%; }
details.qc-chip p { margin: 6px 0 0; padding: 8px 10px; border-radius: 8px; background: rgba(0,0,0,.3);
  color: #c6cdda; border-left: 3px solid #fbbf24; font-size: .85rem; }
details.qc-chip.critical p { border-left-color: #fca5a5; }
/* citations */
.qc-cites { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
details.qc-cite summary { list-style: none; cursor: pointer; display: inline-flex; gap: 6px; padding: 3px 10px;
  border-radius: 99px; border: 1px solid rgba(255,255,255,.18); background: rgba(0,0,0,.2); font-size: .75rem; font-weight: 600; }
details.qc-cite summary::-webkit-details-marker { display: none; }
details.qc-cite[open] { flex-basis: 100%; }
details.qc-cite[open] summary, details.qc-cite summary:hover { border-color: #2dd4bf; background: rgba(45,212,191,.13); }
.qc-ok { color: #4ade80; } .qc-unverified { color: #fbbf24; }
details.qc-cite blockquote { margin: 6px 0 0; padding: 8px 10px; border-left: 3px solid #2dd4bf; border-radius: 8px;
  background: rgba(0,0,0,.3); font-style: italic; font-size: .85rem; }
details.qc-cite .meta { font-size: .72rem; color: #aab3c5; font-style: normal; display: block; margin-bottom: 2px; }
@media (max-width: 720px) { .qc-steps { grid-template-columns: 1fr; } .qc-step { flex-direction: row; text-align: left; } }
@media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important; } }
</style>
"""  # noqa: E501  (CSS rules read best one per line)


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


# --------------------------------------------------------------------------- processing
def steps_html(step: int, status: str) -> str:
    items = []
    for i, label in enumerate(STEPS):
        state = "done" if i < step else ("active" if i == step else "")
        mark = "&#10003;" if i < step else ""
        current = ' aria-current="step"' if i == step else ""
        items.append(f'<li class="qc-step {state}"{current}><span class="qc-dot">{mark}</span>{esc(label)}</li>')
    width = min(100, step / (len(STEPS) - 1) * 100)
    return (
        f'<ol class="qc-steps">{"".join(items)}</ol>'
        f'<div class="qc-track"><div class="qc-fill" style="width:{width:.0f}%"></div></div>'
        f'<p class="qc-status" role="status">{esc(status)}</p>'
    )


def compare(
    c: Container,
    files: list[tuple[str, bytes]],
    client_name: str,
    building_name: str,
    requirements: ClientRequirements,
    show: Callable[[int, str], None],
) -> Submission:
    """Upload -> process (in a worker thread, so the steps can follow) -> confirm suggested matches -> finalize."""
    show(0, f"Uploading {len(files)} PDFs...")
    sub, stored = application.create_submission(
        c, client_name=client_name, building_name=building_name, requirements=requirements, files=files, actor=ACTOR
    )
    sid = sub.submission_id
    worker = threading.Thread(target=application.process, args=(c, sid, stored), daemon=True)
    worker.start()
    while worker.is_alive():
        read = len(c.deps.quotes.for_submission(sid))
        current = application.get_submission(c, sid)
        if current.flags or current.clause_groups or read >= len(files):
            show(3, "Checking premiums, sums insured and comparability...")
        elif read:
            show(2, f"Extracting figures: {read} of {len(files)} quotes read...")
        else:
            show(1, f"Reading {len(files)} PDFs...")
        time.sleep(0.3)
    worker.join()
    sub = application.get_submission(c, sid)
    if sub.status.value == "needs_review":
        # No review screen in the demo: confirm every suggested clause match, resolve no flags (they stay visible).
        show(4, "Building the comparison, recommendation and reports...")
        groups = {g.group_id: True for g in sub.pending_groups()}
        sub = application.submit_review(c, sid, groups=groups, flags={}, actor=ACTOR, role="reviewer")
    return sub


def run_and_store(
    kind: str,
    c: Container,
    files: list[tuple[str, bytes]],
    client: str,
    building: str,
    requirements: ClientRequirements,
) -> None:
    placeholder = st.empty()

    def show(step: int, status: str) -> None:
        placeholder.markdown(steps_html(step, status), unsafe_allow_html=True)

    try:
        sub = compare(c, files, client, building, requirements, show)
    except Exception as exc:  # bad upload (not a PDF, too large, ...), kill switch, or daily cap
        placeholder.empty()
        st.error(f"The quotes could not be compared: {redact(exc)}")
        return
    if sub.status.value == "failed":
        placeholder.empty()
        st.error(f"Processing failed: {redact(sub.error or 'unknown error')}")
        return
    show(len(STEPS), "Done.")
    st.session_state.update(sid=sub.submission_id, kind=kind, messages=[])
    st.rerun()


# --------------------------------------------------------------------------- results
def gross(s: Any) -> float | None:
    return s.gross_calculated if s.gross_calculated is not None else s.gross_stated


def cheapest_id(snaps: list[Any]) -> str | None:
    quoted = [s for s in snaps if not s.declined and gross(s) is not None]
    if not quoted:
        return None
    currencies = [s.currency for s in quoted]
    main = max(set(currencies), key=currencies.count)
    same = [s for s in quoted if s.currency == main]
    return min(same, key=lambda s: gross(s) or 0).quote_id


def is_recommended(label: str, recommended: str | None) -> bool:
    if not recommended:
        return False
    a, b = label.lower(), recommended.lower()
    return a == b or a.startswith(b) or b.startswith(a)


def flag_chips(flags: list[Any]) -> str:
    chips = []
    for f in flags:
        name = f.code.replace("_", " ").lower()
        sev = f.severity.value
        chips.append(
            f'<details class="qc-chip {sev}" title="{esc(f.message)}"><summary>{esc(name)}</summary>'
            f"<p>{esc(f.message)}</p></details>"
        )
    return f'<div class="qc-flags">{"".join(chips)}</div>' if chips else ""


def card_html(s: Any, flags: list[Any], recommended: str | None, cheapest: str | None) -> str:
    rec = is_recommended(s.label, recommended)
    badges = []
    if rec:
        badges.append('<span class="qc-badge rec">&#9733; AI recommended</span>')
    if cheapest == s.quote_id:
        badges.append('<span class="qc-badge cheap">Cheapest</span>')
    if s.declined:
        badges.append('<span class="qc-badge declined">Declined</span>')
    value = gross(s)
    if s.declined or value is None:
        amount = "No quote" if s.declined else "Not stated"
    else:
        amount = f"<small>{esc(s.currency or '')}</small>{value:,.0f}"
    note = ""
    stated, calculated = s.gross_stated, s.gross_calculated
    if not s.declined and stated is not None and calculated is not None and abs(stated - calculated) >= 1:
        note = f'<span class="qc-note">Quote states {s.gross_stated:,.0f}; figure shown is recalculated</span>'
    facts = ""
    if not s.declined:
        share = s.coverage_provided / s.coverage_total * 100 if s.coverage_total else 0
        terror = '<b class="qc-yes">&#10003; Covered</b>' if s.terrorism_covered else "Not covered"
        facts = (
            f'<div class="qc-fact"><span>Extensions</span>{s.coverage_provided} / {s.coverage_total} provided'
            f'<div class="qc-meter"><i style="width:{share:.0f}%"></i></div></div>'
            f'<div class="qc-fact"><span>Terrorism</span>{terror}</div>'
            f'<div class="qc-fact"><span>Storm deductible</span>{esc(s.storm_deductible or "Not stated")}</div>'
        )
    classes = "qc-card" + (" rec" if rec else "") + (" declined" if s.declined else "")
    return (
        f'<div class="{classes}"><div class="qc-badges">{"".join(badges)}</div>'
        f'<div class="qc-name">{esc(s.label)}</div>'
        f'<div><div class="qc-label">Gross premium</div><div class="qc-amount">{amount}</div>{note}</div>'
        f"{facts}{flag_chips(flags)}</div>"
    )


def render_results(c: Container, sub: Submission) -> None:
    rec = sub.recommendation
    open_flags = [f for f in sub.flags if f.open and f.severity.value in ("critical", "warning")]
    open_flags.sort(key=lambda f: 0 if f.severity.value == "critical" else 1)
    labels = {s.label for s in sub.snapshots}
    general = [f for f in open_flags if not f.insurer or f.insurer not in labels]
    cheapest = cheapest_id(sub.snapshots)
    parts = [
        '<div class="qc-head"><div><div class="qc-section">Comparison</div>'
        f'<div class="qc-muted">{esc(sub.client_name)} &middot; {esc(sub.building_name)}</div></div>'
        '<span class="qc-pill">Draft for broker review</span></div>'
    ]
    if rec:
        parts.append(
            '<div class="qc-rec"><div class="qc-eyebrow">AI draft recommendation</div>'
            f'<div class="qc-rec-name">{esc(rec.recommended_insurer)}</div><p>{esc(rec.executive_summary)}</p></div>'
        )
    if general:
        parts.append(flag_chips(general))
    cards = [
        card_html(
            s, [f for f in open_flags if f.insurer == s.label], rec.recommended_insurer if rec else None, cheapest
        )
        for s in sub.snapshots
    ]
    parts.append(f'<div class="qc-grid">{"".join(cards)}</div>')
    st.markdown("".join(parts), unsafe_allow_html=True)

    left, right = st.columns(2)
    for col, kind, label, ext, mime in (
        (left, "excel", "Download Excel", "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        (
            right,
            "word",
            "Download Word",
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
    ):
        path = sub.outputs.get(kind)
        if path and Path(path).exists():
            name = f"{'Quote_Comparison' if kind == 'excel' else 'Quote_Summary'}_{sub.submission_id}_Draft.{ext}"
            col.download_button(
                label,
                Path(path).read_bytes(),
                file_name=name,
                mime=mime,
                type="primary",
                width="stretch",
                key=f"dl_{kind}",
            )
        else:
            col.caption(f"{label}: not available")


# --------------------------------------------------------------------------- chat
def citations_html(citations: list[dict[str, Any]]) -> str:
    chips = []
    for c in citations:
        ok = bool(c.get("valid"))
        mark = '<b class="qc-ok">&#10003;</b>' if ok else '<b class="qc-unverified">!</b>'
        page = f", p.{c['page']}" if c.get("page") is not None else ""
        meta = ("Verified in the PDF" if ok else "Not verified in the PDF") + (
            f" &middot; {esc(c['section'])}" if c.get("section") else ""
        )
        chips.append(
            f'<details class="qc-cite"><summary>{mark}{esc(c.get("insurer", ""))}{esc(page)}</summary>'
            f'<blockquote><span class="meta">{meta}</span>&ldquo;{esc(c.get("quote", ""))}&rdquo;</blockquote>'
            "</details>"
        )
    return f'<div class="qc-cites">{"".join(chips)}</div>' if chips else ""


def ask(c: Container, sid: str, question: str) -> None:
    question = question.strip()[:1000]
    if not question:
        return
    messages: list[dict[str, Any]] = st.session_state.setdefault("messages", [])
    if st.session_state.get("chat_count", 0) >= CHAT_QUESTIONS_PER_SESSION:
        st.session_state["notice"] = (
            f"This public demo answers up to {CHAT_QUESTIONS_PER_SESSION} questions per session, and you have "
            "reached that limit. Thank you for trying it!"
        )
        return
    if uses_gemini(c) and c.usage.used_today() >= c.settings.max_llm_calls_per_day:
        st.session_state["notice"] = "The demo's daily AI budget is used up. Please try again tomorrow."
        return
    st.session_state["chat_count"] = st.session_state.get("chat_count", 0) + 1
    messages.append({"role": "user", "text": question})
    try:
        answer = application.ask(c, sid, question)
        c.deps.audit.record(
            AuditEvent(
                submission_id=sid,
                actor=ACTOR,
                action="chat_question",
                detail={"question": question, "not_found": answer.not_found},
            )
        )
        messages.append(
            {
                "role": "assistant",
                "text": answer.answer,
                "calculation": answer.calculation,
                "citations": [x.model_dump() for x in answer.citations],
            }
        )
    except Exception as exc:
        messages.append({"role": "assistant", "text": f"Sorry, that did not work: {redact(exc)}", "citations": []})


def render_chat(c: Container, sid: str) -> None:
    with st.container(border=True):
        st.markdown('<div class="qc-section">Ask the quotes</div>', unsafe_allow_html=True)
        st.markdown(
            '<div class="qc-muted">Answers come only from the uploaded quotes. Each source is checked against the PDF '
            "text.</div>",
            unsafe_allow_html=True,
        )
        cols = st.columns(len(EXAMPLE_QUESTIONS))
        for i, (col, q) in enumerate(zip(cols, EXAMPLE_QUESTIONS, strict=True)):
            if col.button(q, key=f"ex{i}", width="stretch"):
                ask(c, sid, q)
        question = st.chat_input("Ask about limits, deductibles, premiums...", key="chat_box")
        if question:
            ask(c, sid, question)
        if st.session_state.get("notice"):
            st.info(st.session_state.pop("notice"))
        for m in st.session_state.get("messages", []):
            with st.chat_message("user" if m["role"] == "user" else "assistant"):
                st.markdown(m["text"])
                if m.get("calculation"):
                    st.caption(f"Calculation: {m['calculation']}")
                if m.get("citations"):
                    st.markdown(citations_html(m["citations"]), unsafe_allow_html=True)


# --------------------------------------------------------------------------- page
def sample_zip() -> bytes:
    folder = Path(application.__file__).parent / "resources" / "demo" / "pdfs"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in SAMPLE_FILES:
            z.write(folder / name, name)
    return buf.getvalue()


def sample_pdfs() -> list[tuple[str, bytes]]:
    folder = Path(application.__file__).parent / "resources" / "demo" / "pdfs"
    return [(n, (folder / n).read_bytes()) for n in SAMPLE_FILES]


def upload_form(live: Container | None, live_error: str | None) -> None:
    with st.container(border=True):
        st.markdown('<div class="qc-section">Try with sample quotes</div>', unsafe_allow_html=True)
        st.markdown(
            '<div class="qc-muted">Four synthetic quotes for one warehouse, read by the built-in demo model '
            "(no AI calls). Must-have cover: Terrorism.</div>",
            unsafe_allow_html=True,
        )
        a, b = st.columns([3, 2])
        sample_clicked = a.button("Try with sample quotes", type="primary", width="stretch", key="sample")
        b.download_button(
            "Download the sample PDFs (zip)",
            sample_zip(),
            file_name="sample_quotes.zip",
            mime="application/zip",
            width="stretch",
            key="sample_zip",
        )
    if sample_clicked:
        run_and_store(
            "sample",
            sample_container(),
            sample_pdfs(),
            SAMPLE_CLIENT,
            SAMPLE_BUILDING,
            ClientRequirements(must_have=["Terrorism"]),
        )
        return

    with st.container(border=True):
        st.markdown('<div class="qc-section">Upload your own quotes</div>', unsafe_allow_html=True)
        if live is None:
            st.warning(f"Uploads are not available right now: {live_error}")
        elif uses_gemini(live):
            st.markdown(
                f'<div class="qc-muted">Read by Gemini ({esc(live.settings.extract_model)}). '
                f"{GEMINI_SUBMISSIONS_PER_SESSION} comparisons per session.</div>",
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<div class="qc-muted">The offline demo model reads only the bundled sample quotes '
                "(use the zip above).</div>",
                unsafe_allow_html=True,
            )
        files = st.file_uploader("Quotation PDFs (2 to 6)", type=["pdf"], accept_multiple_files=True, key="files")
        c1, c2 = st.columns(2)
        client = c1.text_input("Client", SAMPLE_CLIENT, key="client")
        building = c2.text_input("Building", SAMPLE_BUILDING, key="building")
        with st.expander("Client requirements (optional)", expanded=False):
            r1, r2 = st.columns(2)
            budget = r1.number_input(
                "Budget ceiling (gross premium, AED; 0 = none)", min_value=0.0, step=1000.0, key="budget"
            )
            max_aop = r2.number_input("Max AOP deductible (AED; 0 = none)", min_value=0.0, step=1000.0, key="max_aop")
            must = st.pills("Must-have covers", MUST_HAVE_OPTIONS, selection_mode="multi", key="must")
            financed = st.toggle("Property is financed (a loss payee is needed)", key="financed")
        clicked = st.button("Compare quotes", type="primary", width="stretch", key="compare", disabled=live is None)
    if not clicked or live is None:
        return
    if uses_gemini(live):
        if st.session_state.get("gemini_runs", 0) >= GEMINI_SUBMISSIONS_PER_SESSION:
            st.info(
                f"This public demo allows {GEMINI_SUBMISSIONS_PER_SESSION} comparisons with the AI model per session, "
                "and you have used them. The sample quotes above still work."
            )
            return
        if live.usage.used_today() >= live.settings.max_llm_calls_per_day:
            st.info("The demo's daily AI budget is used up. The sample quotes still work; try uploads tomorrow.")
            return
    uploads = files or []
    if not MIN_FILES <= len(uploads) <= MAX_FILES:
        st.error(f"Upload {MIN_FILES} to {MAX_FILES} quotation PDFs to compare (you selected {len(uploads)}).")
        return
    if not client.strip() or not building.strip():
        st.error("Enter the client and building names.")
        return
    if uses_gemini(live):
        st.session_state["gemini_runs"] = st.session_state.get("gemini_runs", 0) + 1
    reqs = ClientRequirements(
        budget_max=budget or None, max_aop_deductible=max_aop or None, must_have=list(must or []), financed=financed
    )
    run_and_store("live", live, [(f.name, f.getvalue()) for f in uploads], client.strip(), building.strip(), reqs)


def main() -> None:
    st.set_page_config(
        page_title="Quote Comparator",
        page_icon=":material/fact_check:",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(
        '<div class="qc-brand"><span class="qc-mark">&#10003;</span><h1 class="qc-title">Quote Comparator</h1></div>'
        '<p class="qc-tagline">Drop in the insurers\' quotations. Get a side-by-side comparison with every figure '
        "traced to its page.</p>"
        f'<div class="qc-banner" role="note">{esc(BANNER)}</div>',
        unsafe_allow_html=True,
    )
    live, live_error = live_container()
    sid, kind = st.session_state.get("sid"), st.session_state.get("kind")
    c = sample_container() if kind == "sample" else live
    if sid and c is not None:
        try:
            sub = application.get_submission(c, sid)
        except Exception:  # data folder reset by a restart
            st.session_state.pop("sid", None)
            st.rerun()
        render_results(c, sub)
        if st.button("Start over with new quotes", key="start_over"):
            for key in ("sid", "kind", "messages"):
                st.session_state.pop(key, None)
            st.rerun()
        render_chat(c, sid)
    else:
        upload_form(live, live_error)
    st.markdown(
        '<p class="qc-muted" style="text-align:center;margin-top:2rem">Draft output for broker review. '
        "Synthetic demo data.</p>"
        f'<p class="qc-muted qc-provider" style="text-align:center">{esc(provider_status(live))}</p>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":  # streamlit run (and AppTest) execute the file as __main__; tests import it
    main()
