"""Model loading and one set of hooks for every experiment.

All edits act at one position, `final` (the prompt's last token, "A:"). Hooks:
  o_proj pre-hook   capture each head's input (cap_heads) / replace chosen heads' input (head_patch)
  o_proj hook       capture the attention output (cap_heads), needed for the head's normalised contribution
  block hook        add a vector after a layer (add), remove a direction from REMOVE_START on (remove),
                    swap in a source state, whole or inside a subspace P (swap), capture the residual
                    stream after every layer (cap_resid)
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import torch

import config


def load():
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(config.MODEL_ID, revision=config.MODEL_COMMIT)
    model = AutoModelForCausalLM.from_pretrained(config.MODEL_ID, revision=config.MODEL_COMMIT,
                                                 dtype=torch.bfloat16, device_map="auto")
    model.eval(); model.requires_grad_(False)
    return tok, model


class Runner:
    def __init__(self, tok, model):
        self.tok, self.model = tok, model
        self.blocks = model.model.layers
        cfg = model.config
        self.L, self.H, self.d = cfg.num_hidden_layers, cfg.num_attention_heads, cfg.hidden_size
        self.D = self.d // self.H
        self.device = model.get_input_embeddings().weight.device
        self.nl = self.enc("\n")[-1]
        self.reset()
        self.got: dict[Any, torch.Tensor] = {}
        for l, b in enumerate(self.blocks):
            b.self_attn.o_proj.register_forward_pre_hook(self._pre(l))
            b.self_attn.o_proj.register_forward_hook(self._post(l))
            b.register_forward_hook(self._block(l))

    # ---------- state
    def reset(self) -> None:
        self.S = {"final": None, "cap_heads": False, "head_patch": {}, "add": {}, "remove": None, "swap": {}, "cap_resid": False}

    def enc(self, s: str) -> list[int]:
        return self.tok.encode(s, add_special_tokens=False)

    # ---------- hooks
    def _pre(self, l):
        def f(_m, inp):
            x, S = inp[0], self.S
            if S["final"] is None or x.shape[1] <= S["final"]:
                return None
            if S["cap_heads"]:
                self.got[("in", l)] = x[0, S["final"]].float().clone()
            if S["head_patch"].get(l):
                x = x.clone()
                for row, h, vec in S["head_patch"][l]:
                    x[row, S["final"], h * self.D:(h + 1) * self.D] = vec.to(x.dtype)
                return (x,)
            return None
        return f

    def _post(self, l):
        def f(_m, _i, out):
            S = self.S
            if S["cap_heads"] and S["final"] is not None and out.shape[1] > S["final"]:
                self.got[("out", l)] = out[0, S["final"]].float().clone()
        return f

    def _block(self, l):
        def f(_m, _i, out):
            S = self.S
            hid = out[0] if isinstance(out, tuple) else out
            if S["final"] is None or hid.shape[1] <= S["final"]:
                return None
            add, rem, swp = S["add"].get(l), S["remove"], S["swap"].get(l)
            do_rem = rem is not None and l >= config.REMOVE_START
            if add is None and not do_rem and swp is None:
                if S["cap_resid"]:
                    self.got[("h", l)] = hid[0, S["final"]].float().clone()
                return None
            hid = hid.clone()
            x = hid[:, S["final"]].float()
            if add is not None:
                x = x + add[None]
            if do_rem:
                u, m = rem["u"], rem["m"][l]
                x = x - ((x - m[None]) @ u)[:, None] * u[None]
            if swp is not None:                      # (P or None, h_src): P None = whole state
                P, src = swp
                x = src[None].expand_as(x).clone() if P is None else x - ((x - src[None]) @ P) @ P.T
            hid[:, S["final"]] = x.to(hid.dtype)
            if S["cap_resid"]:
                self.got[("h", l)] = x[0].clone()
            return (hid, *out[1:]) if isinstance(out, tuple) else hid
        return f

    # ---------- running
    @torch.no_grad()
    def forward(self, ids: list[int], rows: int = 1, keep: int = 1, **state) -> torch.Tensor:
        """Logits for the last `keep` positions. `state` sets hook options for this call; `final` defaults to the
        last token of `ids` unless given."""
        self.S.update({"final": len(ids) - 1, **state}); self.got.clear()
        x = torch.tensor([ids], device=self.device).expand(rows, -1)
        out = self.model(input_ids=x, use_cache=False, logits_to_keep=keep).logits.float()
        self.reset()
        return out

    @torch.no_grad()
    def greedy(self, ids: list[int], **state) -> str:
        """Greedy answer until a newline; edits stay at the prompt's last token."""
        seq = list(ids)
        for _ in range(config.MAX_NEW_TOKENS):
            nxt = int(self.forward(seq, final=len(ids) - 1, **state)[0, -1].argmax())
            if nxt == self.nl or "\n" in self.tok.decode([nxt]):
                break
            seq.append(nxt)
        return self.tok.decode(seq[len(ids):]).split("\n")[0].strip()

    @torch.no_grad()
    def logp(self, ids: list[int], answer: str, rows: int = 1, **state) -> torch.Tensor:
        """log p(" " + answer) after the prompt, per row."""
        t = self.enc(" " + answer)
        lg = self.forward(ids + t, rows=rows, keep=len(t) + 1, final=len(ids) - 1, **state)[:, :len(t)].log_softmax(-1)
        return lg.gather(2, torch.tensor(t, device=self.device)[None, :, None].expand(rows, -1, -1)).sum((1, 2))

    @torch.no_grad()
    def head_contributions(self) -> tuple[torch.Tensor, torch.Tensor]:
        """After a cap_heads forward: each head's input (L, H*D) and its contribution to the residual stream,
        through the post-attention norm with the whole attention output's scale (L, H, d)."""
        ins = torch.stack([self.got[("in", l)] for l in range(self.L)])
        contrib = torch.zeros(self.L, self.H, self.d, device=self.device)
        for l, b in enumerate(self.blocks):
            ln = b.post_attention_layernorm
            rms = torch.sqrt(self.got[("out", l)].pow(2).mean() + ln.variance_epsilon)
            Wo = b.self_attn.o_proj.weight.float().view(self.d, self.H, self.D)
            contrib[l] = ln.weight.float()[None] * torch.einsum("ehd,hd->he", Wo, ins[l].view(self.H, self.D)) / rms
        return ins, contrib

    def lens_ranks(self, tokens: dict[str, int], layers=config.LENS_LAYERS) -> dict[str, dict[int, int]]:
        """After a cap_resid forward: logit-lens rank (1 = top) of each token at each layer."""
        W = self.model.lm_head.weight
        out = defaultdict(dict)
        for l in layers:
            z = self.model.model.norm(self.got[("h", l)][None].to(W.dtype))[0].float() @ W.float().T
            for k, t in tokens.items():
                out[k][l] = int((z > z[t]).sum()) + 1
        return dict(out)
