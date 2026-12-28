"""Build benchmark cases from SPL XML: the hidden answer key, and the text the pipeline may see.

The two are produced by separate functions on purpose. `narrative_text` must never include the
coded product section (LOINC 48780-1); that section is where the answers are.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from lxml import etree

NS = {"h": "urn:hl7-org:v3"}
H = "{urn:hl7-org:v3}"
PRODUCT_DATA = "48780-1"
BOXED_WARNING = "34066-1"
CONTRAINDICATIONS = "34070-3"

# Text that DailyMed renders from the coded product section. If any of it reaches the pipeline, the
# benchmark is reading its own answer key.
LEAK_MARKERS = re.compile(r"Basis of Strength|Item Code \(Source\)|Marketing Category|"
                          r"Ingredient Name\s+Strength|\bUNII:", re.IGNORECASE)


def parse(path: Path) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = etree.parse(str(path), parser).getroot()
    if root.tag != f"{H}document":
        raise ValueError(f"{path.name}: not an SPL document (root is {root.tag})")
    return root


def _clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


# Text the pipeline sees -------------------------------------------------------------------------

_BLOCK = {f"{H}{t}" for t in ("paragraph", "item", "title", "caption", "footnote")}


def _render(el: etree._Element, out: list[str]) -> None:
    if not isinstance(el.tag, str):
        return
    if el.tag == f"{H}excerpt":
        return  # Highlights: printed at the top of the document by narrative_text
    if el.tag == f"{H}tr":
        out.append("\n" + "\t".join(_clean("".join(td.itertext())) for td in el
                                    if td.tag in (f"{H}td", f"{H}th")))
        return
    if el.tag == f"{H}section":
        code = el.find("h:code", NS)
        if code is not None and code.get("code") == PRODUCT_DATA:
            return
    if el.tag in _BLOCK:
        out.append("\n")
    if el.tag == f"{H}br":
        out.append("\n")
    if el.text:
        out.append(re.sub(r"\s+", " ", el.text))
    for child in el:
        _render(child, out)
        if child.tail:
            out.append(re.sub(r"\s+", " ", child.tail))
    if el.tag in _BLOCK:
        out.append("\n")


def narrative_text(root: etree._Element) -> str:
    out: list[str] = []
    title = root.find("h:title", NS)
    if title is not None:
        _render(title, out)
    for excerpt in root.iterfind(".//h:excerpt", NS):
        heading = _clean("".join(excerpt.getparent().find("h:title", NS).itertext())) \
            if excerpt.getparent().find("h:title", NS) is not None else ""
        out.append(f"\n----- {re.sub(r'^[0-9. ]+', '', heading)} -----\n")
        for child in excerpt:
            _render(child, out)
    for section in root.iterfind("h:component/h:structuredBody/h:component/h:section", NS):
        _render(section, out)
    lines = (re.sub(r"[ \u00a0]+", " ", ln).strip() for ln in "".join(out).split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


# Answer key -------------------------------------------------------------------------------------

def _quantity(q: etree._Element | None) -> dict | None:
    if q is None:
        return None
    n, d = q.find("h:numerator", NS), q.find("h:denominator", NS)
    if n is None or not n.get("value"):
        return None
    per_unit = d.get("unit") if d is not None else None
    return {"value": n.get("value"), "unit": n.get("unit") or "1",
            "per_value": d.get("value") if d is not None else None,
            "per_unit": None if per_unit in (None, "1") else per_unit}


def answer_key(root: etree._Element) -> dict:
    ingredients, forms, routes, ndcs, names = [], [], [], [], []
    for wrapper in root.iterfind(".//h:subject/h:manufacturedProduct", NS):
        routes += [r.get("displayName") for r in wrapper.iterfind(".//h:routeCode", NS)
                   if r.get("displayName")]
        for code in wrapper.iterfind(".//h:code[@codeSystem='2.16.840.1.113883.6.69']", NS):
            # Skip the source manufacturer's NDC, which repackager labels cite in asEquivalentEntity.
            if any(a.tag == f"{H}asEquivalentEntity" for a in code.iterancestors()):
                continue
            if code.get("code"):
                ndcs.append(code.get("code"))
        for form in wrapper.iterfind(".//h:formCode", NS):
            parent = form.getparent()
            if parent.tag in (f"{H}manufacturedProduct", f"{H}partProduct") and form.get("displayName"):
                forms.append(form.get("displayName"))
                names.append(_clean(parent.findtext("h:name", None, NS)))
        for ing in wrapper.iterfind(".//h:ingredient", NS):
            if not (ing.get("classCode") or "").startswith("ACTI"):
                continue
            sub = ing.find("h:ingredientSubstance", NS)
            strength = _quantity(ing.find("h:quantity", NS))
            if sub is None or strength is None:
                continue
            aliases = [_clean(sub.findtext("h:name", None, NS))]
            # classCode says whether the strength is of the salt (ACTIB), the active moiety (ACTIM)
            # or a reference substance (ACTIR), so labels may print any of these names.
            aliases += [_clean(e.text) for e in sub.iterfind(".//h:activeMoiety/h:activeMoiety/h:name", NS)]
            aliases += [_clean(e.text) for e in ing.iterfind(".//h:asEquivalentSubstance//h:name", NS)]
            item = {"names": sorted({a.lower() for a in aliases if a}), **strength}
            if item not in ingredients:
                ingredients.append(item)

    def section(code: str) -> str:
        parts = []
        for c in root.iterfind(f".//h:section/h:code[@code='{code}']", NS):
            buf: list[str] = []
            for child in c.getparent():
                if child.tag in (f"{H}text", f"{H}component"):
                    _render(child, buf)
            parts.append(_clean(" ".join(buf)))
        return " ".join(parts).strip()

    org = root.find("h:author//h:representedOrganization/h:name", NS)
    return {
        "labeler": _clean(org.text) if org is not None else None,
        "product_names": sorted(set(filter(None, names))),
        "dosage_forms": sorted(set(forms)),
        "routes": sorted(set(routes)),
        "ndcs": sorted(set(ndcs)),
        "ingredients": ingredients,
        "boxed_warning": bool(section(BOXED_WARNING)),
        "contraindications": section(CONTRAINDICATIONS),
    }


def case(path: Path) -> dict:
    root = parse(path)
    text = narrative_text(root)
    if m := LEAK_MARKERS.search(text):
        raise ValueError(f"{path.name}: answer key leaked into the text ({m.group(0)!r})")
    return {
        "doc_id": root.find("h:setId", NS).get("root"),
        "version": root.find("h:versionNumber", NS).get("value"),
        "file": path.name,
        "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "gold": answer_key(root),
        "text": text,
        "text_source": "spl-narrative",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build benchmark cases from a directory of SPL XML")
    ap.add_argument("xml_dir", type=Path)
    ap.add_argument("-o", "--out", type=Path, required=True, help="output JSONL")
    args = ap.parse_args(argv)
    seen, failed = set(), 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as f:
        for path in sorted(args.xml_dir.glob("*.xml")):
            try:
                c = case(path)
            except (ValueError, AttributeError, etree.XMLSyntaxError) as e:
                failed += 1
                print(f"rejected {path.name}: {e}", file=sys.stderr)
                continue
            if c["doc_id"] in seen:
                print(f"duplicate set id, skipped: {path.name}", file=sys.stderr)
                continue
            seen.add(c["doc_id"])
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"{len(seen)} cases written, {failed} files rejected", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
