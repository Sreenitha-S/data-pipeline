# Bash + Python Data Pipeline

Automated pipeline: downloads a public CSV with `curl`, cleans and summarises it
with Python, and runs hourly via cron.

## Architecture

    cron (hourly)
     └── run_pipeline.sh        (Bash orchestrator)
          ├── dependency check + lock file
          ├── venv create/activate
          ├── curl download (retries, validation)
          ├── python src/processor.py
          │     CSVLoader -> DataCleaner -> Summarizer -> ReportWriter
          └── rotate old raw files

Dataset: seaborn "tips" CSV (restaurant bills and tips).

## Usage

    ./run_pipeline.sh          # run once
    ./install_cron.sh          # schedule hourly
    crontab -l                 # verify
    tail -f logs/pipeline.log  # watch logs
    pytest -v                  # run tests (inside venv)

Override settings: `MIN_TIP_PCT=20 ./run_pipeline.sh`

## Output (data/output/latest/)

- summary.json - row counts, min/max/mean/median, average tip % by day
- filtered.csv - rows with tip_pct >= MIN_TIP_PCT
- rejected.csv - malformed rows with the reason

## Error handling

| Failure | Handled by | Behaviour |
|---|---|---|
| Missing curl/python3 | Bash | logged, exit 1 |
| Download fails/timeouts | Bash | 3 retries, logged, exit 1 |
| Empty file / HTML page | Bash | detected, exit 1 |
| Overlapping runs | Bash (flock) | second run exits |
| Bad header / empty input | Python | PipelineError, exit 2 |
| Malformed row | Python | skipped, logged, saved to rejected.csv |

## Author

SREENITHA S - Day 5 mini-project
