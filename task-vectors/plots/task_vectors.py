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


def own_task():
    d = json.loads((config.RESULTS / "eval_own.json").read_text())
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
    ax.set_title("Each task vector does its own task", loc="left", fontsize=12, color=TEXT, pad=22)
    ax.text(0, 1.02, "Task vector added to the final token of “Q: <input>\\nA:”. "
            "For random word → capital, any capital counts.", transform=ax.transAxes, fontsize=8.5, color=TEXT2)
    style(ax)
    ax.legend(frameon=False, fontsize=9, loc="upper left", bbox_to_anchor=(0, -0.2), ncol=3, labelcolor=TEXT)
    fig.tight_layout()
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / "1_own_task.png", dpi=200)


if __name__ == "__main__":
    own_task()
