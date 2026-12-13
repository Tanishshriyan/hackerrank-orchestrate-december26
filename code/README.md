# Deterministic campaign planner

This submission implements a local, reproducible campaign-planning agent for
the December 2026 Orchestrate challenge. It uses only the supplied CSV,
briefs, SQLite reports, and creative metadata; no API key or external model is
required.

## Reproduce the output

From the repository root:

```powershell
python code/main.py
```

This writes `output.csv` at the repository root with one record for every row
in `dataset/marketing_requests.csv`.

## Design

- `engine.py` indexes the supplied databases and selects reports using the
  request's `as_of` cutoff, `reported_on`, `settles_on`, and effective dates.
- Pending or unavailable secondary reports never qualify a funded candidate.
- Cost-per-outcome, confirmed-outcome yield, and net-value requests use
  different ranking calculations.
- The allocator tracks request budget, scope caps, and `(scope_id, ad_id)`
  limits separately. The database defines ad-limit records with `scope_id`,
  so a local stock or placement ceiling is not transferred to another market.
- JSON claims and numerical values are rendered deterministically from the
  computed candidate records and cite source IDs from the supplied files.
- `evaluation/main.py` independently re-reads the original databases and
  validates the exact generated `output.csv`.

## Checks

```powershell
python code/check_samples.py
python code/evaluation/main.py
```

The sample checker reconciles all 37 worked allocation sets and budgets; array
ordering is treated as non-semantic. The independent validator checks all 500
release requests for schema, case coverage, budget, eligibility, scope and
ad-limit constraints, and independently verified secondary metrics.

The baseline does not call an LLM or visual model. Creative recommendations
use the supplied ad copy, CTA, media paths, video-segment records, and AB-test
records. Pixel-level image/video interpretation remains an explicit limitation
and should be added only with a documented provider, token/cost report, and a
fresh full-run validation.

## Optional AI reasoning layer

Put your local Gemini settings in the repository-root `.env` file (it is
excluded from version control and archives):

```text
GEMINI_API_KEY=your-key-here
ORCHESTRATE_PROVIDER=gemini
ORCHESTRATE_AI=1
ORCHESTRATE_MODEL=gemini-3.5-flash-lite
```

Then run `python code/main.py` from the repository root.

The implementation calls Gemini through its HTTPS API using only the Python
standard library; no key is stored in the repository. It caches structured
question checklists by SHA-256 of the request and prompt version, uses bounded
concurrency, records provider usage, and inspects only media referenced by
questions requiring creative review. Images are sent as inline image data to
the vision-capable model; videos remain explicitly uninspected unless a
supported frame extractor is available. `OPENAI_API_KEY` remains supported as
an alternative provider with `ORCHESTRATE_PROVIDER=openai`. The model cannot
write allocations, metric values, budgets, limits, or evidence IDs.
