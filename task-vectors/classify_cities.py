#!/usr/bin/env python3
"""Split the "other" answers of remove_tv_answers.json into: the landmark's own name repeated, another city in the
landmark's country, and the rest.

An answer counts as "another city in the country" when the model, asked with ten "city -> country" examples
(CITY_COUNTRY_DEMOS), places it in the landmark's country. Answers already classed as capital, country, the
landmark's own city or another capital are kept as they are.
Output: results/remove_tv_answers_cities.json (shares per condition with the new classes, and a sample of answers
per new class for checking by eye)
Usage: classify_cities.py
"""
from __future__ import annotations

import json
import time
from collections import Counter

import config
import tasks as T
from model import Runner, load

CITY_COUNTRY_DEMOS = [("Lyon", "France"), ("Munich", "Germany"), ("Milan", "Italy"), ("Seville", "Spain"),
                      ("Manchester", "United Kingdom"), ("Osaka", "Japan"), ("Chicago", "United States"),
                      ("Mumbai", "India"), ("Kazan", "Russia"), ("Toronto", "Canada")]
CLASSES = ("capital", "country", "city", "country_city", "repeats_landmark", "other_capital", "other")


def main() -> None:
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)
    d = json.loads((config.RESULTS / "remove_tv_answers.json").read_text())
    tok, model = load()
    R = Runner(tok, model)
    where = {}
    others = sorted({a["answer"] for c in d["conditions"].values() for a in c["answers"] if a["class"] == "other" and a["answer"]})
    for s in others:
        where[s] = R.greedy(R.enc(T.qa(CITY_COUNTRY_DEMOS, s)))
    log(phase="located", n_unique=len(others))

    res, samples = {}, {"country_city": [], "repeats_landmark": [], "other": []}
    for c, v in d["conditions"].items():
        counts = Counter()
        for a in v["answers"]:
            cls = a["class"]
            if cls == "other":
                if a["answer"] and (T.matches(a["answer"], a["landmark"]) or T.matches(a["landmark"], a["answer"])):
                    cls = "repeats_landmark"
                elif a["answer"] and T.matches(where.get(a["answer"]), a["country"], aliases=True):
                    cls = "country_city"
                if c == "GF|mean" and len(samples[cls]) < 25:
                    samples[cls].append({"landmark": a["landmark"], "country": a["country"], "answer": a["answer"],
                                         "model_places_it_in": where.get(a["answer"])})
            counts[cls] += 1
        n = len(v["answers"])
        res[c] = {k: round(counts[k] / n, 3) for k in CLASSES}
        log(cond=c, **res[c])
    (config.RESULTS / "remove_tv_answers_cities.json").write_text(json.dumps(
        {"n_test": len(next(iter(d["conditions"].values()))["answers"]), "shares": res,
         "samples_GF_mean": samples}, indent=1, ensure_ascii=False))
    log(phase="done")


if __name__ == "__main__":
    main()
