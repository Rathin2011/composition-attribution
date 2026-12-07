#!/usr/bin/env python3
"""What does each task vector make the model say about a landmark? Add it to "Q: <landmark>\\nA:" (no examples).

Test landmarks (tasks.load_landmarks "test"). Each task vector is added at the final token:
  own setting     its own (layer, scale) from eval_own.json
  shared setting  GF's (layer, scale), so all vectors are compared at one place
Controls: no task vector; a random direction with GF's norm at GF's setting.
Each answer is classified (tasks.classify): true capital / the landmark's country / the landmark's city (the model's
own city answer) / another capital / other.
Output: results/eval_landmark.json (shares per class, and the first 20 answers per condition)
Usage: eval_landmark.py [--smoke]
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter

import torch

import config
import tasks as T
from model import Runner, load


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--fixed", default="", help="one shared setting for every task vector, e.g. 16x3")
    args = ap.parse_args()
    out = config.RESULTS / ("smoke" if args.smoke else "")
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)

    tok, model = load()
    R = Runner(tok, model)
    lm = T.load_landmarks()
    test = lm["test"][:10] if args.smoke else lm["test"]
    capitals = sorted({r["GFx"] for r in lm["all"]})
    tvs = {k: v.to(R.device).float() for k, v in torch.load(out / "task_vectors.pt").items()}
    chosen = {k: v["chosen"] for k, v in json.loads((out / "eval_own.json").read_text()).items()}
    gl, gs = chosen["GF"]["layer"], chosen["GF"]["scale"]
    g = torch.Generator(device="cpu").manual_seed(config.SEED)
    rnd = torch.randn(R.d, generator=g).to(R.device)
    rnd = rnd / rnd.norm() * tvs["GF"].norm()

    if args.fixed:
        fl, fs = int(args.fixed.split("x")[0]), float(args.fixed.split("x")[1])
        conds = {"none": {}, "random": {fl: fs * rnd}, **{k: {fl: fs * v} for k, v in tvs.items()}}
    else:
        conds = {"none": {}, "random(GF setting)": {gl: gs * rnd}}
    for k, v in ({} if args.fixed else tvs).items():
        if k in chosen:
            conds[f"{k}(own L{chosen[k]['layer']} x{chosen[k]['scale']:g})"] = {chosen[k]["layer"]: chosen[k]["scale"] * v}
        conds[f"{k}(GF setting)"] = {gl: gs * v}

    cities = {r["x"]: T.own_city(R, r["x"]) for r in test}
    log(phase="cities", examples=list(cities.items())[:5])
    res = {}
    for c, add in conds.items():
        counts, examples = Counter(), []
        for r in test:
            ans = R.greedy(R.enc(T.zero_shot(r["x"])), add=add)
            cls = T.classify(ans, r, cities[r["x"]], capitals)
            counts[cls] += 1
            if len(examples) < 20:
                examples.append({"landmark": r["x"], "answer": ans, "class": cls,
                                 "capital": r["GFx"], "country": r["Fx"], "city": cities[r["x"]]})
        res[c] = {"shares": {k: round(counts[k] / len(test), 3) for k in T.CLASSES}, "examples": examples}
        log(cond=c, **res[c]["shares"])
    fn = out / (f"eval_landmark_fixed_L{args.fixed}.json" if args.fixed else "eval_landmark.json")
    fn.write_text(json.dumps({"n_test": len(test), "setting": args.fixed or "own / GF", "conditions": res}, indent=1,
                                                       ensure_ascii=False))
    log(phase="done")


if __name__ == "__main__":
    main()
