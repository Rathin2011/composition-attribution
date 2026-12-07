#!/usr/bin/env python3
"""Remove each task vector's direction from the landmark -> capital prompt and see what changes.

Prompt: N_SHOT landmark -> capital examples (from the "learn" landmarks) + a test landmark.
At the final token, after every layer from REMOVE_START to the last, with u = unit task vector:
  mean  h <- h - u u^T (h - m_l)   m_l = average final-token state on "Q: <landmark>\\nA:" ("mean" landmarks)
  zero  h <- h - u u^T h
Control: a random direction.
Measured per condition: answer class (tasks.classify); mean log p of the capital and of the country;
logit-lens median rank of the country and the capital at LENS_LAYERS.
Output: results/remove_tv.json
Usage: remove_tv.py [--smoke]
"""
from __future__ import annotations

import argparse
import json
import random
import time
from collections import Counter

import torch

import config
import tasks as T
from model import Runner, load


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--only", default="", help="answers only, for these conditions joined by +, e.g. none+GF|mean; "
                    "saves every answer to remove_tv_answers.json")
    args = ap.parse_args()
    out = config.RESULTS / ("smoke" if args.smoke else "")
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)

    tok, model = load()
    R = Runner(tok, model)
    lm = T.load_landmarks()
    test, mean_set = (lm["test"][:10], lm["mean"][:20]) if args.smoke else (lm["test"], lm["mean"])
    capitals = sorted({r["GFx"] for r in lm["all"]})
    gf = T.build_tasks(lm)["GF"]
    tvs = {k: v.to(R.device).float() for k, v in torch.load(out / "task_vectors.pt").items()}

    # no-example averages of the final-token state
    m = {l: torch.zeros(R.d, device=R.device) for l in range(R.L)}
    for r in mean_set:
        R.forward(R.enc(T.zero_shot(r["x"])), cap_resid=True)
        for l in range(R.L):
            m[l] += R.got[("h", l)] / len(mean_set)
    zero = {l: torch.zeros(R.d, device=R.device) for l in range(R.L)}
    g = torch.Generator(device="cpu").manual_seed(config.SEED)
    dirs = {k: v / v.norm() for k, v in tvs.items()}
    dirs["random"] = (lambda v: v / v.norm())(torch.randn(R.d, generator=g).to(R.device))

    conds = {"none": None}
    for mode, base in (("mean", m), ("zero", zero)):
        for k, u in dirs.items():
            conds[f"{k}|{mode}"] = {"u": u, "m": base}
    if args.only:
        conds = {c: conds[c] for c in args.only.split("+")}

    cities = {r["x"]: T.own_city(R, r["x"]) for r in test}
    rng = random.Random(f"{config.SEED}:remove")
    prompts = {r["x"]: gf.prompt(rng, (r["x"], r["GFx"]))[0] for r in test}
    log(phase="setup", n_test=len(test), n_mean=len(mean_set))

    res = {}
    for c, rem in conds.items():
        counts, lp_cap, lp_cty = Counter(), 0.0, 0.0
        ranks = {"country": {l: [] for l in config.LENS_LAYERS}, "capital": {l: [] for l in config.LENS_LAYERS}}
        examples = []
        for r in test:
            ids = R.enc(prompts[r["x"]])
            ans = R.greedy(ids, remove=rem)
            cls = T.classify(ans, r, cities[r["x"]], capitals)
            counts[cls] += 1
            if args.only:
                examples.append({"landmark": r["x"], "capital": r["GFx"], "country": r["Fx"],
                                 "city": cities[r["x"]], "answer": ans, "class": cls})
                continue
            lp_cap += float(R.logp(ids, r["GFx"], remove=rem)[0])
            lp_cty += float(R.logp(ids, r["Fx"], remove=rem)[0])
            R.forward(ids, remove=rem, cap_resid=True)
            rk = R.lens_ranks({"country": R.enc(" " + r["Fx"])[0], "capital": R.enc(" " + r["GFx"])[0]})
            for k in ranks:
                for l in config.LENS_LAYERS:
                    ranks[k][l].append(rk[k][l])
            if len(examples) < 20:
                examples.append({"landmark": r["x"], "answer": ans, "class": cls})
        n = len(test)
        if args.only:
            res[c] = {"shares": {k: round(counts[k] / n, 3) for k in T.CLASSES}, "answers": examples}
            log(cond=c, **res[c]["shares"])
            continue
        med = lambda v: sorted(v)[len(v) // 2]
        res[c] = {"shares": {k: round(counts[k] / n, 3) for k in T.CLASSES},
                  "mean_logp_capital": round(lp_cap / n, 3), "mean_logp_country": round(lp_cty / n, 3),
                  "median_rank_country": {l: med(v) for l, v in ranks["country"].items()},
                  "median_rank_capital": {l: med(v) for l, v in ranks["capital"].items()},
                  "examples": examples}
        log(cond=c, **res[c]["shares"])
    (out / ("remove_tv_answers.json" if args.only else "remove_tv.json")).write_text(json.dumps({"n_test": len(test), "remove_from_layer": config.REMOVE_START,
                                                    "conditions": res}, indent=1, ensure_ascii=False))
    log(phase="done")


if __name__ == "__main__":
    main()
