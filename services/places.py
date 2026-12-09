"""City coordinates, so location can be scored by distance from the job.

CITY_COORDINATES lists cities by state with their latitude and longitude.
Southern California, where Bright Sky recruits most, is covered city by city
(including San Diego neighborhoods that people give as their location). Other
places have their main cities and a few suburbs. To cover a new market, add
its cities here; a city that isn't listed falls back to a same-state check in
ranking_service.

Coordinates are city centers, to about a mile. Distances are straight-line
miles, which is close enough for the distance bands in ranking_config.
"""

from difflib import get_close_matches
from math import asin, cos, radians, sin, sqrt


CITY_COORDINATES = {
    "ca": {
        # San Diego County
        "san diego": (32.7157, -117.1611),
        "chula vista": (32.6401, -117.0842),
        "national city": (32.6781, -117.0992),
        "imperial beach": (32.5839, -117.1131),
        "coronado": (32.6859, -117.1831),
        "bonita": (32.6578, -117.0300),
        "otay mesa": (32.5720, -116.9700),
        "san ysidro": (32.5550, -117.0450),
        "el cajon": (32.7948, -116.9625),
        "la mesa": (32.7678, -117.0231),
        "lemon grove": (32.7426, -117.0314),
        "spring valley": (32.7448, -116.9989),
        "santee": (32.8384, -116.9739),
        "lakeside": (32.8573, -116.9222),
        "alpine": (32.8351, -116.7664),
        "ramona": (33.0417, -116.8681),
        "poway": (32.9628, -117.0359),
        "la jolla": (32.8328, -117.2713),
        "mira mesa": (32.9156, -117.1439),
        "kearny mesa": (32.8336, -117.1400),
        "rancho bernardo": (33.0200, -117.0800),
        "rancho santa fe": (33.0203, -117.2028),
        "del mar": (32.9595, -117.2653),
        "solana beach": (32.9912, -117.2712),
        "encinitas": (33.0370, -117.2920),
        "carlsbad": (33.1581, -117.3506),
        "oceanside": (33.1959, -117.3795),
        "vista": (33.2000, -117.2425),
        "san marcos": (33.1434, -117.1661),
        "escondido": (33.1192, -117.0864),
        "valley center": (33.2184, -117.0342),
        "fallbrook": (33.3764, -117.2512),
        # Imperial County
        "el centro": (32.7920, -115.5631),
        "calexico": (32.6789, -115.4989),
        "imperial": (32.8476, -115.5694),
        "brawley": (32.9787, -115.5303),
        # Riverside County
        "temecula": (33.4936, -117.1484),
        "murrieta": (33.5539, -117.2139),
        "wildomar": (33.5989, -117.2800),
        "menifee": (33.6971, -117.1853),
        "lake elsinore": (33.6681, -117.3273),
        "perris": (33.7825, -117.2286),
        "hemet": (33.7476, -116.9720),
        "riverside": (33.9806, -117.3755),
        "corona": (33.8753, -117.5664),
        "eastvale": (33.9636, -117.5639),
        "jurupa valley": (33.9922, -117.4855),
        "moreno valley": (33.9425, -117.2297),
        "beaumont": (33.9295, -116.9773),
        "banning": (33.9256, -116.8764),
        "palm springs": (33.8303, -116.5453),
        "cathedral city": (33.7797, -116.4653),
        "palm desert": (33.7222, -116.3745),
        "la quinta": (33.6634, -116.3100),
        "indio": (33.7206, -116.2156),
        "coachella": (33.6803, -116.1739),
        # Orange County
        "san clemente": (33.4270, -117.6120),
        "dana point": (33.4672, -117.6981),
        "san juan capistrano": (33.5017, -117.6625),
        "laguna niguel": (33.5225, -117.7075),
        "aliso viejo": (33.5676, -117.7256),
        "mission viejo": (33.6000, -117.6720),
        "laguna hills": (33.6125, -117.7123),
        "rancho santa margarita": (33.6409, -117.6031),
        "lake forest": (33.6470, -117.6892),
        "irvine": (33.6846, -117.8265),
        "newport beach": (33.6189, -117.9298),
        "costa mesa": (33.6411, -117.9187),
        "huntington beach": (33.6595, -117.9988),
        "fountain valley": (33.7092, -117.9537),
        "santa ana": (33.7455, -117.8677),
        "tustin": (33.7459, -117.8262),
        "orange": (33.7879, -117.8531),
        "garden grove": (33.7739, -117.9414),
        "westminster": (33.7592, -118.0067),
        "anaheim": (33.8366, -117.9143),
        "cypress": (33.8170, -118.0373),
        "buena park": (33.8675, -117.9981),
        "fullerton": (33.8704, -117.9242),
        "placentia": (33.8722, -117.8703),
        "brea": (33.9167, -117.9001),
        "yorba linda": (33.8886, -117.8131),
        # Los Angeles County
        "los angeles": (34.0522, -118.2437),
        "long beach": (33.7701, -118.1937),
        "san pedro": (33.7361, -118.2923),
        "carson": (33.8317, -118.2820),
        "torrance": (33.8358, -118.3406),
        "redondo beach": (33.8492, -118.3884),
        "manhattan beach": (33.8847, -118.4109),
        "el segundo": (33.9192, -118.4165),
        "hawthorne": (33.9164, -118.3526),
        "gardena": (33.8883, -118.3090),
        "inglewood": (33.9617, -118.3531),
        "culver city": (34.0211, -118.3965),
        "santa monica": (34.0195, -118.4912),
        "compton": (33.8958, -118.2201),
        "lakewood": (33.8536, -118.1340),
        "cerritos": (33.8583, -118.0648),
        "norwalk": (33.9022, -118.0817),
        "downey": (33.9401, -118.1332),
        "whittier": (33.9792, -118.0328),
        "city of industry": (34.0197, -117.9587),
        "el monte": (34.0686, -118.0276),
        "alhambra": (34.0953, -118.1270),
        "pasadena": (34.1478, -118.1445),
        "arcadia": (34.1397, -118.0353),
        "monrovia": (34.1442, -117.9990),
        "azusa": (34.1336, -117.9076),
        "covina": (34.0900, -117.8903),
        "west covina": (34.0686, -117.9390),
        "diamond bar": (34.0286, -117.8103),
        "pomona": (34.0551, -117.7500),
        "claremont": (34.0967, -117.7198),
        "glendale": (34.1425, -118.2551),
        "burbank": (34.1808, -118.3090),
        "north hollywood": (34.1870, -118.3813),
        "van nuys": (34.1867, -118.4490),
        "san fernando": (34.2819, -118.4390),
        "santa clarita": (34.3917, -118.5426),
        "palmdale": (34.5794, -118.1165),
        "lancaster": (34.6868, -118.1542),
        # San Bernardino County
        "chino": (34.0122, -117.6889),
        "chino hills": (33.9898, -117.7326),
        "ontario": (34.0633, -117.6509),
        "montclair": (34.0775, -117.6898),
        "upland": (34.0975, -117.6484),
        "rancho cucamonga": (34.1064, -117.5931),
        "fontana": (34.0922, -117.4350),
        "rialto": (34.1064, -117.3703),
        "colton": (34.0739, -117.3137),
        "san bernardino": (34.1083, -117.2898),
        "loma linda": (34.0483, -117.2612),
        "highland": (34.1283, -117.2086),
        "redlands": (34.0556, -117.1825),
        "yucaipa": (34.0336, -117.0431),
        "hesperia": (34.4264, -117.3009),
        "victorville": (34.5362, -117.2928),
        "apple valley": (34.5008, -117.1859),
        "barstow": (34.8958, -117.0173),
        # Ventura and Santa Barbara Counties
        "thousand oaks": (34.1706, -118.8376),
        "simi valley": (34.2694, -118.7815),
        "moorpark": (34.2856, -118.8820),
        "camarillo": (34.2164, -119.0376),
        "oxnard": (34.1975, -119.1771),
        "ventura": (34.2746, -119.2290),
        "santa barbara": (34.4208, -119.6982),
        "santa maria": (34.9530, -120.4357),
        # Central and Northern California
        "san luis obispo": (35.2828, -120.6596),
        "bakersfield": (35.3733, -119.0187),
        "visalia": (36.3302, -119.2921),
        "fresno": (36.7378, -119.7871),
        "merced": (37.3022, -120.4830),
        "modesto": (37.6391, -120.9969),
        "stockton": (37.9577, -121.2908),
        "salinas": (36.6777, -121.6555),
        "monterey": (36.6002, -121.8947),
        "san jose": (37.3382, -121.8863),
        "santa clara": (37.3541, -121.9552),
        "sunnyvale": (37.3688, -122.0363),
        "palo alto": (37.4419, -122.1430),
        "fremont": (37.5485, -121.9886),
        "hayward": (37.6688, -122.0808),
        "san francisco": (37.7749, -122.4194),
        "oakland": (37.8044, -122.2712),
        "berkeley": (37.8716, -122.2727),
        "richmond": (37.9358, -122.3478),
        "walnut creek": (37.9101, -122.0652),
        "concord": (37.9780, -122.0311),
        "vallejo": (38.1041, -122.2566),
        "santa rosa": (38.4404, -122.7141),
        "sacramento": (38.5816, -121.4944),
        "elk grove": (38.4088, -121.3716),
        "roseville": (38.7521, -121.2880),
        "chico": (39.7285, -121.8375),
        "redding": (40.5865, -122.3917),
    },
    "az": {
        "yuma": (32.6927, -114.6277),
        "phoenix": (33.4484, -112.0740),
        "scottsdale": (33.4942, -111.9261),
        "tempe": (33.4255, -111.9400),
        "mesa": (33.4152, -111.8315),
        "chandler": (33.3062, -111.8413),
        "glendale": (33.5387, -112.1860),
        "tucson": (32.2226, -110.9747),
    },
    "nv": {
        "las vegas": (36.1699, -115.1398),
        "henderson": (36.0395, -114.9817),
        "reno": (39.5296, -119.8138),
    },
    "tx": {
        "dallas": (32.7767, -96.7970),
        "fort worth": (32.7555, -97.3308),
        "arlington": (32.7357, -97.1081),
        "irving": (32.8140, -96.9489),
        "garland": (32.9126, -96.6389),
        "plano": (33.0198, -96.6989),
        "frisco": (33.1507, -96.8236),
        "mckinney": (33.1972, -96.6398),
        "denton": (33.2148, -97.1331),
        "austin": (30.2672, -97.7431),
        "round rock": (30.5083, -97.6789),
        "san antonio": (29.4241, -98.4936),
        "houston": (29.7604, -95.3698),
        "sugar land": (29.6197, -95.6349),
        "katy": (29.7858, -95.8245),
        "the woodlands": (30.1658, -95.4613),
        "el paso": (31.7619, -106.4850),
    },
    "co": {
        "denver": (39.7392, -104.9903),
        "aurora": (39.7294, -104.8319),
        "colorado springs": (38.8339, -104.8214),
    },
    "ut": {"salt lake city": (40.7608, -111.8910)},
    "nm": {"albuquerque": (35.0844, -106.6504)},
    "id": {"boise": (43.6150, -116.2023)},
    "wa": {
        "seattle": (47.6062, -122.3321),
        "bellevue": (47.6101, -122.2015),
        "tacoma": (47.2529, -122.4443),
    },
    "or": {"portland": (45.5152, -122.6784)},
    "il": {"chicago": (41.8781, -87.6298)},
    "ga": {"atlanta": (33.7490, -84.3880)},
    "fl": {
        "miami": (25.7617, -80.1918),
        "orlando": (28.5383, -81.3792),
        "tampa": (27.9506, -82.4572),
        "jacksonville": (30.3322, -81.6557),
    },
    "nc": {
        "charlotte": (35.2271, -80.8431),
        "raleigh": (35.7796, -78.6382),
    },
    "tn": {"nashville": (36.1627, -86.7816)},
    "ny": {"new york": (40.7128, -74.0060)},
    "ma": {"boston": (42.3601, -71.0589)},
    "pa": {
        "philadelphia": (39.9526, -75.1652),
        "pittsburgh": (40.4406, -79.9959),
    },
    "dc": {"washington": (38.9072, -77.0369)},
    "md": {"baltimore": (39.2904, -76.6122)},
    "va": {"ashburn": (39.0438, -77.4874)},
    "mn": {"minneapolis": (44.9778, -93.2650)},
    "mo": {
        "kansas city": (39.0997, -94.5786),
        "st louis": (38.6270, -90.1994),
    },
    "mi": {"detroit": (42.3314, -83.0458)},
    "oh": {"columbus": (39.9612, -82.9988)},
    "in": {"indianapolis": (39.7684, -86.1581)},
    "la": {"new orleans": (29.9511, -90.0715)},
    "ok": {"oklahoma city": (35.4676, -97.5164)},
    "ne": {"omaha": (41.2565, -95.9345)},
}

# How close a misspelled city name must be to a listed one (difflib ratio).
# "los angles" -> "los angeles" is 0.95; "vista" -> "visalia" is 0.67.
FUZZY_CUTOFF = 0.85

# Regions people give as their location, and the city to measure from.
# Keys are normalized (lowercase, punctuation removed).
REGION_ALIASES = {
    "inland empire": ("riverside", "ca"),
    "north county": ("san marcos", "ca"),
    "north county san diego": ("san marcos", "ca"),
    "south bay san diego": ("chula vista", "ca"),
    "orange county": ("santa ana", "ca"),
    "bay area": ("san francisco", "ca"),
    "silicon valley": ("san jose", "ca"),
    "coachella valley": ("palm desert", "ca"),
    "imperial valley": ("el centro", "ca"),
    "temecula valley": ("temecula", "ca"),
    "san fernando valley": ("van nuys", "ca"),
    "dfw": ("dallas", "tx"),
    "dallas fort worth": ("dallas", "tx"),
    "st louis": ("st louis", "mo"),
    "saint louis": ("st louis", "mo"),
    "new york city": ("new york", "ny"),
    "nyc": ("new york", "ny"),
    "washington dc": ("washington", "dc"),
}

# Words around a city name that don't change where it is:
# "Greater San Diego Area", "San Diego Metropolitan Area", "San Diego County".
_PREFIXES = ("greater ",)
_SUFFIXES = (
    " metropolitan area", " metro area", " metroplex", " metro",
    " bay area", " county", " area", " region",
)


def _clean(name: str) -> str:
    """Strip region words, so "greater san diego area" becomes "san diego"."""

    name = " ".join(str(name or "").split())
    changed = True
    while changed:
        changed = False
        for prefix in _PREFIXES:
            if name.startswith(prefix):
                name = name[len(prefix):]
                changed = True
        for suffix in _SUFFIXES:
            if name.endswith(suffix) and len(name) > len(suffix):
                name = name[: -len(suffix)]
                changed = True
    return name.strip()


def find_city(city: str, state: str | None = None,
              prefer_state: str | None = None) -> tuple[str, str, tuple[float, float]] | None:
    """Look up a normalized city name. Returns (city, state, coordinates).

    With a state, only that state is searched. Without one, prefer_state
    (usually the job's state) is tried first, then any state where the name
    is unique. Returns None when the city isn't in the table or is ambiguous.
    """

    city = str(city or "").strip()
    if not city:
        return None

    for name in (city, _clean(city)):
        if name in REGION_ALIASES:
            alias_city, alias_state = REGION_ALIASES[name]
            if state and state != alias_state:
                return None
            return alias_city, alias_state, CITY_COORDINATES[alias_state][alias_city]

        if state:
            found = CITY_COORDINATES.get(state, {}).get(name)
            if found:
                return name, state, found
            continue

        if prefer_state and name in CITY_COORDINATES.get(prefer_state, {}):
            return name, prefer_state, CITY_COORDINATES[prefer_state][name]

        matches = [
            code for code, cities in CITY_COORDINATES.items() if name in cities
        ]
        if len(matches) == 1:
            return name, matches[0], CITY_COORDINATES[matches[0]][name]

    # Not found as typed: allow a small misspelling ("los angles"), within the
    # given state, else the preferred state, else any state if only one
    # city is that close.
    name = _clean(city)
    tries = [state] if state else [code for code in (prefer_state, None) if code or code is None]
    for code in tries:
        states = [code] if code else list(CITY_COORDINATES)
        close = [
            (match, each)
            for each in states
            for match in get_close_matches(name, CITY_COORDINATES.get(each, {}), n=1, cutoff=FUZZY_CUTOFF)
        ]
        if len(close) == 1:
            match, each = close[0]
            return match, each, CITY_COORDINATES[each][match]
        if close:
            return None

    return None


def miles_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Straight-line distance in miles (haversine)."""

    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 3958.8 * asin(sqrt(h))
