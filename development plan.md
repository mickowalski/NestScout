# NestScout development plan

## Starting point and MVP goal

The repository currently contains a movie-search scaffold built with FastAPI, Qdrant, and OpenAI embeddings. This plan builds on the conversational CLI described in the [proposal](docs/Proposal.md) and [system design](docs/System%20Design.md). The historical catalogue covers every Polish city represented in the source dataset. The plan adopts PostgreSQL for both the default containerized database and a user-managed local database.

The MVP is complete when a buyer can describe their requirements, confirm the interpreted criteria, get a shortlist of historical apartment sale listings from the cities they selected, and compare it with a second scenario. Docker Compose starts PostgreSQL by default. The application can also connect to an existing local PostgreSQL instance. It populates the configured database automatically on the first successful launch against that database and reuses the same historical data on subsequent launches. The demo will raise the budget by PLN 50,000 while keeping the selected cities, observation month, and all other criteria fixed.

## 1. Set up the NestScout commands

- Keep the existing Python source layout and uv dependency management. Rename the package and create a CLI entry point that initializes the catalogue if needed before starting a conversation.
- Replace the movie routes, service, seed data, and Qdrant configuration as their NestScout replacements land. Make a Docker Compose workflow the default. Start PostgreSQL as a Compose service with a named data volume and a health check, and run the CLI interactively after the database is ready.
- Define environment variables for the database host, port, name, username, password, and optional TLS mode. Default the host to the PostgreSQL service name under Compose. Provide a Compose configuration for running just the app against an existing local PostgreSQL instance, and document how to address the host database from inside the container.
- Document connection settings, the source CSV directory, model settings, and the API key in `.env.example` with example values. Report connection failures without exposing passwords. Keep catalogue initialization and deterministic tests runnable without model credentials.

**Done when** the documented Compose command opens the CLI with the bundled PostgreSQL service, and an app-only launch connects to a local instance using explicitly supplied credentials. Configuration errors identify the connection or setting that needs attention.

## 2. Seed the catalogue once from a fixed Kaggle dataset

- Use a fixed set of Kaggle monthly sales CSVs from August 2023 through June 2024 as the sole source for the application catalogue. Document the expected filenames and how to obtain them, and verify reuse and redistribution terms. Use synthetic fixtures for automated tests.
- Profile every city in the sales CSVs. Verify headers, filename dates, city labels, price and distance units, listing ID semantics, amenity encodings, missing values, and duplicates before using those fields in search.
- Store one historical listing observation per verified identity within a month. Preserve the source listing ID, city, observation month, search and comparison fields, and unknown values as SQL `NULL`. Verify whether source IDs are unique across cities before choosing a deduplication key. Keep different months as separate snapshots.
- Initialize the NestScout schema and load only the expected Kaggle files in a single transaction on the first launch against a fresh database. Serialize concurrent attempts and record completion in the database with the import. If any expected file is missing, show its name and directory. If initialization fails, roll back and retry the same import on the next launch.
- Use the initially loaded catalogue as a fixed snapshot for the lifetime of the database. On later launches, open the completed PostgreSQL catalogue directly. Report imported, skipped, duplicate, and rejected rows by city and month during initialization, with reasons for rejection. Keep raw CSVs and database backups out of version control.

**Done when** a fresh launch loads all cities from the fixed Kaggle files, counts reconcile by city and month after documented exclusions, and sample values match the source files. A restart returns the same catalogue whether the CSV directory is absent or contains additional files. An interrupted first launch can be retried without leaving duplicate rows or a partial catalogue.

## 3. Implement deterministic search, ranking, and scenario tools

- Define typed criteria for one or more cities, or all covered cities, for a single observation month. Validate city names against the catalogue and explain when a city is outside the dataset or has no observations for the selected month. Validate hard requirements, optional preferences, supported fields, and result limits. Use explicit units for prices, areas, and distances.
- Query PostgreSQL with parameters and use confirmed criteria for all hard filters. For the MVP, a missing value cannot satisfy a hard requirement. Keep unknown preferences visible in the comparison and give them no ranking credit.
- Define a transparent ranking rule and a stable tie-breaker. Return the catalogue observation ID, source listing ID, city, month, and the fields and calculations the report can cite, including price per square metre where area is valid.
- Apply scenario changes to a copy of the confirmed criteria. Compare matching counts and changes in the shortlist, and handle an empty shortlist or an unchanged result explicitly.

**Done when** fixture results match independently calculated expectations for searches in one city and across cities, boundary prices, missing values, ranking ties, empty results, and the PLN 50,000 scenario.

## 4. Build the conversational CLI and confirmation flow

- Add session state for proposed criteria, the confirmed baseline, and any scenario under review. Support confirmation, correction, and follow-up messages.
- Connect the preferences agent through a model API. Validate its structured output and ask about ambiguities that would change eligibility or the comparison.
- Show the buyer the selected cities, month, hard requirements, preferences, and any scenario changes. Run search only after confirmation and keep the baseline available for subsequent comparisons.
- Connect the analysis agent to the typed, read-only search and comparison tools. The orchestrator validates arguments and uses the confirmed criteria to enforce search scope. Handle invalid model output, timeouts, and tool errors in the CLI.

**Done when** a buyer can correct a proposed criterion, confirm it, run a search, and compare a scenario from the same session. A scripted model response verifies that no search runs before confirmation.

## 5. Generate and validate the buyer-facing report

- Render the side-by-side table from deterministic results. Include listing IDs, cities, observation month, asking prices, relevant features, and missing values. Label the listings as historical.
- Give the reporting agent the evidence returned by the tools. Require structured explanations tied to catalogue observation IDs and evidence fields for inclusion reasons, trade-offs, and scenario changes.
- Validate listing references, dates, numeric values, and cited features against tool output before display. If a generated explanation fails validation, show the catalogue-backed table and comparison summary.

**Done when** valid comparisons render correctly, deliberately mismatched facts are excluded, and the CLI still presents the computed results when explanation generation fails.

## 6. Evaluate the complete workflow

- Create a versioned [Langfuse dataset](https://langfuse.com/docs/evaluation/experiments/datasets) of labelled buyer conversations covering hard requirements, preferences, ambiguous language, missing features, no matches, and follow-up changes. Derive expected search results and scenario deltas independently from the catalogue.
- Run deterministic checks with fixtures and use Langfuse experiments to exercise the full CLI workflow against the imported catalogue and configured model. Include searches in different cities, a search spanning multiple cities, and a request for a city outside the dataset. Score confirmed criteria, hard-filter violations, and scenario deltas with deterministic checks.
- Use [LLM-as-a-Judge in Langfuse](https://langfuse.com/docs/evaluation/evaluation-methods/llm-as-a-judge) to score whether the report's claims are supported by the tool results and whether it clearly explains trade-offs and missing information. Give the judge the confirmed criteria, tool results, and final report. Compare its scores and explanations with human labels on a small sample before relying on them.
- Record case counts, evaluation scores, failures, latency, and model usage in Langfuse. Capture model and prompt versions and structured agent and tool traces while minimising retained buyer text.

**Done when** the demo and deterministic checks pass, the Langfuse experiment shows the scores and any remaining failures, and displayed demo facts match the tool results.

## 7. Prepare the graduation submission

- Replace the template README with clean-clone setup instructions, where to put the source CSVs before first launch, model configuration, and the exact commands for running the CLI and the demo. Document the default Compose workflow, volume persistence, and the configuration and schema permissions needed for a user-managed local PostgreSQL instance. Update the architecture to reflect the implemented system.
- Walk through setup, first launch, and the baseline and scenario demo from a clean clone using the default Compose workflow. Restart the stack and confirm it reuses the stored catalogue. Repeat the first launch and restart with an existing local PostgreSQL instance. Verify the dependency lockfile, environment-variable template, ignored local data, and repository history for secrets.
- Complete the [submission checklist](docs/SUBMISSION_CHECKLIST.md) and place the final submission on `main`.

**Done when** a reviewer can reproduce the demo from the documented steps and see which month and criteria each result uses.

## After the MVP

Investigate cross-month price histories within the existing dataset once listing identity is understood. Use the evaluation set to decide whether a separate verification agent improves results enough to justify its latency and cost.
