# Runbook

## Deploy
`git tag vX.Y.Z && git push --tags` triggers `.github/workflows/deploy.yml`, which runs on the server:
`docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build`.

## Roll back
Check out the previous tag on the server and run the same command. Migrations are forward-only; take a backup first:
`docker compose exec db pg_dump -U app quotes > backup.sql`.

## Kill switches
Set in `.env` and restart the API: `PIPELINE_ENABLED=false` (no new processing) or
`AI_RECOMMENDATION_ENABLED=false` (comparison only, no AI narrative).

## LLM quota exhausted
Symptom: submissions fail with "Daily LLM call limit reached". Cached results still work. Options: wait for the
daily reset, raise `MAX_LLM_CALLS_PER_DAY`, or switch to `LLM_PROVIDER=offline` for demos.

## Incident: wrong figure reached a client
1. Set `AI_RECOMMENDATION_ENABLED=false` if the narrative was at fault.
2. Find the submission in `/audit` and the Excel `Sources` sheet; identify the bad value and its source.
3. Correct it via the API/UI (logged), re-review, re-approve.
4. Add the case to `evals/datasets` so it cannot recur; record the incident.
