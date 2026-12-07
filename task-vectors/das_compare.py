#!/usr/bin/env python3
"""Compare the per-question name-token subspaces from das_questions.py.

1. Overlap of every pair of subspaces: ||Q_x^T Q_y||_F^2 / k (1 = same subspace; random = k / d).
2. Cross-use: swap with question X's subspace on question Y's prompt (test landmarks, same pairs for every X).
   Share of pairs whose answer becomes B's answer to Y. Controls: random subspace, whole name state.
Output: results/das_questions/compare.json
Usage: das_compare.py [--smoke]
"""
from __future__ import annotations

import argparse
import json
import random
import time

import torch

import config
import tasks as T
from das_questions import name_span
from model import Runner, load


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    args = ap.parse_args()
    root = config.RESULTS / ("smoke" if args.smoke else "") / "das_questions"
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)
    qs = [q for q in T.QUESTIONS if (root / q / "Q.pt").exists()]
    Qs = {q: torch.load(root / q / "Q.pt").float() for q in qs}
    k = config.DAS_K
    overlap = {f"{a}|{b}": round(float((Qs[a].T @ Qs[b]).pow(2).sum() / k), 3) for i, a in enumerate(qs) for b in qs[i + 1:]}
    log(phase="overlap", random=round(k / Qs[qs[0]].shape[0], 4), **overlap)

    tok, model = load()
    R = Runner(tok, model)
    L = config.DAS_LAYER
    Qd = {q: v.to(R.device) for q, v in Qs.items()}
    Qd["random"] = torch.linalg.qr(torch.randn(R.d, k, generator=torch.Generator().manual_seed(config.SEED)))[0].to(R.device)
    Qd["whole"] = None
    demo = {d[0] for d in T.FACT_DEMOS}
    test = [r for r in T.load_landmarks()["test"] if r["x"] not in demo]
    if args.smoke:
        test = test[:16]

    cap = {}
    S = {"on": False, "Q": None, "span": None, "src": None}

    def hook(_m, _i, out):
        hid = out[0] if isinstance(out, tuple) else out
        if S["on"] == "cap":
            cap["h"] = hid[0].float().clone()
            return None
        if not S["on"]:
            return None
        sp, h = S["span"], hid[0, S["span"]].float()
        new = S["src"] if S["Q"] is None else h + ((S["src"] - h) @ S["Q"]) @ S["Q"].T
        hid = hid.clone(); hid[0, sp] = new.to(hid.dtype)
        return (hid, *out[1:]) if isinstance(out, tuple) else hid

    model.model.layers[L].register_forward_hook(hook)

    @torch.no_grad()
    def gen(ids):
        seq = list(ids)
        for _ in range(config.MAX_NEW_TOKENS):
            nxt = int(model(input_ids=torch.tensor([seq], device=R.device), use_cache=False, logits_to_keep=1).logits[0, -1].argmax())
            if nxt == R.nl or "\n" in tok.decode([nxt]):
                break
            seq.append(nxt)
        return tok.decode(seq[len(ids):]).split("\n")[0].strip()

    rng = random.Random(config.SEED)
    res = {}
    for y in T.QUESTIONS:
        items = []
        for r in test:
            pr = T.fact_prompt(y, r["x"]); sp = name_span(R, pr, r["x"])
            if sp is None:
                continue
            ids = R.enc(pr)
            ans = gen(ids)
            S["on"] = "cap"
            with torch.no_grad():
                model(input_ids=torch.tensor([ids], device=R.device), use_cache=False, logits_to_keep=1)
            S["on"] = False
            h = cap["h"][sp]
            items.append({"r": r, "ids": ids, "span": sp, "ans": ans, "last": h[-1], "rest": h[:-1].mean(0) if len(sp) > 1 else h[-1]})
        prs = []
        for _ in range(4000):
            a, b = rng.sample(items, 2)
            if a["r"]["Fx"] != b["r"]["Fx"] and a["ans"] and b["ans"] and not T.matches(a["ans"], b["ans"]) and not T.matches(b["ans"], a["ans"]):
                prs.append((a, b))
            if len(prs) >= (6 if args.smoke else config.N_SWAP_PAIRS):
                break
        res[y] = {"n_pairs": len(prs)}
        for x, Q in Qd.items():
            hit = 0
            for a, b in prs:
                n = len(a["span"])
                src = torch.cat([b["rest"][None].expand(n - 1, -1), b["last"][None]]) if n > 1 else b["last"][None]
                S.update(on=True, Q=Q, span=a["span"], src=src)
                hit += T.matches(gen(a["ids"]), b["ans"])
                S["on"] = False
            res[y][x] = round(hit / max(len(prs), 1), 3)
        log(prompt_question=y, **res[y])
    (root / "compare.json").write_text(json.dumps({"overlap": overlap, "random_overlap": round(k / R.d, 4),
                                                   "cross_use_swap_to_B": res}, indent=1, ensure_ascii=False))
    log(phase="done")


if __name__ == "__main__":
    main()
