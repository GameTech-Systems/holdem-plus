"""The look of the four pages comes from one file, static/tokens.css: no page brings a colour or a text size of its own,
and each of the three looks (Daylight, Felt and Night) is complete and easy to read."""

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).parent / "static"
PAGES = ("index.html", "analytics.html", "strategy.html", "operator.html")
SHEETS = ("shared.css", "style.css")
SCRIPTS = ("app.js", "views.js", "panels.js", "look.js")
STARTS_WITH = {"index.html": "felt", "analytics.html": "daylight", "strategy.html": "daylight", "operator.html": "daylight"}


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _no_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _styles(name: str) -> str:
    """The CSS of a stylesheet, or everything inside a page's <style> blocks and style="..." attributes."""
    text = _read(name)
    if name.endswith(".css"):
        return _no_comments(text)
    blocks = re.findall(r"<style>(.*?)</style>", text, flags=re.S)
    return _no_comments("\n".join(blocks + [f"{{{a}}}" for a in re.findall(r'style="([^"]*)"', text)]))


TOKENS = _no_comments(_read("tokens.css"))


def _values(block: str) -> dict:
    return {name: value.strip() for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", block)}


def _looks() -> dict:
    """The names each look sets. Daylight is the first :root block; the other two replace some of it."""
    looks = {"daylight": _values(re.search(r":root \{(.*?)\n\}", TOKENS, flags=re.S).group(1))}
    for name, block in re.findall(r':root\[data-look="(\w+)"\] \{(.*?)\n  \}', TOKENS, flags=re.S):
        looks[name] = _values(block)
    return looks


# ---------- where the look comes from ----------

@pytest.mark.parametrize("page", PAGES)
def test_page_loads_the_shared_look_first(page):
    text = _read(page)
    head = text[: text.index("</head>")]
    found = re.findall(r'<link rel="stylesheet"[^>]*>|<style>|<script src="[^"]*"></script>', head)
    assert found[:2] == ['<link rel="stylesheet" href="tokens.css">', '<link rel="stylesheet" href="shared.css">']
    # Not deferred: the visitor's look has to be there before the page is drawn.
    assert '<script src="look.js"></script>' in found
    assert re.search(r"<html[^>]*>", text).group().count('data-look="felt"') == (STARTS_WITH[page] == "felt")
    assert text.count("<look-settings></look-settings>") == 1


@pytest.mark.parametrize("name", PAGES + SHEETS)
def test_colours_and_text_sizes_are_named(name):
    css = _styles(name)
    assert re.findall(r"#[0-9a-fA-F]{3,8}\b(?=[^{}]*[;}])|rgba?\(\s*\d[^)]*\)|hsla?\([^)]*\)", css) == []
    # Named, or a part of the text around it (em), down to a floor of 15px.
    sizes = re.findall(r"(?:font-size|font):\s*([^;}]+)", css)
    assert [s for s in sizes if "var(--size-" not in s and not re.fullmatch(r"inherit|[\d.]+em|max\(15px, [\d.]+em\)|(\S+ )?1em/1 .*", s)] == []


def test_every_name_is_defined_and_used():
    everything = {name: _no_comments(_read(name)) for name in PAGES + SHEETS + SCRIPTS + ("tokens.css",)}
    text = "\n".join(everything.values())
    defined = set(re.findall(r"(--[\w-]+):", TOKENS))
    local = set(re.findall(r"(--[\w-]+):", "\n".join(t for n, t in everything.items() if n != "tokens.css")))
    used = set(re.findall(r"(--[\w-]+)(?![\w-]*:)(?=[^\w-])", re.sub(r"--[\w-]+:", "", text)))
    built = {n for n in defined if n.startswith("--heat-")}  # put together in the Strategy Guide's script
    assert set(re.findall(r"var\((--[\w-]+)\)", text)) - defined - local == set()
    assert defined - used - built == set()


def test_the_looks_replace_the_same_names_and_print_uses_none_of_them():
    looks = _looks()
    assert set(looks) == {"daylight", "felt", "night"}
    assert set(looks["felt"]) == set(looks["night"])
    assert set(looks["felt"]) < set(looks["daylight"])
    # Paper is white: the dark looks are for screens only.
    outside = re.sub(r"@media screen \{.*?\n\}", "", TOKENS, flags=re.S)
    assert "data-look" not in outside


def test_fonts_come_from_this_site_with_their_licences():
    faces = re.findall(r"@font-face \{[^}]*font-family: \"?([\w ]+)\"?;[^}]*url\(([^)]+)\)", TOKENS)
    assert len(faces) == TOKENS.count("@font-face")
    for family, file in faces:
        assert (STATIC / file).is_file(), file
        licence = "LICENSE-" + family.removesuffix(" Semi Condensed").lower().replace(" ", "-")
        assert "SIL Open Font License" in _read(f"fonts/{licence}"), licence
    for name in PAGES + SHEETS + ("tokens.css",):
        assert re.findall(r'(?:url\(|<link[^>]*href="|src=")\s*https?://', _read(name)) == [], name


# ---------- contrast ----------

def _contrast(a: str, b: str) -> float:
    def light(colour):
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _blend(over: str, strength: float, under: str) -> str:
    top = [int(n) for n in over.split(",")]
    base = [int(under[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(strength * t + (1 - strength) * u):02x}" for t, u in zip(top, base))


@pytest.mark.parametrize("look", ("daylight", "felt", "night"))
def test_every_look_has_enough_contrast(look):
    looks = _looks()
    c = {**looks["daylight"], **looks[look]}
    text_on = [(t, on) for t in ("--text", "--muted") for on in ("--bg", "--panel", "--panel-2", "--felt")]
    text_on += [("--accent", "--bg"), ("--accent", "--panel"), ("--on-accent", "--accent"), ("--bg", "--text")]
    text_on += [("--card-black", "--card-face"), ("--card-red", "--card-face")]
    text_on += [("--card-blue", "--card-face"), ("--card-green", "--card-face")]
    text_on += [(f"--tier-{n}-text", f"--tier-{n}") for n in range(1, 5)]
    low = {pair: round(_contrast(c[pair[0]], c[pair[1]]), 2) for pair in text_on}
    assert {pair: ratio for pair, ratio in low.items() if ratio < 4.5} == {}
    # Parts of a picture need 3 to 1: bars, and the light against the felt.
    for mark in ("--series-table", "--series-plus", "--series-holdem"):
        assert _contrast(c[mark], c["--panel"]) >= 3, mark
    # The outline is all that shows where a quiet button or a field is.
    for under in ("--bg", "--panel", "--panel-2"):
        assert _contrast(c["--edge"], c[under]) >= 3, under
    # The Strategy Guide's percentages, on the strongest colour it puts behind them.
    for heat in ("--heat-up", "--heat-down"):
        assert _contrast(c["--text"], _blend(c[heat], 0.85, c["--panel"])) >= 4.5, heat
