"""
app.py - Loop Ops Command Center

Read-only view of the ticket pipeline: incidents, the escalation queue,
every ticket, and how the results are produced. It never calls the AI;
all AI results were generated once by src/ai_classify.py and stored in
the database.

Run locally:  streamlit run app/app.py --server.address localhost
"""

import math
from datetime import timedelta

import pandas as pd
import streamlit as st

import db

st.set_page_config(page_title="Loop Ops Command Center", page_icon="🛰️", layout="wide")

SEVERITY_COLOR = {"SEV1": "red", "SEV2": "orange", "SEV3": "blue", "SEV4": "gray"}
PRIORITY_COLOR = {"P1": "red", "P2": "orange", "P3": "blue", "P4": "gray"}


def load(fn, *args, what="this section"):
    """Run a query function; on failure show a short note instead of crashing."""
    try:
        return fn(*args)
    except Exception as e:  # keep the rest of the page working
        st.info(f"Could not load {what} ({e.__class__.__name__}).")
        return None


def fmt_time(ts):
    return "—" if pd.isna(ts) else pd.Timestamp(ts).strftime("%b %d, %H:%M")


def has_text(v):
    return isinstance(v, str) and v.strip() != ""


def fmt_amount(amount, currency):
    if pd.isna(amount):
        return ""
    return f"{amount:,.0f} {currency or ''}".strip()


# ---- Ticket detail (used by the queue and the ticket explorer) -------------
def ticket_detail(t):
    st.markdown(f"#### {t.ticket_id} · {t.customer_name}")
    c1, c2 = st.columns(2, gap="large")

    with c1:
        st.markdown("**What the customer wrote**")
        st.markdown(f"Subject: *{t.ticket_subject}*")
        if t.subject_misleading:
            st.warning("The subject hides the real issue. Triage used the body, not the subject.")
        st.markdown(f"> {t.ticket_body}")
        st.caption(f"Created {fmt_time(t.created_at)} · status {t.status} · "
                   f"product recorded by support: {t.recorded_product}")

        hist = load(db.customer_history, t.ticket_id, what="customer history")
        if hist is not None and not hist.empty:
            st.markdown("**Same customer, previous 7 days**")
            hist = hist.assign(created_at=hist.created_at.map(fmt_time))
            st.dataframe(hist, hide_index=True, width="stretch",
                         column_config={"created_at": "Created", "ticket_id": "Ticket",
                                        "ticket_subject": "Subject", "status": "Status"})

    with c2:
        st.markdown("**AI triage**")
        b = st.columns([1, 6])
        with b[0]:
            st.badge(t.priority, color=PRIORITY_COLOR.get(t.priority, "gray"))
        b[1].markdown(f"**{t.ticket_type}** · {t.product_area} · {t.issue_category}")
        st.markdown(t.summary)
        extra = []
        if has_text(t.deadline):
            extra.append(f"Deadline: **{t.deadline}**")
        amount = fmt_amount(t.amount, t.currency)
        if amount:
            extra.append(f"Amount: **{amount}**")
        if extra:
            st.markdown(" · ".join(extra))

        st.markdown("**How this priority was decided**")
        default = load(db.default_impact, t.category_code, what="category default")
        loop_rule = ("Yes: Loop's terms set a time limit, so urgency is High"
                     if t.has_loop_deadline else "No")
        incident = (f"{t.incident_id} ({t.incident_severity})"
                    if isinstance(t.incident_id, str) else "Not part of an incident")
        steps = pd.DataFrame([
            ("1. Category", f"{t.category_code} · {t.issue_category}",
             f"Default impact for this category: {default}"),
            ("2. Impact (AI)", t.impact, t.reason),
            ("3. Urgency (AI)", t.ai_urgency,
             f"Customer deadline: {t.deadline}" if has_text(t.deadline) else "No deadline stated"),
            ("4. Loop deadline rule", loop_rule, ""),
            ("5. Priority matrix", f"{t.impact} × {t.urgency} → {t.priority}",
             "Lookup in ref.priority_matrix"),
            ("6. Incident", incident, ""),
        ], columns=["Step", "Result", "Why"])
        st.dataframe(steps, hide_index=True, width="stretch",
                     column_config={"Why": st.column_config.TextColumn(width="large")})


def selected_row(event, df):
    rows = event.selection.rows if event and event.selection else []
    return df.iloc[rows[0]] if rows else None


# ---- Header ---------------------------------------------------------------
st.title("Loop Ops Command Center")
s = load(db.summary, what="the summary")
if s is not None:
    as_of = (pd.Timestamp(s.last_ticket_at).normalize() + timedelta(days=1)).strftime("%b %d, %Y")
    st.caption(f"Data as of {as_of} · {int(s.tickets)} support tickets · "
               f"AI triage by Claude, {int(s.ai_match_pct)}% match with human labels · read-only")
    m = st.columns(4)
    m[0].metric("Open incidents", int(s.open_incidents))
    m[1].metric("Open tickets", int(s.open_tickets))
    m[2].metric("Open P1 tickets", int(s.open_p1))
    m[3].metric("AI category match", f"{int(s.ai_match_pct)}%")

tab_inc, tab_queue, tab_all, tab_how = st.tabs(
    ["Incidents", "Escalation queue", "All tickets", "How it works"])

# ---- Incidents ------------------------------------------------------------
with tab_inc:
    st.markdown("Several customers reporting the same problem is a platform issue, "
                "not separate tickets. Each incident below groups those tickets and "
                "shows when the tool would have raised the alarm.")
    inc = load(db.incidents, what="incidents")
    levels = load(db.severity_levels, what="severity levels")
    rule = load(db.incident_rule, what="the incident rule")
    gap = None
    if rule is not None and not rule.empty:
        gap = float(rule.set_index("parameter").loc["max_gap_hours", "value"])

    if inc is not None and inc.empty:
        st.success("No incidents detected.")
    for i in (inc.itertuples() if inc is not None else []):
        with st.container(border=True):
            st.badge(i.severity, color=SEVERITY_COLOR.get(i.severity, "gray"))
            st.subheader(i.issue_category)
            st.caption(f"{i.product_area} · {i.incident_id} · {i.status}")

            k = st.columns(4)
            k[0].metric("Customers affected", f"{i.customer_count} of {i.active_customers}",
                        help=f"{i.customer_share:.0%} of active customers")
            k[1].metric("Tickets", i.ticket_count)
            k[2].metric("Still open", i.open_ticket_count)
            if pd.notna(i.sev4_at) and pd.notna(i.sev2_at):
                lead = (i.sev2_at - i.sev4_at).total_seconds() / 3600
                k[3].metric("Early warning", f"{math.floor(lead * 10 + 0.5) / 10:.1f} h",
                            help="Time between the SEV4 warning (2nd customer) "
                                 "and the SEV2 threshold (3rd customer)")

            left, right = st.columns([1, 1], gap="large")
            with left:
                st.markdown("**Why this is an incident**")
                lines = [f"- **Rule:** same category, consecutive tickets no more than "
                         f"{gap:g} h apart, 2 or more customers" if gap else "",
                         f"- **{fmt_time(i.started_at)}** first report"]
                if pd.notna(i.sev4_at):
                    lines.append(f"- **{fmt_time(i.sev4_at)}** 2nd customer → SEV4 early warning")
                if pd.notna(i.sev3_at):
                    lines.append(f"- **{fmt_time(i.sev3_at)}** 3rd customer → SEV3")
                if pd.notna(i.sev2_at):
                    lines.append(f"- **{fmt_time(i.sev2_at)}** 3rd customer, money movement → SEV2")
                if pd.notna(i.sev1_at):
                    lines.append(f"- **{fmt_time(i.sev1_at)}** threshold reached → SEV1")
                if levels is not None and i.severity != "SEV1":
                    sev1 = levels.set_index("severity").loc["SEV1"]
                    needed = max(int(sev1.min_customers),
                                 math.ceil(float(sev1.min_customer_share) * i.active_customers))
                    lines.append(f"- SEV1 would need {needed} customers "
                                 f"({float(sev1.min_customer_share):.0%} of active); "
                                 f"reached {i.customer_count}")
                lines.append(f"- **{fmt_time(i.ended_at)}** last report")
                st.markdown("\n".join(l for l in lines if l))
            with right:
                st.markdown("**Tickets per day in this category**")
                daily = load(db.daily_counts, i.category_code, what="the daily chart")
                if daily is not None and not daily.empty:
                    daily = daily.assign(day=pd.to_datetime(daily.day).dt.strftime("%b %d"))
                    st.bar_chart(daily, x="day", y="tickets", height=220,
                                 x_label="", y_label="Tickets")

            with st.expander(f"Tickets in this incident ({i.ticket_count})"):
                it = load(db.incident_tickets, i.incident_id, what="incident tickets")
                if it is not None:
                    it = it.assign(created_at=it.created_at.map(fmt_time))
                    st.dataframe(it, hide_index=True, width="stretch",
                                 column_config={
                                     "created_at": "Created", "ticket_id": "Ticket",
                                     "customer_name": "Customer", "status": "Status",
                                     "priority": "Priority", "issue": "Issue",
                                     "waiting_hours": st.column_config.NumberColumn(
                                         "Hours open / to resolve", format="%.0f")})

# ---- Escalation queue -----------------------------------------------------
all_tickets = load(db.tickets, what="tickets")

with tab_queue:
    st.markdown("Open tickets in the order to work them: priority first, security "
                "tickets first within the same priority, then the longest wait. "
                "Select a row to see the details.")
    if all_tickets is not None:
        q = all_tickets[~all_tickets.is_resolved].sort_values("queue_rank").reset_index(drop=True)
        flags = q.apply(lambda r: ", ".join(f for f, on in [
            ("Security", r.ticket_type == "security"),
            ("Subject misleading", bool(r.subject_misleading)),
            ("Loop deadline", bool(r.has_loop_deadline))] if on), axis=1)
        view = pd.DataFrame({
            "Rank": q.queue_rank.astype(int), "Priority": q.priority, "Flags": flags,
            "Waiting (h)": q.waiting_hours, "Customer": q.customer_name,
            "Issue": q.issue,
            "Incident": [f"{s} · {c}" if isinstance(s, str) else ""
                         for s, c in zip(q.incident_severity, q.issue_category)],
            "Deadline": q.deadline.fillna(""),
            "Amount": [fmt_amount(a, c) for a, c in zip(q.amount, q.currency)],
        })
        event = st.dataframe(view, hide_index=True, width="stretch",
                             height=35 * (len(view) + 1) + 3,
                             on_select="rerun", selection_mode="single-row", key="queue",
                             column_config={
                                 "Rank": st.column_config.NumberColumn(width="small"),
                                 "Priority": st.column_config.TextColumn(width="small"),
                                 "Flags": st.column_config.TextColumn(width="medium"),
                                 "Waiting (h)": st.column_config.NumberColumn(format="%.0f", width="small"),
                                 "Issue": st.column_config.TextColumn(width="medium")})
        row = selected_row(event, q)
        st.divider()
        ticket_detail(row if row is not None else q.iloc[0])

# ---- All tickets ----------------------------------------------------------
with tab_all:
    if all_tickets is not None:
        f = st.columns(5)
        area = f[0].multiselect("Product area", sorted(all_tickets.product_area.unique()))
        ttype = f[1].multiselect("Type", sorted(all_tickets.ticket_type.unique()))
        prio = f[2].multiselect("Priority", sorted(all_tickets.priority.unique()))
        status = f[3].multiselect("Status", sorted(all_tickets.status.unique()))
        search = f[4].text_input("Search subject or body")
        t = all_tickets
        if area:
            t = t[t.product_area.isin(area)]
        if ttype:
            t = t[t.ticket_type.isin(ttype)]
        if prio:
            t = t[t.priority.isin(prio)]
        if status:
            t = t[t.status.isin(status)]
        if search:
            hit = (t.ticket_subject.str.contains(search, case=False, na=False)
                   | t.ticket_body.str.contains(search, case=False, na=False))
            t = t[hit]
        t = t.reset_index(drop=True)
        st.caption(f"{len(t)} of {len(all_tickets)} tickets")
        view = pd.DataFrame({
            "Created": t.created_at.map(fmt_time), "Ticket": t.ticket_id,
            "Customer": t.customer_name, "Subject": t.ticket_subject,
            "Area": t.product_area, "Category": t.issue_category,
            "Type": t.ticket_type, "Priority": t.priority, "Status": t.status,
        })
        event = st.dataframe(view, hide_index=True, width="stretch",
                             on_select="rerun", selection_mode="single-row", key="all")
        row = selected_row(event, t)
        if row is not None:
            st.divider()
            ticket_detail(row)
        else:
            st.caption("Select a row to see the details.")

# ---- How it works ---------------------------------------------------------
with tab_how:
    st.markdown("#### Pipeline")
    counts = load(db.pipeline_counts, what="pipeline counts")
    n = dict(zip(counts.step, counts.rows)) if counts is not None else {}

    def c(step):
        v = n.get(step)
        return "?" if v is None else str(v)

    st.graphviz_chart(f"""
    digraph {{
      rankdir=LR; node [shape=box, style="rounded,filled", fillcolor="#F1F5F9",
                        color="#94A3B8", fontname="Helvetica", fontsize=11];
      csv   [label="Ticket CSV"];
      raw   [label="raw\\n{c('Raw tickets')} rows, all text"];
      stg   [label="staging\\n{c('Staging tickets')} clean, {c('Rejected rows')} rejected"];
      mart  [label="mart star schema\\n{c('Fact tickets')} tickets"];
      ref   [label="ref rules (CSV seeds)\\ntaxonomy, matrix, severity"];
      ai    [label="Claude, run once\\n{c('AI classified')} classified, {c('AI needs review')} to review"];
      inc   [label="Incidents\\n{c('Incidents')} detected"];
      pri   [label="Priority and\\nescalation queue"];
      app   [label="This app\\n(read-only)", fillcolor="#CCFBF1", color="#0F766E"];
      csv -> raw -> stg -> mart -> ai -> inc -> app;
      ai -> pri -> app; ref -> ai; ref -> inc; ref -> pri;
    }}""")
    st.caption("The app only reads the database. AI results were generated once and "
               "stored, so the app keeps working even if the API key expires.")

    st.markdown("#### AI quality (compared with 100 human labels)")
    ev = load(db.ai_vs_label, what="the AI evaluation")
    if ev is not None and len(ev):
        sec = ev[ev.label_type == "security"]
        a = st.columns(3)
        a[0].metric("Category match", f"{ev.category_match.sum()}/{len(ev)}")
        a[1].metric("Ticket type match", f"{ev.type_match.sum()}/{len(ev)}")
        a[2].metric("Security tickets found", f"{(sec.ai_type == 'security').sum()}/{len(sec)}")
        miss = ev[~(ev.category_match.fillna(False) & ev.type_match.fillna(False))]
        if not miss.empty:
            st.markdown("**Disagreements**")
            st.dataframe(miss[["ticket_id", "label_category", "ai_category",
                               "label_type", "ai_type", "ai_reason"]],
                         hide_index=True, width="stretch")

    st.markdown("#### Rules (stored as data, editable without code)")
    r1, r2 = st.columns(2, gap="large")
    with r1:
        pm = load(db.priority_matrix, what="the priority matrix")
        if pm is not None:
            st.markdown("**Priority matrix**: impact × urgency")
            order = ["High", "Medium", "Low"]
            grid = pm.pivot(index="impact", columns="urgency", values="priority")
            st.dataframe(grid.reindex(index=order, columns=order), width="stretch")
    with r2:
        if levels is not None:
            st.markdown("**Incident severity**")
            st.dataframe(levels, hide_index=True, width="stretch")
        if gap is not None:
            st.caption(f"Tickets in the same category join an incident when they arrive "
                       f"no more than {gap:g} hours apart.")

    tax = load(db.taxonomy, what="the taxonomy")
    if tax is not None:
        other = int(tax.loc[tax.category_code == "OTHER", "tickets_in_sample"].sum())
        total = int(tax.tickets_in_sample.sum())
        used = int((tax.tickets_in_sample > 0).sum())
        with st.expander(f"Issue taxonomy: {len(tax)} categories, {used} used in this sample, "
                         f"{other}/{total} tickets in OTHER"):
            st.dataframe(tax, hide_index=True, width="stretch")