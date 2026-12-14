
# Loop Ops Command Center

**Live app:** https://loop-ops-command-center.streamlit.app

An AI-assisted triage tool for Loop's support queue. It reads 100 support tickets, classifies each one with Claude, works out its priority with explicit rules, and groups tickets from different customers into platform incidents, so ops can see the problems that matter first.

> If the app shows a "wake up" button, click it and wait about a minute. Free Streamlit apps sleep when nobody has used them for a while.

## The problem

In this data, the worst customer experiences aren't the everyday questions. They're platform incidents and money that can't move, handled one ticket at a time.

## What the tool found

- **2 SEV2 incidents** (card transactions declined: 12 of 27 customers; incoming payments delayed: 8 of 27). Grouping tickets across customers would have raised the alarm **7.1 h and 11.0 h** before the third customer reported.
- **6 of the 8 open P1 tickets** belong to those two incidents, so fixing two root causes clears most of the urgent queue.
- **TKT-2079** has the subject "Quick question" but reports an unrecognized admin user. It is classified as security and sits at the top of the queue.
- **Cobalt Robotics' wire** moved from P2 (TKT-2072) to P1 (TKT-2085) when the follow-up said payroll depended on it.

## How it works

| Step                | What happens                                                                                                                                                                                                                                       |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1. Load             | Raw CSV → `raw` (all text) → `staging` (typed, validated: 100 clean, 0 rejected) → `mart` star schema (`fact_ticket`, `dim_customer`, `dim_date`)                                                                                   |
| 2. Rules as data    | Taxonomy (89 contact reasons in 14 product areas), priority matrix, severity levels and the incident rule live in CSV seeds (`seeds/`), loaded into `ref`. Ops can change a rule by editing a CSV, with no code change.                        |
| 3. Classify         | Claude (Sonnet 5.5, structured JSON output) reads each ticket plus the same customer's previous 7 days and returns category, ticket type, impact, urgency, deadline, amount and a one-line reason. Run once; results stored in `mart.ticket_ai`. |
| 4. Prioritise       | Priority = impact × urgency matrix lookup (P1–P4). Categories where Loop's own terms set a time limit (e.g. cancelling a payment, card disputes) force urgency to High.                                                                          |
| 5. Detect incidents | Same category, incident/security tickets, consecutive tickets ≤ 24 h apart, 2+ customers. Severity SEV4 (early warning at 2 customers) up to SEV1 (money movement and ≥ 50% of active customers).                                                |
| 6. Show             | Streamlit app with four views: incidents, escalation queue, all tickets, and how it works. Every priority shows the steps that produced it.                                                                                                        |

**Ticket types** follow ITIL, decided in two steps: first *is something broken?* (security, incident); only if not, *what does it take to resolve?* (complaint, service request, question).

## AI quality

Compared with 100 tickets I labelled by hand (the labels are never shown to the model):

- Category: **98/100**
- Ticket type: **99/100**
- Security tickets found: **4/4**

The two disagreements are shown in the app. TKT-2009 sits between two overlapping categories; TKT-2086 is a follow-up that my labelling rules treat as a complaint, a rule the prompt does not include.

## Reliability and safety

- **The app never calls the AI.** It only reads stored results, so an expired API key or an API outage cannot break it, and every visitor sees the same results.
- **Read-only database role.** The deployed app connects to Neon Postgres as `app_reader`, which can only `SELECT`.
- **Failures stay small.** If one query fails, that section shows a short note and the rest of the page keeps working. If the AI returns something invalid, the ticket is marked `needs_review` instead of stopping the run.
- No secrets in the repo: `.env` and `.streamlit/secrets.toml` are git-ignored.

## Limitations and next steps

- Severity thresholds are assumptions, not tuned to this sample. At real volumes, incident detection should compare against a baseline (anomaly detection) instead of a fixed gap.
- The model is not fully deterministic on overlapping categories (see TKT-2009); merging or clarifying those categories is the fix.
- Future: keyword-based security fallback, urgency keywords as a second check, and running classification as new tickets arrive.
- 100 tickets is a small sample; the accuracy figures should be re-checked on more data.

## Repository layout

```
app/        Streamlit app (app.py) and all database queries (db.py)
data/       Sample ticket CSV provided by Loop for this challenge
seeds/      Rules as data: taxonomy, priority matrix, severity levels, incident rule, human labels
sql/        01–10: schemas, cleaning, star schema, reference tables, AI results, incidents, evaluation, priority
src/        Python loaders and the AI classifier
output/     Saved output of each step, as evidence the pipeline ran
```

## Run it locally

Requires Python 3.12 and PostgreSQL 16.

1. `pip install -r requirements.txt`
2. Create `.env` in the project folder with `DATABASE_URL=postgresql://...` and, only if you want to re-run classification, `ANTHROPIC_API_KEY=...`
3. Run, in order:
   - `sql/01_setup.sql`, `sql/02_raw.sql`, then `python src/load_raw.py`
   - `sql/03_quality_checks.sql`, `sql/04_staging.sql`, `sql/05_mart.sql`
   - `sql/06_ref_tables.sql`, then `python src/load_ref.py`
   - `sql/08_ticket_ai.sql`, then `python src/check_api.py` (a tiny test call) and `python src/ai_classify.py`
   - `sql/07_incident.sql`, `sql/09_ai_eval.sql`, `sql/10_priority.sql`
4. `streamlit run app/app.py`

Classifying all 100 tickets costs under US$2.

## How I built it

I designed the taxonomy, the ticket-type rules, the priority and severity logic, and hand-labelled the 100 tickets used for evaluation. I used Claude to help write and debug the code, and reviewed and tested each step against the data.
