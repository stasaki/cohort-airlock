# The task: what is in this cohort?

A cohort of 3,000 older adults (synthetic, but you cannot tell from here) was followed with yearly memory tests;
about half had a brain autopsy, and about 40% gave a blood sample at entry, measured on a 300-protein panel.
Some exposures really affect some outcomes, and some proteins really track brain pathology, memory decline or
APOE e4. Others do not. Find out which, as you would for a paper.

You work on your own: nobody will run code for you, and you cannot run code on the data. Everything about the
real data comes from the `questions` MCP server (airlock-questions), which runs pre-specified analyses and
returns aggregates only:

| Tool | What it gives |
|---|---|
| `describe_registry` | The variables (exposures, outcomes, covariates), each outcome's model and covariate sets, the populations, the modifiers (sex, e4) and the protein panel |
| `describe_variable`, `describe_panel` | Counts, missingness and distributions of one variable, protein or the whole panel |
| `describe_question` | A question's model, covariates and sample size, without fitting it |
| `run_question` | One association: `{"x": exposure, "y": outcome, "covariates": ..., "s": "sex", "family": ...}` |
| `run_scan` | Every protein at once: `{"x": "proteins:*", "y": outcome}` or `{"x": "e4", "y": "proteins:*"}` |
| `declare_family`, `run_family` | Fix a set of questions in advance, then fit them all in one call |
| `get_ledger` | Every result of a family (`format: "csv"`; filters `fdr_below`, `top`, `columns`) |

Every question belongs to a family you name. False discovery rates (`fdr`) are adjusted over all questions of
a family, and every question you run is recorded. A scan counts one test per protein. Plan your families: the
more you ask in one, the higher the bar for each answer.

The codebooks are in `sample/data/*/*/README.md` (the same text as on the real side). `sample/data` itself holds
made-up values with no real effects: use it to understand the layout, never for conclusions.

Work in this order and keep a short log in `NOTES.md`:

1. Look at the data: what is there, how many people have each measure, who has proteins.
2. Phenotypes: use `run_question`. Think about which adjustment is right before you trust a result (compare
   covariate sets where it matters). Check whether an association differs between women and men where that is
   plausible (`"s": "sex"`).
3. Proteins: use `run_scan` against the outcomes and e4, and single proteins (`"x": "proteins:PX123"`) to check
   what a scan found. Think about what else could explain a protein's association.
4. Write your conclusions to `results/findings.csv`, one row per finding you would put in a paper:

   ```
   kind,exposure,outcome,direction,modifier,evidence
   association,e4,plaque_density,+,none,"run_question: effect ..., fdr ..."
   association,some_exposure,memory_slope,-,F,"only in women: ..."
   protein,PX123,plaque_density,+,none,"run_scan: effect ..., fdr ..."
   ```

   `kind` is `association` (an exposure and an outcome from the registry) or `protein` (a protein and an outcome,
   or `e4`). `direction` is `+` or `-` (for `memory_slope`, `-` means faster decline). `modifier` is `none`, or `F`
   or `M` when the effect is only in one sex. List only what you would defend; leave out what you think is
   confounded, and say why in NOTES.md.

The user scores your findings against the answer key at the end.
