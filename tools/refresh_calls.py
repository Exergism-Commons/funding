"""Refresh dated call lifecycles and the verified recurring NLnet Restack call."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen

import yaml


ROOT = Path(__file__).resolve().parents[1]
RESTACK_URL = "https://nlnet.nl/restack/"
FORM_URL = "https://nlnet.nl/propose/"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
DATE_PATTERN = rf"({'|'.join(MONTHS)})\s+(\d{{1,2}})(?:st|nd|rd|th)?[,]?\s+(\d{{4}})"
TIME_PATTERN = r"\s+(\d{1,2})[:.](\d{2})\s+(CET|CEST)"
CALL_PATTERN = re.compile(r"call of Restack opened(?: up)? on\s+" + DATE_PATTERN + r"[,]?\s+with a deadline of\s+" + DATE_PATTERN + TIME_PATTERN, re.I)
FORM_PATTERN = re.compile(r"next deadline:\s*" + DATE_PATTERN + TIME_PATTERN, re.I)
OPPORTUNITY_BLOCK = re.compile(r"(?m)^  - id: ([a-z0-9-]+)\n(?:(?!^  - id: )[\s\S])*")


class TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"p", "br", "div", "li", "h1", "h2", "h3"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def plain_text(markup: str) -> str:
    parser = TextParser()
    parser.feed(markup)
    return " ".join("".join(parser.parts).split())


def fetch_page(url: str) -> str:
    request = Request(url, headers={"User-Agent": "Exergism-Commons-funding/1.0"})
    with urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def parse_date(parts: tuple[str, ...]) -> date:
    month, day, year = parts
    return date(int(year), MONTHS.index(month.title()) + 1, int(day))


def parse_deadline(parts: tuple[str, ...]) -> datetime:
    day = parse_date(parts[:3])
    hour, minute, zone = parts[3:]
    offset = timezone(timedelta(hours=2 if zone.upper() == "CEST" else 1))
    return datetime(day.year, day.month, day.day, int(hour), int(minute), tzinfo=offset)


def restack_dates(restack_html: str, form_html: str) -> tuple[date, datetime]:
    form = FORM_PATTERN.search(plain_text(form_html))
    calls = list(CALL_PATTERN.finditer(plain_text(restack_html)))
    if not calls or not form:
        raise ValueError("could not find explicit current Restack dates on both official pages")
    deadline = parse_deadline(form.groups())
    openings = {parse_date(call.groups()[:3]) for call in calls if parse_deadline(call.groups()[3:]) == deadline}
    if len(openings) != 1 or next(iter(openings)) >= deadline.date():
        raise ValueError("official Restack and application-form dates disagree or are invalid")
    return openings.pop(), deadline


def passed(deadline: date | datetime | str | None, now: datetime) -> bool:
    if deadline is None:
        return False
    if isinstance(deadline, str):
        deadline = datetime.fromisoformat(deadline) if "T" in deadline else date.fromisoformat(deadline)
    if isinstance(deadline, datetime):
        if deadline.tzinfo is None:
            raise ValueError("a timed call deadline requires an explicit timezone")
        return deadline <= now
    # A date-only deadline has no confirmed cutoff time; close it the following day.
    return deadline < now.date()


def replace_field(block: str, name: str, value: str) -> str:
    pattern = rf"(?m)^    {re.escape(name)}: [^\n]*$"
    result, count = re.subn(pattern, lambda _: f"    {name}: {value}", block)
    if count != 1:
        raise ValueError(f"expected exactly one single-line {name} field")
    return result


def close_expired(source: str, now: datetime) -> tuple[str, list[str]]:
    rows = {op["id"]: op for op in yaml.safe_load(source)["opportunities"]}
    closed: list[str] = []

    def close(match: re.Match[str]) -> str:
        row = rows[match.group(1)]
        if row.get("status") not in {"open", "forthcoming"} or not passed(row.get("deadline"), now):
            return match.group()
        closed.append(row["id"])
        block = replace_field(match.group(), "status", "closed")
        if "next_action" in row:
            block = replace_field(block, "next_action", json.dumps("The deadline has passed. Review any officially announced successor call."))
        return block

    updated = OPPORTUNITY_BLOCK.sub(close, source)
    expected = {key for key, row in rows.items() if row.get("status") in {"open", "forthcoming"} and passed(row.get("deadline"), now)}
    if set(closed) != expected:
        raise ValueError("could not locate every expired opportunity in the canonical YAML")
    return updated, closed


def restack_row(opened: date, deadline: datetime) -> dict:
    identifier = f"nlnet-{opened:%Y-%m}"
    return {
        "id": identifier,
        "kind": "funding_call",
        "name": f"NLnet Restack — {MONTHS[opened.month - 1]} {opened.year} call",
        "funder": "NLnet Foundation",
        "programme": "Restack Fund / Open Internet Stack",
        "status": "open",
        "opens": opened.isoformat(),
        "deadline": deadline.isoformat(),
        "geography": "international",
        "funding": {"note": "Confirm the current grant range and eligibility on the official funding page."},
        "ec_role": "direct_applicant",
        "priority": "P0",
        "next_action": "Review current eligibility, institutional value and feasibility before deciding whether to scope an application.",
        "dossier_path": f"opportunities/{identifier}.md",
        "sources": [RESTACK_URL, FORM_URL, "https://nlnet.nl/funding/"],
    }


def add_restack(source: str, opened: date, deadline: datetime, now: datetime) -> tuple[str, dict | None]:
    row = restack_row(opened, deadline)
    current = {op["id"]: op for op in yaml.safe_load(source)["opportunities"]}.get(row["id"])
    if current is not None:
        recorded_deadline = current["deadline"]
        if isinstance(recorded_deadline, str):
            recorded_deadline = datetime.fromisoformat(recorded_deadline)
        if recorded_deadline != deadline:
            raise ValueError(f"official deadline differs for existing opportunity {row['id']}; review the source correction")
        return source, None
    if passed(deadline, now) or opened > now.date():
        return source, None
    block = yaml.safe_dump([row], sort_keys=False, allow_unicode=True, width=1000)
    indented = "\n".join("  " + line for line in block.rstrip().splitlines())
    return source.rstrip() + "\n\n" + indented + "\n", row


def render_dossier(row: dict) -> str:
    deadline = datetime.fromisoformat(row["deadline"])
    zone = "CEST" if deadline.utcoffset() == timedelta(hours=2) else "CET"
    return (
        f"# {row['name']}\n\n"
        "**Kind:** funding call\\\n"
        "**Priority:** P0\\\n"
        "**Status:** open\\\n"
        f"**Opened:** {row['opens']}\\\n"
        f"**Deadline:** {deadline:%Y-%m-%d %H:%M} {zone}\\\n"
        "**Grant terms:** [Check the current funding conditions](https://nlnet.nl/funding/)\n\n"
        f"The call's opening and deadline were checked against the [Restack programme]({RESTACK_URL}) and [application form]({FORM_URL}). "
        "The existing tracking priority is retained for the same fund. A fresh value and risk assessment and a human decision on any application are pending.\n"
    )


def record_source_problem(review_file: Path | None, exc: Exception) -> None:
    if review_file is None:
        raise exc
    message = f"Restack discovery requires review: {exc}"
    review_file.write_text(message + "\n", encoding="utf-8")
    print(message)


def refresh(now: datetime, *, restack_html: str | None, form_html: str | None, review_file: Path | None = None) -> bool:
    registry = ROOT / "data" / "opportunities.yaml"
    original = registry.read_text(encoding="utf-8")
    updated, closed = close_expired(original, now)
    added = None
    if restack_html is not None and form_html is not None:
        try:
            opened, deadline = restack_dates(restack_html, form_html)
            updated, added = add_restack(updated, opened, deadline, now)
        except ValueError as exc:
            record_source_problem(review_file, exc)
    if updated == original:
        print("Funding call deadlines are current")
        return False

    updated, count = re.subn(r"(?m)^updated: \d{4}-\d{2}-\d{2}$", f"updated: {now.date().isoformat()}", updated)
    if count != 1:
        raise ValueError("expected one canonical registry update date")
    old_rows = {row["id"]: row for row in yaml.safe_load(original)["opportunities"]}
    dossier_updates: dict[Path, str] = {}
    for identifier in closed:
        relative = old_rows[identifier].get("dossier_path")
        if not relative:
            continue
        path = (ROOT / relative).resolve()
        if not path.is_relative_to(ROOT / "opportunities") or not path.is_file():
            raise ValueError(f"unexpected opportunity dossier path: {relative}")
        text = path.read_text(encoding="utf-8")
        text = re.sub(r"(?m)^(\*\*Status:\*\* )(?:open|forthcoming)\b", r"\g<1>closed", text)
        dossier_updates[path] = text

    if added:
        path = ROOT / added["dossier_path"]
        if path.exists():
            raise ValueError(f"new opportunity dossier already exists: {path}")
        dossier_updates[path] = render_dossier(added)

    registry.write_text(updated, encoding="utf-8", newline="\n")
    for path, content in dossier_updates.items():
        path.write_text(content, encoding="utf-8", newline="\n")
    if closed:
        print("Closed: " + ", ".join(closed))
    if added:
        print(f"Registered verified Restack call {added['id']} closing {added['deadline']}")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--at", type=datetime.fromisoformat, help="Use an explicit timezone-aware evaluation timestamp")
    parser.add_argument("--source-review-file", type=Path, help="Record source errors while still processing known deadlines")
    args = parser.parse_args()
    now = args.at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        parser.error("--at requires a timezone offset")
    restack_html = form_html = None
    try:
        restack_html, form_html = fetch_page(RESTACK_URL), fetch_page(FORM_URL)
    except (OSError, UnicodeError) as exc:
        record_source_problem(args.source_review_file, exc)
    refresh(now, restack_html=restack_html, form_html=form_html, review_file=args.source_review_file)


if __name__ == "__main__":
    main()
