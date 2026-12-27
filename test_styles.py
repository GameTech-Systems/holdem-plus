"""The look of the four pages comes from one file, static/tokens.css: no page brings a colour or a text size of its own."""

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).parent / "static"
PAGES = ("index.html", "analytics.html", "strategy.html", "operator.html")
SCRIPTS = ("app.js", "views.js", "panels.js")


def _no_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _styles(name: str) -> str:
    """The CSS of a stylesheet, or everything inside a page's <style> blocks and style="..." attributes."""
    text = (STATIC / name).read_text(encoding="utf-8")
    if name.endswith(".css"):
        return _no_comments(text)
    blocks = re.findall(r"<style>(.*?)</style>", text, flags=re.S)
    return _no_comments("\n".join(blocks + [f"{{{a}}}" for a in re.findall(r'style="([^"]*)"', text)]))


@pytest.mark.parametrize("page", PAGES)
def test_page_loads_the_shared_settings_first(page):
    text = (STATIC / page).read_text(encoding="utf-8")
    assert re.search(r'<link rel="stylesheet"[^>]*>|<style>', text).group() == '<link rel="stylesheet" href="tokens.css">'


@pytest.mark.parametrize("name", PAGES + ("style.css",))
def test_colours_and_text_sizes_are_named(name):
    css = _styles(name)
    assert re.findall(r"#[0-9a-fA-F]{3,8}\b(?=[^{}]*[;}])|rgba?\(\s*\d[^)]*\)|hsla?\([^)]*\)", css) == []
    assert [size for size in re.findall(r"font-size:\s*([^;}]+)", css) if not size.startswith("var(--size-")] == []


def test_every_name_is_defined_and_used():
    defined = set(re.findall(r"(--[\w-]+):", _no_comments((STATIC / "tokens.css").read_text(encoding="utf-8"))))
    everything = "\n".join((STATIC / f).read_text(encoding="utf-8") for f in PAGES + SCRIPTS + ("style.css", "tokens.css"))
    used = set(re.findall(r"var\((--[\w-]+)\)", everything))
    # Two are put together in the pages' scripts: the chart's heat colours and the stats page's three bars.
    built = {n for n in defined if n.startswith("--heat-") or n.startswith("--s-")}
    assert used - defined == set()
    assert defined - used - built == set()
