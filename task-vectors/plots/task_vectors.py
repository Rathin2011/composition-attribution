#!/usr/bin/env python3
"""Figures for the task-vector results. Usage: python plots/task_vectors.py  (writes figures/task_vectors/*.png)"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import config  # noqa: E402

OUT = ROOT / "figures" / "task_vectors"
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"
BLUE, ORANGE, GRAY = "#257de0", "#f47230", "#bdbdbd"
NAMES = {"GF": "landmark → capital", "F": "landmark → country", "G": "country → capital",
         "country_city": "country → city", "word_capital": "random word → capital"}


def style(ax):
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(TEXT2)
    ax.tick_params(colors=TEXT2, length=0)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


SHARED = "eval_own_fixed_L16x3.json"   # one setting for every task vector: layer 16, x3


def own_task():
    d = json.loads((config.RESULTS / SHARED).read_text())
    tasks = list(NAMES)
    series = [("no examples", "no_task_vector", GRAY), ("no examples + task vector", "task_vector", BLUE),
              ("10 examples", "10_examples", ORANGE)]
    fig, ax = plt.subplots(figsize=(9, 4.2))
    w = 0.26
    for i, (label, key, color) in enumerate(series):
        xs = [t + (i - 1) * (w + 0.02) for t in range(len(tasks))]
        vals = [100 * d[t]["test_accuracy"][key] for t in tasks]
        bars = ax.bar(xs, vals, w, color=color, label=label, zorder=2)
        for x, v in zip(xs, vals):
            ax.text(x, v + 1.5, f"{v:.0f}", ha="center", va="bottom", fontsize=8.5, color=TEXT2)
    labels = [f"{NAMES[t]}\n(n={d[t]['n_test']})" for t in tasks]
    ax.set_xticks(range(len(tasks)), labels, fontsize=9, color=TEXT)
    ax.set_ylim(0, 105)
    ax.set_ylabel("accuracy on its own task (%)", color=TEXT, fontsize=10)
    ax.set_title("Each task vector does its own task", loc="left", fontsize=12, color=TEXT, pad=34)
    ax.text(0, 1.02, "Task vector added to the final token of “Q: <input>\\nA:”, after layer 16, ×3 (same for all).\n"
            "For random word → capital, any capital counts.", transform=ax.transAxes, fontsize=8.5, color=TEXT2)
    style(ax)
    ax.legend(frameon=False, fontsize=9, loc="upper left", bbox_to_anchor=(0, -0.2), ncol=3, labelcolor=TEXT)
    fig.tight_layout()
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / "1_own_task.png", dpi=200)


def on_landmark():
    d = json.loads((config.RESULTS / "eval_landmark_fixed_L16x3.json").read_text())
    rows = [("none", "no task vector"), ("random", "random direction")] + [(k, NAMES[k]) for k in NAMES]
    classes = [("capital", "true capital", BLUE), ("country", "landmark's country", ORANGE),
               ("city", "landmark's city", "#00a888"), ("other_capital", "another capital", "#f2a600"),
               ("other", "other", "#d9d9d9")]
    fig, ax = plt.subplots(figsize=(9, 4.4))
    for i, (key, label) in enumerate(reversed(rows)):
        left = 0.0
        for cls, _, color in classes:
            v = 100 * d["conditions"][key]["shares"][cls]
            ax.barh(i, v, left=left, height=0.62, color=color, edgecolor="white", linewidth=1.5, zorder=2)
            if v >= 7:
                ax.text(left + v / 2, i, f"{v:.0f}", ha="center", va="center", fontsize=8.5,
                        color="white" if cls in ("capital", "country") else TEXT)
            left += v
    ax.set_yticks(range(len(rows)), [lab for _, lab in reversed(rows)], fontsize=9.5, color=TEXT)
    ax.set_xlim(0, 100)
    ax.set_xlabel("share of answers (%)", color=TEXT, fontsize=10)
    ax.set_title("Only the landmark → capital task vector gives the right capital from a landmark",
                 loc="left", fontsize=12, color=TEXT, pad=22)
    ax.text(0, 1.02, f"Each task vector added to “Q: <landmark>\\nA:”, after layer 16, ×3. "
            f"{d['n_test']} held-out landmarks, no examples.", transform=ax.transAxes, fontsize=8.5, color=TEXT2)
    for sp in ("top", "right", "left", "bottom"):
        ax.spines[sp].set_visible(False)
    ax.tick_params(colors=TEXT2, length=0)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for _, _, c in classes]
    ax.legend(handles, [l for _, l, _ in classes], frameon=False, fontsize=9, ncol=5, loc="upper left",
              bbox_to_anchor=(0, -0.14), labelcolor=TEXT, handlelength=1.2)
    fig.tight_layout()
    fig.savefig(OUT / "2_on_landmark.png", dpi=200)


def removal():
    d = json.loads((config.RESULTS / "remove_tv_answers_cities.json").read_text())
    S = d["shares"]
    rows = [("none", "nothing removed"), ("random", "random direction")] + [(k, NAMES[k]) for k in NAMES]
    classes = [("capital", "true capital", BLUE), ("country", "landmark's country", ORANGE),
               ("place", "another place in the country", "#00a888"), ("rest", "other", "#d9d9d9")]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6), sharey=True)
    for ax, mode, title in ((axes[0], "mean", "set to its no-example mean"),
                            (axes[1], "zero", "set to zero (projected out)")):
        for i, (key, _) in enumerate(reversed(rows)):
            c = S["none"] if key == "none" else S[f"{key}|{mode}"]
            c = {**c, "place": c["city"] + c["country_city"],
                 "rest": c["repeats_landmark"] + c["other_capital"] + c["other"]}
            left = 0.0
            for cls, _, color in classes:
                v = 100 * c[cls]
                ax.barh(i, v, left=left, height=0.62, color=color, edgecolor="white", linewidth=1.5, zorder=2)
                if v >= 7:
                    ax.text(left + v / 2, i, f"{v:.0f}", ha="center", va="center", fontsize=8,
                            color="white" if cls in ("capital", "country") else TEXT)
                left += v
        ax.set_title(title, loc="left", fontsize=10, color=TEXT)
        ax.set_xlim(0, 100)
        ax.set_xlabel("share of answers (%)", fontsize=9.5, color=TEXT)
        for sp in ("top", "right", "left", "bottom"):
            ax.spines[sp].set_visible(False)
        ax.tick_params(colors=TEXT2, length=0)
    axes[0].set_yticks(range(len(rows)), [lab for _, lab in reversed(rows)], fontsize=9.5, color=TEXT)
    fig.suptitle("Removing the landmark → capital task vector turns capital answers into country answers",
                 x=0.01, ha="left", fontsize=12, color=TEXT, y=0.985)
    fig.text(0.01, 0.885, f"Ten landmark → capital examples + a test landmark ({d['n_test']} landmarks). Each task vector's "
             "direction removed at the final token, layers 8–31.\n“Another place in the country”: "
             "the landmark's own city, or an answer the model places in the landmark's country (asked with ten city → country examples).", fontsize=8, color=TEXT2)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for _, _, c in classes]
    fig.legend(handles, [l for _, l, _ in classes], frameon=False, fontsize=9, ncol=4, loc="lower left",
               bbox_to_anchor=(0.01, 0.0), labelcolor=TEXT, handlelength=1.2)
    fig.tight_layout(rect=(0, 0.06, 1, 0.88))
    fig.savefig(OUT / "3_removal.png", dpi=200)


def lens():
    d = json.loads((config.RESULTS / "remove_tv.json").read_text())
    C = d["conditions"]
    lines = [("none", "nothing removed", "#4d4d4d"), ("GF|zero", "landmark → capital removed", BLUE),
             ("F|zero", "landmark → country removed", ORANGE)]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.4), sharey=True)
    for ax, key, title in ((axes[0], "median_rank_country", "country's rank"),
                           (axes[1], "median_rank_capital", "capital's rank")):
        for cond, label, color in lines:
            r = C[cond][key]
            ls = sorted(int(l) for l in r)
            ax.plot(ls, [r[str(l)] for l in ls], color=color, linewidth=2, marker="o", markersize=5, label=label)
        ax.set_yscale("log")
        ax.set_ylim(2e5, 0.8)
        ax.set_title(title, loc="left", fontsize=10.5, color=TEXT)
        ax.set_xlabel("layer", fontsize=9.5, color=TEXT)
        ax.set_xticks(ls)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        for sp in ("left", "bottom"):
            ax.spines[sp].set_color(TEXT2)
        ax.tick_params(colors=TEXT2, length=0)
        ax.yaxis.grid(True, color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
    axes[0].set_yticks([1, 10, 100, 1000, 10000, 100000], ["1", "10", "100", "1k", "10k", "100k"])
    axes[0].set_ylabel("median rank (1 = top word)", fontsize=9.5, color=TEXT)
    fig.suptitle("The country's rise can be removed without stopping the capital's",
                 x=0.01, ha="left", fontsize=12, color=TEXT, y=0.985)
    fig.text(0.01, 0.915, "Logit lens at the final token, ten landmark → capital examples + a test landmark "
             f"({d['n_test']} landmarks). Direction projected out (set to zero) at layers {d['remove_from_layer']}–31.",
             fontsize=8.5, color=TEXT2)
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, frameon=False, fontsize=9, ncol=3, loc="lower left", bbox_to_anchor=(0.01, 0.0), labelcolor=TEXT)
    fig.tight_layout(rect=(0, 0.06, 1, 0.92))
    fig.savefig(OUT / "4_lens.png", dpi=200)


if __name__ == "__main__":
    which = sys.argv[1:] or ["1", "2", "3", "4"]
    if "1" in which:
        own_task()
    if "2" in which:
        on_landmark()
    if "3" in which:
        removal()
    if "4" in which:
        lens()
