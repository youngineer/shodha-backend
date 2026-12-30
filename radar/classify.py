"""Classify a job from its title and description. Pure functions, no network."""
import re
import zlib
from functools import lru_cache

from .util import ROOT, load_config

# Raise the number when parsing or location rules change, so stored jobs are classified again.
# Edits to config/skills.json are picked up through the checksum.
CLASSIFIER_VERSION = f"10-{zlib.crc32((ROOT / 'config' / 'skills.json').read_bytes()):08x}"

TRACKS = ["FPGA/RTL", "ASIC/Verification", "Embedded/Firmware", "Software", "Other Relevant"]
LEVELS = ["Intern", "Entry", "Mid", "Senior", "Staff+", "Manager"]


def _rx(pattern):
    return re.compile(pattern, re.I)


# ---------------------------------------------------------------- track

_NOT_A_JOB_FOR_US = _rx(
    r"\b(?:recruit(?:er|ing|ment)|talent (?:acquisition|partner)|sales|account (?:executive|manager|director)|marketing|counsel|attorney|"
    r"paralegal|accountant|accounting|payroll|buyer|procurement|sourcing|supply chain|logistics|warehouse|customer (?:success|care|service)|"
    r"product (?:manag\w+|market\w+|owner)|program manag\w+|project manag\w+|business (?:development|analyst|partner|manager)|"
    r"administrative|assistant(?! (?:vice president|manager|(?:principal |staff |senior )?engineer))|receptionist|human resources|hr|people partner|facilities|janitor|electrician|welder|machinist|assembler|"
    r"copywriter|graphic designer|ux|ui designer|product designer|interest form|talent (?:community|pool|network)|event|academy|"
    r"trader|trading operations|tax|treasury|audit(?:or)?|finance manager|nurse|physician|clinical|biolog\w+|chemist|"
    r"it (?:operations|support|manager|director|administrator|specialist|services)|information technology|construction|civil|hvac|plumb\w+|safety officer|security guard|teacher|instructor|"
    r"technician|category manager|commodity manager|public policy|communications manager|"
    r"solutions? (?:consultant|sales)|partner manager|operations associate|legal)\b"
)
# The four lists below judge only titles that name no target track. A title such as "Equipment Software Engineer" never gets there.
_FAB = _rx(
    r"\b(?:process (?:\w+ )?(?:engineer\w*|integration|development|technolog\w+|control|owner|module|specialist|expert)|(?:unit|wafer|etch|wet|dry|assembly) process\w*|"
    r"engineer\w*,? ?[-–(]? ?(?:\w+ )?process\b|process (?:&|and) equipment|equipment|maintenance|technician|operators?|yield|(?:photo)?lithograph\w*|etch(?:ing)?|thin[- ]?films?|implant\w*|cmp|cvd|pvd|metrology|"
    r"(?:engineer\w*,? ?[-–(]? ?|process |module |furnace |dry |wet )diffusion|diffusion (?:process|engineer\w*|module|equipment|furnace|area)|failure analysis|packaging|"
    r"package (?:technolog\w+|development|engineer\w*|assembly|integration)|assembly|wafers?|(?:\d+mm )?fabs?|fabrication|clean ?room|foundry operations|facility|facilities|ehs|"
    r"environment\w*,?(?: health| safety|,? &| and)+|industrial engineer\w*|manufacturing|production (?:engineer\w*|manage\w+|supervis\w+|shift|control|operations?)|"
    r"shift (?:engineer\w*|lead\w*|supervis\w+|manager)|proc[ée]d[ée]s?|reliability)\b"
)
_OTHER_DISCIPLINE = _rx(
    r"\b(?:mechanical|mechanic|mechatronic\w*|civil|chemical|chemist\w*|materials?|thermal|structural|optical|optics|hvac|wastewater|electrical maintenance|field service|"
    r"applications? sales|supplier (?:quality|qa|development|engineer\w*)|factory qa|quality control|incoming quality)\b"
)
_BUSINESS = _rx(
    r"\b(?:financ(?:e|ial)|fico|fp&a|accounting|hr|recruit\w*|legal|sales|marketing|supply chain|scm|procurement|purchasing|logistics?|buyer|"
    r"(?:demand|supply|material|production|operations?|line|strategic) plann\w+|(?:corporate|global|internal|external|employee|innovation and) communications?|"
    r"communications? (?:specialist|manager|intern\w*|coordinator|associate)|specialist,? communications?|kommunik\w+|customer support|administrative|project coordinator|office (?:manage\w+|assistant|coordinator|administrat\w+|operations|services)|workplace|"
    r"controlling|pricing|m&a|compensation|total rewards|talent development|employee relations|pr specialist|go-to-market|trade compliance|industry development|real estate|"
    r"(?:account|contract|order|vendor|facility) management|(?:revenue|business) operations|business controls|pmo)\b"
)
_SOFT_BUSINESS = _rx(r"\b(?:planner|strategy|talent|risk management|communications?)\b")
_TECHNICAL = _rx(
    r"\b(?:engineer\w*|ing[ée]nieur\w*|architect\w*|developer|entwickler|scientist|research\w*|hardware|design\w*|data|analytics|security|network\w*|wireless|r&d|robotics|quant\w*|trading)\b"
)
# Words that keep a title whatever else it says.
_TARGET = _rx(
    r"(?<!\w)(?:fpgas?|cplds?|rtl|asics?|socs?|vlsi|verilog|vhdl|uvm|dft|verification|(?:pre|post)[- ]?silicon|emulation|prototyping|firmware|embedded|software|swe|sde|"
    r"(?:silicon|chip|asic|soc|system|design|electrical|hardware|ip|cpu|gpu|npu) validation|digital (?:design|ic|asic|logic|circuit|layout|verification|hardware|concept|engineer\w*)|"
    r"(?:silicon|chip|soc|ic|cpu|gpu|npu|circuit|logic) (?:design\w*|architect\w*)|comput(?:er|ing) architect\w*|micro-?architect\w*|"
    r"(?:site|network|service|data|database|platform|infrastructure|infra|cloud|production|systems?) reliability|sre|storage production|supercomput\w*|hpc|clusters?|"
    r"cpus?|gpus?|tpus?|npus?|trading|control plane|agentic|ngc|methodology|aec|scm engineer|reliability specialist|(?<!fico )solutions? architect\w*|devops|back[- ]?end software|distributed systems?|kernel|linux|compilers?|kubernetes|cloud|(?:platform|infrastructure|backend|systems?) (?:software )?engineer\w*|"
    r"machine learning|deep learning|ml|llms?|(?:ai|ml)(?:/ml)? (?:systems?|engineer\w*|research\w*|infrastructure|infra|platforms?|scientist|compiler)|"
    r"low[- ]latency|hft|quant|quantitative|c\+\+|python|rust)(?!\w)"
)
# At equipment makers a customer engineer services tools; at chip companies the title names the product they integrate.
_CUSTOMER_ENGINEER = _rx(r"\bcustomer engineer\w*\b")
_CHIP_PRODUCT = _rx(r"\b(?:adas|automotive|cockpit|camera|sw|hw|processors?|platforms?|v2x|modem|wireless|5g|wi-?fi|bluetooth|audio|gaming|ai|data center|field applications?)\b")
# For mechanical, optical and similar work the bare words are enough: "Optical Systems Engineer" stays.
_TARGET_IN_DISCIPLINE = _rx(r"\b(?:digital|systems)\b")
_FPGA = _rx(r"\b(?:fpgas?|cplds?)\b")
_RTL = _rx(
    r"\b(?:rtl|verilog|vhdl|system\s?verilog|digital (?:logic |ic |circuit |hardware |design|ip )|digital design|logic design\w*|digital (?:asic )?engineer|"
    r"soc (?:design|integration|rtl)|ip design|micro-?architect\w*|cpu design|gpu design|front[- ]?end design engineer)\b"
)
_VERIFICATION = _rx(r"\bverification\b|\b(?:DV|UVM)\b")
_EMULATION = _rx(
    r"\b(?:emulation|hls|high[- ]level synthesis|eda|(?:hardware|silicon|post[- ]silicon|soc|asic|chip|board|system|electrical|ip|product|design) validation|"
    r"validation (?:engineer|engineering|lead)|post[- ]silicon|silicon bring[- ]?up|low[- ]latency hardware|trading hardware|cad engineer\w*)\b"
)
_ASIC = _rx(
    r"\b(?:asics?|vlsi|design verification|formal verification|physical design|physical verification|dft|design for test\w*|static timing|sta engineer|"
    r"chip (?:design|lead|architect\w*|engineer\w*)|silicon (?:design|engineer\w*|architect\w*|implementation)|(?:ic|soc|cpu|gpu|npu) (?:design\w*|engineer\w*|verification|architect\w*|implementation)|"
    r"(?:analog|mixed[- ]signal|rf|rfic|circuit|memory|mask|ic) (?:ic |circuit |mixed[- ]signal |design |custom )*(?:design\w*|layout)|layout (?:engineer|design\w*)|"
    r"dram design\w*|nand design\w*|serdes|standard cell|place and route|uvm)\b"
)
_EMBEDDED = _rx(
    r"\b(?:firmware|f/w|fw engineer\w*|embedded(?! (?:finance|payments?|banking|partner\w*|analytics|insurance|lending))|bsp|device drivers?|driver (?:engineer|developer|software)|rtos|bootloader|uefi|bios|openbmc|kernel)\b"
)
_HARDWARE = _rx(
    r"\b(?:(?:hardware|electronics|electronic(?! trading)|electrical hardware|pcb|board|avionics|signal integrity|power integrity|high[- ]speed|circuit board) (?:\w+ ){0,2}(?:engineer\w*|design\w*|architect\w*|developer)|"
    r"hardware (?:engineering|development|architecture)|hw (?:engineer\w*|design\w*)|computer architect\w*|electronics engineer)\b"
)
_HARDWARE_NOISE = _rx(r"\b(?:mechanical|technician|datacenter|data center|packaging|thermal|manufactur\w+|reliability|supplier|quality|repair)\b")
_SOFTWARE = _rx(
    r"\b(?:software|swe|sde|sdet|back[- ]?end|front[- ]?end|full[- ]?stack|devops|site reliability|sre|web developer|mobile (?:engineer|developer)|"
    r"(?:ios|android|java|python|c\+\+|golang|go|rust|kotlin|react|node|\.net|c#|ruby|scala|cloud|platform|infrastructure|data|ml|machine learning|ai|security|api|"
    r"compiler|kernel|core|application|applications|linux|database|graphics|robotics|qa|test automation|automation|tools?|build|release|payments?|algorithm|autonomy|perception) "
    r"(?:\w+ )?(?:engineer|developer|programmer)|"
    r"(?:engineer|developer|programmer)(?: \w+)?,? ?[-–(,] ?(?:back[- ]?end|front[- ]?end|full[- ]?stack|platform|infrastructure|java|python|c\+\+|golang)|"
    r"(?:cyber ?security|information security|application security) (?:\w+ )?(?:engineer|architect|analyst)|(?:machine learning|ml|data science|data engineering|computer science) (?:\w+ )?intern(?:ship)?|"
    r"developer|programmer|member of technical staff|computer scientist|software engineering)(?!\w)"
)
_SOFTWARE_NOISE = _rx(
    r"\b(?:mechanical|hardware|electrical|process|manufacturing|test technician|technician|field service|field applications?|field engineer|facilities|"
    r"product engineer|production engineer|quality engineer|equipment|yield|sales engineer|solutions? engineer|support engineer|applications? engineer|propulsion|structures?|thermal|"
    r"systems? (?:test )?engineer|data ?cent(?:er|re)|network (?:deployment|operations) engineer|automation engineer|tool(?:s|ing)? engineer|build engineer|developer (?:advocate|relations|marketing)|"
    r"factory qa|supplier qa|real estate|land developer|business developer|curriculum|content developer|leadership developer|power|rf|optical|packaging|materials?)\b"
)
_ENGINEERISH = _rx(
    r"\b(?:engineer\w*|developer|architect|designer|researcher|scientist|technical (?:lead\w*|staff)|technologist|intern(?:ship)?|graduate|specialist|"
    r"ing[ée]nieur\w*|ingenieur|entwickler|エンジニア)\b|エンジニア|工程師|工程师|개발자|엔지니어"
)
_DESC_FPGA = _rx(r"\b(?:fpgas?|verilog|system\s?verilog|vhdl|vivado|quartus|rtl)\b")
_DESC_ASIC = _rx(r"\b(?:asics?|uvm|tape-?out|physical design|rtl|soc|system\s?verilog|dft|silicon|semiconductor)\b")
_DESC_EMBEDDED = _rx(r"\b(?:firmware|embedded (?:software|systems?|linux|c)|rtos|microcontrollers?|mcu|bare[- ]metal|device drivers?)\b")


def _count(rx, text):
    return len(rx.findall(text or ""))


def _plain(title):
    return re.sub(r"\s+", " ", re.sub(r"[_/|]+", " / ", title or ""))


def is_excluded(title):
    """Whether a title names fab, factory, other engineering or business work and no target track, so it is neither kept nor read."""
    title = _plain(title)
    return _other_work(title, _track(title))


def _other_work(title, track):
    if track not in ("maybe", "Other Relevant") or _TARGET.search(title):
        return False
    if _FAB.search(title) or _BUSINESS.search(title):
        return True
    return track == "maybe" and bool(
        _OTHER_DISCIPLINE.search(title) and not _TARGET_IN_DISCIPLINE.search(title)
        or _CUSTOMER_ENGINEER.search(title) and not _CHIP_PRODUCT.search(title)
        or _SOFT_BUSINESS.search(title) and not _TECHNICAL.search(title)
    )


@lru_cache(maxsize=65536)
def track_from_title(title):
    """A track, "maybe" if only the description can tell, or None if not relevant."""
    t = _plain(title)
    track = _track(t)
    return None if _other_work(t, track) else track


def _track(t):
    fpga = bool(_FPGA.search(t))
    if _NOT_A_JOB_FOR_US.search(t) and not (fpga and _ENGINEERISH.search(t)):
        return None
    if fpga:
        return "FPGA/RTL"
    if _EMULATION.search(t) and not re.search(r"\b(?:software|process|clinical|cleaning)\b", t, re.I):
        return "maybe" if re.search(r"(?:^|[^\w])(?:system|product|electrical|design|validation) ?(?:validation|engineer)", t, re.I) and not re.search(
            r"\b(?:silicon|soc|asic|chip|hardware|emulation|eda|hls)\b", t, re.I) else "Other Relevant"
    if re.search(r"\b(?:rtl|verilog|vhdl)\b", t, re.I) and not _VERIFICATION.search(t):
        return "FPGA/RTL"
    if _ASIC.search(t) or (_VERIFICATION.search(t) and re.search(r"\b(?:rtl|silicon|soc|chip|ip|dv|uvm|digital|cpu|gpu)\b", t, re.I)):
        if re.search(r"\b(?:digital|logic|rtl|front[- ]?end)\b", t, re.I) and not re.search(r"\b(?:analog|mixed|verification|layout|physical)\b", t, re.I):
            return "FPGA/RTL"
        return "ASIC/Verification"
    if _RTL.search(t) and not _VERIFICATION.search(t):
        return "FPGA/RTL"
    if _VERIFICATION.search(t):
        return "maybe" if _ENGINEERISH.search(t) else None
    if _EMBEDDED.search(t):
        return "Embedded/Firmware"
    if _HARDWARE.search(t):
        return "maybe" if _HARDWARE_NOISE.search(t) else "Other Relevant"
    if re.search(r"\bsoftware\b", t, re.I) and _ENGINEERISH.search(t) and not re.search(r"\b(?:sales|solutions?|support) engineer", t, re.I):
        return "Software"
    if re.search(r"\b(?:site reliability|sre)\b", t, re.I) or _SOFTWARE.search(t) and not _SOFTWARE_NOISE.search(t):
        return "Software"
    return "maybe" if _ENGINEERISH.search(t) else None


def classify_track(title, description):
    track = track_from_title(title)
    if track != "maybe":
        return track
    fpga, asic, embedded = (_count(rx, description) for rx in (_DESC_FPGA, _DESC_ASIC, _DESC_EMBEDDED))
    if _VERIFICATION.search(title) and re.search(r"\b(?:uvm|system\s?verilog|rtl)\b", description or "", re.I):
        return "ASIC/Verification"
    if re.search(r"\bvalidation\b", title, re.I) and asic + fpga >= 2:
        return "Other Relevant"
    # A generic title needs a real concentration of terms, not one passing mention.
    if fpga >= 3:
        return "FPGA/RTL" if fpga >= asic or re.search(r"\b(?:fpga|vhdl)\b", description, re.I) and fpga >= 4 else "ASIC/Verification"
    if asic >= 4 and re.search(r"\b(?:uvm|rtl|tape-?out|system\s?verilog|physical design|asics?)\b", description or "", re.I):
        return "ASIC/Verification"
    if embedded >= 3:
        return "Embedded/Firmware"
    if fpga >= 2:
        return "Other Relevant"
    return None


# ---------------------------------------------------------------- level

_LEVEL_PATTERNS = [
    ("Manager", _rx(r"\b(?:manager|mgr|director|head of|vp|vice president|avp|svp|chief|team lead(?:er)?|group lead(?:er)?|people lead)\b")),
    ("Staff+", _rx(r"\b(?:staff|principal|princ|distinguished|fellow|pmts)\b|(?<!micro-)(?<!micro )\barchitect\b")),
    ("Senior", _rx(r"\b(?:senior|sr|snr|lead|smts|expert|experienced lead)\b|\b(?:iii|iv|v)\b|\b(?:engineer|developer|designer|sde|swe|level|e|l|ic)[ -]?[345]\b")),
    ("Mid", _rx(r"\b(?:ii|mid|mid-?level|intermediate|experienced)\b|\b(?:engineer|developer|designer|sde|swe|level|e|l|ic)[ -]?2\b")),
    ("Entry", _rx(
        r"\b(?:junior|jr|entry[- ]?level|entry|new[- ]?grad(?:uate)?s?|grad(?:uate)?s?|college grad\w*|early[- ]careers?|campus|trainee|fresh(?:er|[- ]grad\w*)?|associate|apprentice|"
        r"university hire|ncg|rcg|20\d\d (?:\w+ ){0,3}(?:software|hardware|fpga) (?:engineer|developer) program(?:me)?)\b|\bi\b|\b(?:engineer|developer|designer|sde|swe|level|e|l|ic)[ -]?1\b")),
]
_INTERN = _rx(
    r"\b(?:intern|interns|internships?|co-?op|working student|werkstudent\w*|praktikum|praktikant\w*|stagiaire|stage|alternan\w+|apprenti\w*|"
    r"student (?:worker|assistant|engineer|researcher|position|job)|thesis|summer (?:analyst|associate|20\d\d)|placement (?:student|year)|industrial placement)\b|インターン|实习|實習"
)
_MULTI = _rx(r"/|,|\bor\b|\bto\b|&|\band\b|\||[-–] (?=(?:senior|sr|staff|principal|mid|lead)\b)")
_RANK = {"Entry": 1, "Mid": 2, "Senior": 3, "Staff+": 4, "Manager": 5}


def classify_level(title, min_years, description=""):
    """Return (level, basis). Basis is "title", "years", "description" or "assumed"."""
    t = re.sub(r"[_]+", " ", title or "")
    # "Member of Technical Staff" is a job family, not a Staff-level title.
    t = re.sub(r"\btechnical staff\b", "", t, flags=re.I)
    t = re.sub(r"\b(?:product|program|project|sales) manager\b", "manager", t, flags=re.I)
    if _INTERN.search(t):
        return "Intern", "title"
    hits = {}
    for level, rx in _LEVEL_PATTERNS:
        m = rx.search(t)
        if m:
            hits[level] = m.span()
    if "Entry" in hits and re.search(r"\bassociate\b", t, re.I) and len(hits) > 1 and not re.search(
            r"associate\s*(?:,|/|\bor\b|to\b)", t, re.I):
        del hits["Entry"]  # "Associate Director", "Senior Associate"
    if "Manager" in hits and not re.search(r"\b(?:or|/) *(?:engineering )?manager", t, re.I):
        return "Manager", "title"
    if set(hits) == {"Staff+"} and re.search(r"\barchitect\b", t, re.I) and not re.search(r"\b(?:staff|principal|princ|distinguished|fellow)\b", t, re.I) and min_years is not None:
        hits = {}  # "Architect" alone says little, so the stated years decide
    if hits:
        if len(hits) > 1:
            spans = sorted(hits.values())
            between = t[spans[0][1]: spans[-1][0]]
            if _MULTI.search(between) and len(between) < 45:
                return min(hits, key=_RANK.get), "title"
        return max(hits, key=_RANK.get), "title"
    if min_years is not None:
        if min_years <= 1:
            return "Entry", "years"
        if min_years <= 4:
            return "Mid", "years"
        return ("Senior" if min_years <= 9 else "Staff+"), "years"
    if re.search(r"\b(?:new grad(?:uate)?s?|recent graduates?|fresh graduates?|entry[- ]level (?:role|position|engineer|opportunity)|graduate program(?:me)?)\b", description or "", re.I):
        return "Entry", "description"
    return "Mid", "assumed"


# ---------------------------------------------------------------- years

_NUM_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen".split())}
_N = r"(?:\d{1,2}(?:\.\d)?|" + "|".join(_NUM_WORDS) + r")"
_YEARS = re.compile(
    rf"(?<![\w.$€£-])(?P<low>{_N})\s*(?:\(\s*\d{{1,2}}\s*\)\s*)?(?P<plus>\+|plus\b|or more\b|or above\b)?\s*"
    rf"(?:(?:-|–|—|~|to|or|and)\s*(?P<high>{_N})\s*(?:\(\s*\d{{1,2}}\s*\)\s*)?\+?\s*)?"
    rf"[- ]?(?:\+\s*)?(?:years?|yrs?)\b(?!\s*old)(?P<tail>\+?)", re.I)
_YEARS_CJK = re.compile(r"(\d{1,2})\s*(?:年以上|年\s*이상|년\s*이상)")
_UPPER_ONLY = _rx(r"\b(?:up to|less than|under|maximum(?: of)?|max|no more than|fewer than|within)\s*$")
_EXPERIENCE = _rx(
    r"\b(?:experience[ds]?|exp|industry|professional(?:ly)?|hands[- ]on|background|track record|working (?:with|in|on|as)|work history|"
    r"in (?:a|an) (?:similar|related)|of (?:relevant|related|practical|post|design|development|software|engineering|verification|programming|rtl|asic|fpga|embedded|firmware)|"
    r"designing|developing|building|coding|programming|post[- ]qualification|in (?:software|hardware|asic|fpga|rtl|embedded|digital|firmware|verification|design))\b")
_NOT_REQUIREMENT = _rx(
    r"\b(?:for (?:over|more than|nearly|almost|the (?:last|past))|over the (?:last|past|next)|in the (?:last|past|next)|(?:last|past|next) (?:\w+ )?(?:\d+ )?years?|founded|since \d{4}|building on|legacy|heritage|years? of (?:\w+[ -]+){0,7}(?:innovation|excellence|history|leadership in)|"
    r"our (?:\w+ )?(?:history|heritage|company)|we (?:have|bring)|years? (?:sooner|earlier|later)|years? (?:in business|running|ago|contract|term|degree|programme?|vesting|anniversary)|"
    r"celebrat\w+|combined|collective|warranty|roadmap|company with|leader (?:for|in)|every|per year|vest\w*|"
    r"decades?|life ?cycle of|graduat\w+ (?:with)?in|after (?:\d+|one|two|three|four|five) years?|parental|leave|tenure|sabbatical|service award)\b")
_DEGREE_LENGTH = _rx(r"\b(?:\d|three|four|two|five)[- ]?years? (?:\w+ )?(?:degree|diploma|bachelor\w*|university|college|undergraduate|program|course)\b")
_PREFERRED_HEADER = _rx(
    r"^\W*(?:preferred|desired|desirable|nice[- ]to[- ]haves?|bonus(?: points)?|good to have|it'?s a plus|pluses|plus(?:es)?|ideal(?:ly)?|"
    r"what (?:will|would) (?:set|make) you (?:apart|stand out)|ways to stand out|additional (?:qualifications|skills)|extra credit|advantageous|what we'?d (?:love|like) to see|"
    r"(?:\w+ ){0,3}(?:preferred|desired|nice to have|a plus|stand out)(?: \w+){0,5})\W*$")
_ANY_HEADER = _rx(
    r"^\W*(?:(?:minimum|basic|required|key|core|essential|job|your|our|the|what|who|you|about|position|role|must|technical|education|benefits|compensation|responsibilit\w+|qualifications?|requirements?|skills|experience|why|how|perks)\b.{0,60})$")
_PREFERRED_INLINE = _rx(
    r"\b(?:preferred|preferably|is a plus|a plus\b|nice to have|ideally|desirable|desired|bonus|advantage(?:ous)?|would be (?:great|beneficial|ideal)|highly valued)\b")
_DEGREE = re.compile(
    r"(?P<bachelor>\b(?:[Bb]achelor(?:[’']?s)?|BACHELOR(?:[’']?S)?|B\.?\s?S\.?(?:c\.?)?(?:EE|CS|CE)?|B\.?\s?E\.?|B\.?\s?Tech\.?|BTech|BEng|B\.Eng|[Uu]ndergraduate)(?![\w])\.?)|"
    r"(?P<master>\b(?:[Mm]aster(?:[’']?s)?|MASTER(?:[’']?S)?|M\.?\s?S\.?(?:c\.?)?(?:EE|CS|CE)?|M\.?\s?E\.?|M\.?\s?Tech\.?|MTech|MEng|M\.Eng)(?![\w])\.?)|"
    r"(?P<phd>\b(?:P\.?h\.?\s?D\.?|PHD|[Dd]octora(?:te|l)\w*|[Dd]octoral)(?![\w])\.?)")


def _num(text):
    text = text.lower()
    return _NUM_WORDS[text] if text in _NUM_WORDS else int(float(text))


def _sentences(text):
    """Yield (sentence, in_preferred_section) while tracking simple section headers."""
    preferred, previous = False, ""
    for line in (text or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        if len(line) < 30 and _YEARS.search(line) and re.match(r"\W*(?:\w+ )?experience\W*$", previous, re.I):
            line = f"{previous}: {line}"  # "Experience" as a label, with the figure on the next line
        previous = line
        if len(line) < 80 and not _YEARS.search(line):
            if _PREFERRED_HEADER.match(line) and not re.search(r"\b(?:required|minimum)\b", line, re.I):
                preferred = True
                continue
            if _ANY_HEADER.match(line) or (line.endswith(":") and len(line) < 60):
                preferred = False
                continue
        for sentence in re.split(r"(?<=[a-z0-9)%][.!?])\s+(?=[A-Z•\-*])|\s*[•▪●]\s*", line):
            if sentence.strip():
                yield sentence.strip(), preferred


def _degree_groups(sentence, mentions):
    """Pair each year figure in a sentence with the degrees it applies to."""
    degrees = [(m.start(), m.lastgroup) for m in _DEGREE.finditer(sentence)]
    if not degrees:
        return [set() for _ in mentions]
    groups = []
    degrees_first = degrees[0][0] < mentions[0][0]
    for i, (start, end) in enumerate(mentions):
        if degrees_first:
            low = mentions[i - 1][1] if i else -1
            groups.append({d for pos, d in degrees if low < pos < start})
        else:
            high = mentions[i + 1][0] if i + 1 < len(mentions) else len(sentence)
            groups.append({d for pos, d in degrees if end <= pos < high})
    return groups


def parse_years(description):
    """Read the minimum years of experience a job asks for.

    Rules: alternatives tied to different degrees give the lowest non-PhD figure, separate
    requirements give the highest, and "preferred" figures are ignored.
    Returns {"min": int or None, "by_degree": {...}, "evidence": str or None}.
    """
    general, by_degree, evidence = [], {}, {}
    alternatives = []
    for sentence, in_preferred in _sentences(description):
        if in_preferred or _DEGREE_LENGTH.search(sentence) and not _EXPERIENCE.search(sentence):
            continue
        found = []
        for m in _YEARS.finditer(sentence):
            before, after = sentence[max(0, m.start() - 60): m.start()], sentence[m.end(): m.end() + 90]
            around = before[-45:] + m.group(0) + after[:40]
            if _NOT_REQUIREMENT.search(around) and not re.search(r"\b(?:minimum|at least|require\w*|must have)\b", before, re.I):
                continue
            if _DEGREE_LENGTH.match(sentence[m.start():]):
                continue
            # "20+ years in silicon validation" at the start of a bullet is a requirement without the word "experience".
            leads_bullet = (m.group("plus") or m.group("tail") or m.group("high")) and re.fullmatch(
                r"\W*(?:(?:you )?(?:have|has|possess|bring)|typically|with|minimum(?: of)?|at least|over|ideal candidate has)?\W*(?:at least|minimum(?: of)?|over)?\W*", sentence[: m.start()], re.I) and re.match(
                r"\W*(?:in|of|with|as|\w+ing)\b", after, re.I)
            if not leads_bullet and not _EXPERIENCE.search(sentence[max(0, m.start() - 100): m.end() + 110]) and not (_DEGREE.search(sentence) and m.group("plus")):
                continue
            clause = re.split(r"[;.]|,\s*(?:and |but )?(?:ideally|preferably)|\bpreferably (?:in|with|using|on|at)\b", after)[0]
            clause = re.sub(r"\((?!\s*(?:strongly |highly )?(?:preferred|desir|ideal|a plus|nice))[^)]*\)?", " ", clause)  # "(C++14 or later desirable)"
            clause = clause.split(")")[0]
            if _PREFERRED_INLINE.search(clause[:90]) or re.search(r"\b(?:preferred|ideally|preferably)\W*(?:\w+\W+){0,3}$", before, re.I):
                continue
            value = 0 if _UPPER_ONLY.search(before) else _num(m.group("low"))
            if value > 25:
                continue
            found.append((m.start(), m.end(), value))
        for m in _YEARS_CJK.finditer(sentence):
            found.append((m.start(), m.end(), int(m.group(1))))
        if not found:
            continue
        groups = _degree_groups(sentence, [(a, b) for a, b, _ in found])
        plain = []
        for (_, _, value), degrees in zip(found, groups):
            if degrees == {"phd"}:
                continue
            if degrees:
                for degree in degrees - {"phd"}:
                    # The same degree repeated across bullets: keep the first, usually the main requirement.
                    by_degree.setdefault(degree, value)
            else:
                plain.append(value)
            evidence.setdefault(value, sentence[:240])
        if plain:
            is_alternative = len(plain) > 1 and re.search(r"\bor\b", sentence, re.I) and by_degree
            (alternatives if is_alternative else general).append(min(plain) if is_alternative else max(plain))
    candidates = list(general)
    if by_degree:
        candidates.append(min(by_degree.values()))
    elif alternatives:
        candidates.append(min(alternatives))
    if not candidates:
        if re.search(r"\bno (?:prior |previous |work )?experience (?:is )?(?:required|needed|necessary)\b", description or "", re.I):
            return {"min": 0, "by_degree": {}, "evidence": "No experience required"}
        return {"min": None, "by_degree": {}, "evidence": None}
    value = max(candidates)
    return {"min": value, "by_degree": by_degree if len(by_degree) > 1 else {}, "evidence": evidence.get(value)}


# ---------------------------------------------------------------- visa

_VISA_TOPIC = _rx(
    r"\bsponsor(?:s|ed|ing|ship)?\b|\b(?:work|employment|working|skilled|dependent|dependant)?[- ]?(?:visas?)\b|\bwork (?:permits?|passes)\b|\bemployment pass\b|"
    r"\bwork(?:ing)? (?:authori[sz]ation|rights|eligibility)\b|\b(?:right|authori[sz]ed|eligible|legally able|permission|entitled|permitted) to work\b|\bcitizen(?:s|ship)?\b|\bpermanent residen\w+\b|"
    r"\bH-?1B\b|\bu\.?s\.? persons?\b|\bimmigration\b")
_IMMIGRATION = _rx(
    r"\bvisas?\b|\bimmigration\b|\bwork (?:permits?|passes|authori[sz]ation|rights)\b|\bemployment (?:pass|authori[sz]ation|sponsorship)\b|\bH-?1B\b|"
    r"\bsponsorship\b|\bto work\b|\bsponsor (?:candidates|applicants|you|work|employment|individuals|overseas|international|foreign|people|this|for)\b")
_VISA_NO = _rx(
    r"(?:\b(?:un(?:able|willing)|not (?:be )?(?:able|in a position|willing|currently able|going)|cannot|can ?not|can['’]t|won['’]t|will not|do(?:es)? not|don['’]t|doesn['’]t|not currently|isn['’]t able|aren['’]t able|not)\b"
    r"(?:\W+\w+){0,9}?\W+(?:sponsor\w*|visas?|work permits?|immigration)\b)|"
    r"\b(?:sponsorship|visas? (?:support|assistance|applications?)|sponsor)\b(?:\W+\w+){0,8}?\W+(?:not|unavailable|isn['’]t|cannot|won['’]t|unable)\b(?!\W+(?:guarantee\w*|limited|only|necessar\w*|required|need\w*))|"
    r"\bvisas? (?:\w+ ){0,2}(?:not|cannot) (?:be )?(?:provided|offered|available|sponsored|supported)\b|"
    r"\bno (?:\w+ ){0,3}(?:sponsorship|visas?)\b|"
    r"\bwithout (?:\w+[ ,]+){0,8}?(?:sponsor\w*|visas?)\b|"
    r"\b(?:not|in)eligible for (?:\w+ ){0,5}(?:sponsor\w*|visas?)\b|"
    r"\b(?:must|should|need to|only)\b[^.]{0,60}\b(?:be|hold|have|possess|consider|accept\w*)\b[^.]{0,60}\b(?:(?:u\.?s\.?|australian|singapore\w*|canadian|uk|british|new zealand|nz|american|indian|japanese)\s+(?:\w+ ){0,2}(?:citizen\w*|persons?|national\w*))|"
    r"\b(?:u\.?s\.?|united states|australian|canadian|singapore\w*|uk|british|new zealand) citizenship (?:is |status )?(?:required|mandatory|necessary)\b|"
    r"\bcitizenship\b(?: is| status)? (?:required|a must)\b|\brequires? (?:u\.?s\.?|australian|canadian|uk) citizenship\b|"
    r"\b(?:only|exclusively)\b[^.]{0,40}\b(?:citizens?|permanent residents?|prs?)\b|\b(?:citizens?|permanent residents?|prs?)(?: \w+){0,3} only\b|"
    r"\bmust (?:be|hold|have|possess)\b[^.]{0,50}\b(?:existing|current|valid|full|unrestricted|already|permanent)\b[^.]{0,40}\b(?:right|rights|authori[sz]ation|authori[sz]ed|permit|visas?|permission)\b|"
    r"\b(?:full|unrestricted|existing) (?:\w+ )?(?:working|work) rights\b")
_VISA_YES = _rx(
    r"\b(?:visas?|immigration|sponsorship)\b(?:\W+\w+){0,8}?\W+(?:available|provided|offered|supported|considered|possible|included|covered|assistance|support)\b|"
    r"\b(?:we|will|can|do|does|able to|happy to|willing to|open to|company|may)\b(?:\W+\w+){0,5}?\W+(?:sponsor\w*|provide|offer|support|assist|cover|help)\b(?:\W+\w+){0,8}?\W*(?:visas?|work permits?|immigration|employment pass|sponsorship|candidates)\b|"
    r"\b(?:visa|immigration) (?:and \w+ )?(?:sponsorship|support|assistance|sponsoring|application)\b|\brelocation (?:and|&|/|\+) visa\b|"
    r"\bsponsor(?:s|ing)? (?:\w+ ){0,3}(?:visas?|work permits?)\b|\beligible for (?:\w+ ){0,4}(?:sponsorship|visa)\b")
_VISA_QUESTION = _rx(r"\?\s*$|\b(?:will you (?:now|require|need)|do you (?:now|require|need)|whether (?:you|or not)|please (?:indicate|state|confirm)|if you (?:require|need)|require\w* (?:visa )?sponsorship (?:now|to))\b")
_VISA_SOFT = _rx(r"\b(?:not guaranteed|case[- ]by[- ]case|aren['’]t able to (?:successfully )?sponsor (?:visas )?for every)\b")
_VISA_CARD = _rx(r"\b(?:business visas?|visa (?:inc|card|direct|checkout)|mastercard|amex|american express)\b")


def parse_visa(description):
    """Return ("Yes" | "No" | "Not stated", evidence sentence or None)."""
    yes = None
    for line in (description or "").split("\n"):
        for sentence in re.split(r"(?<=[a-z0-9)][.!?])\s+(?=[A-Z])|\s*[•▪●]\s*", line):
            sentence = sentence.strip()
            if not _VISA_TOPIC.search(sentence) or _VISA_CARD.search(sentence):
                continue
            if _VISA_SOFT.search(sentence) and re.search(r"\bsponsor|visa", sentence, re.I):
                yes = yes or sentence
                continue
            if _VISA_NO.search(sentence) and re.search(
                    r"\b(?:visas?|immigration|sponsorship|work|working|citizen\w*|persons?|residents?|employment|candidates|applicants|national\w*|prs?)\b", sentence, re.I) and not re.search(
                    r"\b(?:regardless of|without regard|discriminat\w+|equal opportunity|on the basis)\b", sentence, re.I):
                return "No", sentence[:320]
            if not yes and _IMMIGRATION.search(sentence) and _VISA_YES.search(sentence) and not _VISA_QUESTION.search(sentence):
                yes = sentence
    return ("Yes", yes[:320]) if yes else ("Not stated", None)


_RELOCATION_NO = _rx(
    r"\b(?:no|not|cannot|can['’]t|unable to|does not|do not|don['’]t|won['’]t|without)\b[^.]{0,60}\brelocation (?:assistance|support|packages?|benefits?|expenses|costs?)\b|"
    r"\brelocation (?:assistance|support|packages?|benefits?|expenses|costs?)?\s?(?:\w+ ){0,3}(?:is|are|will)? ?(?:not|un)\s?(?:be )?(?:available|provided|offered|eligible|covered|included)\b")
_RELOCATION_YES = _rx(
    r"\brelocation (?:assistance|support|packages?|benefits?|bonus|allowance|stipend|expenses|reimbursement|help|costs? covered)\b|"
    r"\b(?:we|company|will|can|do)\b[^.]{0,40}\b(?:offer|provide|support|assist|help|cover|sponsor)\w*\b[^.]{0,40}\brelocat\w+|\brelocation (?:is |and visa (?:\w+ )?)?(?:available|provided|offered|covered|supported)\b")


def parse_relocation(description):
    """Return ("Yes" | "No" | "Not stated", evidence sentence or None)."""
    for sentence, _ in _sentences(description):
        if "relocat" not in sentence.lower():
            continue
        if _RELOCATION_NO.search(sentence):
            return "No", sentence[:240]
        if _RELOCATION_YES.search(sentence) and not _VISA_QUESTION.search(sentence):
            return "Yes", sentence[:240]
    return "Not stated", None


# ---------------------------------------------------------------- skills and contacts

@lru_cache(maxsize=1)
def _skill_patterns():
    compiled = []
    for name, patterns in load_config("skills.json")["skills"].items():
        compiled.append((name, [
            re.compile(p[5:]) if p.startswith("(?-i)") else re.compile(p, re.I) for p in patterns]))
    return compiled


def match_skills(title, description):
    text = f"{title}\n{description or ''}"
    return [name for name, patterns in _skill_patterns() if any(p.search(text) for p in patterns)]


_EMAIL = re.compile(r"(?<![\w.+-])([A-Za-z0-9][\w.+-]{0,63}@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24})(?![\w-])")
_BAD_LOCAL = _rx(
    r"accom+odat|accessib|adjustment|disabilit|privacy|gdpr|dpo|data.?protect|no.?reply|do.?not.?reply|legal|complian|ethic|fraud|phish|abuse|security|support|"
    r"\beeo|\bada\b|benefit|press|media|webmaster|unsubscribe|example|agenc|vendor|dataprivacy|assist")
_BAD_CONTEXT = _rx(
    r"\b(?:accom+odat\w+|disabilit\w+|accessib\w+|reasonable adjustments?|privacy|gdpr|data protection|personal data|fraud\w*|scam\w*|phishing|impersonat\w+|"
    r"legitima\w+|suspicious|report (?:it|any|them|this)|sensitive personal|bank (?:account|details)|unsolicited|agenc(?:y|ies)|assistance (?:with|in|during) (?:the )?appl\w+|special (?:needs|assistance)|technical (?:issues?|difficult\w+)|official (?:email|domain|communication)\w*)\b|반환|서류")


def find_contact_email(description):
    """An email the posting prints for applicants, or None. Never guesses."""
    text = description or ""
    for m in _EMAIL.finditer(text):
        email = m.group(1).rstrip(".")
        if _BAD_LOCAL.search(email.split("@")[0]):
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        line_end = text.find("\n", m.end())
        line = text[line_start: line_end if line_end > 0 else len(text)]
        near = line[max(0, m.start() - line_start - 250): m.end() - line_start + 150]
        if not _BAD_CONTEXT.search(near):
            return email
    return None


# ---------------------------------------------------------------- for_me and score

def is_for_me(job, settings):
    rule = settings["for_me"]
    years = job.get("min_years")
    return (
        job["track"] in rule["tracks"]
        and job["level"] not in rule["excluded_levels"]
        and (years is None or years <= rule["max_years"])
    )


def score_points(job, settings):
    """The points for each part of the score, so the page can explain it."""
    weights = settings["score"]
    years, level = job.get("min_years"), job["level"]
    if years is None:
        experience = weights["experience_by_level_if_years_missing"].get(level, 0)
    else:
        experience = weights["experience_by_years"].get(str(years), 0)
    experience = min(experience, weights["level_cap"].get(level, experience))
    return {
        "region": weights["region"].get(job["region"], 0),
        "experience": experience,
        "track": weights["track"].get(job["track"], 0),
        "visa": weights["visa"].get(job["visa"], 0),
    }


def score_max(settings):
    """The most points each part can give."""
    weights = settings["score"]
    return {
        "region": max(weights["region"].values()),
        "experience": max(*weights["experience_by_years"].values(), *weights["experience_by_level_if_years_missing"].values()),
        "track": max(weights["track"].values()),
        "visa": max(weights["visa"].values()),
    }


def score_job(job, settings):
    return sum(score_points(job, settings).values())


def classify(title, description):
    """Everything derived from the text, or None if the job is not relevant."""
    track = classify_track(title, description)
    if track is None:
        return None
    years = parse_years(description)
    level, basis = classify_level(title, years["min"], description)
    visa, visa_evidence = parse_visa(description)
    relocation, relocation_evidence = parse_relocation(description)
    return {
        "track": track,
        "track_basis": "description" if track_from_title(title) == "maybe" else "title",
        "level": level,
        "level_basis": basis,
        "min_years": years["min"],
        "years_by_degree": years["by_degree"],
        "years_evidence": years["evidence"],
        "visa": visa,
        "visa_evidence": visa_evidence,
        "relocation": relocation,
        "relocation_evidence": relocation_evidence,
        "skills": match_skills(title, description),
        "contact_email": find_contact_email(description),
    }
