"""Plain-dialogue cue parsing for SRT and ASS. No Kodi imports, unit-testable."""
import re

_SRT_TIME = re.compile(
    r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_TAG = re.compile(r"<[^>]+>|\{[^}]*\}")


def _clean(text):
    text = _TAG.sub("", text)
    text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _srt_seconds(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def parse_srt(content):
    cues = []
    blocks = re.split(r"\r?\n\r?\n", content.strip())
    for block in blocks:
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            match = _SRT_TIME.search(line)
            if match:
                start = _srt_seconds(*match.groups()[:4])
                end = _srt_seconds(*match.groups()[4:])
                text = _clean("\n".join(lines[i + 1:]))
                if text and end > start:
                    cues.append((start, end, text))
                break
    return sorted(cues)


def _ass_seconds(value):
    parts = value.strip().split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return None


def parse_ass(content):
    cues = []
    fmt = None
    in_events = False
    for raw in content.splitlines():
        line = raw.strip()
        if line.lower().startswith("[events]"):
            in_events = True
            continue
        if line.startswith("[") and in_events:
            in_events = False
        if not in_events:
            continue
        if line.lower().startswith("format:"):
            fmt = [f.strip().lower() for f in line[7:].split(",")]
            continue
        if line.lower().startswith("dialogue:"):
            body = line[9:].lstrip()
            if fmt and "start" in fmt and "end" in fmt and "text" in fmt:
                # Text is last and may contain commas; split only up to it.
                fields = body.split(",", len(fmt) - 1)
                if len(fields) < len(fmt):
                    continue
                row = dict(zip(fmt, fields))
                start = _ass_seconds(row["start"])
                end = _ass_seconds(row["end"])
                text = _clean(row["text"])
            else:
                fields = body.split(",", 9)
                if len(fields) < 10:
                    continue
                start = _ass_seconds(fields[1])
                end = _ass_seconds(fields[2])
                text = _clean(fields[9])
            if start is not None and end is not None and text and end > start:
                cues.append((start, end, text))
    return sorted(cues)


def parse(content, filename=""):
    lower = filename.lower()
    if lower.endswith((".ass", ".ssa")):
        return parse_ass(content)
    if lower.endswith(".srt"):
        return parse_srt(content)
    # Unknown extension: sniff.
    if "[events]" in content.lower():
        return parse_ass(content)
    return parse_srt(content)


def cue_at(cues, when):
    """Return text of the cue covering `when` seconds, or ''."""
    # Last cue starting at or before `when` wins; check it and a few
    # predecessors so overlapping cues still resolve.
    lo, hi = 0, len(cues)
    while lo < hi:
        mid = (lo + hi) // 2
        if cues[mid][0] <= when:
            lo = mid + 1
        else:
            hi = mid
    for idx in range(lo - 1, max(lo - 6, -1), -1):
        start, end, text = cues[idx]
        if start <= when < end:
            return text
    return ""


def cue_index_at(cues, when):
    """Index of the cue covering `when`, or the next cue's index
    when between cues, clamped to the list. -1 when empty."""
    if not cues:
        return -1
    lo, hi = 0, len(cues)
    while lo < hi:
        mid = (lo + hi) // 2
        if cues[mid][0] <= when:
            lo = mid + 1
        else:
            hi = mid
    for idx in range(lo - 1, max(lo - 6, -1), -1):
        start, end, _text = cues[idx]
        if start <= when < end:
            return idx
    return min(lo, len(cues) - 1)
