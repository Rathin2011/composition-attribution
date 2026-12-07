# Task vectors for two-hop recall in OLMo-3 7B

Learn task vectors (Todd et al., 2024) for several tasks with one recipe, check that each does its own task,
see what each makes the model say about a landmark, and remove each from the landmark → capital prompt.

## Tasks

| Name | Task |
|---|---|
| `GF` | landmark → capital (two hops) |
| `F` | landmark → country |
| `G` | country → capital |
| `country_city` | country → its largest non-capital city |
| `word_capital` | random word → random capital ("answer with a capital") |

## Scripts (run in this order)

| Script | What it does | Output |
|---|---|---|
| `learn_tv.py` | Learns one task vector per task: average head outputs at the final token over 100 ten-example prompts, score heads by patching their average into 50 control prompts, sum the top 20. | `results/task_vectors.pt`, `heads.json`, `tv_cosine.json` |
| `eval_own.py` | Adds each task vector to a prompt with no examples (`Q: <input>\nA:`); picks layer and scale on a dev split; reports accuracy on its own task. | `results/eval_own.json` |
| `eval_landmark.py` | Adds each task vector to `Q: <landmark>\nA:`; classifies answers as capital / country / city / other capital / other. | `results/eval_landmark.json` |
| `remove_tv.py` | Removes each task vector's direction at the final token (layers 8–31) of the ten-example landmark → capital prompt, setting it to the no-example mean or to zero; answer classes, log p, logit-lens ranks. | `results/remove_tv.json` |

Content-vector scripts:

| Script | What it does | Output |
|---|---|---|
| `das_questions.py --question q` | DAS subspace (64 directions) at the landmark's name tokens, layer 12, trained separately for each question (country, capital, currency, language, city). | `results/das_questions/<q>/` |
| `das_compare.py` | Overlap between the per-question subspaces, and swaps with one question's subspace on another question. | `results/das_questions/compare.json` |
| `content_avg_name.py` | Content subspace at the name tokens, layer 12, without training: landmark-specific state averaged over six prompts, top 64 directions; compared with DAS. | `results/content_avg_name/` |
| `content_avg.py` | The same at the final token, layers 18 and 22. | `results/content_avg/` |
| `remove_tv_content.py` | Removes each task vector and measures the content at the final token (layer 22) through the averaged subspace. | `results/remove_tv_content.json` |

Figures: `python plots/task_vectors.py` writes `figures/task_vectors/` (needs matplotlib).

Settings are in `config.py`; tasks and prompts in `tasks.py`; hooks in `model.py`.

## Running

```bash
./run_all.sh --smoke   # tiny run, writes to results/smoke/
./run_all.sh           # full run
```

On a machine without SGE: `python learn_tv.py && python eval_own.py && python eval_landmark.py && python remove_tv.py`.

The landmark dataset path is `config.MANIFEST` (or set `TV_MANIFEST`). Each line is JSON with
`query: {x: landmark, Fx: country, GFx: capital}`.

## Notes

- Landmarks are split once (seed 0) into disjoint sets: learning (150), test (250), and averages for the
  mean removal (300).
- `G`, `country_city` and `word_capital` have small pools, so their own-task evaluation uses inputs that also
  appear in the learning prompts (the evaluation prompt has no examples).
- Answers are greedy, up to 8 tokens; an answer is correct if it starts with the target.
