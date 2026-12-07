#!/usr/bin/env python3
"""Content subspace at the landmark's name tokens, layer DAS_LAYER, learned without any task or training.

Prompts per landmark: the five question prompts (tasks.fact_prompt) and the prompt with no examples.
Name-token states at layer DAS_LAYER, summarised as two vectors per landmark and prompt: the last name token and the
mean of the other name tokens (the same split the swap uses). For each of the two: subtract each prompt's mean over
landmarks, then average over prompts -> content. Subspace = top CONTENT_K principal directions of the "rest"
landmarks' contents (last-token and other-token contents pooled).
Compared with the per-question DAS subspaces (results/das_questions/<q>/Q.pt):
  1. Overlap ||P^T Q||_F^2 / k with each, and with the span of all five.
  2. Swap on the test landmarks, every question y, at the name tokens (last <- B's last, others <- mean of B's
     others), inside: the averaged subspace (B from the same prompt; B from the prompt with no examples), y's own DAS
     subspace, a random subspace, and the whole name state. Share of pairs whose answer becomes B's answer to y.
Output: results/content_avg_name/{subspace.pt, summary.json}
Usage: content_avg_name.py [--smoke]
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

PROMPTS = T.QUESTIONS + ("none",)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    args = ap.parse_args()
    root = config.RESULTS / ("smoke" if args.smoke else "")
    out = root / "content_avg_name"
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)
    L, k = config.DAS_LAYER, config.CONTENT_K

    tok, model = load()
    R = Runner(tok, model)
    lm = T.load_landmarks()
    demo = {d[0] for d in T.FACT_DEMOS}
    rest = [r for r in lm["rest"] if r["x"] not in demo]
    test = [r for r in lm["test"] if r["x"] not in demo]
    if args.smoke:
        rest, test = rest[:80], test[:16]
    text = lambda p, x: T.zero_shot(x) if p == "none" else T.fact_prompt(p, x)

    S = {"mode": None, "span": None, "Q": None, "src": None}
    cap = {}

    def hook(_m, _i, out):
        hid = out[0] if isinstance(out, tuple) else out
        if S["mode"] == "cap":
            cap["h"] = hid[0, S["span"]].float().clone()
            return None
        if S["mode"] != "swap" or hid.shape[1] <= S["span"][-1]:
            return None
        h = hid[0, S["span"]].float()
        new = S["src"] if S["Q"] is None else h + ((S["src"] - h) @ S["Q"]) @ S["Q"].T
        hid = hid.clone(); hid[0, S["span"]] = new.to(hid.dtype)
        return (hid, *out[1:]) if isinstance(out, tuple) else hid

    model.model.layers[L].register_forward_hook(hook)

    @torch.no_grad()
    def collect(rows, with_ids=False):
        """last-token and other-token states (n, prompts, d) on CPU; rows where every prompt has a valid span."""
        keep, last, oth, info = [], [], [], []
        for r in rows:
            ls, os_, inf = [], [], {}
            for p in PROMPTS:
                pr = text(p, r["x"]); sp = name_span(R, pr, r["x"])
                if sp is None:
                    break
                ids = R.enc(pr)
                S.update(mode="cap", span=sp)
                model(input_ids=torch.tensor([ids], device=R.device), use_cache=False, logits_to_keep=1)
                S["mode"] = None
                h = cap["h"]
                ls.append(h[-1].cpu()); os_.append((h[:-1].mean(0) if len(sp) > 1 else h[-1]).cpu())
                inf[p] = {"ids": ids, "span": sp}
            else:
                keep.append(r); last.append(torch.stack(ls)); oth.append(torch.stack(os_)); info.append(inf)
        return keep, torch.stack(last), torch.stack(oth), info

    rest, Lr, Or, _ = collect(rest)
    test, Lt, Ot, info = collect(test)
    log(phase="states", n_rest=len(rest), n_test=len(test))

    mu_L, mu_O = Lr.mean(0), Or.mean(0)                          # prompts x d
    content = torch.cat([(Lr - mu_L).mean(1), (Or - mu_O).mean(1)])
    P = torch.linalg.svd(content - content.mean(0), full_matrices=False)[2][:k].T      # d x k
    torch.save({"P": P, "mu_last": mu_L, "mu_other": mu_O, "prompts": PROMPTS}, out / "subspace.pt")

    # ---------- 1. overlap with the DAS subspaces
    das = {q: torch.load(root / "das_questions" / q / "Q.pt").float()
           for q in T.QUESTIONS if (root / "das_questions" / q / "Q.pt").exists()}
    ov = {q: round(float((P.T @ Q).pow(2).sum() / k), 3) for q, Q in das.items()}
    if das:
        U = torch.linalg.qr(torch.cat(list(das.values()), 1))[0]
        ov["span_of_all"] = round(float((P.T @ U).pow(2).sum() / k), 3)
        ov["random_vs_span_of_all"] = round(U.shape[1] / R.d, 3)
    ov["random"] = round(k / R.d, 4)
    ca = (Lt - mu_L)
    half_a, half_b = [PROMPTS.index(p) for p in ("capital", "currency", "city")], [PROMPTS.index(p) for p in ("country", "language", "none")]
    a_, b_ = ca[:, half_a].mean(1), ca[:, half_b].mean(1)
    a_, b_ = a_ / a_.norm(dim=1, keepdim=True), b_ / b_.norm(dim=1, keepdim=True)
    sim = a_ @ b_.T; n = sim.shape[0]
    halves = {"same_landmark": round(float(sim.diag().mean()), 3),
              "other_landmarks": round(float((sim.sum() - sim.diag().sum()) / (n * (n - 1))), 3)}
    log(phase="overlap", halves_cosine=halves, **ov)

    # ---------- 2. swaps
    Pd = P.to(R.device)
    Rr = torch.linalg.qr(torch.randn(R.d, k, generator=torch.Generator().manual_seed(config.SEED)))[0].to(R.device)
    rng = random.Random(config.SEED)
    jn = PROMPTS.index("none")
    swaps = {}
    for y in T.QUESTIONS:
        jy = PROMPTS.index(y)
        ans = [R.greedy(info[i][y]["ids"]) for i in range(len(test))]
        prs = []
        for _ in range(4000):
            a, b = rng.sample(range(len(test)), 2)
            if test[a]["Fx"] != test[b]["Fx"] and ans[a] and ans[b] and not T.matches(ans[a], ans[b]) and not T.matches(ans[b], ans[a]):
                prs.append((a, b))
            if len(prs) >= (6 if args.smoke else config.N_SWAP_PAIRS):
                break
        conds = {"avg|same": (Pd, "same"), "avg|no_task": (Pd, "no_task"), "random|same": (Rr, "same"),
                 "whole|same": (None, "same")}
        if y in das:
            conds["das_own|same"] = (das[y].to(R.device), "same")
        hits = {c: 0 for c in conds}
        for a, b in prs:
            sp, ids = info[a][y]["span"], info[a][y]["ids"]
            for c, (Q, s) in conds.items():
                if s == "same":
                    last, oth = Lt[b, jy], Ot[b, jy]
                else:   # B's state from the prompt with no examples, moved to prompt y's means
                    last, oth = Lt[b, jn] - mu_L[jn] + mu_L[jy], Ot[b, jn] - mu_O[jn] + mu_O[jy]
                n_ = len(sp)
                src = (torch.cat([oth[None].expand(n_ - 1, -1), last[None]]) if n_ > 1 else last[None]).to(R.device)
                S.update(mode="swap", span=sp, Q=Q, src=src)
                seq = list(ids)
                with torch.no_grad():
                    for _ in range(config.MAX_NEW_TOKENS):
                        nxt = int(model(input_ids=torch.tensor([seq], device=R.device), use_cache=False,
                                        logits_to_keep=1).logits[0, -1].argmax())
                        if nxt == R.nl or "\n" in tok.decode([nxt]):
                            break
                        seq.append(nxt)
                S["mode"] = None
                hits[c] += T.matches(tok.decode(seq[len(ids):]).split("\n")[0].strip(), ans[b])
        swaps[y] = {"n_pairs": len(prs), **{c: round(v / max(len(prs), 1), 3) for c, v in hits.items()}}
        log(question=y, **swaps[y])
    (out / "summary.json").write_text(json.dumps({"layer": L, "k": k, "n_rest": len(rest), "n_test": len(test),
                                                  "halves_cosine": halves, "overlap": ov, "swap_to_B": swaps},
                                                 indent=1, ensure_ascii=False))
    log(phase="done")


if __name__ == "__main__":
    main()
