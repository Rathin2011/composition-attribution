#!/bin/bash
# Submit the whole pipeline as chained SGE jobs. Pass --smoke to run a tiny version first.
set -euo pipefail
cd "$(dirname "$0")"
A="${1:-}"
j1=$(qsub -terse -N tv_learn -v SCRIPT=learn_tv.py,ARGS="$A" jobs/run.sge)
j2=$(qsub -terse -N tv_own -hold_jid "$j1" -v SCRIPT=eval_own.py,ARGS="$A" jobs/run.sge)
j3=$(qsub -terse -N tv_landmark -hold_jid "$j2" -v SCRIPT=eval_landmark.py,ARGS="$A" jobs/run.sge)
j4=$(qsub -terse -N tv_remove -hold_jid "$j1" -v SCRIPT=remove_tv.py,ARGS="$A" jobs/run.sge)
echo "learn $j1  eval_own $j2  eval_landmark $j3  remove $j4"
