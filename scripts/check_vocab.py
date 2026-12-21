"""Count total and unique words in a draft and reject banned words."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

BANNED = frozenset({"heartbeat", "headroom", "rejuvenate", "revoke", "revocation"})
WORD_RE = re.compile(r"[a-z]+(?:'[a-z]+)?")


def analyze_text(text: str) -> tuple[int, int, list[str], list[str]]:
    """Return total word count, unique word count, sorted banned hits, and long words."""
    words = WORD_RE.findall(text.lower())
    unique = set(words)
    banned = sorted(unique & BANNED)
    long_words = sorted((w for w in unique if len(w) >= 9), key=lambda w: (-len(w), w))
    return len(words), len(unique), banned, long_words[:10]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check unique word count and banned words.")
    parser.add_argument("path", nargs="?", help="Optional file path; reads stdin when omitted.")
    args = parser.parse_args(argv)
    text = Path(args.path).read_text() if args.path else sys.stdin.read()
    total, unique, banned, long_words = analyze_text(text)
    ratio = (unique / total) if total else 0.0
    print(f"total={total} unique={unique} ratio={ratio:.2f} banned={banned} long={long_words}")
    return 1 if banned else 0


if __name__ == "__main__":
    raise SystemExit(main())
