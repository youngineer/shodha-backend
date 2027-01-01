"""Small helpers shared by every module."""
import html
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SECRET_NAMES = ("RAPIDAPI_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GEMINI_API_KEY", "DB_SERVICE_URI", "LOGIN_PASSWORD", "TAVILY_API_KEY", "CF_AI_GATEWAY_TOKEN", "CLOUDFLARE_API_TOKEN")


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, value, compact=False):
    """Write atomically, so an interrupted run cannot leave half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if compact:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_config(name):
    return load_json(ROOT / "config" / name)


def secret(name):
    return (os.environ.get(name) or "").strip()


def redact(text):
    """Strip secret values and query strings from anything we may log or save."""
    text = str(text)
    for name in SECRET_NAMES:
        value = secret(name)
        if len(value) >= 4:
            text = text.replace(value, "[hidden]")
    text = re.sub(r"postgres(?:ql)?://\S+", "[hidden]", text)
    text = re.sub(r"/bot[^/\s]+/", "/bot[hidden]/", text)
    text = re.sub(r"(https?://[^\s?'\"]+)\?[^\s'\"]*", r"\1", text)
    return text[:300]


_BLOCK = re.compile(r"</?(?:p|div|br|li|ul|ol|h[1-6]|tr|table|section|hr)\b[^>]*>", re.I)


def html_to_text(raw):
    """HTML to plain text, one block element per line."""
    if not raw:
        return ""
    text = str(raw)
    # Greenhouse double-escapes its content.
    if "&lt;" in text and not re.search(r"<(?:p|div|br|li|ul|span)\b", text, re.I):
        text = html.unescape(text)
    text = re.sub(r"<(script|style)\b.*?</\1\s*>", " ", text, flags=re.I | re.S)
    text = _BLOCK.sub("\n", text)
    text = re.sub(r"<[a-zA-Z/!][^>]*>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[\u200b-\u200d\ufeff\u2060]", "", text).replace("\xa0", " ")
    lines = (re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def make_excerpt(text, limit):
    text = re.sub(r"\s*\n\s*", "\n", text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0] + "…"
