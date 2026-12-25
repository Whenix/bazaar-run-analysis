"""Render a self-contained, offline Dooley level-three core report."""

import argparse
import json
from pathlib import Path


def render(data, output, item_choices=None):
    """Write the interactive report from the analyzer's runs and decision pages."""
    directory = Path(__file__).resolve().parent
    if item_choices is None:
        item_choices = data.get("item_choices")
    if item_choices is not None:
        if not isinstance(item_choices, dict) or not isinstance(item_choices.get("cores"), dict):
            raise ValueError("The item choices report must contain a cores object")
        for key in ("start", "end_exclusive"):
            if data.get(key) and item_choices.get(key) and data[key] != item_choices[key]:
                raise ValueError("The item choices were prepared for a different time window")
        data = {**data, "item_choices": item_choices}
    # A literal less-than sign would allow local game text to close the script tag.
    compact = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    compact = compact.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    template = (directory / "core_template.html").read_text(encoding="utf-8")
    script = (directory / "core_report_ui.js").read_text(encoding="utf-8")
    page = template.replace("/*__CORE_SCRIPT__*/", script).replace("<!--__CORE_DATA__-->", compact)
    output = Path(output)
    from dashboard import public_topic
    if public_topic(output, page):
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json_report", type=Path)
    parser.add_argument("html_report", type=Path)
    parser.add_argument("--item-choices", type=Path, help="Optional item choice and final ten-win outcomes JSON")
    args = parser.parse_args()
    choices = json.loads(args.item_choices.read_text(encoding="utf-8-sig")) if args.item_choices else None
    render(json.loads(args.json_report.read_text(encoding="utf-8-sig")), args.html_report, choices)
