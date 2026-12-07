"""Task definitions and prompts.

Every task is a list of (input, answer) pairs. A prompt is N_SHOT example pairs followed by a query:
    "Q: <input>\\nA: <answer>\\n\\n" * N_SHOT + "Q: <query>\\nA:"
Head scoring uses a control prompt with the same examples:
    kind "answer":       answers shuffled so none matches its input; score = log p(true answer of the query)
    kind "capital_mass": answers replaced by random words;         score = log P(first token is any capital)
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field

import config

COUNTRY_ALIASES = {"United Kingdom": ["UK", "Britain", "England", "Scotland", "Wales"],
                   "United States": ["USA", "US", "America"],
                   "People's Republic of China": ["China"], "Czech Republic": ["Czechia"],
                   "Netherlands": ["Holland"]}

# Largest city other than the capital.
CITY = {"United States": "New York City", "United Kingdom": "Manchester", "Germany": "Hamburg", "Italy": "Milan",
        "Turkey": "Istanbul", "Spain": "Barcelona", "Russia": "Saint Petersburg", "Poland": "Kraków",
        "China": "Shanghai", "Egypt": "Alexandria", "Sweden": "Gothenburg", "France": "Marseille",
        "Greece": "Thessaloniki", "India": "Mumbai", "Austria": "Graz", "Netherlands": "Rotterdam", "Japan": "Osaka",
        "Bulgaria": "Plovdiv", "Denmark": "Aarhus", "Australia": "Sydney", "Canada": "Toronto", "Switzerland": "Zurich",
        "Ireland": "Cork", "Israel": "Tel Aviv", "Norway": "Bergen", "Ukraine": "Kharkiv",
        "Vietnam": "Ho Chi Minh City", "Pakistan": "Karachi", "Nigeria": "Lagos", "Brazil": "São Paulo",
        "Mexico": "Guadalajara", "Czech Republic": "Brno", "South Korea": "Busan", "Saudi Arabia": "Jeddah",
        "Kazakhstan": "Almaty", "Morocco": "Casablanca", "Tanzania": "Dar es Salaam", "Belgium": "Antwerp",
        "Argentina": "Córdoba", "Colombia": "Medellín", "Portugal": "Porto", "Indonesia": "Surabaya",
        "New Zealand": "Auckland", "South Africa": "Johannesburg", "Chile": "Valparaíso",
        "Romania": "Cluj-Napoca", "Finland": "Tampere", "Hungary": "Debrecen", "Thailand": "Chiang Mai"}

WORDS = ["apple", "river", "pencil", "garden", "window", "silver", "candle", "mountain", "blanket", "orange", "violin",
         "bottle", "ladder", "feather", "planet", "carpet", "tiger", "marble", "button", "kettle", "forest", "rocket",
         "pillow", "hammer", "lemon", "anchor", "basket", "camera", "dragon", "engine", "falcon", "guitar", "helmet",
         "island", "jacket", "kitten", "lantern", "magnet", "needle", "oyster", "parrot", "quilt", "saddle", "tunnel",
         "umbrella", "velvet", "wagon", "yogurt", "zipper", "bridge", "cactus", "dolphin", "puzzle", "sandal"]

# Fixed examples used only to get the model's own answer for a landmark's city (eval_landmark.py).
CITY_DEMOS = [("Golden Gate Bridge", "San Francisco"), ("Leaning Tower of Pisa", "Pisa"),
              ("Cologne Cathedral", "Cologne"), ("Sagrada Família", "Barcelona"), ("Taj Mahal", "Agra"),
              ("Hermitage Museum", "Saint Petersburg"), ("Big Ben", "London"), ("Wawel Castle", "Kraków"),
              ("Forbidden City", "Beijing"), ("Kinkaku-ji", "Kyoto"), ("Christ the Redeemer", "Rio de Janeiro"),
              ("Sydney Opera House", "Sydney")]


# Fixed examples for asking several questions about a landmark (content_avg.py).
# landmark: country, capital, currency, language, city
FACT_DEMOS = [
    ("Golden Gate Bridge", "United States", "Washington, D.C.", "Dollar", "English", "San Francisco"),
    ("Leaning Tower of Pisa", "Italy", "Rome", "Euro", "Italian", "Pisa"),
    ("Cologne Cathedral", "Germany", "Berlin", "Euro", "German", "Cologne"),
    ("Sagrada Família", "Spain", "Madrid", "Euro", "Spanish", "Barcelona"),
    ("Taj Mahal", "India", "New Delhi", "Rupee", "Hindi", "Agra"),
    ("Hermitage Museum", "Russia", "Moscow", "Ruble", "Russian", "Saint Petersburg"),
    ("Big Ben", "United Kingdom", "London", "Pound", "English", "London"),
    ("Wawel Castle", "Poland", "Warsaw", "Zloty", "Polish", "Kraków"),
    ("Forbidden City", "China", "Beijing", "Yuan", "Chinese", "Beijing"),
    ("Kinkaku-ji", "Japan", "Tokyo", "Yen", "Japanese", "Kyoto"),
    ("Christ the Redeemer", "Brazil", "Brasília", "Real", "Portuguese", "Rio de Janeiro"),
    ("Sydney Opera House", "Australia", "Canberra", "Dollar", "English", "Sydney"),
]
QUESTIONS = ("country", "capital", "currency", "language", "city")


def fact_prompt(question: str, landmark: str) -> str:
    j = 1 + QUESTIONS.index(question)
    return qa([(d[0], d[j]) for d in FACT_DEMOS], landmark)


def qa(pairs: list[tuple[str, str]], query: str) -> str:
    return "".join(f"Q: {a}\nA: {b}\n\n" for a, b in pairs) + f"Q: {query}\nA:"


def zero_shot(query: str) -> str:
    return f"Q: {query}\nA:"


def load_landmarks() -> dict[str, list[dict]]:
    """Unique landmarks from the manifest, shuffled once and split into learn / test / mean."""
    seen, rows = set(), []
    for line in open(config.MANIFEST, encoding="utf-8"):
        q = json.loads(line)["query"]
        if not all(isinstance(q.get(k), str) and q[k].strip() for k in ("x", "Fx", "GFx")) or q["x"] in seen:
            continue
        seen.add(q["x"])
        rows.append({"x": q["x"], "Fx": q["Fx"], "GFx": q["GFx"]})
    random.Random(config.SEED).shuffle(rows)
    a, b = config.N_LEARN, config.N_LEARN + config.N_TEST
    return {"learn": rows[:a], "test": rows[a:b], "mean": rows[b:b + config.N_MEAN],
            "rest": rows[b + config.N_MEAN:], "all": rows}


@dataclass
class Task:
    name: str
    description: str
    pairs: list[tuple[str, str]]          # pool used for examples and learning queries
    score_kind: str = "answer"            # "answer" or "capital_mass"
    eval_pairs: list[tuple[str, str]] = field(default_factory=list)   # queries for eval_own.py
    eval_kind: str = "exact"              # "exact" (true answer) or "any_capital"

    def prompt(self, rng: random.Random, query: tuple[str, str]) -> tuple[str, str, str]:
        """(prompt, control prompt, query's answer)."""
        pool = [p for p in self.pairs if p[0] != query[0]]
        demos = rng.sample(pool, config.N_SHOT)
        if self.score_kind == "answer":
            labs = [b for _, b in demos]
            sh = labs[:]
            for _ in range(1000):
                rng.shuffle(sh)
                if all(x != y for x, y in zip(sh, labs)):
                    break
            ctrl = qa([(a, s) for (a, _), s in zip(demos, sh)], query[0])
        else:
            ctrl = qa([(a, w) for (a, _), w in zip(demos, rng.sample(WORDS, config.N_SHOT))], query[0])
        return qa(demos, query[0]), ctrl, query[1]


def build_tasks(lm: dict[str, list[dict]]) -> dict[str, Task]:
    learn, test = lm["learn"], lm["test"]
    capitals = sorted({r["GFx"] for r in lm["all"]})
    cc = sorted({(r["Fx"], r["GFx"]) for r in lm["all"]})
    rng = random.Random(config.SEED + 1)
    words_caps = [(w, rng.choice(capitals)) for w in WORDS]
    return {
        "GF": Task("GF", "landmark -> capital", [(r["x"], r["GFx"]) for r in learn],
                   eval_pairs=[(r["x"], r["GFx"]) for r in test]),
        "F": Task("F", "landmark -> country", [(r["x"], r["Fx"]) for r in learn],
                  eval_pairs=[(r["x"], r["Fx"]) for r in test]),
        "G": Task("G", "country -> capital", cc, eval_pairs=cc),
        "country_city": Task("country_city", "country -> largest non-capital city", sorted(CITY.items()),
                             eval_pairs=sorted(CITY.items())),
        "word_capital": Task("word_capital", "random word -> random capital", words_caps, score_kind="capital_mass",
                             eval_pairs=words_caps, eval_kind="any_capital"),
    }


def norm(s: str | None) -> str:
    return (s or "").strip().rstrip(".").lower()


def matches(answer: str | None, target: str, aliases: bool = False) -> bool:
    """Answer starts with the target (or, for countries, one of its aliases)."""
    a = norm(answer)
    names = [target] + (COUNTRY_ALIASES.get(target, []) if aliases else [])
    return any(n and (a == norm(n) or a.startswith(norm(n) + " ") or a.startswith(norm(n) + ","))
               for n in names)


def own_city(runner, landmark: str) -> str:
    """The model's own answer for the landmark's city, from the fixed CITY_DEMOS prompt."""
    return runner.greedy(runner.enc(qa(CITY_DEMOS, landmark)))


CLASSES = ("capital", "country", "city", "other_capital", "other")


def classify(answer: str, row: dict, city: str, capitals: list[str]) -> str:
    """capital = true capital; country = landmark's country (with aliases); city = the model's own city answer
    for the landmark (when it is neither); other_capital = another dataset capital; else other."""
    if matches(answer, row["GFx"]):
        return "capital"
    if matches(answer, row["Fx"], aliases=True):
        return "country"
    if city and not matches(city, row["GFx"]) and not matches(city, row["Fx"], aliases=True) and matches(answer, city):
        return "city"
    if any(matches(answer, c) for c in capitals):
        return "other_capital"
    return "other"
