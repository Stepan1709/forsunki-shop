"""Русские названия марок и моделей: «бмв», «мерс», «спринтер», «х5» вместо BMW, Mercedes-Benz, Sprinter, X5.

Справочник хранит названия как у производителя, а пишут их чаще по-русски. Словарь общий для списков в форме автомобиля и для
поиска в магазине. Новой марки в словаре может не быть: тогда она ищется только по своему названию.
"""

import re
import unicodedata

# Марка справочника: как её пишут ещё. У отечественных марок наоборот, латиницей.
_MAKES: dict[str, tuple[str, ...]] = {
    "Audi": ("ауди",),
    "BMW": ("бмв", "бэха", "беха", "бумер"),
    "Bobcat": ("бобкэт", "бобкат"),
    "Case": ("кейс",),
    "Case IH": ("кейс",),
    "Caterpillar": ("катерпиллер", "катерпиллар", "кат", "cat"),
    "Chevrolet": ("шевроле", "шеви"),
    "Citroën": ("ситроен",),
    "Cummins": ("камминз", "каминз", "каменс", "камминс"),
    "DAF": ("даф",),
    "Dacia": ("дачия", "дача"),
    "Deutz": ("дойц", "дойтц"),
    "Deutz-Fahr": ("дойц фар", "дойтц"),
    "Doosan": ("дусан", "доосан"),
    "Fendt": ("фендт",),
    "Fiat": ("фиат",),
    "Ford": ("форд",),
    "Foton": ("фотон",),
    "Hitachi": ("хитачи",),
    "Hyster": ("хистер", "хайстер"),
    "Hyundai": ("хендай", "хендэ", "хундай", "хюндай", "хёндэ"),
    "Isuzu": ("исузу",),
    "Iveco": ("ивеко",),
    "JCB": ("джисиби", "жсб"),
    "Jaguar": ("ягуар",),
    "Jeep": ("джип",),
    "John Deere": ("джон дир", "джондир"),
    "Kia": ("киа", "кия"),
    "Komatsu": ("комацу", "коматсу"),
    "Kubota": ("кубота",),
    "Land Rover": ("ленд ровер", "лэнд ровер", "лендровер", "ровер"),
    "Lexus": ("лексус",),
    "MAN": ("ман",),
    "Mercedes-Benz": ("мерседес бенц", "мерседес", "мерс", "мерин", "мб", "mb"),
    "Mitsubishi": ("мицубиси", "митсубиси", "мицубиши", "митсубиши"),
    "Mitsubishi Fuso": ("мицубиси фусо", "митсубиси", "фусо"),
    "New Holland": ("нью холланд", "нью холанд"),
    "Nissan": ("ниссан", "нисан"),
    "Opel": ("опель",),
    "PACCAR": ("паккар",),
    "Peugeot": ("пежо",),
    "Porsche": ("порше", "порш"),
    "Renault": ("рено",),
    "SEAT": ("сеат",),
    "Saab": ("сааб",),
    "Scania": ("скания",),
    "Skoda": ("шкода",),
    "SsangYong": ("ссангйонг", "санг йонг", "сангйонг", "санъенг", "саньенг"),
    "TATA": ("тата",),
    "Takeuchi": ("такеучи",),
    "Toyota": ("тойота", "тоёта"),
    "Volkswagen": ("фольксваген", "фольцваген", "фольц", "фольк", "фв", "vw"),
    "Volvo": ("вольво",),
    "Volvo CE": ("вольво",),
    "Yanmar": ("янмар",),
    "ГАЗ": ("gaz", "газель"),
    "ЗИЛ": ("zil",),
    "ЗМЗ": ("zmz",),
    "КАМАЗ": ("kamaz",),
    "КАвЗ": ("kavz",),
    "Кировец": ("kirovets",),
    "ЛиАЗ": ("liaz",),
    "МАЗ": ("maz",),
    "ММЗ": ("mmz",),
    "МТЗ": ("mtz", "беларус", "белорус"),
    "НефАЗ": ("nefaz",),
    "ПАЗ": ("paz", "пазик"),
    "УАЗ": ("uaz", "уазик"),
    "Урал": ("ural",),
    "ЯМЗ": ("yamz",),
}

# В справочнике двигателей концерн назван иначе, чем марка машины.
_ENGINE_MAKES: dict[str, tuple[str, ...]] = {
    "Volkswagen": ("VW",),
    "Peugeot": ("Peugeot", "PSA"),
    "Citroën": ("PSA",),
}

# Слова из названий моделей.
_MODEL_WORDS: dict[str, str] = {
    "actros": "актрос", "actyon": "актион", "agrotron": "агротрон", "arocs": "арокс", "astra": "астра",
    "atego": "атего", "aumark": "аумарк", "auris": "аурис", "avensis": "авенсис", "axor": "аксор",
    "berlingo": "берлинго", "boxer": "боксер", "caddy": "кадди кэдди", "california": "калифорния",
    "canter": "кантер", "captiva": "каптива", "captur": "каптюр каптур", "cayenne": "кайен каен",
    "ceed": "сид", "cerato": "церато серато", "cherokee": "чероки", "citan": "ситан", "class": "класс",
    "clio": "клио", "compass": "компас", "connect": "коннект", "corolla": "королла", "cruiser": "крузер",
    "cruze": "круз", "daily": "дейли", "discovery": "дискавери", "dokker": "доккер", "ducato": "дукато",
    "duster": "дастер", "elantra": "элантра", "eurocargo": "еврокарго", "eurostar": "евростар",
    "eurotrakker": "евротраккер", "evoque": "эвок", "fabia": "фабия", "fe": "фе", "fluence": "флюенс",
    "focus": "фокус", "fortuner": "фортунер", "freelander": "фрилендер", "galaxy": "гэлакси галакси",
    "golf": "гольф", "grand": "гранд", "hiace": "хайс хайэйс", "hilux": "хайлюкс", "hunter": "хантер",
    "ibiza": "ибица", "insignia": "инсигния", "jetta": "джетта", "jumper": "джампер", "kangoo": "кангу",
    "kodiaq": "кодиак", "koleos": "колеос", "kyron": "кайрон", "land": "ленд лэнд", "leon": "леон",
    "lodgy": "лоджи", "logan": "логан", "macan": "макан", "magnum": "магнум", "maxxum": "максум",
    "megane": "меган", "midlum": "мидлум", "mondeo": "мондео", "multivan": "мультивен мультивэн",
    "navara": "навара", "next": "некст", "note": "ноут", "octavia": "октавия", "pajero": "паджеро",
    "panamera": "панамера", "partner": "партнер", "passat": "пассат", "pathfinder": "патфайндер",
    "patriot": "патриот", "picasso": "пикассо", "plus": "плюс", "polo": "поло", "prado": "прадо",
    "premium": "премиум", "prima": "прима", "puma": "пума", "punto": "пунто", "qashqai": "кашкай",
    "range": "рендж рэндж", "rapid": "рапид", "rexton": "рекстон", "rodius": "родиус",
    "roomster": "румстер", "rover": "ровер", "sandero": "сандеро", "santa": "санта", "scenic": "сценик",
    "series": "серия серии", "signum": "сигнум", "sorento": "соренто", "sport": "спорт",
    "sportage": "спортейдж спортаж", "sports": "спорт", "sprinter": "спринтер", "starex": "старекс",
    "stralis": "стралис", "superb": "суперб", "tiguan": "тигуан", "touareg": "туарег", "touran": "туран",
    "tourer": "турер", "trafic": "трафик", "trail": "трейл трэйл", "trakker": "траккер",
    "transit": "транзит", "transporter": "транспортер", "tucson": "туссан туксон", "vario": "варио",
    "vectra": "вектра", "vector": "вектор", "verso": "версо", "viano": "виано", "vito": "вито",
    "vivaro": "виваро", "wrangler": "вранглер", "yeti": "йети", "zafira": "зафира",
}  # fmt: skip

# Буквы, одинаковые на вид: «х5» и «ом651» набирают, не переключив раскладку.
_LATIN, _CYRILLIC = "abcehkmoptxy", "авсенкмортху"
_TO_CYRILLIC = str.maketrans(_LATIN, _CYRILLIC)
_TO_LATIN = str.maketrans(_CYRILLIC, _LATIN)
_LOOKALIKE = re.compile(f"[{_CYRILLIC}0-9.-]+")

# В запросе «форсунка на бмв» важна только марка.
_NOISE = frozenset(
    {"форсунка", "форсунки", "форсунку", "тнвд", "насос", "для", "на", "от", "двигатель"}
)
_MIN_PREFIX = 3  # «мер» уже похоже на «мерседес», а две буквы подошли бы ко многим маркам


def fold(text: str) -> str:
    """Нижний регистр, «ё» как «е», без надстрочных знаков: «Citroën» -> «citroen». «Й» остаётся собой."""
    text = text.lower().replace("ё", "е")
    plain = (
        c if c == "й" else unicodedata.normalize("NFD", c)[0]
        for c in unicodedata.normalize("NFC", text)
    )
    return "".join(plain)


def make_search(make: str) -> str:
    """Все написания марки одной строкой: в ней ищет поле «Поиск» списка."""
    return " ".join(dict.fromkeys([fold(make), *map(fold, _MAKES.get(make, ()))]))


def model_search(title: str) -> str:
    plain = fold(title).replace("'", "")
    words = re.findall(r"[a-z0-9]+", plain)
    russian = [_MODEL_WORDS[w] for w in words if w in _MODEL_WORDS]
    similar = [w.translate(_TO_CYRILLIC) for w in words if w not in _MODEL_WORDS]
    return " ".join(dict.fromkeys([plain, *russian, *similar]))


def _aliases() -> dict[str, tuple[str, ...]]:
    """Написание -> названия в справочнике двигателей."""
    found: dict[str, tuple[str, ...]] = {}
    for make, others in _MAKES.items():
        names = _ENGINE_MAKES.get(make, (make,))
        for alias in (make, *others):
            key = fold(alias).replace("-", " ")
            found[key] = tuple(dict.fromkeys((*found.get(key, ()), *names)))
    return found


_BY_ALIAS = _aliases()


def _names(phrase: str) -> tuple[str, ...]:
    phrase = phrase.replace("-", " ")  # «мерседес-бенц»
    if exact := _BY_ALIAS.get(phrase):
        return exact
    if len(phrase) < _MIN_PREFIX:
        return ()
    found = (n for alias, names in _BY_ALIAS.items() if alias.startswith(phrase) for n in names)
    return tuple(dict.fromkeys(found))


def query_variants(query: str) -> list[str]:
    """Как ещё можно понять запрос: «бмв n47» -> «BMW n47», «ом651» -> «om651». Сам запрос в список не входит."""
    words = fold(query).split()
    similar = [w.translate(_TO_LATIN) if _LOOKALIKE.fullmatch(w) else w for w in words]
    for size in (2, 1):  # сначала марки из двух слов: «ленд ровер»
        for start in range(len(words) - size + 1):
            names = _names(" ".join(words[start : start + size]))
            if names:
                rest = [
                    w
                    for i, w in enumerate(similar)
                    if not start <= i < start + size and words[i] not in _NOISE
                ]
                return [" ".join([name, *rest]) for name in names]
    return [" ".join(similar)] if similar != words else []
