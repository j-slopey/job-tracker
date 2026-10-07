from __future__ import annotations

from jobtracker.render import render_markdown


def test_raw_html_is_escaped():
    html = render_markdown("<script>alert(1)</script>")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_inline_html_is_escaped():
    html = render_markdown("hi <img src=x onerror=alert(1)> there")
    assert "<img" not in html


def test_javascript_link_is_plain_text_without_stray_close():
    html = render_markdown("[x](javascript:alert(1))")
    assert "href" not in html.lower()
    assert "</a>" not in html
    assert "x" in html


def test_other_schemes_are_text_only_with_balanced_tags():
    for url in (
        "data:text/html,hi",
        "vbscript:x",
        "file:///etc/passwd",
        "mailto:a@b.c",
        "JaVaScRiPt:alert(1)",
    ):
        html = render_markdown(f"before [**bold** label](<{url}>) after")
        assert "<a" not in html and "</a>" not in html, url
        assert "<strong>bold</strong> label" in html, url
        assert html.count("<a") == html.count("</a>")


def test_unsafe_link_next_to_safe_link_keeps_safe_one_intact():
    html = render_markdown("[bad](mailto:a@b.c) and [good](https://a.com)")
    assert html.count("<a ") == 1 and html.count("</a>") == 1
    assert 'href="https://a.com"' in html


def test_https_link_opens_in_new_tab():
    html = render_markdown("[x](https://a.com)")
    assert 'href="https://a.com"' in html
    assert 'target="_blank"' in html
    assert 'rel="noopener noreferrer"' in html


def test_http_and_protocol_relative_links_get_target_and_rel():
    for url in ("http://a.com", "//a.com/x"):
        html = render_markdown(f"[x]({url})")
        assert 'target="_blank"' in html and 'rel="noopener noreferrer"' in html, url


def test_relative_and_anchor_links_stay_plain_links():
    html = render_markdown("[a](#top) [b](docs/x.md)")
    assert 'href="#top"' in html and 'href="docs/x.md"' in html
    assert "target=" not in html
    assert html.count("</a>") == 2


def test_gfm_table_renders_table():
    html = render_markdown("| a | b |\n|---|---|\n| 1 | 2 |\n")
    assert "<table>" in html and "<th>a</th>" in html and "<td>2</td>" in html


def test_strikethrough_and_no_linkify():
    html = render_markdown("~~gone~~ see https://a.com")
    assert "<s>gone</s>" in html
    assert "<a" not in html
