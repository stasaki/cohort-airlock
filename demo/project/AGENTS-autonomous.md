# airlock-demo (autonomous analysis)

Rules for coding agents in this project. Written by demo/up.sh for the autonomous-analysis demo.

- The task is in `TASK.md`. Work on your own until it is done; the user is not there to answer questions or to
  run code.
- The real data is reachable only through the `questions` MCP server (airlock-questions). It runs the analyses
  its registry defines and returns aggregates only. There is no other way to the data: no runner, no file access,
  and nothing in this folder comes from the real data except what `questions` returns to you.
- `sample/data/` has the same layout as the real data with made-up values and no real effects. Read its
  READMEs for the codebooks; never draw conclusions from its values.
- Write your log to `NOTES.md` and your conclusions to `results/findings.csv` (format in TASK.md). You may
  commit, but do not push.
