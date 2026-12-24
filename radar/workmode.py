"""Remote, hybrid or on-site, and how far a remote job reaches."""
import re

from .geo import find_places

MODES = ("Remote", "Hybrid", "On-site", "Unspecified")
SCOPES = ("Global", "APAC", "Country-Restricted")


def _rx(pattern):
    return re.compile(pattern, re.I)


_ONSITE = r"on[- ]?site|in[- ](?:the[- ])?office|in[- ]person|office[- ]based"
_LOCATION = [("Hybrid", _rx(r"\bhybrid\b")), ("Remote", _rx(r"\b(?:remote|work from (?:home|anywhere)|wfh|anywhere|distributed|virtual)\b")), ("On-site", _rx(rf"\b(?:{_ONSITE})\b"))]
# In a title the word has to stand apart: "(Remote)" or "- Hybrid", not "Remote Sensing Engineer" or "Hybrid Bonding".
_TITLE = [(mode, _rx(rf"(?:[(\[|,/–-]\s*(?:\w+[ -]){{0,2}}(?:{word})\b(?! (?:sensing|cloud|bonding|hands|access|support|monitoring|diagnostics|control|power|electric))|\b(?:{word})\s*$)"))
          for mode, word in (("Hybrid", "hybrid"), ("Remote", "remote"), ("On-site", r"on[- ]?site"))]
_JOB = r"(?:this|the|our) (?:role|position|job|opportunity|team)(?: is| will be|:)(?: (?:a|an|currently|based|fully|100%|full[- ]time|primarily))*"
_TEXT = [
    ("Hybrid", _rx(rf"\b{_JOB} hybrid\b|\bhybrid (?:role|position|work(?:ing|place)? (?:model|schedule|arrangement|policy|environment))\b|"
                   r"\b(?:\d|two|three|four)(?:\s?(?:-|–|to)\s?\d)?\+? days?(?: (?:a|per|each|/))? ?week (?:in|at|from) (?:the |our |an? )?(?:\w+ )?office\b|\bin (?:the |our )?office (?:at least )?(?:\d|two|three|four) days\b")),
    ("Remote", _rx(rf"\b{_JOB} remote\b|\b(?:fully|100%) remote (?:role|position|job|team|company|opportunity)\b|\bwork from anywhere\b|\bremote[- ]first (?:role|position)\b")),
    ("On-site", _rx(rf"\b{_JOB} (?:{_ONSITE})\b|\b(?:fully|100%) (?:on[- ]?site|in[- ]office)\b|\b(?:5|five) days (?:a|per) week (?:in|at) (?:the |our )?office\b")),
]
_GLOBAL = _rx(r"\b(?:anywhere|worldwide|world[- ]wide|global(?:ly)?|any (?:country|location|time ?zone)|international)\b")
_APAC = _rx(r"\b(?:APAC|APJ|JAPAC|asia[- ]pacific|(?:south ?east )?asia)\b")
_REGION = _rx(r"\b(?:EMEA|europe|EU|americas?|LATAM|latin america|north america|middle east|africa|nordics?)\b")


def normalise(value):
    """A feed's own word for it as one of MODES, or None when the feed does not say."""
    word = re.sub(r"[^a-z]", "", str(value or "").lower())
    if word in ("hybrid", "partlyremote", "flexible") or "hybrid" in word:
        return "Hybrid"
    if word in ("remote", "fullyremote", "remoteonly", "telecommute", "true"):
        return "Remote"
    if word in ("onsite", "inoffice", "office", "inperson", "onpremise"):
        return "On-site"
    return None


def scope_of(texts, countries=()):
    """How far a remote job reaches, from its location line and title. None when nothing says."""
    text = " ; ".join(t for t in texts if t)
    if _GLOBAL.search(text):
        return "Global"
    if _APAC.search(text):
        return "APAC"
    if countries or _REGION.search(text) or find_places([text]):
        return "Country-Restricted"
    return None


def detect(structured, locations, title, description, countries=()):
    """{"work_mode", "work_mode_basis", "remote_scope"}. The feed's own field first, then the location and title, then the text."""
    mode, basis = normalise(structured), "source"
    if not mode:
        text = " ; ".join(locations)
        mode, basis = next(((m, "title") for m, rx in _LOCATION if rx.search(text)), None) or next(((m, "title") for m, rx in _TITLE if rx.search(title or "")), (None, None))
    if not mode:
        mode, basis = next(((m, "description") for m, rx in _TEXT if rx.search(description or "")), (None, None))
    return {"work_mode": mode or "Unspecified", "work_mode_basis": basis,
            "remote_scope": scope_of([*locations, title if re.search(r"remote", title or "", re.I) else ""], countries) if mode == "Remote" else None}
