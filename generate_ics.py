import csv
import hashlib
import io
import os
import re
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SHEET_ID = os.environ.get("SHEET_ID", "1YI-7bq33gvvJPdFzxf02wr8eg4ysS_k9p0QBfzyuJ-I")
GID = os.environ.get("GID", "940389517")
CSV_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid={GID}"

TZ = ZoneInfo("Asia/Jerusalem")
START_TIME = time(12, 15)
DURATION = timedelta(hours=1, minutes=15)
LOCATION = "Ziskind Building, Lecture Hall 1, Weizmann Institute of Science"
CAL_NAME = "Weizmann Vision & AI Seminar"
OUTPUT_PATH = Path("public/seminar.ics")

# Matches inline date overrides like "(19.1 - note the changed date)"
DATE_OVERRIDE_RE = re.compile(r"\((\d{1,2})[./](\d{1,2})\b[^)]*\)")

# Matches internal availability lines in the notes, like "Michal away"
AWAY_NOTE_RE = re.compile(r"\s*\S.*\saway\s*[.!]?\s*", re.IGNORECASE)


def escape_ics(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def fold_line(line: str, limit: int = 75) -> str:
    """RFC 5545 line folding at 75 octets."""
    raw = line.encode("utf-8")
    if len(raw) <= limit:
        return line
    chunks = []
    start = 0
    while start < len(line):
        budget = limit if not chunks else limit - 1
        end = start
        size = 0
        while end < len(line):
            ch_len = len(line[end].encode("utf-8"))
            if size + ch_len > budget:
                break
            size += ch_len
            end += 1
        prefix = "" if not chunks else " "
        chunks.append(prefix + line[start:end])
        start = end
    return "\r\n".join(chunks)


def parse_date(value: str) -> date | None:
    s = value.strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d.%m/%Y", "%d/%m/%y", "%d.%m.%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def parse_date_cell(value: str) -> tuple[date | None, time]:
    """Parse a date with an optional start time, like "19/01/2027 14:15"."""
    m = re.fullmatch(r"(\S+)\s+(\d{1,2}:\d{2})", value.strip())
    if not m:
        return parse_date(value), START_TIME
    try:
        return parse_date(m.group(1)), datetime.strptime(m.group(2), "%H:%M").time()
    except ValueError:
        return None, START_TIME


def public_notes(value: str) -> str:
    """Drop "<name> away" lines, keeping all other notes."""
    kept = [line for line in value.splitlines() if not AWAY_NOTE_RE.fullmatch(line)]
    return "\n".join(kept).strip()


def fetch_rows() -> list[list[str]]:
    req = urllib.request.Request(CSV_URL, headers={"User-Agent": "vision-seminar-ics/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        text = resp.read().decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


def build_ics(rows: list[list[str]]) -> tuple[str, int]:
    header_idx = None
    for i, row in enumerate(rows):
        if len(row) > 3 and row[1].strip().lower() == "date" and row[3].strip().lower() == "speaker":
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("Could not find 'Date' / 'Speaker' header row in CSV.")

    now_utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    today = datetime.now(TZ).date()

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Weizmann Vision and AI Seminar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_ics(CAL_NAME)}",
        "X-WR-TIMEZONE:Asia/Jerusalem",
    ]

    count = 0
    for row in rows[header_idx + 1 :]:
        date_cell = row[1].strip() if len(row) > 1 else ""
        if date_cell.lower() == "wish list":
            break

        speaker = row[3].strip() if len(row) > 3 else ""
        if not date_cell or not speaker:
            continue

        talk_date, start_time = parse_date_cell(date_cell)
        if not talk_date:
            # "::warning::" makes GitHub Actions show this on the run page
            print(f"::warning::Skipping {speaker!r}: cannot read date {date_cell!r}")
            continue

        override_note = ""
        m = DATE_OVERRIDE_RE.search(speaker)
        if m:
            day, month = int(m.group(1)), int(m.group(2))
            talk_date = date(talk_date.year, month, day)
            override_note = m.group(0)
            speaker = DATE_OVERRIDE_RE.sub("", speaker).strip()

        if talk_date < today:
            continue

        affiliation = row[4].strip() if len(row) > 4 else ""
        notes = public_notes(row[5]) if len(row) > 5 else ""

        title = f"Vision & AI Seminar: {speaker}"
        if affiliation:
            title += f" ({affiliation})"

        desc_parts = ["Weizmann Institute Vision & AI Seminar"]
        if affiliation:
            desc_parts.append(f"Affiliation: {affiliation}")
        if override_note:
            desc_parts.append(f"Date note: {override_note.strip('()')}")
        if notes:
            desc_parts.append(f"Notes: {notes}")
        description = "\n".join(desc_parts)

        dt_start = datetime.combine(talk_date, start_time, tzinfo=TZ).astimezone(timezone.utc)
        dt_end = dt_start + DURATION

        uid_hash = hashlib.sha256(f"{talk_date.isoformat()}|{speaker}".encode("utf-8")).hexdigest()[:16]
        uid = f"{uid_hash}@weizmann-vision-seminar"

        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTAMP:{now_utc}",
            f"DTSTART:{dt_start.strftime('%Y%m%dT%H%M%SZ')}",
            f"DTEND:{dt_end.strftime('%Y%m%dT%H%M%SZ')}",
            f"SUMMARY:{escape_ics(title)}",
            f"LOCATION:{escape_ics(LOCATION)}",
            f"DESCRIPTION:{escape_ics(description)}",
            "END:VEVENT",
        ])
        count += 1

    lines.append("END:VCALENDAR")
    content = "\r\n".join(fold_line(line) for line in lines) + "\r\n"
    return content, count


def main() -> None:
    rows = fetch_rows()
    ics_content, count = build_ics(rows)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(ics_content, encoding="utf-8")
    # Optional minimal landing page so the root Pages URL isn't a 404
    (OUTPUT_PATH.parent / "index.html").write_text(
        f"<!doctype html><meta charset='utf-8'><title>{CAL_NAME}</title>"
        f"<p>Subscribe to the calendar feed: <a href='seminar.ics'>seminar.ics</a></p>\n",
        encoding="utf-8",
    )
    print(f"Wrote {count} upcoming talks to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()