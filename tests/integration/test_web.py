"""The single-page web app: served at /, assets under /static, self-contained, and in step with the API."""

from __future__ import annotations

import html
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from tools import page_flow

from quote_comparator.api.main import WEB_DIR, create_app
from quote_comparator.bootstrap import Container, get_container

ASSETS = {"/static/app.css": "text/css", "/static/app.js": "text/javascript"}
# The only absolute URL allowed: the SVG namespace in the inline favicon (an identifier, never fetched).
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
EXTERNAL = re.compile(r"(?:https?:)?//[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.IGNORECASE)


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    api = create_app()
    api.dependency_overrides[get_container] = lambda: container
    with TestClient(api) as c:
        yield c


def test_root_serves_the_page_with_a_strict_content_security_policy(client: TestClient) -> None:
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "<title>Quote Comparator</title>" in r.text
    csp = r.headers["content-security-policy"]
    for directive in ("default-src 'self'", "script-src 'self'", "style-src 'self'", "connect-src 'self'"):
        assert directive in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "/" not in client.get("/openapi.json").json()["paths"]  # the page is not part of the API contract


def test_assets_are_served_with_their_content_types(client: TestClient) -> None:
    page = client.get("/").text
    referenced = set(re.findall(r'(?:src|href)="(/static/[^"?]+)', page))
    assert referenced == set(ASSETS)  # one CSS and one JS file, and nothing else to load
    for path, kind in ASSETS.items():
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["content-type"].startswith(kind), r.headers["content-type"]
        assert len(r.content) > 1000
    assert client.get("/static/missing.js").status_code == 404
    assert client.get("/static/../index.html").status_code == 404


def test_docs_and_health_are_kept(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200
    assert client.get("/health").json()["status"] == "ok"


def test_page_loads_nothing_from_other_origins(client: TestClient) -> None:
    for path in ("/", *ASSETS):
        text = client.get(path).text
        found = [m for m in EXTERNAL.findall(text.replace(SVG_NAMESPACE, "")) if m]
        assert not found, f"{path} refers to {found}"
        assert "@import" not in text and "<iframe" not in text
    # no inline script or style element: both would be blocked by the policy above
    page = client.get("/").text
    assert re.search(r"<script(?![^>]*\bsrc=)", page) is None
    assert "<style" not in page and " style=" not in page and "onclick=" not in page.lower()


def test_page_uses_only_existing_endpoints(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    used = {
        "/submissions": "post",
        "/submissions/{submission_id}": "get",
        "/submissions/{submission_id}/quotes": "get",
        "/submissions/{submission_id}/review": "post",
        "/submissions/{submission_id}/retry": "post",
        "/submissions/{submission_id}/files/{kind}": "get",
        "/submissions/{submission_id}/chat": "post",
    }
    for path, method in used.items():
        assert method in paths.get(path, {}), f"{method.upper()} {path} is not in the API"
    js = (WEB_DIR / "static" / "app.js").read_text("utf-8")
    for fragment in ('"/submissions"', '"/quotes"', '"/review"', '"/retry"', '"/chat"', '"/files/"'):
        assert fragment in js


def test_python_mirror_of_the_page_is_in_step_with_it() -> None:
    """tools/page_flow.py repeats the page's calls in the e2e test: same identity, defaults and example questions."""
    js = (WEB_DIR / "static" / "app.js").read_text("utf-8")
    page = html.unescape((WEB_DIR / "index.html").read_text("utf-8"))
    identity = re.search(r"var IDENTITY = \{ \"X-User\": \"([^\"]+)\", \"X-Role\": \"([^\"]+)\" \}", js)
    assert identity and identity.groups() == (page_flow.IDENTITY["X-User"], page_flow.IDENTITY["X-Role"])
    assert re.findall(r'<button class="example" type="button">([^<]+)</button>', page) == list(
        page_flow.EXAMPLE_QUESTIONS
    )
    assert f'value="{page_flow.DEMO_CLIENT}"' in page
    assert f'value="{page_flow.DEMO_BUILDING}"' in page
    done = re.search(r"var DONE = \{([^}]*)\}", js)
    assert done and set(re.findall(r"(\w+): true", done.group(1))) == page_flow.DONE


def test_web_files_live_inside_the_package() -> None:
    import quote_comparator

    package = WEB_DIR.parent
    assert package == __import__("pathlib").Path(quote_comparator.__file__).resolve().parent
    assert {p.relative_to(WEB_DIR).as_posix() for p in WEB_DIR.rglob("*") if p.is_file()} == {
        "index.html",
        "static/app.css",
        "static/app.js",
    }
