# Threat model

## What it protects against

cohort-airlock protects against **accidental** leaks of individual-level data to coding agents (and, through
them, to model providers, logs, commits and pull requests):

- bugs in analysis code, e.g. a table written out with the ID column still in it, or a phenotype subset written
  to `summary/` instead of `processed/`;
- error messages and logs that quote values or IDs and get pasted into a conversation;
- controlled-access files copied into a folder agents can read;
- file names and paths that contain sample IDs.

## What it does not protect against

In Interactive mode, data deliberately encoded into numbers or file names. Code written by an agent runs on the real data and the
agent sees some of its results (aggregates, run status, error types), so that channel cannot be closed. Closing it
would need a different design, such as a person reviewing all code before it runs on real data, or not running
agent-written code on real data at all.

It is also not access control between people: anyone who can run `lab.sh` on the host can read the data.

## Project boundaries

Autonomous projects can submit registered questions. They cannot start arbitrary code on real data through
the lab. The host excludes the stats network, credentials, other projects and Interactive HOME.
The stats service checks project tokens independently. Editing project MCP settings cannot grant access.
Switching modes preserves existing project files. Repeated aggregate queries still require disclosure review.

The host account, its Podman control socket, lab code, settings and state are trusted. Keep them out of
agent mounts. Run agents only inside the lab containers. A process with host operator privileges can
change policy and edit audit logs. Host-wide RStudio is for trusted people only.

## How

- **Separation.** Individual-level data (`Data/`) is never mounted in an agent's container. Agents see code, dummy
  data and exported aggregates (`Projects/`) and open data (`Resource/`). Code runs on the real data in a runner
  container with no network.
- **One way out, checked.** Everything that leaves the real-data side goes through `airlock_core/`:
  1. Each format handler in airlock-stats builds a summary with IDs masked and counts below `MIN_CELL` suppressed;
     ID columns, minima and maxima are never shown.
  2. `airlock_core.release.run_checked` withholds any answer that still contains something that looks like a sample ID,
     returns only safe error messages (other exceptions are reduced to their type name), and logs every call with
     its full result on the real-data side.
  3. Files read word for word (`read_summary`, `read_doc`, `lab.sh export`) must pass the strict ID check (short
     IDs included) and the column rules (`airlock_core.PrivacyRules`).
  4. Runner output is shown in the terminal only if it passes the strict ID check.
- **Pseudo-IDs** for sample-level work: the mapping never leaves the real-data side.
- **Fail closed.** If the sample ID list cannot be read, every tool stops; if a privacy rules file (base or
  profile) cannot be read, no file is returned word for word or exported. The server refuses to start if its data
  mount is writable.

ID detection is a lookup in the site's sample ID list (every ID type: participant, specimen, library, ...), with
case and separators ignored; IDs of `MIN_ID_LEN_FOR_SUBSTRING` or more characters are also found inside other
strings (`GTX-0001_rna.bam`), shorter ones only as whole values. A numeric ID with leading zeros also matches
without them. An identifier that is not in the list is not caught.

## Accepted under the example policy

The example policy ([data-policy-template.md](data-policy-template.md)) is: aggregate values may be published, and
individual-level data without IDs may be published as supplementary material for papers. **Sample IDs are the
hard line**; pseudo-IDs are allowed in output because the mapping never leaves the real-data side. Under that
policy, these are acceptable:

- `read_summary` checks for IDs and the column rules. Its check for per-person tables is a heuristic based on
  column names, so it does not prove that a file is really aggregated.
- `lab.sh export` lets through what `read_summary` would return, so the same limits apply to `Projects/<p>/results/`,
  and from there files can be committed, pushed or sent to an API by the project's agent.
- Interactive agents by default read all of `Projects/` (other projects read-only), so a real-data file put in any project folder by
  mistake reaches every Interactive project's agent, not only that project's. Audit with `lab.sh inventory <PROJECTS_DIR>`
  now and then; the files there should be code, dummy data and exported aggregates only. Keys or `.env` files kept
  in a project folder are readable by Interactive agents too (keys passed with `--secret` live outside Projects).
- An API key passed with `--secret` is readable by that agent (it could print it into the conversation or a
  file). Pass only keys you accept it seeing, and revoke a key that leaks. This includes a GitHub token
  (`--secret github=FILE`): give it read access only, so that the agent can fetch and read but not push, and
  remember that a leaked token reads every repository it was made for. It adds no new way for data to leave,
  since agent containers already reach the internet.
- `read_doc` returns allowlisted files word for word; it too checks only for IDs and the privacy rules. A runner
  given `--write` on a folder that an allowlist pattern covers could write a file that matches it.
- `describe_file` withholds means, standard deviations and quantiles below the
  [numeric threshold](../airlock-stats/README.md#numeric-distributions). This is a minimum support check,
  not a guarantee of anonymity. Quantiles may equal observed values. Without recognized person IDs,
  multiple records or specimens can come from the same individual. Include the person key in
  `ID_COLUMNS` and the input table. Review repeated queries and overlapping datasets for differencing.
  File dimensions, missing rates and distinct counts can still describe small groups.
- Agents read `Resource/` directly. The `SOURCE.toml` check catches files put there without a deliberate
  `access = "open"`, but not a `SOURCE.toml` that is wrong about the data.
- airlock-stats sees all of `Data/`, so every Interactive project's agent can get aggregates of any dataset. Run separate
  instances for data under different use terms.

If your policy is stricter (for example, ID-free individual-level data may not be published), revisit the items
above first, starting with the per-person heuristic and `describe_file` on small files.
