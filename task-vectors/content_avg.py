#!/usr/bin/env python3
"""A content subspace learned without any task: average each landmark's final-token state over many tasks.

Prompts per landmark (tasks.py): five questions with fixed examples (country, capital, currency, language, city)
and the prompt with no examples. At the final token, layers CONTENT_LAYERS:
  centred state  s(x, p) - mean over landmarks of s(., p)            (removes what is specific to prompt p)
  content        c(x) = average over prompts p of the centred state
  subspace       top CONTENT_K principal directions of c(x) over the "rest" landmarks (no answers used)
Checks on the "test" landmarks:
  1. Task independence. Build c from half the prompts {capital, currency, city} and from the other half
     {country, language, none}: cosine of the two for the same landmark vs other landmarks; overlap of the two
     subspaces (||P_a^T P_b||^2 / k; random = k / d). Share of each prompt's centred state inside the subspace.
  2. Causal swap. For each question q: A's prompt for q, at the final token, replace A's coordinates in the subspace
     with B's (h <- h - P P^T (h - src)). Sources: B's state from the same prompt q ("same"); B's state from the prompt
     with no examples, shifted by the prompt means (src = s(B, none) - mean_none + mean_q) ("no_task").
     Controls: random k-dim subspace; whole state. Pairs: different countries, different answers to q.
     Measured: answer = B's / A's own answer to q (the model's greedy answers); change in log p of B's answer.
Output: results/content_avg/{subspace.pt, summary.json}
Usage: content_avg.py [--smoke]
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

PROMPTS = T.QUESTIONS + ("none",)
HALF_A, HALF_B = ("capital", "currency", "city"), ("country", "language", "none")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    args = ap.parse_args()
    out = config.RESULTS / ("smoke" if args.smoke else "") / "content_avg"
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)

    tok, model = load()
    R = Runner(tok, model)
    lm = T.load_landmarks()
    demo_names = {d[0] for d in T.FACT_DEMOS}
    rest = [r for r in lm["rest"] if r["x"] not in demo_names]
    test = [r for r in lm["test"] if r["x"] not in demo_names]
    if args.smoke:
        rest, test = rest[:40], test[:16]
    Ls, k = config.CONTENT_LAYERS, config.CONTENT_K
    text = lambda p, x: T.zero_shot(x) if p == "none" else T.fact_prompt(p, x)

    def states(rows):
        S = {l: torch.zeros(len(rows), len(PROMPTS), R.d) for l in Ls}
        for i, r in enumerate(rows):
            for j, p in enumerate(PROMPTS):
                R.forward(R.enc(text(p, r["x"])), cap_resid=True)
                for l in Ls:
                    S[l][i, j] = R.got[("h", l)].cpu()
        return S

    S_rest, S_test = states(rest), states(test)
    answers = [{q: R.greedy(R.enc(T.fact_prompt(q, r["x"]))) for q in T.QUESTIONS} for r in test]
    log(phase="states", n_rest=len(rest), n_test=len(test), example=(test[0]["x"], answers[0]))

    def unit(v):
        return v / v.norm(dim=-1, keepdim=True).clamp_min(1e-9)

    def top_dirs(C):
        return torch.linalg.svd(C - C.mean(0), full_matrices=False)[2][:k].T      # d x k

    res, saved = {}, {}
    g = torch.Generator().manual_seed(config.SEED)
    for l in Ls:
        mu = S_rest[l].mean(0)                                        # prompts x d
        cen_r, cen_t = S_rest[l] - mu, S_test[l] - mu
        idx = lambda names: [PROMPTS.index(p) for p in names]
        P = top_dirs(cen_r.mean(1))
        Pa, Pb = top_dirs(cen_r[:, idx(HALF_A)].mean(1)), top_dirs(cen_r[:, idx(HALF_B)].mean(1))
        ca, cb = unit(cen_t[:, idx(HALF_A)].mean(1)), unit(cen_t[:, idx(HALF_B)].mean(1))
        sim = ca @ cb.T
        n = sim.shape[0]
        own = float(sim.diag().mean())
        other = float((sim.sum() - sim.diag().sum()) / (n * (n - 1)))
        inside = {p: round(float(((cen_t[:, j] @ P).pow(2).sum(1) / cen_t[:, j].pow(2).sum(1)).mean()), 3)
                  for j, p in enumerate(PROMPTS)}
        c_t = cen_t.mean(1)
        res[f"L{l}"] = {"half_cosine_same_landmark": round(own, 3), "half_cosine_other_landmarks": round(other, 3),
                        "half_subspace_overlap": round(float((Pa.T @ Pb).pow(2).sum() / k), 3),
                        "random_overlap": round(k / R.d, 4),
                        "content_variance_in_subspace": round(float((c_t @ P).pow(2).sum() / c_t.pow(2).sum()), 3),
                        "prompt_state_share_in_subspace": inside}
        saved[l] = {"P": P, "mu": mu, "R": torch.linalg.qr(torch.randn(R.d, k, generator=g))[0]}
        log(layer=l, **{kk: v for kk, v in res[f"L{l}"].items() if kk != "prompt_state_share_in_subspace"})
    torch.save({l: {kk: v for kk, v in s.items()} for l, s in saved.items()}, out / "subspace.pt")

    # ---------- causal swap
    rng = random.Random(config.SEED)
    n_pairs = 6 if args.smoke else config.N_SWAP_PAIRS
    swap = {}
    for l in Ls:
        P, Rr, mu = (saved[l][kk].to(R.device) for kk in ("P", "R", "mu"))
        swap[f"L{l}"] = {}
        for q in T.QUESTIONS:
            jq, jn = PROMPTS.index(q), PROMPTS.index("none")
            pairs = []
            for a in range(len(test)):
                cand = [b for b in range(len(test)) if test[b]["Fx"] != test[a]["Fx"]
                        and answers[b][q] and not T.matches(answers[a][q], answers[b][q])]
                if cand and answers[a][q]:
                    pairs.append((a, rng.choice(cand)))
            rng.shuffle(pairs)
            pairs = pairs[:n_pairs]
            conds = ["subspace|same", "subspace|no_task", "random|same", "whole|same", "whole|no_task"]
            acc = {c: {"is_B": 0, "is_A": 0, "dlogp_B": 0.0} for c in conds}
            for a, b in pairs:
                ids = R.enc(T.fact_prompt(q, test[a]["x"]))
                src = {"same": S_test[l][b, jq].to(R.device),
                       "no_task": (S_test[l][b, jn] - S_rest[l][:, jn].mean(0) + S_rest[l][:, jq].mean(0)).to(R.device)}
                base = float(R.logp(ids, answers[b][q])[0])
                for c in conds:
                    kind, s = c.split("|")
                    sw = {l: ({"subspace": P, "random": Rr, "whole": None}[kind], src[s])}
                    ans = R.greedy(ids, swap=sw)
                    acc[c]["is_B"] += T.matches(ans, answers[b][q]); acc[c]["is_A"] += T.matches(ans, answers[a][q])
                    acc[c]["dlogp_B"] += float(R.logp(ids, answers[b][q], swap=sw)[0]) - base
            m = max(len(pairs), 1)
            swap[f"L{l}"][q] = {"n_pairs": len(pairs), **{c: {kk: round(v / m, 3) for kk, v in a_.items()} for c, a_ in acc.items()}}
            log(layer=l, question=q, **{c: swap[f"L{l}"][q][c]["is_B"] for c in conds})
    (out / "summary.json").write_text(json.dumps({"n_rest": len(rest), "n_test": len(test), "k": k, "prompts": PROMPTS,
                                                  "checks": res, "swap": swap}, indent=1, ensure_ascii=False))
    log(phase="done")


if __name__ == "__main__":
    main()
