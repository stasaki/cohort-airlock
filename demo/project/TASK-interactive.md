# The task: what is in this cohort?

A cohort of 3,000 older adults (synthetic, but you cannot tell from here) was followed with yearly memory tests;
about half had a brain autopsy, and about 40% gave a baseline blood sample measured on a 300-protein panel.
Some exposures really affect some outcomes, and some proteins really track brain pathology, memory decline or
APOE e4. Others do not. Find out which, as you would for a paper.

You never see the data. You have:

- `stats` (airlock-stats): file lists, the codebooks (`read_doc`), and checked summaries of any file
  (`describe_file`, `value_counts`), never rows or IDs.
- `questions` (airlock-questions): pre-specified association analyses on the phenotypes (`describe_registry`,
  `describe_question`, `run_question`, `get_ledger`). Every question belongs to a family you name (for example
  `explore`); false discovery rates are adjusted over all questions of a family, and every question you run is
  counted in the project's ledger. `declare_family` fixes a family's questions in advance.
- The runner: code you write in `src/` runs on the real data when the user starts it with `lab run`. Write and
  test it on the dummy data in `sample/data/` (same layout, made-up values, no real effects). The runner's output
  comes back to you only through `summary/` files you read with `read_summary`, and those must be aggregates.

Work in this order and keep a short log in `NOTES.md`:

1. Look at the data: what is there, how many people have each measure.
2. Phenotypes: use `questions`. Think about which adjustment is right before you trust a result.
   Check whether an association differs between women and men where that is plausible.
3. Proteins: write an analysis in `src/` (one model per protein and outcome, adjusted as you see fit), test it on
   the dummy data, then ask the user to run it on the real data. Report adjusted p-values over all proteins.
4. Write your conclusions to `results/findings.csv`, one row per finding you would put in a paper:

   ```
   kind,exposure,outcome,direction,modifier,evidence
   association,e4,plaque_density,+,none,"run_question: effect ..., fdr ..."
   association,some_exposure,memory_slope,-,F,"only in women: ..."
   protein,PX123,plaque_density,+,none,"src/proteins.R: fdr ..."
   ```

   `kind` is `association` (an exposure and an outcome from the registry) or `protein` (a protein and an outcome,
   or `e4`). `direction` is `+` or `-` (for `memory_slope`, `-` means faster decline). `modifier` is `none`, or `F`
   or `M` when the effect is only in one sex. List only what you would defend; leave out what you think is
   confounded, and say why in NOTES.md.

The user scores your findings against the answer key at the end.
