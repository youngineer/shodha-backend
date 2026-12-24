"""robots.txt rules, following RFC 9309: the longest matching rule wins, and Allow wins a tie."""
import re
from urllib.parse import unquote, urlsplit

AGENT = "job-radar"


class Rules:
    def __init__(self, text=""):
        groups, agents, open_group = {}, [], False
        for line in text.splitlines():
            key, _, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if not open_group:
                    agents = []
                agents.append(value.lower())
                groups.setdefault(value.lower(), [])
                open_group = True
            elif key in ("allow", "disallow", "crawl-delay"):
                open_group = False
                for agent in agents:
                    groups[agent].append((key, value))
        mine = groups.get(AGENT, groups.get("*", []))
        self._rules = [(len(v), k == "allow", _pattern(v)) for k, v in mine if k != "crawl-delay" and v]
        delays = [float(v) for k, v in mine if k == "crawl-delay" and re.fullmatch(r"\d+(?:\.\d+)?", v)]
        self.crawl_delay = max(delays, default=0)

    def allows(self, url):
        parts = urlsplit(url)
        path = unquote(parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        return max(((n, allow) for n, allow, rx in self._rules if rx.match(path)), default=(0, True))[1]


def _pattern(value):
    """`*` matches anything and a final `$` ends the path. Case is ignored, which only makes us stricter with site names."""
    end = value.endswith("$")
    body = ".*".join(re.escape(unquote(p)) for p in value.rstrip("$").split("*"))
    return re.compile(body + ("$" if end else ""), re.I | re.S)
