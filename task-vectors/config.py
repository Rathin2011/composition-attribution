"""Settings shared by every script. Paths can be overridden with environment variables."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESULTS = Path(os.environ.get("TV_RESULTS", ROOT / "results"))

MODEL_ID = "allenai/Olmo-3-1025-7B"
MODEL_COMMIT = "373bad25002f1624757a73235c5ca844c6375c25"

# Landmark dataset: JSON lines with a "query" {x: landmark, Fx: country, GFx: capital}.
MANIFEST = Path(os.environ.get(
    "TV_MANIFEST",
    "/projectnb/buinlp/rathin/composition-experiments/multi-context-interventions/"
    "generalized-task-experiments/results/landmark-country-capital/prompt_manifest.jsonl"))

SEED = 0
N_SHOT = 10          # examples in each prompt
N_PROMPTS = 100      # prompts averaged to get each head's mean output
N_SCORE = 50         # prompts used to score heads
K_HEADS = 20         # heads summed into a task vector
HEAD_BATCH = 32      # heads patched per forward pass when scoring

# Landmark splits (disjoint): learning task vectors, testing, and averages for the "mean" removal.
N_LEARN, N_TEST, N_MEAN = 150, 250, 300

# Adding a task vector to a prompt with no examples: grid searched on a dev split in eval_own.py.
ADD_LAYERS = (0, 4, 8, 12, 16)
ADD_SCALES = (1.0, 2.0, 3.0)
N_DEV = 50

# Removing a task vector at the final token: from this layer to the last.
REMOVE_START = 8
LENS_LAYERS = (14, 16, 18, 20, 22, 25, 28, 31)

MAX_NEW_TOKENS = 8

# Task-independent content subspace (content_avg.py)
CONTENT_LAYERS = (18, 22)
CONTENT_K = 64
N_SWAP_PAIRS = 60

# DAS per question at the name tokens (das_questions.py)
DAS_LAYER = 12
DAS_K = 64
DAS_STEPS = 1000
DAS_BATCH = 8
DAS_LR = 1e-3
DAS_EVAL_EVERY = 100
DAS_N_VAL = 100

# Asking questions with the content after task removal (remove_tv_content.py)
N_ASK_PAIRS = 40
