#!/usr/bin/env python3
"""Learn a 64-direction subspace (DAS) at the landmark's name tokens, layer DAS_LAYER, separately per question.

Question q in (country, capital, currency, language, city): prompt = tasks.fact_prompt(q, landmark) (12 fixed examples).
Swap (as the earlier name code): at the name tokens of A, after layer DAS_LAYER,
    h_A <- h_A + (src - h_A) Q Q^T,   src: last token <- B's last name token, other tokens <- mean of B's other tokens
Q (d x k) has orthonormal columns (torch orthogonal parametrisation). Loss: -log p(B's answer to q | A's prompt, swapped).
B's answer = the model's own greedy answer on B's clean prompt. Pairs: A, B from different countries, answers differ.
Landmarks: "rest" split (minus FACT_DEMOS), 85% train / 15% validation; the checkpoint with the best validation
swap rate is kept. Test on the "test" split: share of pairs whose answer becomes B's, for Q, a random subspace,
and the whole name state.
Output: results/das_questions/<q>/{Q.pt, summary.json}
Usage: das_questions.py --question currency [--smoke]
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


def name_span(R: Runner, prompt: str, x: str) -> list[int] | None:
    ids = R.enc(prompt)
    pre = prompt[: prompt.rindex(f" {x}\nA:")]
    upto = prompt[: prompt.rindex("\nA:")]
    a, b = len(R.enc(pre)), len(R.enc(upto))
    if R.enc(pre) != ids[:a] or R.enc(upto) != ids[:b] or not 0 < a < b < len(ids):
        return None
    return list(range(a, b))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--question", required=True, choices=T.QUESTIONS)
    ap.add_argument("--smoke", action="store_true")
    args = ap.parse_args()
    q, L, k = args.question, config.DAS_LAYER, config.DAS_K
    steps, every, n_val = (20, 10, 8) if args.smoke else (config.DAS_STEPS, config.DAS_EVAL_EVERY, config.DAS_N_VAL)
    out = config.RESULTS / ("smoke" if args.smoke else "") / "das_questions" / q
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    log = lambda **kw: print(json.dumps({**kw, "s": round(time.time() - t0)}, ensure_ascii=False), flush=True)
    torch.manual_seed(config.SEED)

    tok, model = load()
    R = Runner(tok, model)
    lm = T.load_landmarks()
    demo = {d[0] for d in T.FACT_DEMOS}
    rest = [r for r in lm["rest"] if r["x"] not in demo]
    test = [r for r in lm["test"] if r["x"] not in demo]
    if args.smoke:
        rest, test = rest[:40], test[:16]

    # ---------- clean answers, name spans, source states at layer L
    cap = {}
    hk = model.model.layers[L].register_forward_hook(
        lambda _m, _i, o: cap.__setitem__("h", (o[0] if isinstance(o, tuple) else o)[0].detach().float().cpu()))

    def item(r):
        pr = T.fact_prompt(q, r["x"])
        span = name_span(R, pr, r["x"])
        if span is None:
            return None
        ans = R.greedy(R.enc(pr))
        if not ans:
            return None
        cap.clear()
        with torch.no_grad():
            model(input_ids=torch.tensor([R.enc(pr)], device=R.device), use_cache=False, logits_to_keep=1)
        h = cap["h"][span]
        src_rest = h[:-1].mean(0) if len(span) > 1 else h[-1]
        return {"r": r, "ids": R.enc(pr), "span": span, "ans": ans, "ans_ids": R.enc(" " + ans),
                "last": h[-1], "rest": src_rest}

    items = {s: [it for it in map(item, rows) if it] for s, rows in (("rest", rest), ("test", test))}
    hk.remove()
    rng = random.Random(f"{config.SEED}:{q}")
    pool = items["rest"][:]
    rng.shuffle(pool)
    n_tr = int(0.85 * len(pool))
    split = {"train": pool[:n_tr], "val": pool[n_tr:], "test": items["test"]}
    log(phase="items", **{s: len(v) for s, v in split.items()}, example=(split["train"][0]["r"]["x"], split["train"][0]["ans"]))

    def pairs(lst, n):
        out = []
        for _ in range(n * 20):
            a, b = rng.sample(lst, 2)
            if a["r"]["Fx"] != b["r"]["Fx"] and not T.matches(a["ans"], b["ans"]) and not T.matches(b["ans"], a["ans"]):
                out.append((a, b))
            if len(out) >= n:
                break
        return out

    # ---------- swap hook (training and evaluation)
    lin = torch.nn.utils.parametrizations.orthogonal(torch.nn.Linear(k, R.d, bias=False).to(R.device))
    S = {"on": False, "Q": None, "span": None, "src": None}

    def swap_hook(_m, _i, out):
        if not S["on"]:
            return None
        hid = out[0] if isinstance(out, tuple) else out
        sp = S["span"]
        h = hid[0, sp].float()
        src = S["src"].to(R.device)
        new = h + (src - h) if S["Q"] is None else h + ((src - h) @ S["Q"]) @ S["Q"].T
        hid = hid.clone()
        hid[0, sp] = new.to(hid.dtype)
        return (hid, *out[1:]) if isinstance(out, tuple) else hid

    model.model.layers[L].register_forward_hook(swap_hook)

    def src_for(a, b):
        n = len(a["span"])
        return torch.cat([b["rest"][None].expand(n - 1, -1), b["last"][None]]) if n > 1 else b["last"][None]

    def logp_B(a, b, Q):
        S.update(on=True, Q=Q, span=a["span"], src=src_for(a, b))
        ids = a["ids"] + b["ans_ids"]
        lg = model(input_ids=torch.tensor([ids], device=R.device), use_cache=False,
                   logits_to_keep=len(b["ans_ids"]) + 1).logits[0, :-1].float().log_softmax(-1)
        S["on"] = False
        return lg.gather(1, torch.tensor(b["ans_ids"], device=R.device)[:, None]).sum()

    @torch.no_grad()
    def swap_rate(prs, Q):
        hit = 0
        for a, b in prs:
            S.update(on=True, Q=Q, span=a["span"], src=src_for(a, b))
            seq = list(a["ids"])
            for _ in range(config.MAX_NEW_TOKENS):
                nxt = int(model(input_ids=torch.tensor([seq], device=R.device), use_cache=False,
                                logits_to_keep=1).logits[0, -1].argmax())
                if nxt == R.nl or "\n" in tok.decode([nxt]):
                    break
                seq.append(nxt)
            S["on"] = False
            hit += T.matches(tok.decode(seq[len(a["ids"]):]).split("\n")[0].strip(), b["ans"])
        return hit / max(len(prs), 1)

    # ---------- train
    val_pairs = pairs(split["val"], n_val)
    opt = torch.optim.Adam(lin.parameters(), lr=config.DAS_LR)
    best, best_Q, hist = -1.0, None, []
    for step in range(1, steps + 1):
        opt.zero_grad()
        loss = 0.0
        for a, b in pairs(split["train"], config.DAS_BATCH):
            l_ = -logp_B(a, b, lin.weight) / config.DAS_BATCH
            l_.backward()
            loss += float(l_)
        opt.step()
        if step % every == 0 or step == steps:
            with torch.no_grad():
                Qd = lin.weight.detach().clone()
            v = swap_rate(val_pairs, Qd)
            hist.append({"step": step, "loss": round(loss, 3), "val_swap": round(v, 3)})
            log(step=step, loss=round(loss, 3), val_swap=round(v, 3))
            if v > best:
                best, best_Q = v, Qd.cpu()
    torch.save(best_Q, out / "Q.pt")

    # ---------- test
    Qb = best_Q.to(R.device)
    Rr = torch.linalg.qr(torch.randn(R.d, k, generator=torch.Generator().manual_seed(config.SEED)))[0].to(R.device)
    tp = pairs(split["test"], 8 if args.smoke else config.N_SWAP_PAIRS * 2)
    test_res = {"das": swap_rate(tp, Qb), "random": swap_rate(tp, Rr), "whole": swap_rate(tp, None)}
    summary = {"question": q, "layer": L, "k": k, "n": {s: len(v) for s, v in split.items()}, "best_val_swap": best,
               "test_swap_to_B": {kk: round(v, 3) for kk, v in test_res.items()}, "n_test_pairs": len(tp),
               "history": hist}
    (out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    log(phase="done", **summary["test_swap_to_B"])


if __name__ == "__main__":
    main()
