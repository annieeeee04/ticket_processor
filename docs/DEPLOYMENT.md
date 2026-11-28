# Branches, CI/CD and deployment

`main` only changes through pull requests. Production only changes when a **release** pull request is merged.

## Branch rules

| Branch | Use it for | When its PR is merged into `main` |
| --- | --- | --- |
| `feature/<name>` | New work, e.g. `feature/ci-cd` | CI runs; nothing is deployed |
| `fix/<name>` | Bug fixes | CI runs; nothing is deployed |
| `release/<x.y.z>` | Shipping a version, e.g. `release/0.2.0` | CI has already passed; **production is deployed** |

Names are checked by CI: lowercase, and a release branch must match the `version` in `package.json` and must not reuse a version that was already released. Any other name fails CI, so the PR can't be merged.

## The pipeline

Everything runs in one workflow, `.github/workflows/pipeline.yml`. Each stage starts only when the one before it succeeded.

```
feature/x or fix/x ──PR──▶ ① CI                                         (stops here)

release/0.2.0 ──PR merged──▶ ① CI ─▶ ② your approval ─▶ ③ deploy ─▶ ④ health ─▶ ⑤ publish

every 30 minutes ─────────────────────────────────────────────────▶ ④ health

Run workflow (version) ─────────────▶ ② your approval ─▶ ③ deploy ─▶ ④ health   (rollback)
```

| Stage | Job | What it does |
| --- | --- | --- |
| ① CI | `Branch name and version`, `Type check, test and build`, `Backend lint, migrations and tests`, `Docker image builds` | Branch-name and version rules (PRs only); frontend type check, tests, build; backend lint, migrations and tests against Postgres 16; Docker image + container health check. After a release merge it re-runs on exactly what landed on `main`. |
| ② Approval | (the `production` environment) | The deploy job pauses until you click **Review deployments → Approve and deploy** in the run. GitHub emails you when it is waiting. |
| ③ Deploy | `Deploy to production` | Build, upload to S3, refresh CloudFront. |
| ④ Health | `Production health` | After a deploy: waits until `/health.json` reports the new version. On the schedule: checks production is `ok` and on the latest release; a failure emails you. |
| ⑤ Publish | `Tag, release and publish image` | Tags `v<x.y.z>`, creates a GitHub Release, publishes the Docker image to GitHub Container Registry, deletes the release branch. |

## How to ship a release

1. Merge the feature PRs you want into `main`.
2. Create the release branch from `main` and set the version:
   ```bash
   git switch main && git pull
   git switch -c release/0.2.0
   npm version 0.2.0 --no-git-tag-version
   git commit -am "Release 0.2.0"
   git push -u origin release/0.2.0
   ```
3. Open a PR from `release/0.2.0` into `main`. Wait for CI.
4. Merge it. Open **Actions → Pipeline** → the run. When CI is green it pauses at **Deploy to production**: click **Review deployments**, tick `production`, **Approve and deploy**. When the run is green, the version is live.

## Checking health and logs

- **Is it up, and which version?** Open `<SITE_URL>/health.json`. The page header also shows the version.
- **Deploy history:** GitHub → **Environments → production** lists every deployment, with links to its run.
- **Deploy logs:** GitHub → **Actions → Pipeline** → the run.
- **Uptime:** GitHub → **Actions → Pipeline**, the scheduled runs. Red means down or running an old version.
- **Errors in production:** AWS Console → CloudWatch → Alarms → the stack's `ServerErrorAlarm`; CloudFront → the distribution → **Monitoring** for requests and error rates.
- **Roll back:** Actions → Pipeline → **Run workflow**, enter the previous version (e.g. `0.1.0`), then approve it.

## One-time setup

These steps need your own accounts, so they are done by hand once.

### 1. AWS (about $1 a month at demo traffic)

1. Sign in to the AWS Console and switch the region to **us-east-1**.
2. Open **CloudFormation → Create stack → With new resources**, upload `infra/cloudformation.yml`, name it `ticket-radar`.
3. Keep `GitHubRepo` as is. It is the repository as GitHub's OIDC token names it, `owner@ownerId/name@repoId`; GitHub's subject claim includes the numeric IDs, so plain `owner/name` is rejected. Set `CreateGitHubOIDCProvider` to `false` only if the account already has the GitHub identity provider. Optionally set `AlertEmail` (confirm the email AWS sends).
4. Create the stack, wait for `CREATE_COMPLETE`, and open the **Outputs** tab.

No AWS keys are stored in GitHub: the workflow signs in with OIDC, and the role only accepts the `production` environment of this repository.

### 2. GitHub repository settings

1. **Settings → Environments → New environment** named `production`. Under **Deployment protection rules**, tick **Required reviewers**, add yourself, untick **Prevent self-review**, and **Save protection rules**. This is the approval gate. (Required reviewers need a public repository or a paid GitHub plan.)
2. **Settings → Secrets and variables → Actions → Variables**, add one per stack output:

   | Variable | Stack output |
   | --- | --- |
   | `AWS_REGION` | `AwsRegion` |
   | `AWS_ROLE_ARN` | `DeployRoleArn` |
   | `S3_BUCKET` | `S3Bucket` |
   | `CLOUDFRONT_DISTRIBUTION_ID` | `CloudFrontDistributionId` |
   | `SITE_URL` | `SiteUrl` |

3. **Settings → Branches → Add branch ruleset** for `main`: require a pull request before merging, require the status checks `Branch name and version`, `Type check, test and build`, `Backend lint, migrations and tests` and `Docker image builds`, and block force pushes.
4. **Settings → General → Pull Requests**: turn on **Automatically delete head branches**, so feature branches are removed after merge.

## Moving to containers later

Every release publishes `ghcr.io/annieeeee04/ticket_processor:<version>`, an nginx image that serves the app on port 8080 with a health check on `/health.json`. When the app gets a backend, the same image can run on ECS Fargate or on EKS with Argo CD, and the deploy step changes from “upload to S3” to “roll out the new image”.
