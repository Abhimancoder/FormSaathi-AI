"""
Milestone 4.7e2 Automated Security & Frontend Asset Separation Test Suite.

Covers:
  - Static CSS (/app/styles.css) and JS (/app/app.js) extraction and serving.
  - Zero inline <style>, inline <script>, inline style="...", and inline on*= handlers.
  - Self-hosted WOFF2 fonts (Plus Jakarta Sans, JetBrains Mono, Noto Sans Devanagari) with zero external CDN requests.
  - Strict production Content Security Policy without unsafe-inline, unsafe-eval, or wildcard origins.
"""

import os
import re

from fastapi.testclient import TestClient

from app.main import app


FRONTEND_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "frontend")
)


def test_static_assets_served_and_exist():
    client = TestClient(app)

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert '<link rel="stylesheet" href="/app/styles.css">' in r_html.text
    assert '<script src="/app/app.js" defer></script>' in r_html.text

    r_css = client.get("/app/styles.css")
    assert r_css.status_code == 200
    assert "text/css" in r_css.headers.get("content-type", "").lower()

    r_js = client.get("/app/app.js")
    assert r_js.status_code == 200
    assert "javascript" in r_js.headers.get("content-type", "").lower()

    assert os.path.isfile(os.path.join(FRONTEND_DIR, "styles.css"))
    assert os.path.isfile(os.path.join(FRONTEND_DIR, "app.js"))


def test_no_inline_scripts_styles_or_event_handlers_remain():
    with open(os.path.join(FRONTEND_DIR, "index.html"), "r", encoding="utf-8") as f:
        html = f.read()
    with open(os.path.join(FRONTEND_DIR, "app.js"), "r", encoding="utf-8") as f:
        js = f.read()

    assert "<style" not in html.lower()
    assert "<style" not in js.lower()
    assert not re.search(r'\bstyle\s*=\s*["\']', html)
    assert not re.search(r'\bstyle\s*=\s*["\']', js)
    assert "cssText" not in js
    assert not re.search(r'setAttribute\s*\(\s*["\']style["\']', js)
    assert not re.search(r'createElement\s*\(\s*["\']style["\']', js)
    assert "insertAdjacentHTML" not in js
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.IGNORECASE)
    assert not re.search(r"\bon(click|change|submit|input|keydown|keyup|load|error)=", html, re.IGNORECASE)
    assert not re.search(r"\bon(click|change|submit|input|keydown|keyup|load|error)=", js, re.IGNORECASE)


def test_generated_css_classes_exist_in_stylesheet_and_api_hooks_intact():
    with open(os.path.join(FRONTEND_DIR, "index.html"), "r", encoding="utf-8") as f:
        html = f.read()
    with open(os.path.join(FRONTEND_DIR, "app.js"), "r", encoding="utf-8") as f:
        js = f.read()
    with open(os.path.join(FRONTEND_DIR, "styles.css"), "r", encoding="utf-8") as f:
        css = f.read()

    used_static = set(re.findall(r"\bfs-s-\d+\b", html))
    used_dynamic = set(re.findall(r"\bfs-d-\d+\b", js))
    assert len(used_static) >= 80
    assert len(used_dynamic) >= 30

    for cls in sorted(used_static | used_dynamic | {"fs-draft-row", "fs-draft-actions", "fs-btn-xs"}):
        assert f".{cls}" in css, f"Missing CSS class .{cls} in styles.css"

    for hook in (
        "/api/upload",
        "/api/chat",
        "/api/forms/analyze",
        "/api/forms/guidance/step/current",
        "/api/forms/guidance/confirm-step",
        "/api/forms/draft/update-field",
        "/api/forms/draft/generate",
        "promptChecklistUpload",
        "toggleTaskCompletion",
    ):
        assert hook in js


def test_self_hosted_fonts_and_zero_external_cdn_links():
    with open(os.path.join(FRONTEND_DIR, "index.html"), "r", encoding="utf-8") as f:
        html = f.read()
    with open(os.path.join(FRONTEND_DIR, "styles.css"), "r", encoding="utf-8") as f:
        css = f.read()
    with open(os.path.join(FRONTEND_DIR, "app.js"), "r", encoding="utf-8") as f:
        js = f.read()

    for content in (html, css, js):
        assert "fonts.googleapis.com" not in content
        assert "fonts.gstatic.com" not in content

    for family in ("Plus Jakarta Sans", "JetBrains Mono", "Noto Sans Devanagari"):
        assert f"font-family: '{family}'" in css

    font_urls = re.findall(r"url\('(/app/fonts/[^']+\.woff2)'\)", css)
    assert len(font_urls) >= 13

    client = TestClient(app)
    for url_path in font_urls:
        rel = url_path.replace("/app/", "").replace("/", os.sep)
        disk_path = os.path.join(FRONTEND_DIR, rel)
        assert os.path.isfile(disk_path), f"Missing font file: {disk_path}"
        r_font = client.get(url_path)
        assert r_font.status_code == 200
        assert len(r_font.content) > 1000


def test_production_strict_csp_and_dev_compatibility(monkeypatch):
    client = TestClient(app)

    # Production strict CSP
    monkeypatch.setenv("ENV", "production")
    r_prod = client.get("/")
    assert r_prod.status_code == 200
    csp = r_prod.headers.get("Content-Security-Policy", "")

    for directive in (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "font-src 'self'",
        "img-src 'self' data: blob:",
        "frame-src 'self' blob:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "frame-ancestors 'none'",
        "form-action 'self'",
    ):
        assert directive in csp

    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert "*" not in csp
    assert r_prod.headers.get("X-Content-Type-Options") == "nosniff"
    assert r_prod.headers.get("X-Frame-Options") == "DENY"
    assert "max-age=31536000" in r_prod.headers.get("Strict-Transport-Security", "")

    # Development compatibility preserved
    monkeypatch.setenv("ENV", "development")
    r_dev = client.get("/")
    assert r_dev.status_code == 200
    assert r_dev.headers.get("Content-Security-Policy") == "frame-ancestors 'none'"
