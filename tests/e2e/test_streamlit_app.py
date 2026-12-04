"""The Streamlit Community Cloud demo (streamlit_app.py), driven with Streamlit's AppTest.

Configuration is passed as AppTest secrets (they take precedence over .env), so these tests never use a real API
key or make a Gemini call: Gemini tests use a fake key and stop before any request is made.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from quote_comparator import application

pytestmark = pytest.mark.slow

APP = str(Path(__file__).resolve().parents[2] / "streamlit_app.py")
FAKE_KEY = "fake-key-for-tests-0123456789"
BANNER = "Live demo - upload synthetic quotes only, never real client documents. Data resets when the app restarts."


@pytest.fixture(autouse=True)
def _fresh_caches() -> Iterator[None]:
    st.cache_resource.clear()  # each test gets its own data folder and containers
    yield
    st.cache_resource.clear()


def app(tmp_path: Path, **secrets: object) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=180)
    at.secrets["DATA_DIR"] = str(tmp_path)
    at.secrets["LLM_PROVIDER"] = "offline"
    for key, value in secrets.items():
        at.secrets[key] = value
    return at


def text(at: AppTest) -> str:
    """Everything the page shows as text."""
    parts = [e.value for kind in ("markdown", "caption", "info", "warning", "error", "success") for e in at.get(kind)]
    parts += [b.label for b in at.button] + [d.label for d in at.get("download_button")]
    return "\n".join(str(p) for p in parts)


def b1_pdfs(n: int = 3) -> list[tuple[str, bytes, str]]:
    files = application.demo_files()["Building 1 - Al Quoz Warehouse & Showroom"]
    return [(name, data, "application/pdf") for name, data in files[:n]]


def test_page_renders_header_banner_samples_and_upload_without_sidebar(tmp_path: Path) -> None:
    at = app(tmp_path).run()
    assert not at.exception
    page = text(at)
    assert "Quote Comparator" in page and BANNER in page
    assert {b.label for b in at.button} == {"Try with sample quotes", "Compare quotes"}
    assert [d.label for d in at.get("download_button")] == ["Download the sample PDFs (zip)"]
    assert len(at.get("file_uploader")) == 1
    assert [t.label for t in at.text_input] == ["Client", "Building"]
    assert at.expander[0].label == "Client requirements (optional)"
    assert len(at.sidebar.children) == 0  # no sidebar, no identity fields
    assert "#MainMenu" in page and "footer" in page  # Streamlit's menu and footer are hidden


def test_sample_quotes_produce_results_downloads_and_a_cited_answer(tmp_path: Path) -> None:
    # A fake Gemini key for uploads: the samples must still use the offline model (a real call would fail)
    at = app(tmp_path, LLM_PROVIDER="gemini", GOOGLE_API_KEY=FAKE_KEY).run()
    at.button(key="sample").click().run()
    assert not at.exception and not at.error, [e.value for e in at.error]
    page = text(at)
    for insurer in ("Dune Line", "Falcon Crest", "Oasis Shield", "Saffron Coast"):
        assert insurer in page
    assert "AI recommended" in page and "Cheapest" in page
    assert 'class="qc-chip critical"' in page and "premium mismatch" in page  # open flag shown as a chip
    downloads = {d.label: d for d in at.get("download_button")}
    assert set(downloads) == {"Download Excel", "Download Word"}
    for d in downloads.values():
        assert d.proto.type == "primary"

    at.chat_input(key="chat_box").set_value("What is the flood deductible for Dune Line?").run()
    assert not at.exception
    answers = [m for m in at.chat_message if m.name == "assistant"]
    assert len(answers) == 1
    body = "\n".join(e.value for e in answers[0].markdown)
    assert "5% of loss" in body and "25,000" in body
    assert 'class="qc-cite"' in body and "Verified in the PDF" in body and "p.1" in body

    at.button(key="ex0").click().run()  # an example question
    assert len([m for m in at.chat_message if m.name == "assistant"]) == 2
    assert at.session_state["chat_count"] == 2


def test_upload_flow_with_the_offline_model(tmp_path: Path) -> None:
    at = app(tmp_path).run()
    at.get("file_uploader")[0].set_value(b1_pdfs(3)).run()
    at.button(key="compare").click().run()
    assert not at.exception and not at.error, [e.value for e in at.error]
    assert at.session_state["kind"] == "live"
    assert {d.label for d in at.get("download_button")} == {"Download Excel", "Download Word"}


def test_upload_needs_two_to_six_pdfs(tmp_path: Path) -> None:
    at = app(tmp_path).run()
    at.button(key="compare").click().run()
    assert any("Upload 2 to 6 quotation PDFs" in e.value for e in at.error)
    at.get("file_uploader")[0].set_value(b1_pdfs(1)).run()
    at.button(key="compare").click().run()
    assert any("you selected 1" in e.value for e in at.error)
    assert "sid" not in at.session_state


def test_chat_limit_per_session(tmp_path: Path) -> None:
    at = app(tmp_path).run()
    at.button(key="sample").click().run()
    at.session_state["chat_count"] = 20
    at.chat_input(key="chat_box").set_value("Which quote is cheapest?").run()
    assert any("up to 20 questions per session" in i.value for i in at.info)
    assert not at.chat_message  # the question was not sent


def test_gemini_submission_limit_per_session(tmp_path: Path) -> None:
    at = app(tmp_path, LLM_PROVIDER="gemini", GOOGLE_API_KEY=FAKE_KEY)
    at.session_state["gemini_runs"] = 3
    at.run()
    at.button(key="compare").click().run()
    assert any("3 comparisons with the AI model per session" in i.value for i in at.info)
    assert "sid" not in at.session_state


def test_daily_cap_defaults_low_and_stops_uploads_when_reached(tmp_path: Path) -> None:
    at = app(tmp_path, LLM_PROVIDER="gemini", GOOGLE_API_KEY=FAKE_KEY, MAX_LLM_CALLS_PER_DAY=0).run()
    at.button(key="compare").click().run()
    assert any("daily AI budget is used up" in i.value for i in at.info)
    assert "sid" not in at.session_state

    import streamlit_app  # importing does not run the page (main() runs only as __main__)

    assert streamlit_app.DEMO_DAILY_LLM_CALLS == 60
    assert streamlit_app.GEMINI_SUBMISSIONS_PER_SESSION == 3 and streamlit_app.CHAT_QUESTIONS_PER_SESSION == 20


def test_error_text_is_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    import streamlit_app

    monkeypatch.setenv("GOOGLE_API_KEY", FAKE_KEY)
    assert (
        streamlit_app.redact(f"400 Bad Request for url ...?key={FAKE_KEY}")
        == "400 Bad Request for url ...?key=[redacted]"
    )


def test_secrets_are_never_displayed(tmp_path: Path) -> None:
    at = app(tmp_path, LLM_PROVIDER="gemini", GOOGLE_API_KEY=FAKE_KEY).run()
    assert FAKE_KEY not in text(at)
    assert "Gemini" in text(at)  # the provider is shown, the key is not


def test_error_text_hides_a_key_that_only_dotenv_provides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import streamlit_app

    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # Settings reads .env from the working directory
    (tmp_path / ".env").write_text(f"GOOGLE_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    assert FAKE_KEY not in streamlit_app.redact(f"failed: key={FAKE_KEY}")


GEMINI_SECRETS = {
    "LLM_PROVIDER": "gemini",
    "GOOGLE_API_KEY": FAKE_KEY,
    "EXTRACT_MODEL": "gemini-test-extract",
    "CHAT_MODEL": "gemini-test-chat",
    "MAX_LLM_CALLS_PER_DAY": 7,  # a TOML integer, as on Streamlit Cloud
}


def test_gemini_in_secrets_is_used_for_uploads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """LLM_PROVIDER="gemini" in st.secrets: uploads are read by Gemini with every secret applied, never offline."""
    from quote_comparator.adapters import llm

    seen: list[llm.GeminiModel] = []

    def fake_extract(self: llm.GeminiModel, document: object, feedback: str | None = None) -> object:
        seen.append(self)  # stop before any network call
        raise llm.LLMError("fake gemini extraction")

    monkeypatch.setattr(llm.GeminiModel, "extract_quote", fake_extract)
    at = app(tmp_path, **GEMINI_SECRETS).run()
    assert not at.exception
    page = text(at)
    assert "AI provider: gemini" in page and FAKE_KEY not in page
    assert "Read by Gemini (gemini-test-extract)" in page

    at.get("file_uploader")[0].set_value(b1_pdfs(2)).run()
    at.button(key="compare").click().run()
    assert not at.exception
    assert seen, "uploads did not reach the Gemini model"
    assert {m.extract_model for m in seen} == {"gemini-test-extract"} and seen[0].chat_model == "gemini-test-chat"
    errors = " ".join(e.value for e in at.error)
    assert "Offline demo mode" not in errors and FAKE_KEY not in errors
    assert at.session_state["gemini_runs"] == 1


def test_samples_stay_offline_when_gemini_is_configured(tmp_path: Path) -> None:
    at = app(tmp_path, **GEMINI_SECRETS).run()
    at.button(key="sample").click().run()  # a real Gemini call with the fake key would fail
    assert not at.exception and not at.error, [e.value for e in at.error]
    assert at.session_state["kind"] == "sample"


def test_footer_shows_offline_without_gemini(tmp_path: Path) -> None:
    at = app(tmp_path).run()
    assert "AI provider: offline" in text(at)


def test_a_secrets_change_takes_effect_without_a_restart(tmp_path: Path) -> None:
    """The live container is cached per configuration, not built once from the secrets of the first run."""
    at = app(tmp_path).run()
    assert "AI provider: offline" in text(at)
    for key, value in GEMINI_SECRETS.items():
        at.secrets[key] = value
    at.run()
    assert "AI provider: gemini" in text(at)


def test_live_settings_apply_every_secret_with_its_type(monkeypatch: pytest.MonkeyPatch) -> None:
    import streamlit_app
    from pydantic import SecretStr

    values = {k: str(v) for k, v in GEMINI_SECRETS.items()} | {"LLM_PROVIDER": " Gemini "}
    monkeypatch.setattr(streamlit_app, "secret_values", lambda: {k: v.strip() for k, v in values.items()})
    settings = streamlit_app.live_settings()
    assert settings.llm_provider == "gemini"
    assert isinstance(settings.google_api_key, SecretStr) and settings.google_api_key.get_secret_value() == FAKE_KEY
    assert (settings.extract_model, settings.chat_model) == ("gemini-test-extract", "gemini-test-chat")
    assert settings.max_llm_calls_per_day == 7 and isinstance(settings.max_llm_calls_per_day, int)
    assert FAKE_KEY not in streamlit_app.config_fingerprint(settings)
