"""
ai_classify.py

Classify each support ticket with Claude and store the result in
mart.ticket_ai. The Streamlit app only reads that table; it never calls
the AI, so the app keeps working even if the API key expires.

What it does
1. Reads tickets (mart.fact_ticket) and the taxonomy (ref.issue_category).
   It never reads ref.ticket_label: the answer key must stay hidden.
2. For each ticket, sends the instructions, the taxonomy, the ticket and
   the same customer's tickets from the previous 7 days.
3. Checks the answer. If it is invalid, retries once with the reason.
   If it is still invalid, stores the ticket as needs_review (category OTHER).
4. Writes each ticket as soon as it is done, so an interrupted run loses
   nothing. Tickets already classified with the same model and prompt
   version are skipped on the next run.
5. Stops cleanly on problems that would affect every ticket (bad key,
   no credit, no connection) and keeps the results written so far.

Run
  python src/ai_classify.py                      # classify pending tickets
  python src/ai_classify.py --limit 3            # try 3 tickets first
  python src/ai_classify.py --tickets TKT-2079 TKT-2085
  python src/ai_classify.py --force              # redo every ticket
"""

import argparse
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import anthropic
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

PROJECT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_FILE = PROJECT_DIR / "output" / "ai_classify_output.txt"

# ---- Settings -------------------------------------------------------------
MODEL = "claude-sonnet-5-5"
EFFORT = "low"            # classification is a short task; keeps cost down
PROMPT_VERSION = "v1"     # change when the instructions change
HISTORY_DAYS = 7          # earlier tickets from the same customer shown as context
MAX_TOKENS = 4000

# USD per million tokens, used only to estimate cost in the summary
PRICES = {
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50},
    "claude-opus-5-5": {"input": 4.00, "output": 20.00},
}

TICKET_TYPES = ["question", "service_request", "incident", "complaint", "security"]
LEVELS = ["High", "Medium", "Low"]

INSTRUCTIONS = """\
You are a support triage assistant for Loop, a Canadian cross-border
business banking platform (multi-currency accounts, FX, corporate cards,
payments, expense management, accounting integrations and Capital).

Classify ONE customer support ticket using the taxonomy below.
Answer only with JSON that matches the required schema.

HOW TO READ THE TICKET
- Judge by the body, not the subject. Subjects such as "Quick question"
  or "Following up" can hide the real issue.
- Earlier tickets from the same customer (last 7 days) are context only.
  Classify the current ticket.

CATEGORY
- Choose exactly one category_code from the taxonomy. Use OTHER only if
  nothing fits.
- An unrecognised user or login, an unrecognised transaction, a former
  employee who still has access, or an account restricted by Loop always
  belongs to a Security & Compliance category.

TICKET TYPE - decide in two steps

Step 1: is something wrong? (judge the situation, not how it will be resolved)
1. security: possible unauthorised access, fraud or a compliance review.
2. incident: something did not work as expected (declined, missing,
   returned, wrong status, stuck). Use incident even if the customer
   also complains or asks Loop to do something.

Step 2: only if nothing is wrong, decide by what is needed to resolve it
3. complaint: the customer is dissatisfied with a price, rule or outcome
   and asks Loop to change or review it.
4. service_request: Loop staff must take an action the customer cannot
   do themselves.
5. question: a reply with information or steps would resolve it.

IMPACT - how much harm if the ticket is not resolved
Start from the category's default impact. Change it only if the ticket
gives a clear reason, and say why.
- High: money is blocked, lost or moving incorrectly; a security risk;
  or several people are affected.
- Medium: something partly does not work but there is a workaround; or
  a dissatisfied customer may leave.
- Low: a how-to question or routine request; no money affected.

URGENCY - how soon harm happens
- High: an explicit near-term deadline (payroll, a payment due today or
  tomorrow, a service about to be cut off), or a security risk.
- Medium: harm is ongoing but no deadline is stated.
- Low: no time pressure.
Repeated follow-ups on an unresolved money issue raise urgency.

OTHER FIELDS
- issue: the specific problem in 12 words or fewer.
- summary: one sentence for the operations team.
- deadline: the deadline the customer states, in their words, or null.
- amount and currency: the largest amount mentioned (number only) and its
  3-letter currency code, or null.
- subject_misleading: true if the subject hides what the body is about.
- reason: one sentence explaining the category, impact and urgency.
"""


class StopRun(Exception):
    """A problem that would affect every ticket, so the run stops."""


# ---- Database --------------------------------------------------------------
def get_engine():
    load_dotenv(PROJECT_DIR / ".env")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set in .env")
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set in .env")
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def load_inputs(engine):
    """Tickets with customer names, and the taxonomy. No labels."""
    with engine.connect() as conn:
        tickets = pd.read_sql(
            "SELECT f.*, c.customer_name "
            "FROM mart.fact_ticket f JOIN mart.dim_customer c USING (customer_key) "
            "ORDER BY f.created_at, f.ticket_id",
            conn,
        )
        categories = pd.read_sql(
            "SELECT category_code, product_area, issue_category, description, "
            "default_ticket_type, default_impact "
            "FROM ref.issue_category ORDER BY category_code",
            conn,
        )
    # Accept either column naming used in the mart
    tickets = tickets.rename(columns={"subject": "ticket_subject", "body": "ticket_body"})
    return tickets, categories


def already_done(engine):
    """Tickets classified with the current model and prompt version."""
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT ticket_id FROM mart.ticket_ai "
                 "WHERE status = 'classified' AND model = :m AND prompt_version = :v"),
            {"m": MODEL, "v": PROMPT_VERSION},
        )
        return {r[0] for r in rows}


UPSERT = text("""
INSERT INTO mart.ticket_ai (
    ticket_id, category_code, issue, ticket_type, impact, urgency, deadline,
    amount, currency, summary, subject_misleading, reason, status, error,
    model, prompt_version, input_tokens, output_tokens, classified_at)
VALUES (
    :ticket_id, :category_code, :issue, :ticket_type, :impact, :urgency, :deadline,
    :amount, :currency, :summary, :subject_misleading, :reason, :status, :error,
    :model, :prompt_version, :input_tokens, :output_tokens, NOW())
ON CONFLICT (ticket_id) DO UPDATE SET
    category_code = EXCLUDED.category_code, issue = EXCLUDED.issue,
    ticket_type = EXCLUDED.ticket_type, impact = EXCLUDED.impact,
    urgency = EXCLUDED.urgency, deadline = EXCLUDED.deadline,
    amount = EXCLUDED.amount, currency = EXCLUDED.currency,
    summary = EXCLUDED.summary, subject_misleading = EXCLUDED.subject_misleading,
    reason = EXCLUDED.reason, status = EXCLUDED.status, error = EXCLUDED.error,
    model = EXCLUDED.model, prompt_version = EXCLUDED.prompt_version,
    input_tokens = EXCLUDED.input_tokens, output_tokens = EXCLUDED.output_tokens,
    classified_at = NOW()
""")


def save(engine, row):
    with engine.begin() as conn:
        conn.execute(UPSERT, row)


# ---- Prompt ---------------------------------------------------------------
def build_system_prompt(categories):
    lines = ["TAXONOMY",
             "(code | product area | name | default type | default impact | description)"]
    for c in categories.itertuples():
        lines.append(f"{c.category_code} | {c.product_area} | {c.issue_category} | "
                     f"{c.default_ticket_type or '-'} | {c.default_impact or '-'} | {c.description}")
    # The taxonomy is the same for every ticket, so it is cached
    return [{"type": "text", "text": INSTRUCTIONS + "\n" + "\n".join(lines),
             "cache_control": {"type": "ephemeral"}}]


def build_schema(codes):
    nullable_string = {"type": ["string", "null"]}
    return {
        "type": "object",
        "properties": {
            "category_code": {"type": "string", "enum": codes},
            "issue": {"type": "string"},
            "ticket_type": {"type": "string", "enum": TICKET_TYPES},
            "impact": {"type": "string", "enum": LEVELS},
            "urgency": {"type": "string", "enum": LEVELS},
            "deadline": nullable_string,
            "amount": {"type": ["number", "null"]},
            "currency": nullable_string,
            "summary": {"type": "string"},
            "subject_misleading": {"type": "boolean"},
            "reason": {"type": "string"},
        },
        "required": ["category_code", "issue", "ticket_type", "impact", "urgency",
                     "deadline", "amount", "currency", "summary",
                     "subject_misleading", "reason"],
        "additionalProperties": False,
    }


def build_user_message(ticket, tickets):
    start = ticket.created_at - timedelta(days=HISTORY_DAYS)
    history = tickets[(tickets.customer_key == ticket.customer_key)
                      & (tickets.created_at >= start)
                      & (tickets.created_at < ticket.created_at)]
    if history.empty:
        context = "None"
    else:
        context = "\n".join(f"- {h.created_at:%Y-%m-%d %H:%M} | {h.ticket_subject} | {h.ticket_body}"
                            for h in history.itertuples())
    return (f"CURRENT TICKET\n"
            f"Ticket ID: {ticket.ticket_id}\n"
            f"Created: {ticket.created_at:%Y-%m-%d %H:%M}\n"
            f"Customer: {ticket.customer_name}\n"
            f"Product (as recorded by support): {ticket.product}\n"
            f"Subject: {ticket.ticket_subject}\n"
            f"Body: {ticket.ticket_body}\n\n"
            f"EARLIER TICKETS FROM THIS CUSTOMER (last {HISTORY_DAYS} days)\n{context}")


# ---- Checking the answer --------------------------------------------------
def validate(raw, codes):
    """Return (clean_result, None) or (None, reason it is invalid)."""
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None, "answer is not valid JSON"

    def pick(value, allowed):
        # Enum values can come back with different capitalisation
        for a in allowed:
            if isinstance(value, str) and value.strip().lower() == a.lower():
                return a
        return None

    code = pick(data.get("category_code"), codes)
    if code is None:
        return None, f"unknown category_code {data.get('category_code')!r}"
    result = {
        "category_code": code,
        "ticket_type": pick(data.get("ticket_type"), TICKET_TYPES),
        "impact": pick(data.get("impact"), LEVELS),
        "urgency": pick(data.get("urgency"), LEVELS),
    }
    for field in ("ticket_type", "impact", "urgency"):
        if result[field] is None:
            return None, f"invalid {field} {data.get(field)!r}"
    for field in ("issue", "summary", "reason"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            return None, f"missing {field}"
        result[field] = data[field].strip()

    amount = data.get("amount")
    result["amount"] = float(amount) if isinstance(amount, (int, float)) else None
    currency = data.get("currency")
    result["currency"] = (currency.strip().upper()
                          if isinstance(currency, str) and len(currency.strip()) == 3 else None)
    if result["amount"] is None:
        result["currency"] = None  # a currency only makes sense with an amount
    deadline = data.get("deadline")
    result["deadline"] = deadline.strip() if isinstance(deadline, str) and deadline.strip() else None
    result["subject_misleading"] = bool(data.get("subject_misleading"))
    return result, None


# ---- Calling the AI ------------------------------------------------------
def call_model(client, system, schema, user_message):
    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": user_message}],
            output_config={"effort": EFFORT,
                           "format": {"type": "json_schema", "schema": schema}},
        )
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
        raise StopRun(f"API key problem: {e.__class__.__name__}. Check ANTHROPIC_API_KEY in .env.")
    except anthropic.BadRequestError as e:
        if "credit" in str(e).lower():
            raise StopRun("Credit balance is too low. Add funds in the Claude Console.")
        raise StopRun(f"Request rejected by the API: {e}")
    except (anthropic.APIConnectionError, anthropic.RateLimitError,
            anthropic.InternalServerError) as e:
        raise StopRun(f"API not reachable after retries ({e.__class__.__name__}). Try again later.")

    usage = response.usage
    tokens = {
        "input": (usage.input_tokens or 0)
                 + (usage.cache_creation_input_tokens or 0)
                 + (usage.cache_read_input_tokens or 0),
        "output": usage.output_tokens or 0,
    }
    if response.stop_reason in ("refusal", "max_tokens"):
        return None, f"stop_reason {response.stop_reason}", tokens
    raw = next((b.text for b in response.content if b.type == "text"), None)
    return raw, None, tokens


def classify_one(client, system, schema, codes, ticket, tickets):
    """Classify one ticket; retry once if the answer is invalid."""
    message = build_user_message(ticket, tickets)
    tokens = {"input": 0, "output": 0}
    error = None
    for attempt in range(2):
        prompt = message if attempt == 0 else (
            message + f"\n\nYour previous answer was invalid ({error}). Answer again.")
        raw, error, used = call_model(client, system, schema, prompt)
        tokens["input"] += used["input"]
        tokens["output"] += used["output"]
        if error is None:
            result, error = validate(raw, codes)
            if error is None:
                return {**result, "status": "classified", "error": None}, tokens
    empty = {k: None for k in ("issue", "ticket_type", "impact", "urgency", "deadline",
                               "amount", "currency", "summary", "subject_misleading", "reason")}
    return {**empty, "category_code": "OTHER", "status": "needs_review", "error": error}, tokens


# ---- Main ------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Classify tickets with Claude.")
    parser.add_argument("--limit", type=int, help="classify at most N pending tickets")
    parser.add_argument("--tickets", nargs="+", help="classify only these ticket IDs")
    parser.add_argument("--force", action="store_true", help="redo tickets already classified")
    args = parser.parse_args()

    engine = get_engine()
    tickets, categories = load_inputs(engine)
    codes = categories["category_code"].tolist()
    system = build_system_prompt(categories)
    schema = build_schema(codes)
    client = anthropic.Anthropic(max_retries=3)  # retries network and rate-limit errors

    todo = tickets
    if args.tickets:
        todo = todo[todo.ticket_id.isin(args.tickets)]
    if not args.force:
        todo = todo[~todo.ticket_id.isin(already_done(engine))]
    if args.limit:
        todo = todo.head(args.limit)

    print(f"Model {MODEL}, prompt {PROMPT_VERSION}: {len(todo)} ticket(s) to classify")
    done, review, total = [], [], {"input": 0, "output": 0}
    stopped = None
    for i, ticket in enumerate(todo.itertuples(), start=1):
        try:
            result, tokens = classify_one(client, system, schema, codes, ticket, tickets)
        except StopRun as e:
            stopped = str(e)
            print(f"\nStopped: {stopped}\nResults written so far are kept; run again to continue.")
            break
        save(engine, {"ticket_id": ticket.ticket_id, **result, "model": MODEL,
                      "prompt_version": PROMPT_VERSION,
                      "input_tokens": tokens["input"], "output_tokens": tokens["output"]})
        total["input"] += tokens["input"]
        total["output"] += tokens["output"]
        if result["status"] == "classified":
            done.append(ticket.ticket_id)
            print(f"[{i}/{len(todo)}] {ticket.ticket_id} {result['category_code']} "
                  f"{result['ticket_type']} {result['impact']}/{result['urgency']}")
        else:
            review.append(ticket.ticket_id)
            print(f"[{i}/{len(todo)}] {ticket.ticket_id} NEEDS REVIEW: {result['error']}")

    price = PRICES.get(MODEL)
    cost = (total["input"] * price["input"] + total["output"] * price["output"]) / 1e6 if price else None
    lines = [
        "ai_classify.py - output",
        f"Run at: {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"Model: {MODEL} (effort {EFFORT}), prompt version: {PROMPT_VERSION}",
        "",
        f"Classified:     {len(done)}",
        f"Needs review:   {len(review)}" + (f"  ({', '.join(review)})" if review else ""),
        f"Tokens:         input {total['input']:,}, output {total['output']:,}",
        f"Estimated cost: ${cost:.2f} (upper bound; cached input is billed less)"
        if cost is not None else "Estimated cost: unknown model price",
    ]
    if stopped:
        lines.append(f"Stopped early:  {stopped}")
    report = "\n".join(lines)
    print("\n" + report)
    OUTPUT_FILE.parent.mkdir(exist_ok=True)
    OUTPUT_FILE.write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()