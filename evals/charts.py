"""Draw the README's charts as SVG files, one light and one dark version of each. Needs no extra packages.

    uv run python evals/charts.py

The numbers are the published ones in docs/RESULTS.md and docs/architecture/GUARDRAILS-SPEC.md; a test checks that they still agree.
"""

from __future__ import annotations

import sys
from html import escape
from pathlib import Path

from labelproof.scoring import wilson

OUT = Path(__file__).parent.parent / "docs/images"
LIGHT = {"bg": "#ffffff", "ink": "#191919", "soft": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2", "muted": "#c2c2c2",
         "a": "#257de0", "b": "#f47230", "c": "#00b894"}
DARK = {"bg": "#191919", "ink": "#efefef", "soft": "#9c9c9c", "grid": "#303030", "axis": "#474747", "muted": "#6b6b6b",
        "a": "#338ced", "b": "#e76624", "c": "#00a888"}
FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif"
W, LEFT, RIGHT = 800, 250, 770

# name, note, released in full, released without doses, held back, released with a wrong value
RUNS = [
    ("Main benchmark", "small model, 150 labels", 63, 25, 62, 6),
    ("Same 50 labels", "small model", 18, 11, 21, 1),
    ("Same 50 labels", "larger model", 19, 8, 23, 2),
    ("After the new rules", "small model, 40 other labels", 11, 6, 23, 1),
]
# planted error, (caught, planted) under the old rules, the same under the new ones
FAULTS = [
    ("12 other kinds", "such as mg instead of mcg", None, None),
    ("A whole product left out", "", (358, 370), (353, 365)),
    ("Wrong company", "", (46, 1054), (1053, 1053)),
    ("Real quote, wrong fact", "", (1099, 1876), (1152, 1871)),
    ("One strength left out", "", (0, 398), (0, 393)),
]


def text(x: float, y: float, s: str, fill: str, size: int = 14, anchor: str = "start", weight: int = 400) -> str:
    return f'<text x="{x:.1f}" y="{y:.1f}" fill="{fill}" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}">{escape(s)}</text>'


def page(c: dict, height: int, title: str, sub: str, body: list[str]) -> str:
    head = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {height}" width="{W}" height="{height}" role="img" font-family="{FONT}">',
            f"<title>{escape(title)}</title>", f'<rect width="{W}" height="{height}" rx="8" fill="{c["bg"]}"/>',
            text(24, 34, title, c["ink"], 18, weight=600), text(24, 57, sub, c["soft"])]
    return "\n".join([*head, *body, "</svg>"]) + "\n"


def bar(x0: float, x1: float, y: float, h: float, fill: str) -> str:
    """A bar from a baseline: square there, rounded at the end that carries the value."""
    r = min(4, x1 - x0)
    return f'<path d="M{x0:.1f} {y}H{x1 - r:.1f}q{r} 0 {r} {r}V{y + h - r}q0 {r} -{r} {r}H{x0:.1f}Z" fill="{fill}"/>'


def names(y: float, name: str, note: str, c: dict) -> list[str]:
    return [text(24, y - (3 if note else -5), name, c["ink"], weight=600)] + ([text(24, y + 15, note, c["soft"], 12)] if note else [])


def key(items: list[tuple[str, str]], y: float, c: dict) -> list[str]:
    out, x = [], 24.0
    for colour, label in items:
        out += [f'<rect x="{x:.1f}" y="{y - 11}" width="12" height="12" rx="3" fill="{colour}"/>', text(x + 18, y, label, c["soft"], 13)]
        x += 18 + 7.2 * len(label) + 22
    return out


def outcomes(c: dict) -> str:
    body = key([(c["a"], "Released in full"), (c["b"], "Released without doses, and marked so"), (c["c"], "Held back for a person")], 88, c)
    goal = LEFT + 0.8 * (RIGHT - LEFT)
    for i, (name, note, *parts) in enumerate(r[:5] for r in RUNS):
        y, x, total = 138 + i * 54, float(LEFT), sum(parts)
        body += names(y + 12, name, note, c)
        for n, colour in zip(parts, (c["a"], c["b"], c["c"]), strict=True):
            w = n / total * (RIGHT - LEFT)
            body += [f'<rect x="{x:.1f}" y="{y}" width="{w - 2:.1f}" height="28" rx="4" fill="{colour}"/>',
                     text(x + 8, y + 19, f"{100 * n / total:.1f}".removesuffix(".0") + "%", "#ffffff", 13, weight=600)]
            x += w
    end = 138 + len(RUNS) * 54 - 18
    body += [f'<line x1="{goal:.1f}" x2="{goal:.1f}" y1="126" y2="{end}" stroke="{c["ink"]}" stroke-width="2" stroke-dasharray="4 4"/>',
             text(goal, 120, "Target: 80% released in full", c["ink"], 12, "middle")]
    return page(c, end + 18, "Most labels still need a person", "What happened to each label, as a share of the run", body)


def errors(c: dict) -> str:
    top, step, most = 128, 46, 30
    end = top + len(RUNS) * step

    def at(pct: float) -> float:
        return LEFT + pct / most * (RIGHT - LEFT)

    body = []
    for pct in range(0, most + 1, 5):
        body += [f'<line x1="{at(pct):.1f}" x2="{at(pct):.1f}" y1="{top - 14}" y2="{end}" stroke="{c["grid" if pct else "axis"]}"/>',
                 text(at(pct), end + 18, f"{pct}%", c["soft"], 12, "middle")]
    for i, (name, note, full, part, _, wrong) in enumerate(RUNS):
        y, n = top + i * step + 14, full + part
        lo, hi = (100 * v for v in wilson(wrong, n))
        body += names(y, name, note, c)
        body += [f'<line x1="{at(lo):.1f}" x2="{at(hi):.1f}" y1="{y}" y2="{y}" stroke="{c["a"]}" stroke-width="2" stroke-linecap="round"/>',
                 f'<circle cx="{at(100 * wrong / n):.1f}" cy="{y}" r="6" fill="{c["a"]}" stroke="{c["bg"]}" stroke-width="2"/>',
                 text(at(100 * wrong / n), y - 12, f"{wrong} of {n}", c["ink"], 12, "middle", 600)]
    body += [f'<line x1="{at(1):.1f}" x2="{at(1):.1f}" y1="{top - 20}" y2="{end}" stroke="{c["ink"]}" stroke-width="2" stroke-dasharray="4 4"/>',
             text(at(1) + 6, top - 24, "Target: the whole line left of 1%", c["ink"], 12)]
    return page(c, end + 34, "Too many wrong values, and too few labels to be sure",
                "Released records scored wrong. Dot: the measured rate. Line: where the true rate probably lies (95% interval)", body)


def faults(c: dict) -> str:
    body, top, step = key([(c["muted"], "Rules before the benchmark"), (c["a"], "Rules now")], 88, c), 112, 52
    end, span = top + len(FAULTS) * step, RIGHT - 60 - LEFT
    for i, (name, note, old, new) in enumerate(FAULTS):
        y = top + i * step
        body += names(y + 18, name, note, c)
        for j, (pair, colour) in enumerate(((old, c["muted"]), (new, c["a"]))):
            share = pair[0] / pair[1] if pair else 1
            by = y + j * 18
            body += [bar(LEFT, LEFT + share * span, by, 16, colour)] if share else []
            body.append(text(LEFT + share * span + 8, by + 13, f"{share:.0%}", c["ink"] if j else c["soft"], 12, weight=600 if j else 400))
    body.append(f'<line x1="{LEFT}" x2="{LEFT}" y1="{top - 8}" y2="{end - 8}" stroke="{c["axis"]}"/>')
    return page(c, end + 8, "The checks stop most planted errors, but not all",
                "Share of deliberate errors caught, planted in correct records for 2,099 labels", body)


CHARTS = {"outcomes": outcomes, "wrong-values": errors, "planted-errors": faults}


def files() -> dict[str, str]:
    return {f"{name}-{mode}.svg": draw(c) for name, draw in CHARTS.items() for mode, c in (("light", LIGHT), ("dark", DARK))}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, svg in files().items():
        (OUT / name).write_text(svg, encoding="utf-8")
    print(f"{len(files())} charts written to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
