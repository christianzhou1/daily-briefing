# Daily briefing

Personal finite morning edition (Android client + AWS hybrid backend).

Product/design source of truth:

[`notes/topics/android-daily-briefing.md`](../../notes/topics/android-daily-briefing.md)

## Layout

```text
daily-briefing/
  infra/     # AWS CDK (Python) — deploy Dynamo, S3, Lambdas, EventBridge
  server/    # Curator, agent runner, ingest, API handlers
  android/   # Native app — later, after GET edition works
```

## Bring-up (AWS + curate first)

See milestones in the note. Short version:

1. [ ] Local `run_curator` + fake model + pytest (no AWS)
2. [ ] CDK app synths; Dynamo + S3 in stack
3. [ ] `handlers.curate` + deploy CURATE Lambda
4. [ ] Ingest + snapshot
5. [ ] API Gateway `GET /edition/today`
6. [ ] Android pull

## Teach mode

You implement; the agent critiques. Do not ask for a full pasted solution until you have an attempt (or you are stuck after trying).
