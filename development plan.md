# NestScout development plan

## Starting point and MVP goal

The repository currently contains a movie-search scaffold built with FastAPI, Qdrant, and OpenAI embeddings. The [proposal](docs/Proposal.md) and [system design](docs/System%20Design.md) define a conversational CLI backed by SQLite and an existing language model.

The MVP is complete when a buyer can describe their requirements, confirm the interpreted criteria, get a shortlist of historical Warsaw apartment sale listings, and compare it with a second scenario. The demo will raise the budget by PLN 50,000 while keeping the observation month and all other criteria fixed.

## 1. Set up the NestScout commands

- Keep the existing Python source layout and uv dependency management. Rename the package and create CLI commands for importing data and starting a conversation.
- Replace the movie routes, service, seed data, and Qdrant configuration as their NestScout replacements land. Update the container entry point to run the CLI and provide persistent paths for the source files and SQLite catalogue.
- Configure the catalogue path, model, and API key through documented settings. Keep the importer and deterministic tests runnable without model credentials.

**Done when** the CLI prints its help and starts without Qdrant, and configuration errors identify the missing setting or file.

## 2. Verify the source data and build the importer

- Obtain the monthly sales CSVs specified in the proposal for August 2023 through June 2024. Verify reuse and redistribution terms and document how to obtain the files. Use synthetic fixtures for automated tests.
- Profile the Warsaw rows. Verify headers, filename dates, price and distance units, listing ID semantics, amenity encodings, missing values, and duplicates before using those fields in search.
- Store one historical listing observation per verified identity within a month. Preserve the source listing ID, observation month, search and comparison fields, and unknown values as SQL `NULL`. Keep different months as separate snapshots.
- Import transactionally and make re-imports repeatable. Report imported, skipped, duplicate, and rejected rows by month, with reasons for rejection. Keep raw CSVs and generated databases out of version control.

**Done when** Warsaw row counts reconcile with the source files after documented exclusions, rerunning the import creates zero duplicate observations, and representative values match the CSVs.

## 3. Implement deterministic search, ranking, and scenario tools

- Define typed criteria for Warsaw, one observation month, hard requirements, and optional preferences. Validate ranges, supported fields, and result limits. Use explicit units for prices, areas, and distances.
- Query SQLite with parameters and use confirmed criteria for all hard filters. For the MVP, a missing value cannot satisfy a hard requirement. Keep unknown preferences visible in the comparison and give them no ranking credit.
- Define a transparent ranking rule and a stable tie-breaker. Return listing IDs, source months, and the fields and calculations the report can cite, including price per square metre where area is valid.
- Apply scenario changes to a copy of the confirmed criteria. Compare matching counts and changes in the shortlist, and handle an empty shortlist or an unchanged result explicitly.

**Done when** fixture results match independently calculated expectations for boundary prices, missing values, ranking ties, empty results, and the PLN 50,000 scenario.

## 4. Build the conversational CLI and confirmation flow

- Add session state for proposed criteria, the confirmed baseline, and any scenario under review. Support confirmation, correction, and follow-up messages.
- Connect the preferences agent through a model API. Validate its structured output and ask about ambiguities that would change eligibility or the comparison.
- Show the buyer the selected month, hard requirements, preferences, and any scenario changes. Run search only after confirmation and keep the baseline available for subsequent comparisons.
- Connect the analysis agent to the typed, read-only search and comparison tools. The orchestrator validates arguments and uses the confirmed criteria to enforce search scope. Handle invalid model output, timeouts, and tool errors in the CLI.

**Done when** a buyer can correct a proposed criterion, confirm it, run a search, and compare a scenario from the same session. A scripted model response verifies that no search runs before confirmation.

## 5. Generate and validate the buyer-facing report

- Render the side-by-side table from deterministic results. Include listing IDs, observation month, asking prices, relevant features, and missing values. Label the listings as historical.
- Give the reporting agent the evidence returned by the tools. Require structured explanations tied to listing IDs and evidence fields for inclusion reasons, trade-offs, and scenario changes.
- Validate listing references, dates, numeric values, and cited features against tool output before display. If a generated explanation fails validation, show the catalogue-backed table and comparison summary.

**Done when** valid comparisons render correctly, deliberately mismatched facts are excluded, and the CLI still presents the computed results when explanation generation fails.

## 6. Evaluate the complete workflow

- Create a versioned [Langfuse dataset](https://langfuse.com/docs/evaluation/experiments/datasets) of labelled buyer conversations covering hard requirements, preferences, ambiguous language, missing features, no matches, and follow-up changes. Derive expected search results and scenario deltas independently from the catalogue.
- Run deterministic checks with fixtures and use Langfuse experiments to exercise the full CLI workflow against the imported Warsaw catalogue and configured model. Score confirmed criteria, hard-filter violations, and scenario deltas with deterministic checks.
- Use [LLM-as-a-Judge in Langfuse](https://langfuse.com/docs/evaluation/evaluation-methods/llm-as-a-judge) to score whether the report's claims are supported by the tool results and whether it clearly explains trade-offs and missing information. Give the judge the confirmed criteria, tool results, and final report. Compare its scores and explanations with human labels on a small sample before relying on them.
- Record case counts, evaluation scores, failures, latency, and model usage in Langfuse. Capture model and prompt versions and structured agent and tool traces while minimising retained buyer text.

**Done when** the demo and deterministic checks pass, the Langfuse experiment shows the scores and any remaining failures, and displayed demo facts match the tool results.

## 7. Prepare the graduation submission

- Replace the template README with clean-clone setup instructions, dataset acquisition and import steps, model configuration, and the exact commands for running the CLI and the demo. Document the Docker Compose workflow and update the architecture to reflect the implemented system.
- Walk through setup, import, and the baseline and scenario demo from a clean clone. Verify the dependency lockfile, environment-variable template, ignored local data, and repository history for secrets.
- Complete the [submission checklist](docs/SUBMISSION_CHECKLIST.md) and place the final submission on `main`.

**Done when** a reviewer can reproduce the demo from the documented steps and see which month and criteria each result uses.

## After the MVP

Evaluate sources for current listings and define freshness and coverage metrics. Investigate cross-month price histories once listing identity is understood. Use the evaluation set to decide whether a separate verification agent improves results enough to justify its latency and cost.
