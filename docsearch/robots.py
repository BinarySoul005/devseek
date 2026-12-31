"""A small robots.txt parser that understands ``*`` and ``$`` patterns.

The crawler uses this to decide which paths it may fetch and how long to wait
between requests to one host. Rules for our own product token win over the
``*`` group. When both an Allow and a Disallow rule match, the longest match
wins; on a tie, Allow wins (the same rule as RFC 9309).
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

DEFAULT_TOKEN = "DocsSearchBot"


def _compile(pattern: str) -> re.Pattern[str]:
    """Turn a robots.txt path pattern into an anchored regex."""
    anchored_end = pattern.endswith("$")
    if anchored_end:
        pattern = pattern[:-1]
    out = []
    for ch in pattern:
        if ch == "*":
            out.append(".*")
        else:
            out.append(re.escape(ch))
    regex = "^" + "".join(out)
    if anchored_end:
        regex += "$"
    return re.compile(regex)


class RobotsRules:
    """Parsed rules that apply to one crawler token."""

    def __init__(self, text: str = "", token: str = DEFAULT_TOKEN):
        self.token = token.lower()
        self.rules: list[tuple[bool, int, re.Pattern[str]]] = []  # (allow, length, regex)
        self.delay: float | None = None
        self._parse(text or "")

    def _parse(self, text: str) -> None:
        groups: list[dict] = []
        current: dict | None = None

        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, value = line.split(":", 1)
            key = key.strip().lower()
            value = value.strip()
            if key == "user-agent":
                # Consecutive User-agent lines share one group of rules.
                if current is None or current["in_rules"]:
                    current = {"agents": [], "rules": [], "delay": None, "in_rules": False}
                    groups.append(current)
                current["agents"].append(value.lower())
                continue
            if current is None:
                continue
            if key in ("allow", "disallow"):
                current["in_rules"] = True
                if value == "" and key == "disallow":
                    continue  # empty Disallow means "allow everything"
                current["rules"].append((key == "allow", value))
            elif key == "crawl-delay":
                current["in_rules"] = True
                try:
                    parsed = float(value)
                except ValueError:
                    parsed = None
                if parsed is not None and parsed >= 0:
                    current["delay"] = parsed

        exact = [group for group in groups if self.token in group["agents"]]
        chosen = exact if exact else [group for group in groups if "*" in group["agents"]]
        for group in chosen:
            for allow, pattern in group["rules"]:
                self.rules.append((allow, len(pattern), _compile(pattern)))
            group_delay = group["delay"]
            if group_delay is not None:
                self.delay = group_delay if self.delay is None else max(self.delay, group_delay)

    def can_fetch(self, url_or_path: str) -> bool:
        """True when the path may be fetched."""
        if "://" in url_or_path:
            parts = urlsplit(url_or_path)
            path = parts.path or "/"
            if parts.query:
                path += "?" + parts.query
        else:
            path = url_or_path or "/"
        best_len = -1
        best_allow = True
        for allow, length, regex in self.rules:
            if regex.match(path) and (length > best_len or (length == best_len and allow)):
                best_len = length
                best_allow = allow
        return best_allow if best_len >= 0 else True

    def crawl_delay(self) -> float | None:
        return self.delay
