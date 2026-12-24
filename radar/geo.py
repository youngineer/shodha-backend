"""Turn free-text locations into countries, cities and a region."""
import re

# code: (name, aliases, cities). The first city spelling is the one displayed.
PLACES = {
    # APAC outside India
    "SG": ("Singapore", ["singapore", "sgp"], []),
    "AU": ("Australia", ["australia", "aus", "new south wales", "nsw", "queensland", "south australia", "western australia"],
           ["sydney", "melbourne", "brisbane", "adelaide", "canberra", "perth", "hobart", "gold coast", "newcastle nsw"]),
    "JP": ("Japan", ["japan", "jpn"], ["tokyo", "東京都", "東京", "大阪", "名古屋", "osaka", "yokohama", "kyoto", "nagoya", "fukuoka", "sendai", "tsukuba", "kumamoto", "hiroshima", "atsugi", "kawasaki", "shinagawa", "sapporo"]),
    "MY": ("Malaysia", ["malaysia", "mys"], ["penang", "pulau pinang", "bayan lepas", "kuala lumpur", "cyberjaya", "selangor", "petaling jaya", "kulim", "johor", "johor bahru", "george town", "ipoh", "batu kawan"]),
    "TW": ("Taiwan", ["taiwan", "twn", "t'ai-wan", "taiwan region"], ["taipei", "new taipei", "hsinchu", "zhubei", "taichung", "tainan", "kaohsiung", "taoyuan", "sanchong", "neihu", "linkou"]),
    "HK": ("Hong Kong", ["hong kong", "hongkong", "hkg", "hksar"], []),
    "KR": ("South Korea", ["south korea", "korea", "kor", "republic of korea"], ["seoul", "seongnam", "pangyo", "suwon", "bundang", "hwaseong", "busan", "incheon", "icheon", "pyeongtaek", "daejeon"]),
    "NZ": ("New Zealand", ["new zealand", "nzl"], ["auckland", "wellington", "christchurch", "mahia"]),
    "CN": ("China", ["china", "chn", "prc"], ["shanghai", "beijing", "shenzhen", "suzhou", "hangzhou", "chengdu", "guangzhou", "wuhan", "nanjing", "xi'an", "xian", "xiamen", "dalian", "tianjin", "chongqing", "wuxi", "zhuhai", "hefei", "dongguan"]),
    "MO": ("Macau", ["macau", "macao"], []),
    "VN": ("Vietnam", ["vietnam", "viet nam", "vnm"], ["ho chi minh city", "ho chi minh", "hanoi", "ha noi", "da nang", "danang", "saigon"]),
    "TH": ("Thailand", ["thailand", "tha"], ["bangkok", "chonburi", "ayutthaya", "chiang mai", "samut prakan", "nakhon ratchasima"]),
    "PH": ("Philippines", ["philippines", "phl"], ["manila", "cavite", "makati", "taguig", "cebu", "quezon city", "laguna"]),
    "ID": ("Indonesia", ["indonesia", "idn"], ["jakarta", "batam", "bandung", "surabaya"]),
    "LK": ("Sri Lanka", ["sri lanka"], ["colombo"]),
    "BD": ("Bangladesh", ["bangladesh"], ["dhaka"]),
    "KH": ("Cambodia", ["cambodia"], ["phnom penh"]),
    # India
    "IN": ("India", ["india", "ind", "karnataka", "telangana", "tamil nadu", "maharashtra", "uttar pradesh", "haryana", "kerala", "gujarat", "andhra pradesh", "west bengal", "rajasthan"],
           ["bengaluru", "bangalore", "hyderabad", "chennai", "pune", "noida", "gurugram", "gurgaon", "mumbai", "new delhi", "delhi", "kolkata", "ahmedabad", "coimbatore", "kochi", "cochin", "thiruvananthapuram", "trivandrum", "mysore", "mysuru", "vizag", "visakhapatnam", "mohali", "chandigarh", "jaipur", "indore", "nagpur", "bhubaneswar", "gift city", "gandhinagar", "vadodara", "sanand"]),
    # Rest of the world
    "US": ("United States", ["united states", "united states of america", "usa", "u.s.", "u.s.a."],
           ["new york", "new york city", "nyc", "san francisco", "bay area", "san jose", "santa clara", "sunnyvale", "mountain view", "palo alto", "menlo park", "cupertino", "milpitas", "fremont", "san mateo", "redwood city", "foster city", "seattle", "bellevue", "kirkland", "redmond", "austin", "dallas", "houston", "chicago", "boston", "denver", "boulder", "longmont", "broomfield", "los angeles", "san diego", "irvine", "costa mesa", "el segundo", "long beach", "phoenix", "chandler", "tempe", "scottsdale", "atlanta", "miami", "tampa", "orlando", "raleigh", "durham", "charlotte", "washington dc", "washington, d.c", "arlington", "huntsville", "philadelphia", "pittsburgh", "detroit", "minneapolis", "portland", "hillsboro", "boise", "salt lake city", "las vegas", "nashville", "westborough", "marlborough", "stamford", "greenwich", "fort collins", "folsom", "san antonio", "el paso", "st. louis"]),
    "CA": ("Canada", ["canada", "can", "ontario", "british columbia", "quebec", "québec", "alberta", "nova scotia", "manitoba"],
           ["toronto", "ottawa", "vancouver", "montreal", "montréal", "waterloo", "markham", "calgary", "burnaby", "kanata", "edmonton", "mississauga"]),
    "GB": ("United Kingdom", ["united kingdom", "uk", "u.k.", "gbr", "england", "scotland", "wales", "great britain", "northern ireland"],
           ["london", "cambridge", "bristol", "edinburgh", "manchester", "oxford", "reading", "southampton", "belfast", "glasgow", "leeds", "newport", "crawley", "maidenhead"]),
    "IE": ("Ireland", ["ireland", "irl"], ["dublin", "cork", "limerick", "galway", "leixlip"]),
    "DE": ("Germany", ["germany", "deu", "deutschland"], ["munich", "münchen", "berlin", "frankfurt", "hamburg", "stuttgart", "dresden", "düsseldorf", "nuremberg", "nürnberg", "duisburg", "eningen", "leipzig", "cologne", "aachen", "karlsruhe", "freiburg", "regensburg", "kassel"]),
    "NL": ("Netherlands", ["netherlands", "the netherlands", "nld", "holland"], ["amsterdam", "eindhoven", "rotterdam", "nijmegen", "delft", "utrecht", "the hague", "veldhoven", "hengelo"]),
    "FR": ("France", ["france", "fra"], ["paris", "grenoble", "toulouse", "rennes", "nice", "sophia antipolis", "lyon", "bordeaux", "cesson-sévigné", "cesson sevigne", "vélizy", "velizy", "elancourt", "cholet", "brest", "gennevilliers"]),
    "BE": ("Belgium", ["belgium", "bel"], ["brussels", "leuven", "mechelen", "ghent", "antwerp", "tubize", "charleroi"]),
    "CH": ("Switzerland", ["switzerland", "che"], ["zurich", "zürich", "geneva", "lausanne", "basel", "neuchâtel", "zug", "bern"]),
    "AT": ("Austria", ["austria", "aut"], ["vienna", "graz", "linz", "villach"]),
    "ES": ("Spain", ["spain", "esp"], ["madrid", "barcelona", "valencia", "seville", "malaga", "málaga"]),
    "PT": ("Portugal", ["portugal", "prt"], ["lisbon", "porto"]),
    "IT": ("Italy", ["italy", "ita"], ["milan", "rome", "turin", "pavia", "catania", "pisa", "florence", "genoa"]),
    "PL": ("Poland", ["poland", "pol"], ["warsaw", "krakow", "kraków", "gdansk", "gdańsk", "wroclaw", "wrocław", "katowice", "poznan", "lodz"]),
    "CZ": ("Czechia", ["czechia", "czech republic", "cze"], ["prague", "brno"]),
    "HU": ("Hungary", ["hungary", "hun"], ["budapest", "szeged"]),
    "RO": ("Romania", ["romania", "rou"], ["bucharest", "cluj-napoca", "cluj", "timisoara", "iasi", "brasov"]),
    "BG": ("Bulgaria", ["bulgaria", "bgr"], ["sofia"]),
    "RS": ("Serbia", ["serbia", "srb"], ["belgrade", "novi sad"]),
    "GR": ("Greece", ["greece", "grc"], ["athens", "thessaloniki", "patras"]),
    "SE": ("Sweden", ["sweden", "swe"], ["stockholm", "gothenburg", "linköping", "lund", "malmö", "västerås", "vaesteras", "uppsala", "kista"]),
    "NO": ("Norway", ["norway", "nor"], ["oslo", "trondheim", "bergen"]),
    "DK": ("Denmark", ["denmark", "dnk"], ["copenhagen", "aarhus", "aalborg"]),
    "FI": ("Finland", ["finland", "fin"], ["helsinki", "espoo", "oulu", "tampere"]),
    "EE": ("Estonia", ["estonia"], ["tallinn"]),
    "LT": ("Lithuania", ["lithuania"], ["vilnius", "kaunas"]),
    "UA": ("Ukraine", ["ukraine"], ["kyiv", "lviv"]),
    "CY": ("Cyprus", ["cyprus"], ["nicosia", "limassol"]),
    "LU": ("Luxembourg", ["luxembourg"], []),
    "MT": ("Malta", ["malta"], []),
    "IL": ("Israel", ["israel", "isr"], ["tel aviv", "haifa", "herzliya", "jerusalem", "petah tikva", "yokneam", "rehovot", "caesarea", "hod hasharon", "migdal haemek", "ra'anana", "raanana"]),
    "AE": ("United Arab Emirates", ["united arab emirates", "uae"], ["dubai", "abu dhabi"]),
    "SA": ("Saudi Arabia", ["saudi arabia", "sau"], ["riyadh", "jeddah", "dhahran"]),
    "QA": ("Qatar", ["qatar"], ["doha"]),
    "BH": ("Bahrain", ["bahrain"], []),
    "TR": ("Türkiye", ["turkey", "türkiye", "turkiye", "tur"], ["istanbul", "ankara", "izmir"]),
    "EG": ("Egypt", ["egypt", "egy"], ["cairo", "giza"]),
    "MA": ("Morocco", ["morocco"], ["casablanca", "rabat"]),
    "ZA": ("South Africa", ["south africa"], ["cape town", "johannesburg"]),
    "BR": ("Brazil", ["brazil", "bra", "brasil"], ["são paulo", "sao paulo", "campinas", "rio de janeiro", "porto alegre", "manaus"]),
    "MX": ("Mexico", ["mexico", "méxico", "mex"], ["guadalajara", "mexico city", "monterrey", "chihuahua", "tijuana", "juarez", "zapopan"]),
    "AR": ("Argentina", ["argentina"], ["buenos aires"]),
    "CO": ("Colombia", ["colombia"], ["bogota", "bogotá", "medellin"]),
    "CL": ("Chile", ["chile"], ["santiago"]),
    "CR": ("Costa Rica", ["costa rica", "cri"], ["heredia"]),
    "PK": ("Pakistan", ["pakistan"], ["karachi", "lahore", "islamabad"]),
}
APAC = {"SG", "AU", "JP", "MY", "TW", "HK", "KR", "NZ", "CN", "MO", "VN", "TH", "PH", "ID", "LK", "BD", "KH"}
REGION_ORDER = ["APAC", "Other", "India"]
CITY_LABEL = {
    "bangalore": "Bengaluru", "gurgaon": "Gurugram", "pulau pinang": "Penang", "bayan lepas": "Penang", "nyc": "New York",
    "new york city": "New York", "münchen": "Munich", "zürich": "Zurich", "ho chi minh": "Ho Chi Minh City", "saigon": "Ho Chi Minh City",
    "cochin": "Kochi", "trivandrum": "Thiruvananthapuram", "mysore": "Mysuru", "ha noi": "Hanoi", "xi'an": "Xi'an", "xian": "Xi'an",
    "new delhi": "Delhi", "montréal": "Montreal", "cluj": "Cluj-Napoca", "cesson-sévigné": "Cesson-Sévigné", "cesson sevigne": "Cesson-Sévigné",
    "東京都": "Tokyo", "東京": "Tokyo", "大阪": "Osaka", "名古屋": "Nagoya", "washington dc": "Washington DC", "washington, d.c": "Washington DC", "vaesteras": "Västerås", "newcastle nsw": "Newcastle",
}

US_STATES = (
    "alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|"
    "kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|"
    "new hampshire|new jersey|new mexico|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|"
    "south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming"
)
US_CODES = (
    "AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|"
    "TN|TX|UT|VT|VA|WA|WV|WI|WY|DC"
)
_US_STATE_NAME = re.compile(rf"(?<!\w)(?:{US_STATES})(?!\w)", re.I)
# "Austin, TX", "US, CA, Santa Clara", "Westborough-MA", "CA - San Jose"
_US_STATE_CODE = re.compile(rf"(?:(?<=[,(] )|(?<=,)|(?<=\w-)|(?<=- )|^)(?:{US_CODES})(?=$|[\s,;)\-/])")
_US_TOKEN = re.compile(r"(?<![\w.])(?:US|U\.S\.?)(?![\w.])")
_CA_CODES = re.compile(r"(?<=, )(?:ON|BC|QC|AB)(?=$|[\s,;)])")
_SEGMENT = re.compile(r"\s*(?:;|\||\n|•|\bor\b|\band\b)\s*")


def _word(names):
    names = sorted(names, key=len, reverse=True)
    # CJK text has no spaces, so word boundaries only apply to Latin names.
    cjk = [n for n in names if not n.isascii() and re.search(r"[\u3040-\u9fff]", n)]
    names = [n for n in names if n not in cjk]
    return re.compile("|".join(cjk + [""]) + r"(?<![\w])(?:" + "|".join(re.escape(n) for n in names) + r")(?![\w])", re.I)


_COUNTRY_RE = {code: _word(p[1]) for code, p in PLACES.items()}
_CITY_RE = {code: _word(p[2]) for code, p in PLACES.items() if p[2]}
_APAC_WORD = re.compile(r"\b(?:APAC|APJ|JAPAC|asia[- ]pacific|south ?east asia|asia)\b", re.I)


def country_name(code):
    return PLACES[code][0] if code in PLACES else None


def _segment_places(segment):
    """(country code, city label or None) pairs found in one location segment."""
    segment = segment.replace("’", "'").strip()
    cities = []
    for code, pattern in _CITY_RE.items():
        for m in pattern.finditer(segment):
            cities.append((code, m.group(0).lower(), m.span()))
    # "New Taipei" beats "Taipei"; overlapping shorter matches are dropped.
    cities = [c for c in cities if not any(o[2] != c[2] and o[2][0] <= c[2][0] and o[2][1] >= c[2][1] for o in cities)]
    countries = {code for code, pattern in _COUNTRY_RE.items() if pattern.search(segment)}
    if "CA" in countries and re.search(r"\bCAN\b", segment, re.I) and not re.search(r"\bCAN\b", segment):
        countries.discard("CA")
    if "GB" in countries and "AU" in countries and not _COUNTRY_RE["GB"].search(re.sub(r"new south wales", "", segment, flags=re.I)):
        countries.discard("GB")
    if "MX" in countries and re.search(r"new mexico", segment, re.I) and not re.search(r"(?<!new )mexico", segment, re.I):
        countries.discard("MX")
    if _CA_CODES.search(segment):
        countries.add("CA")

    state_name = _US_STATE_NAME.search(segment)
    state_code = _US_STATE_CODE.search(segment)
    us = "US" in countries or bool(_US_TOKEN.search(segment))
    foreign = {c[0] for c in cities if c[0] != "US"}
    if not us and (state_name or state_code) and not (countries - {"US"}):
        if state_name:
            us = True
        else:
            # IN, DE, CA, ID, IL, MA and CO are both US states and country codes, and WA is also Western Australia.
            code = "AU" if state_code.group(0) == "WA" else state_code.group(0)
            us = code not in foreign
    if us:
        # "Melbourne, FL" and "Cambridge, MA": the US context overrides the foreign city.
        countries.add("US")
        named = countries - {"US"}
        cities = [c for c in cities if c[0] == "US" or c[0] in named]
    found = []
    for code, city, _ in cities:
        # "London, Ontario": a named country wins over a city from elsewhere, unless it is a plain list of places.
        if countries and code not in countries and not (countries & {"HK", "SG"}):
            continue
        found.append((code, CITY_LABEL.get(city, city.title())))
    with_city = {code for code, _ in found}
    found += [(code, None) for code in sorted(countries) if code not in with_city]
    return found


def find_places(texts):
    """All places mentioned in the given location strings, in order, without repeats."""
    places = []
    for text in texts:
        for segment in _SEGMENT.split(text or ""):
            for place in _segment_places(segment):
                if place not in places:
                    places.append(place)
    with_city = {c for c, city in places if city}
    return [p for p in places if p[1] or p[0] not in with_city]


def region_of(code):
    if code == "IN":
        return "India"
    return "APAC" if code in APAC else "Other"


def locate(texts, country_codes=()):
    """Pick the best-ranked place: APAC first, then the rest of the world, then India."""
    texts = [t for t in texts if t]
    places = find_places(texts)
    known = {code for code, _ in places}
    places += [(c.upper(), None) for c in country_codes if c and c.upper() in PLACES and c.upper() not in known]
    if not places:
        region = "APAC" if any(_APAC_WORD.search(t) for t in texts) else "Other"
        return {"region": region, "country": None, "city": None, "countries": []}
    places.sort(key=lambda p: REGION_ORDER.index(region_of(p[0])))
    code, city = places[0]
    return {
        "region": region_of(code),
        "country": country_name(code),
        "city": city,
        "countries": list(dict.fromkeys(country_name(c) for c, _ in places)),
    }
