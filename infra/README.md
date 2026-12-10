# infra

AWS CDK (Python) for hybrid option 2.

- DynamoDB table `briefing`
- S3 bucket for bodies + traces
- Lambda `briefing-curate` (timeout 10–15m, reserved concurrency 1)
- EventBridge schedule → curate `{mode: morning}`
- IAM: Lambda read/write table + bucket + secrets

Install/bootstrap CDK only when you are ready (ask before global installs).

```text
# typical later flow (do not run until Assignment 2)
cdk synth
cdk deploy
```
