#!/usr/bin/env python3
"""Does each task vector do its own task? Add it to a prompt with no examples, "Q: <input>\\nA:".

For each task: the task vector is added at the final token after layer l, times scale s. (l, s) is chosen on the
first N_DEV evaluation queries over ADD_LAYERS x ADD_SCALES; accuracy is reported on the rest.
References on the same queries: no task vector; N_SHOT examples (no task vector).
Correct = answer starts with the true answer ("any_capital" tasks: with any capital in the dataset).
Output: results/eval_own.json (includes the chosen (layer, scale) per task, used by eval_landmark.py)
Usage: eval_own.py [--tasks ...] [--smoke]
"""
from __future__ import annotations

import argparse
import json
import random
import time

import torch

import config
import tasks as T
from model import Runner, load


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="GF,F,G,country_city,word_capital")
    ap.add_argument("--smoke", action="store_true")
    args = ap.parse_args()
    out = config.RESULTS / ("smoke" if args.smoke else "")
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)

    tok, model = load()
    R = Runner(tok, model)
    lm = T.load_landmarks()
    tasks = T.build_tasks(lm)
    capitals = sorted({r["GFx"] for r in lm["all"]})
    tvs = {k: v.to(R.device).float() for k, v in torch.load(out / "task_vectors.pt").items()}

    def correct(ans, target, task):
        if task.eval_kind == "any_capital":
            return any(T.matches(ans, c) for c in capitals)
        return T.matches(ans, target, aliases=True)

    res = {}
    for name in args.tasks.split(","):
        task = tasks[name]
        qs = list(task.eval_pairs)
        random.Random(f"eval:{name}").shuffle(qs)
        n_dev = min(config.N_DEV, len(qs) // 2)
        dev, test = qs[:n_dev], qs[n_dev:]
        if args.smoke:
            dev, test = dev[:4], test[:6]
        acc = lambda qset, add: sum(correct(R.greedy(R.enc(T.zero_shot(q)), add=add), a, task) for q, a in qset) / len(qset)
        grid = {}
        for l in config.ADD_LAYERS:
            for s in config.ADD_SCALES:
                grid[f"L{l}x{s:g}"] = round(acc(dev, {l: s * tvs[name]}), 3)
        best = max(grid, key=grid.get)
        l, s = int(best[1:best.index("x")]), float(best[best.index("x") + 1:])
        rng = random.Random(f"shot:{name}")
        shot = sum(correct(R.greedy(R.enc(task.prompt(rng, (q, a))[0])), a, task) for q, a in test) / len(test)
        res[name] = {"description": task.description, "n_dev": len(dev), "n_test": len(test),
                     "dev_grid": grid, "chosen": {"layer": l, "scale": s},
                     "test_accuracy": {"no_task_vector": round(acc(test, {}), 3),
                                       "task_vector": round(acc(test, {l: s * tvs[name]}), 3),
                                       f"{config.N_SHOT}_examples": round(shot, 3)}}
        log(task=name, chosen=res[name]["chosen"], **res[name]["test_accuracy"])
    old = json.loads((out / "eval_own.json").read_text()) if (out / "eval_own.json").exists() else {}
    (out / "eval_own.json").write_text(json.dumps({**old, **res}, indent=1, ensure_ascii=False))
    log(phase="done")


if __name__ == "__main__":
    main()
