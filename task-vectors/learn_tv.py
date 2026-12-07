#!/usr/bin/env python3
"""Learn one task vector per task with the same recipe (Todd et al. 2024).

For each task:
  1. N_PROMPTS prompts (N_SHOT examples + query): record each head's input and its contribution to the residual
     stream at the final token; average over prompts.
  2. Score each head on N_SCORE control prompts: replace the head's input at the final token with its average and
     measure the gain in the task's score (tasks.py: log p of the true answer with shuffled examples, or the
     probability of answering with any capital).
  3. Task vector = sum of the top K_HEADS heads' average contributions.
Output: results/task_vectors.pt {name: vector}, results/heads.json {name: [[layer, head, score], ...]}
Usage: learn_tv.py [--tasks GF,F,...] [--smoke]
"""
from __future__ import annotations

import argparse
import json
import random
import time
from collections import defaultdict

import torch

import config
import tasks as T
from model import Runner, load


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="GF,F,G,country_city,word_capital")
    ap.add_argument("--smoke", action="store_true")
    args = ap.parse_args()
    n_prompts, n_score = (8, 3) if args.smoke else (config.N_PROMPTS, config.N_SCORE)
    out = config.RESULTS / ("smoke" if args.smoke else "")
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)

    tok, model = load()
    R = Runner(tok, model)
    lm = T.load_landmarks()
    tasks = T.build_tasks(lm)
    capitals = sorted({r["GFx"] for r in lm["all"]})
    cap_first = torch.tensor(sorted({R.enc(" " + c)[0] for c in capitals}), device=R.device)
    heads = [(l, h) for l in range(R.L) for h in range(R.H)]

    def score(ids, answer, kind, rows, patch=None):
        if kind == "answer":
            return R.logp(ids, answer, rows=rows, head_patch=patch or {})
        lg = R.forward(ids, rows=rows, head_patch=patch or {})[:, -1].log_softmax(-1)
        return torch.logsumexp(lg[:, cap_first], -1)

    tvs, info = {}, {}
    for name in args.tasks.split(","):
        task = tasks[name]
        rng = random.Random(f"{config.SEED}:{name}")
        queries = [rng.choice(task.pairs) for _ in range(n_prompts)]
        items = [task.prompt(rng, q) for q in queries]
        sum_in = torch.zeros(R.L, R.H * R.D, device=R.device)
        sum_c = torch.zeros(R.L, R.H, R.d, device=R.device)
        for pr, _, _ in items:
            R.forward(R.enc(pr), cap_heads=True)
            ins, contrib = R.head_contributions()
            sum_in += ins; sum_c += contrib
        mean_in, mean_c = sum_in / len(items), sum_c / len(items)

        eff = torch.zeros(R.L, R.H, device=R.device)
        for _, ctrl, ans in items[:n_score]:
            ids = R.enc(ctrl)
            base = float(score(ids, ans, task.score_kind, 1)[0])
            for s in range(0, len(heads), config.HEAD_BATCH):
                chunk = heads[s:s + config.HEAD_BATCH]
                patch = defaultdict(list)
                for i, (l, h) in enumerate(chunk):
                    patch[l].append((i, h, mean_in[l, h * R.D:(h + 1) * R.D]))
                vals = score(ids, ans, task.score_kind, len(chunk), dict(patch))
                for (l, h), v in zip(chunk, vals.tolist()):
                    eff[l, h] += v - base
        eff /= n_score
        ranked = sorted(heads, key=lambda lh: -float(eff[lh]))[:config.K_HEADS]
        tvs[name] = sum(mean_c[l, h] for l, h in ranked).cpu()
        info[name] = {"description": task.description, "heads": [[l, h, round(float(eff[l, h]), 4)] for l, h in ranked],
                      "norm": round(float(tvs[name].norm()), 3)}
        log(task=name, top5=info[name]["heads"][:5], norm=info[name]["norm"])

    old = torch.load(out / "task_vectors.pt") if (out / "task_vectors.pt").exists() else {}
    torch.save({**old, **tvs}, out / "task_vectors.pt")
    old_info = json.loads((out / "heads.json").read_text()) if (out / "heads.json").exists() else {}
    (out / "heads.json").write_text(json.dumps({**old_info, **info}, indent=1, ensure_ascii=False))
    names = list({**old, **tvs})
    allv = {**old, **tvs}
    cos = {f"{a}|{b}": round(float(allv[a] @ allv[b] / (allv[a].norm() * allv[b].norm())), 3)
           for i, a in enumerate(names) for b in names[i + 1:]}
    (out / "tv_cosine.json").write_text(json.dumps(cos, indent=1))
    log(phase="done", cosine=cos)


if __name__ == "__main__":
    main()
