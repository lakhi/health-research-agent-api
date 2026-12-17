---
name: pause-unpause-chatbots-azure
description: "Pause or unpause the Azure stacks for the health-research chatbots (hex-gig, vax-study, ssc-psych) — Container Apps scale-to-zero, PostgreSQL stopped, scheduled jobs disabled. Detects each project's current state, asks which to toggle, then acts. Subscriptions: Project - socialeconpsy and Project vaxcommunication."
argument-hint: ""
user-invocable: true
---

# Pause / Unpause Chatbots on Azure

Toggle any combination of the three chatbot stacks between **paused** (Container Apps scaled to
zero, PostgreSQL stopped, scheduled jobs disabled) and **running**.

The skill detects each project's current state first, shows those states in a multi-select, and
toggles only what the user picks — each selected project flips to the opposite of *its own* state,
so pausing one project while unpausing another in the same run is supported.

## Project Registry

| Project | Subscription | RG | API app | UI app | Scheduled job | Database |
|---|---|---|---|---|---|---|
| `hex-gig` | `444c1e5c-ac0d-4420-94ea-d4a5414d20e1` | `healthsociety` | `hex-gig-agent-api` | `hex-gig-agent-ui` | `hex-gig-knowledge-sync` | `hex-gig-postgres-db` (**dedicated**) |
| `vax-study` | `44365843-c70c-4844-a430-ad0193819039` | `vax-study` | `marhinovirus-api` | `marhinovirus-infobot` | — | none — `vax-db` deleted 17 Dec 2026 |
| `ssc-psych` | `44365843-c70c-4844-a430-ad0193819039` | `ssc-psych-test` | `ssc-psych-api` | `ssc-psych-chatbot-ui` | — | none — `vax-db` deleted 17 Dec 2026 |

Replica targets — paused is `0/1` for every app; running differs per project:

| Project | Running min/max | Paused min/max |
|---|---|---|
| `hex-gig` | `1` / `3` | `0` / `1` |
| `vax-study` | `1` / `2` | `0` / `1` |
| `ssc-psych` | `1` / `2` | `0` / `1` |

`hex-gig-knowledge-sync` cron: `0 12 * * *` when running, `0 0 31 2 *` (Feb 31st — never fires) when paused.

> **`vax-db` was deleted on 17 Dec 2026**, after final dumps of both its databases (local, gitignored:
> `results/vax_db_final_dump_2026-12-17/`). vax-study is finished, and the old ssc-psych stack in
> `ssc-psych-test` waits for decommissioning. Neither has a database any more: **pause them only, never
> unpause them** — their apps would start and fail on every request.
>
> ssc-psych moves to `ssc_chatbot_rg` (socialeconpsy) in Step 9 of #52, which waits for the SSC to finish
> its website. Its database will then be on `hex-gig-postgres-db`, shared with hex-gig, and this registry,
> the shared-database rules and `keep-paused-postgres.yml` must be updated before the server is stopped
> for either project.

## Procedure

### Step 0 — Azure login check

```bash
az account show --output none 2>/dev/null || az login --tenant azure.univie.ac.at
```

Both subscriptions live in the `azure.univie.ac.at` tenant, so one login covers all three projects.
Always pass `--subscription` explicitly on every command rather than relying on the active default.

### Step 1 — Detect current state

Three reads, run in parallel:

```bash
# Container Apps in both subscriptions
az containerapp list --subscription 444c1e5c-ac0d-4420-94ea-d4a5414d20e1 \
  --query "[].{name:name,rg:resourceGroup,min:properties.template.scale.minReplicas,max:properties.template.scale.maxReplicas}" -o table

az containerapp list --subscription 44365843-c70c-4844-a430-ad0193819039 \
  --query "[].{name:name,rg:resourceGroup,min:properties.template.scale.minReplicas,max:properties.template.scale.maxReplicas}" -o table

# The remaining PostgreSQL server
az postgres flexible-server show --name hex-gig-postgres-db --resource-group healthsociety \
  --subscription 444c1e5c-ac0d-4420-94ea-d4a5414d20e1 --query "state" -o tsv

```

Optionally confirm the hex-gig job cron:

```bash
az containerapp job show --name hex-gig-knowledge-sync --resource-group healthsociety \
  --subscription 444c1e5c-ac0d-4420-94ea-d4a5414d20e1 \
  --query "properties.configuration.scheduleTriggerConfig.cronExpression" -o tsv
```

**Per-project state is read from the API Container App's `minReplicas`** — `0` means paused,
`≥1` means running. Do *not* use PostgreSQL state as the per-project signal: once ssc-psych shares
`hex-gig-postgres-db`, the server cannot answer a question about a single project.

**Report drift rather than silently fixing it.** Flag, and mention in the final report, any of:

- API app and UI app of the same project disagreeing (one at `0`, the other at `≥1`)
- a project reading as running while its database is `Stopped` (chat will be broken)
- `hex-gig` running but the knowledge-sync cron still set to the disabled expression, or vice versa

Drift does not block the toggle — apply the requested change, then report what was off.

### Step 2 — Ask which projects to toggle

Use **AskUserQuestion** with `multiSelect: true`, one option per project, each label carrying the
detected state and each description naming the concrete resulting action:

```json
{
  "question": "Which chatbot stacks should be toggled?",
  "header": "Projects",
  "multiSelect": true,
  "options": [
    {
      "label": "hex-gig — running",
      "description": "Will PAUSE: agent-api + agent-ui to 0/1, hex-gig-postgres-db stopped, knowledge-sync cron disabled."
    },
    {
      "label": "vax-study — running",
      "description": "Will PAUSE: marhinovirus-api + marhinovirus-infobot to 0/1."
    },
    {
      "label": "ssc-psych — running",
      "description": "Will PAUSE: ssc-psych-api + ssc-psych-chatbot-ui to 0/1."
    }
  ]
}
```

Build the labels and descriptions from the **actual detected state**, not the example above.
If the user selects nothing, exit without making changes.

### Step 3 — Apply

For each selected project, in its own subscription.

**Pausing:**

```bash
# API and UI to zero
az containerapp update --name <api-app> --resource-group <rg> --subscription <sub> \
  --min-replicas 0 --max-replicas 1
az containerapp update --name <ui-app> --resource-group <rg> --subscription <sub> \
  --min-replicas 0 --max-replicas 1

# hex-gig only — Container Apps Jobs have no native suspend toggle, so overwrite the cron
# with a date that can never occur instead of deleting the schedule.
az containerapp job update --name hex-gig-knowledge-sync --resource-group healthsociety \
  --subscription 444c1e5c-ac0d-4420-94ea-d4a5414d20e1 --cron-expression "0 0 31 2 *"

# hex-gig only — dedicated server, safe to stop whenever hex-gig is paused
az postgres flexible-server stop --name hex-gig-postgres-db --resource-group healthsociety \
  --subscription 444c1e5c-ac0d-4420-94ea-d4a5414d20e1
```

**Unpausing** — start the database *first* (it takes ~2 minutes), then scale the apps up:

```bash
az postgres flexible-server start --name <server> --resource-group <db-rg> --subscription <sub>

# hex-gig only — restore the real schedule (there is no `az containerapp job resume`)
az containerapp job update --name hex-gig-knowledge-sync --resource-group healthsociety \
  --subscription 444c1e5c-ac0d-4420-94ea-d4a5414d20e1 --cron-expression "0 12 * * *"

az containerapp update --name <api-app> --resource-group <rg> --subscription <sub> \
  --min-replicas 1 --max-replicas <running-max>
az containerapp update --name <ui-app> --resource-group <rg> --subscription <sub> \
  --min-replicas 1 --max-replicas <running-max>
```

Container App updates for different projects are independent and may run in parallel.

### Shared-database rules

None at the moment. `vax-db`, the server vax-study and ssc-psych shared, was deleted on 17 Dec 2026,
and `hex-gig-postgres-db` has a single tenant until ssc-psych moves onto it (Step 9 of #52). Then it
is ref-counted: stop it only when both hex-gig and ssc-psych are projected paused, and start it
before scaling either up.

### Step 4 — Verify

Re-run the Step 1 detection reads and confirm each toggled project reached its target. PostgreSQL
takes ~2 minutes to reach `Ready` after a start, so a freshly unpaused server may still report
`Starting` — report that as in-progress rather than as a failure.

### Step 5 — Report

Print a per-project table of the final state (API/UI replicas, database, job cron where relevant),
then:

- what state each project was in and what action was taken
- any drift detected in Step 1
- on unpause: PostgreSQL needs ~2 minutes to become fully `Ready`; the apps will serve once it is
- estimated cost effect, using the measured figures in [Cost Context](#cost-context)

### No re-pause deadline any more

Runs that stopped `vax-db` used to end with a re-pause deadline, because nothing re-stopped it after
Azure's 7-day auto-restart. The server was deleted on 17 Dec 2026, so no run needs that line.
`hex-gig-postgres-db` is re-stopped by `keep-paused-postgres.yml`.

## Decision Rules

- Never unpause vax-study or the old ssc-psych stack in `ssc-psych-test`: neither has a database since 17 Dec 2026.
- Never act on a PostgreSQL server in `Starting`, `Stopping`, or `Updating` state — skip that
  database, report it, and still apply the Container App changes for the selected projects.
- On unpause, start PostgreSQL before scaling apps up; the apps come up fast and will retry until
  the database answers, but an app that boots first will log connection errors.
- Never silently normalise drift — apply what was asked, report what was off.
- A project that is already in the requested state is a no-op; say so rather than re-issuing the
  update commands.

## Cost Context

All figures are measured from Azure Cost Management, in EUR, via `az rest` against
`Microsoft.CostManagement/query` (the `az costmanagement query` CLI command was removed from the
extension — use the REST API directly).

### hex-gig — `healthsociety` (2026-05-08 → 2026-07-22, 76 days, €159.30)

- **Running**: ~€2.10/day, ~**€63/month**. Container Apps 72% (€115.02), PostgreSQL 21% (€33.62),
  ACR 6% (€9.91), Azure OpenAI <1% (€0.74).
- **Paused**: ~€0.13/day, ~**€4/month** (ACR storage only).
- **Saving**: ~**€59/month (~94%)**.

### vaxcommunication — `vax-study` + `ssc-psych-test` (2026-07-13 → 2026-08-12, 30 days, €54.12)

| Component | €/month | Pausable? |
|---|---|---|
| vax-study Container Apps | 13.04 | ✅ with vax-study |
| ssc-psych Container Apps | 11.77 | ✅ with ssc-psych |
| `vax-db` PostgreSQL | 13.72 | ⚠️ only when **both** are paused |
| Azure OpenAI (Foundry Models) | 8.52 | ✅ usage-based, falls to ~0 when idle |
| ACR (`vaxacr` + `sscpsychacr`) | 7.08 | ❌ storage, always billed |

- **Both paused**: residual ~€7.08/month (ACR only) — a saving of ~**€47/month (~87%)**.
- **Since 17 Dec 2026**: both stacks are paused and `vax-db` is deleted, so only the two ACRs and the
  log workspaces still bill (about €7/month), until the stacks are decommissioned.
- **vax-study alone paused**: saves ~€13/month of Container Apps plus most Azure OpenAI usage;
  `vax-db` keeps billing because ssc-psych still needs it.
- **ssc-psych alone paused**: saves ~€12/month of Container Apps; `vax-db` keeps billing.

⚠️ **RG totals are not project totals.** `vax-db` and `az-openai-vax-models` are shared but billed
entirely to the `vax-study` resource group, so ssc-psych's true cost is higher than its RG line
suggests and vax-study's is lower.

## The 7-Day PostgreSQL Auto-Restart

Azure force-restarts a stopped Flexible Server after 7 days. The
`.github/workflows/keep-paused-postgres.yml` workflow runs every 6 days and re-stops any server it
finds `Ready` that should be paused, so a stack stays paused indefinitely once this skill has
paused it. Trigger it manually from the GitHub Actions UI only to force an immediate check.

- **`hex-gig-postgres-db`** — fully automated via the `AZURE_CREDENTIALS_SOCIALECONPSY` secret.
- **`vax-db`** — deleted on 17 Dec 2026; the workflow's job for it was removed with it.
