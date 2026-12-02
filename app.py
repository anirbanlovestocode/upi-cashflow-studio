from datetime import timedelta
import pandas as pd
import plotly.express as px
import streamlit as st
from parsers import parse_upi_statement

st.set_page_config(
    page_title="UPI Cashflow & Expense Studio",
    page_icon="📊",
    layout="wide",
)

SUPPORTED_APPS = [
    "Auto-Detect",
    "PhonePe",
    "Google Pay",
    "Slice",
    "Paytm",
    "Navi UPI",
    "Super.money",
    "BHIM / Generic UPI",
]

PERIOD_OPTIONS = {
    "Full Statement Period (Auto-Detected)": None,
    "Last 7 Days": 7,
    "Last 30 Days": 30,
    "Last 90 Days": 90,
    "Last 180 Days": 180,
}

# --- SIDEBAR CONTROLS ---
with st.sidebar:
    st.header("⚙️ Statement Controls")
    uploaded_file = st.file_uploader("Upload UPI Statement (PDF)", type="pdf")
    selected_app = st.selectbox("UPI Platform", SUPPORTED_APPS)
    selected_period = st.selectbox("Time Period Filter", list(PERIOD_OPTIONS.keys()))
    pdf_password = st.text_input(
        "PDF Password (if locked)",
        type="password",
        placeholder="Leave blank if unlocked",
    )
    exclude_self = st.checkbox("Exclude 'Other / Self Transfer'", value=False)
    show_debug = st.checkbox("🔍 Show Raw Page 1 Text (Audit)", value=False)
    st.divider()
    st.caption(
        "🔒 **100% Local & Private:** Your PDF is processed strictly in local RAM on this machine and never saved or uploaded."
    )

# --- HEADER ---
st.title("📊 Multi-UPI Cashflow & Expense Studio")
st.caption(
    "Instant breakdown of who you paid, who paid you, and your net savings across PhonePe, Google Pay, Slice, Paytm, Navi & more."
)

if uploaded_file is None:
    st.info("👈 Upload any UPI statement PDF in the left sidebar to see who you paid most and where your money came from.")
    st.stop()

# --- PARSE & FILTER ---
try:
    raw_txs, detected_app, page1_preview = parse_upi_statement(
        uploaded_file, selected_app=selected_app, password=pdf_password
    )
except Exception as exc:
    st.error(f"Could not read the PDF. Check the password if locked. Details: {exc}")
    st.stop()

if show_debug:
    with st.expander("🔍 Raw Page 1 Text Preview", expanded=True):
        st.code("\n".join(page1_preview.splitlines()[:40]), language="text")

if not raw_txs:
    st.warning("No transactions detected. Enable 'Show Raw Page 1 Text' in the sidebar to inspect the PDF format.")
    st.stop()

df = pd.DataFrame(raw_txs)

if exclude_self:
    df = df[df["person"] != "Other / Self Transfer"]

# Apply period filter based on latest transaction date inside the PDF
valid_dates = [d for d in df["date_obj"] if pd.notnull(d)]
if valid_dates:
    pdf_start, pdf_end = min(valid_dates), max(valid_dates)
    days_limit = PERIOD_OPTIONS[selected_period]
    if days_limit is not None:
        cutoff = pdf_end - timedelta(days=days_limit)
        df = df[df["date_obj"].apply(lambda d: pd.isnull(d) or d >= cutoff)]
        active_start, active_end = cutoff, pdf_end
    else:
        active_start, active_end = pdf_start, pdf_end
    span_days = max((active_end - active_start).days + 1, 1)
    period_label = f"{active_start.strftime('%d %b %Y')} → {active_end.strftime('%d %b %Y')} ({span_days} days)"
else:
    period_label = "Date range not detected"

if df.empty:
    st.warning("No transactions fall within the selected time period.")
    st.stop()

# --- CORE CALCULATIONS ---
debits_df = df[df["type"] == "DEBIT"].copy()
credits_df = df[df["type"] == "CREDIT"].copy()

total_debit = float(debits_df["amount"].sum())
total_credit = float(credits_df["amount"].sum())
net_cashflow = total_credit - total_debit  # Positive = Net Saved, Negative = Net Spent

st.success(f"**Platform:** {detected_app}  |  **Analyzed Period:** {period_label}")

# --- TOP KPI METRICS ---
k1, k2, k3, k4 = st.columns(4)
k1.metric(
    label="💰 Total Credited (Money In)",
    value=f"₹{total_credit:,.2f}",
    delta=f"{len(credits_df)} incoming txns",
    delta_color="normal",
)
k2.metric(
    label="💸 Total Debited (Money Out)",
    value=f"₹{total_debit:,.2f}",
    delta=f"{len(debits_df)} outgoing txns",
    delta_color="inverse",
)

if net_cashflow >= 0:
    k3.metric(
        label="🟢 Net Saved (In − Out)",
        value=f"+₹{net_cashflow:,.2f}",
        delta="Surplus in period",
        delta_color="normal",
    )
else:
    k3.metric(
        label="🔴 Net Spent (Out − In)",
        value=f"-₹{abs(net_cashflow):,.2f}",
        delta="Deficit in period",
        delta_color="inverse",
    )

k4.metric(
    label="🧾 Total Transactions",
    value=f"{len(df)}",
    delta=f"Avg Debit: ₹{(debits_df['amount'].mean() if not debits_df.empty else 0):,.0f}",
    delta_color="off",
)

st.divider()

# --- FRONT PAGE MAIN CHARTS: MOST MONEY GIVEN VS MOST MONEY RECEIVED ---
sent_summary = pd.DataFrame()
recv_summary = pd.DataFrame()

front_left, front_right = st.columns(2)

with front_left:
    st.subheader("💸 Most Money Given (To Whom)")
    if not debits_df.empty:
        sent_summary = (
            debits_df.groupby("person", as_index=False)
            .agg(
                Total_Sent=("amount", "sum"),
                Transactions=("amount", "count"),
                Avg_Amount=("amount", "mean"),
            )
            .sort_values("Total_Sent", ascending=False)
        )
        sent_summary["Share_%"] = (sent_summary["Total_Sent"] / total_debit * 100).round(1)
        sent_summary["Avg_Amount"] = sent_summary["Avg_Amount"].round(2)

        max_show_sent = min(len(sent_summary), 20)
        if max_show_sent > 1:
            top_n_sent = st.slider(
                "Show top recipients",
                min_value=1,
                max_value=max_show_sent,
                value=min(8, max_show_sent),
                key="front_sent_slider",
            )
        else:
            top_n_sent = 1

        chart_sent = sent_summary.head(top_n_sent).iloc[::-1]
        max_sent_val = float(chart_sent["Total_Sent"].max())

        fig_sent = px.bar(
            chart_sent,
            x="Total_Sent",
            y="person",
            orientation="h",
            text="Total_Sent",
            hover_data={"person": False, "Total_Sent": ":,.2f", "Transactions": True, "Share_%": True},
            color="Total_Sent",
            color_continuous_scale=["#fb7185", "#e11d48", "#881337"],
            template="plotly_white",
        )
        fig_sent.update_traces(
            texttemplate="₹%{text:,.0f}",
            textposition="outside",
            textfont=dict(color="#1e293b", size=11),
            marker_line_width=0,
        )
        fig_sent.update_layout(
            height=max(360, top_n_sent * 42),
            paper_bgcolor="#ffffff",
            plot_bgcolor="#ffffff",
            font=dict(color="#1e293b"),
            showlegend=False,
            coloraxis_showscale=False,
            xaxis=dict(
                title="Total Amount Sent (₹)",
                range=[0, max_sent_val * 1.24],
                gridcolor="#e2e8f0",
                zerolinecolor="#cbd5e1",
                tickfont=dict(color="#334155"),
                title_font=dict(color="#1e293b"),
            ),
            yaxis=dict(
                title="",
                tickfont=dict(color="#1e293b", size=12),
            ),
            margin=dict(l=14, r=24, t=14, b=14),
        )
        st.plotly_chart(fig_sent, use_container_width=True, theme=None)
    else:
        st.info("No outgoing payments found in this period.")

with front_right:
    st.subheader("💰 Most Money Received (From Whom)")
    if not credits_df.empty:
        recv_summary = (
            credits_df.groupby("person", as_index=False)
            .agg(
                Total_Received=("amount", "sum"),
                Transactions=("amount", "count"),
                Avg_Amount=("amount", "mean"),
            )
            .sort_values("Total_Received", ascending=False)
        )
        recv_summary["Share_%"] = (recv_summary["Total_Received"] / total_credit * 100).round(1)
        recv_summary["Avg_Amount"] = recv_summary["Avg_Amount"].round(2)

        max_show_recv = min(len(recv_summary), 20)
        if max_show_recv > 1:
            top_n_recv = st.slider(
                "Show top senders",
                min_value=1,
                max_value=max_show_recv,
                value=min(8, max_show_recv),
                key="front_recv_slider",
            )
        else:
            top_n_recv = 1

        chart_recv = recv_summary.head(top_n_recv).iloc[::-1]
        max_recv_val = float(chart_recv["Total_Received"].max())

        fig_recv = px.bar(
            chart_recv,
            x="Total_Received",
            y="person",
            orientation="h",
            text="Total_Received",
            hover_data={"person": False, "Total_Received": ":,.2f", "Transactions": True, "Share_%": True},
            color="Total_Received",
            color_continuous_scale=["#34d399", "#059669", "#064e3b"],
            template="plotly_white",
        )
        fig_recv.update_traces(
            texttemplate="₹%{text:,.0f}",
            textposition="outside",
            textfont=dict(color="#1e293b", size=11),
            marker_line_width=0,
        )
        fig_recv.update_layout(
            height=max(360, top_n_recv * 42),
            paper_bgcolor="#ffffff",
            plot_bgcolor="#ffffff",
            font=dict(color="#1e293b"),
            showlegend=False,
            coloraxis_showscale=False,
            xaxis=dict(
                title="Total Amount Received (₹)",
                range=[0, max_recv_val * 1.24],
                gridcolor="#e2e8f0",
                zerolinecolor="#cbd5e1",
                tickfont=dict(color="#334155"),
                title_font=dict(color="#1e293b"),
            ),
            yaxis=dict(
                title="",
                tickfont=dict(color="#1e293b", size=12),
            ),
            margin=dict(l=14, r=24, t=14, b=14),
        )
        st.plotly_chart(fig_recv, use_container_width=True, theme=None)
    else:
        st.info("No incoming credits found in this period.")

st.divider()

# --- SECONDARY TABS FOR COMPLETE LISTS & PATTERNS ---
tab_directory, tab_patterns, tab_ledger = st.tabs([
    "👥 Full People & Shops Directory",
    "🍩 Categories & Day-of-Week Habits",
    "📑 Full Searchable Ledger & Export",
])

# TAB 1: COMPLETE DIRECTORY OF EVERYONE SENT TO & RECEIVED FROM
with tab_directory:
    dir_left, dir_right = st.columns(2)
    with dir_left:
        st.markdown(f"**All People / Merchants Paid ({len(sent_summary)})**")
        if not sent_summary.empty:
            st.dataframe(sent_summary, use_container_width=True, hide_index=True)
        else:
            st.info("No outgoing payments.")

    with dir_right:
        st.markdown(f"**All People / Sources Received From ({len(recv_summary)})**")
        if not recv_summary.empty:
            st.dataframe(recv_summary, use_container_width=True, hide_index=True)
        else:
            st.info("No incoming payments.")

# TAB 2: CATEGORIES & DAY-OF-WEEK PATTERNS
with tab_patterns:
    cat_col1, cat_col2 = st.columns(2)

    with cat_col1:
        st.subheader("Where Your Money Goes (By Category)")
        if not debits_df.empty:
            cat_df = debits_df.groupby("category", as_index=False)["amount"].sum()
            fig_donut = px.pie(
                cat_df,
                names="category",
                values="amount",
                hole=0.48,
            )
            fig_donut.update_traces(
                textinfo="percent+label",
                hovertemplate="%{label}: ₹%{value:,.2f} (%{percent})",
            )
            fig_donut.update_layout(height=400, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig_donut, use_container_width=True)
        else:
            st.info("No debit data to categorize.")

    with cat_col2:
        st.subheader("Spending & Income by Day of Week")
        dow_df = df[df["date_obj"].notnull()].copy()
        if not dow_df.empty:
            day_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            dow_df["day_name"] = pd.to_datetime(dow_df["date_obj"]).dt.day_name()
            dow_grouped = dow_df.groupby(["day_name", "type"], as_index=False)["amount"].sum()
            fig_dow = px.bar(
                dow_grouped,
                x="day_name",
                y="amount",
                color="type",
                barmode="group",
                category_orders={"day_name": day_order},
                color_discrete_map={"CREDIT": "#16a34a", "DEBIT": "#dc2626"},
            )
            fig_dow.update_layout(
                height=400,
                xaxis_title="Day of Week",
                yaxis_title="Total Amount (₹)",
                margin=dict(l=10, r=10, t=20, b=10),
            )
            st.plotly_chart(fig_dow, use_container_width=True)

# TAB 3: FULL SEARCHABLE LEDGER & CSV EXPORT
with tab_ledger:
    f1, f2, f3 = st.columns([2, 1, 1])
    with f1:
        search_query = st.text_input("Search person, shop, or UTR", placeholder="e.g., Swiggy, Rahul, 6182...")
    with f2:
        type_filter = st.selectbox("Transaction Type", ["All", "DEBIT Only", "CREDIT Only"])
    with f3:
        min_amt = st.number_input("Minimum Amount (₹)", min_value=0.0, value=0.0, step=50.0)

    filtered_ledger = df.copy()
    if type_filter == "DEBIT Only":
        filtered_ledger = filtered_ledger[filtered_ledger["type"] == "DEBIT"]
    elif type_filter == "CREDIT Only":
        filtered_ledger = filtered_ledger[filtered_ledger["type"] == "CREDIT"]

    if min_amt > 0:
        filtered_ledger = filtered_ledger[filtered_ledger["amount"] >= min_amt]

    if search_query.strip():
        q = search_query.strip().lower()
        filtered_ledger = filtered_ledger[
            filtered_ledger["person"].str.lower().str.contains(q, na=False)
            | filtered_ledger["utr"].str.lower().str.contains(q, na=False)
        ]

    display_cols = ["date", "type", "person", "category", "amount", "utr", "app"]
    st.dataframe(filtered_ledger[display_cols], use_container_width=True, hide_index=True)

    csv_bytes = filtered_ledger[display_cols].to_csv(index=False).encode("utf-8")
    st.download_button(
        label="⬇️ Download Filtered Ledger (CSV)",
        data=csv_bytes,
        file_name=f"{detected_app.lower().replace(' ', '_')}_cashflow_report.csv",
        mime="text/csv",
    )
