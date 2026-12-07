#!/usr/bin/env python3
"""After a task vector is removed, what does the content carry to the final token?

Prompt: the 10-example landmark -> capital prompt (same prompts as remove_tv.py). Removal as remove_tv.py: at the final
token, layers REMOVE_START..31, each task vector's direction set to its no-example mean ("mean") or to zero ("zero");
controls: no removal, a random direction.
Content: the task-free subspace P at the final token, layer 22 (content_avg.py, results/content_avg/subspace.pt).
For each condition, h = final-token state at layer 22; centred on that condition's mean over the test landmarks
(so a shift shared by all landmarks is not counted as content); content c = P P^T (h - mean).
  1. Arrival: cosine of c with the same landmark's c under no removal, vs other landmarks'; norm ratio.
  2. Reading: c through the final norm's scale and the unembedding; median rank of the landmark's country, true capital,
     city (the model's own answer), and a random other country.
  3. Asking: put landmark B's content into A's prompt for each question (tasks.fact_prompt), at the final token, layer
     22: h <- h - P P^T (h - src), src = B's state - condition mean + that question's prompt mean. Share of pairs whose
     answer becomes B's answer to the question (A, B from different countries, answers differ).
Output: results/remove_tv_content.json
Usage: remove_tv_content.py [--smoke]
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

LAYER = 22


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    args = ap.parse_args()
    root = config.RESULTS / ("smoke" if args.smoke else "")
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)

    tok, model = load()
    R = Runner(tok, model)
    lm = T.load_landmarks()
    test, mean_set = (lm["test"][:16], lm["mean"][:20]) if args.smoke else (lm["test"], lm["mean"])
    gf = T.build_tasks(lm)["GF"]
    tvs = {k: v.to(R.device).float() for k, v in torch.load(root / "task_vectors.pt").items()}
    sub = torch.load(root / "content_avg" / "subspace.pt")[LAYER]
    P, mu_prompt = sub["P"].to(R.device), sub["mu"].to(R.device)          # mu_prompt: prompts x d
    prompts_order = T.QUESTIONS + ("none",)
    W, gam = model.lm_head.weight.float(), model.model.norm.weight.float()
    eps = getattr(model.config, "rms_norm_eps", 1e-6)

    # removal settings (as remove_tv.py)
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

    rng = random.Random(f"{config.SEED}:remove")
    prompts = {r["x"]: gf.prompt(rng, (r["x"], r["GFx"]))[0] for r in test}
    answers = [{q: R.greedy(R.enc(T.fact_prompt(q, r["x"]))) for q in T.QUESTIONS} for r in test]
    log(phase="setup", n_test=len(test), example=(test[0]["x"], answers[0]))

    # final-token states at LAYER per condition
    H = {}
    for c, rem in conds.items():
        hs = []
        for r in test:
            R.forward(R.enc(prompts[r["x"]]), remove=rem, cap_resid=True)
            hs.append(R.got[("h", LAYER)])
        H[c] = torch.stack(hs)
    log(phase="states")

    n = len(test)
    content = {c: (h - h.mean(0)) @ P @ P.T for c, h in H.items()}
    unit = lambda v: v / v.norm(dim=-1, keepdim=True).clamp_min(1e-9)
    countries = sorted({r["Fx"] for r in lm["all"]})
    first = lambda s: R.enc(" " + s)[0]
    toks = []
    for i, r in enumerate(test):
        t = {"country": first(r["Fx"]), "capital": first(r["GFx"]),
             "other_country": first(rng.choice([c for c in countries if c != r["Fx"]]))}
        city = answers[i]["city"]
        if city and not T.matches(city, r["GFx"]) and not T.matches(city, r["Fx"], aliases=True):
            t["city"] = first(city)
        toks.append(t)

    # pairs for asking (same pairs for every condition)
    pairs = {}
    for q in T.QUESTIONS:
        prs = []
        for _ in range(4000):
            a, b = rng.sample(range(n), 2)
            if test[a]["Fx"] != test[b]["Fx"] and answers[a][q] and answers[b][q] and \
                    not T.matches(answers[a][q], answers[b][q]) and not T.matches(answers[b][q], answers[a][q]):
                prs.append((a, b))
            if len(prs) >= (4 if args.smoke else config.N_ASK_PAIRS):
                break
        pairs[q] = prs

    res = {}
    for c in conds:
        cc, c0 = content[c], content["none"]
        sim = unit(cc) @ unit(c0).T
        arrival = {"cos_same_landmark": round(float(sim.diag().mean()), 3),
                   "cos_other_landmarks": round(float((sim.sum() - sim.diag().sum()) / (n * (n - 1))), 3),
                   "norm_vs_none": round(float((cc.norm(dim=1) / c0.norm(dim=1).clamp_min(1e-9)).mean()), 3)}
        ranks = {k: [] for k in ("country", "capital", "city", "other_country")}
        for i in range(n):
            sc = gam / torch.sqrt(H[c][i].pow(2).mean() + eps)
            lg = (cc[i] * sc) @ W.T
            for k, t in toks[i].items():
                ranks[k].append(int((lg > lg[t]).sum()) + 1)
        med = lambda v: sorted(v)[len(v) // 2] if v else None
        reading = {k: med(v) for k, v in ranks.items()}
        ask = {}
        for q, prs in pairs.items():
            jq = prompts_order.index(q)
            hit = 0
            for a, b in prs:
                src = H[c][b] - H[c].mean(0) + mu_prompt[jq]
                ans = R.greedy(R.enc(T.fact_prompt(q, test[a]["x"])), swap={LAYER: (P, src)})
                hit += T.matches(ans, answers[b][q])
            ask[q] = round(hit / max(len(prs), 1), 3)
        res[c] = {"arrival": arrival, "median_rank": reading, "ask_swap_to_B": ask}
        log(cond=c, **arrival, **{f"rank_{k}": v for k, v in reading.items()}, **{f"ask_{k}": v for k, v in ask.items()})
    (root / "remove_tv_content.json").write_text(json.dumps(
        {"layer": LAYER, "n_test": n, "n_pairs": {q: len(v) for q, v in pairs.items()}, "conditions": res},
        indent=1, ensure_ascii=False))
    log(phase="done")


if __name__ == "__main__":
    main()
