import re
from datetime import datetime
import pdfplumber

# Supports "Nov 28, 2026", "28 Nov 2026", "06 Jan '26" (Slice), "28/11/2026", "2026-11-28"
DATE_REGEX = re.compile(
    r"([A-Za-z]{3}\s+\d{1,2},?\s+'?\d{2,4}|\d{1,2}\s+[A-Za-z]{3},?\s+'?\d{2,4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})"
)

DATE_FORMATS = (
    "%b %d %Y",
    "%d %b %Y",
    "%d %b %y",
    "%b %d %y",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d/%m/%y",
    "%d-%m-%y",
    "%Y-%m-%d",
)

# Skip statement summary headers/footers that inflate totals
SUMMARY_NOISE = (
    "OPENING BALANCE",
    "CLOSING BALANCE",
    "TOTAL CREDITS",
    "TOTAL DEBITS",
    "TOTAL DEBIT",
    "TOTAL CREDIT",
    "STATEMENT PERIOD",
    "GENERATED ON",
    "INTEREST EARNED",
)


def detect_upi_app(sample_text):
    lowered = sample_text.lower()
    if "slice" in lowered:
        return "Slice"
    if "phonepe" in lowered:
        return "PhonePe"
    if "google pay" in lowered or "gpay" in lowered:
        return "Google Pay"
    if "navi" in lowered:
        return "Navi UPI"
    if "paytm" in lowered:
        return "Paytm"
    if "supermoney" in lowered or "super.money" in lowered:
        return "Super.money"
    if "bhim" in lowered:
        return "BHIM UPI"
    return "Generic UPI"


def parse_date(raw_date):
    cleaned = raw_date.replace(",", "").replace("'", "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def classify_transaction(text):
    """Returns 'CREDIT', 'DEBIT', or None (if non-transaction/summary row)."""
    upper = text.upper()

    # Ignore top/bottom summary bars (e.g., Slice's 'Opening balance Total credits Total debits')
    if sum(1 for word in SUMMARY_NOISE if word in upper) >= 2:
        return None
    if any(phrase in upper for phrase in ("TOTAL DEBITS", "TOTAL CREDITS", "STATEMENT SUMMARY")):
        return None

    # 1. Explicit Credit patterns (checked first so 'Paid via Debit Card' on a credit never misclassifies)
    credit_patterns = (
        r"\bUPI[\s\-]CREDIT\b",
        r"\bRECEIVED FROM\b",
        r"\bCREDITED TO\b",
        r"\bINTEREST CR\b",
        r"\bCASHBACK\b",
        r"\bREFUND\b",
        r"(?<!\w)\+\s*(?:₹|RS\.?|INR)",
        r"\bCREDIT\b",
        r"\bCR\b",
    )

    # 2. Explicit Debit patterns
    debit_patterns = (
        r"\bUPI[\s\-]DEBIT\b",
        r"\bPAID TO\b",
        r"\bSENT TO\b",
        r"\bMONEY SENT TO\b",
        r"\bPAYMENT TO\b",
        r"\bTRANSFER TO\b",
        r"\bDEBITED FROM\b",
        r"\bBILL PAYMENT\b",
        r"\bRECHARGE\b",
        r"(?<!\w)-\s*(?:₹|RS\.?|INR)",
        r"\bDEBIT\b",
        r"\bDR\b",
    )

    # Check strong directional labels first
    if re.search(r"\b(?:UPI[\s\-]CREDIT|RECEIVED FROM|INTEREST CR|CASHBACK|REFUND)\b", upper):
        return "CREDIT"
    if re.search(r"\b(?:UPI[\s\-]DEBIT|PAID TO|SENT TO|MONEY SENT TO|PAYMENT TO|TRANSFER TO)\b", upper):
        return "DEBIT"

    is_credit = any(re.search(pat, upper) for pat in credit_patterns)
    is_debit = any(re.search(pat, upper) for pat in debit_patterns)

    if is_credit and not is_debit:
        return "CREDIT"
    if is_debit and not is_credit:
        return "DEBIT"
    if is_credit and is_debit:
        # Whichever marker appears earlier in the transaction block governs direction
        first_cr = min((m.start() for pat in credit_patterns if (m := re.search(pat, upper))), default=9999)
        first_dr = min((m.start() for pat in debit_patterns if (m := re.search(pat, upper))), default=9999)
        return "CREDIT" if first_cr < first_dr else "DEBIT"

    return None


def extract_amount(text):
    """Extracts the primary transaction amount and ignores trailing running balances."""
    # Priority 1: First currency-prefixed value (e.g., -₹1,000 or ₹2,000; ignores 2nd balance column)
    curr_match = re.search(
        r"[+-]?\s*(?:₹|Rs\.?|INR)\s*([\d,]+(?:\.\d{1,2})?)(?!\s*:)",
        text,
        re.IGNORECASE,
    )
    if curr_match:
        return float(curr_match.group(1).replace(",", ""))

    # Priority 2: Amount right after DEBIT / CREDIT keyword
    dir_match = re.search(
        r"\b(?:DEBIT|CREDIT|DR|CR)\b\s*[:\-]?\s*([\d,]+(?:\.\d{1,2})?)(?!\s*:)",
        text,
        re.IGNORECASE,
    )
    if dir_match:
        val = float(dir_match.group(1).replace(",", ""))
        if val < 10_000_000:  # Ignore 12-digit UTRs
            return val

    # Priority 3: First decimal amount in tabular statements
    for num_str in re.findall(r"(?<!\d)([\d,]+\.\d{2})(?!\d)", text):
        val = float(num_str.replace(",", ""))
        if val < 10_000_000:
            return val

    return None


def extract_counterparty(lines, full_text):
    """Extracts clean person or merchant name across PhonePe, GPay, Slice, Paytm, and Navi."""
    # 1. Slice Interest rows: "Interest Cr. for 01-Jul-2026"
    if re.search(r"Interest\s+Cr\.", full_text, re.IGNORECASE):
        return "Bank / Slice Interest"

    # 2. Slice hyphenated format: "UPI-Debit-618244904227-Mr MAHESH SAH-YESB..."
    slice_utr_first = re.search(
        r"UPI-(?:Debit|Credit)-\d+-([^-]+?)-(?:[A-Z]{4}|[a-z0-9._-]+@|\d{8,})",
        full_text,
        re.IGNORECASE,
    )
    if slice_utr_first:
        return slice_utr_first.group(1).strip()

    # 3. Slice name-first format: "UPI Debit-PROSHANTA SONOWAL-4896021200..."
    slice_name_first = re.search(
        r"UPI\s+(?:Debit|Credit)-([^-]+?)-(?:\d{6,}|[a-z0-9._-]+@|Bank Account)",
        full_text,
        re.IGNORECASE,
    )
    if slice_name_first:
        return slice_name_first.group(1).strip()

    # 4. PhonePe / Google Pay / Paytm / Navi standard directional phrases
    for line in lines:
        match = re.search(
            r"(?:Paid to|Sent to|Money sent to|Payment to|Transfer to|Received from|Paid for)\s+(.+)",
            line,
            re.IGNORECASE,
        )
        if match:
            name = re.split(
                r"\s+(?:DEBIT|CREDIT|DR|CR|Transaction ID|Txn ID|UPI Transaction ID|UTR|UPI Ref|Paid by|Credited to|Debited from|₹|Rs\.?|INR)\b",
                match.group(1).strip(),
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0].strip(" -|:")
            if name:
                return name

    # 5. Bank / Navi slash-separated narration: "UPI/DR/4123456789/SWIGGY/HDFC"
    upi_slash = re.search(r"UPI/(?:DR|CR|P2M|P2A)/\d+/([^/\s][^/]+)", full_text, re.IGNORECASE)
    if upi_slash:
        return upi_slash.group(1).strip()

    # 6. Full-block fallback
    fallback = re.search(
        r"(?:Paid to|Sent to|Money sent to|Payment to|Transfer to|Received from|Paid for|Mobile Recharge|Bill Payment)\s+(.+?)(?=\s+(?:DEBIT|CREDIT|DR|CR|Transaction ID|Txn ID|UTR|UPI Ref|Paid by|₹|Rs\.?|INR)|$)",
        full_text,
        re.IGNORECASE,
    )
    if fallback and fallback.group(1).strip():
        return fallback.group(1).strip(" -|:")

    return "Other / Self Transfer"


def categorize_transaction(name, tx_type):
    """Assigns a smart spending/income category for interactive breakdown charts."""
    lower = name.lower()
    if tx_type == "CREDIT":
        if any(k in lower for k in ("interest", "cashback", "reward")):
            return "Interest & Cashback"
        if "refund" in lower:
            return "Refunds"
        return "Money Received (P2P / Transfers)"

    if any(k in lower for k in ("swiggy", "zomato", "cafe", "restaurant", "hotel", "bakery", "tea", "food", "pizza", "burger", "biryani", "sweet", "dairy")):
        return "Food & Dining"
    if any(k in lower for k in ("amazon", "flipkart", "myntra", "mart", "store", "supermarket", "grocery", "blinkit", "zepto", "instamart", "traders", "enterprise")):
        return "Shopping & Groceries"
    if any(k in lower for k in ("airtel", "jio", "vi ", "bsnl", "electricity", "bill", "recharge", "broadband", "gas", "water", "dth", "netflix", "spotify")):
        return "Bills & Recharges"
    if any(k in lower for k in ("uber", "ola", "rapido", "irctc", "railway", "metro", "petrol", "fuel", "hpcl", "bpcl", "iocl", "airlines", "makemytrip")):
        return "Travel & Fuel"
    if any(k in lower for k in ("self", "bank account", "other")):
        return "Self-Transfer / Other"
    return "People (P2P Transfers)"


def extract_utr(text):
    match = re.search(r"\b(\d{12,18})\b", text)
    return match.group(1) if match else ""


def _parse_line_blocks(all_lines, app_name):
    blocks = []
    current_block = []
    for line in all_lines:
        clean = line.strip()
        if DATE_REGEX.match(clean):
            if current_block:
                blocks.append(current_block)
            current_block = [clean]
        elif current_block:
            current_block.append(clean)
    if current_block:
        blocks.append(current_block)

    transactions = []
    seen_keys = set()

    for block in blocks:
        full_text = " ".join(block)
        tx_type = classify_transaction(full_text)
        if not tx_type:
            continue

        date_match = DATE_REGEX.match(block[0])
        if not date_match:
            continue
        raw_date = date_match.group(1)
        tx_date = parse_date(raw_date)

        amount = extract_amount(full_text)
        if amount is None or amount <= 0:
            continue

        person = extract_counterparty(block, full_text)
        utr = extract_utr(full_text)
        date_str = tx_date.strftime("%Y-%m-%d") if tx_date else raw_date

        # Deduplicate repeated headers/rows using UTR when available
        dedup_key = (date_str, tx_type, round(amount, 2), utr if utr else person.lower())
        if utr and dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        transactions.append({
            "date_obj": tx_date,
            "date": date_str,
            "type": tx_type,
            "person": person,
            "category": categorize_transaction(person, tx_type),
            "amount": round(amount, 2),
            "utr": utr,
            "app": app_name,
        })

    return transactions


def _parse_pdf_tables(pdf, app_name):
    transactions = []
    for page in pdf.pages:
        for table in (page.extract_tables() or []):
            for row in table:
                cells = [c.replace("\n", " ").strip() for c in row if c and c.strip()]
                if not cells:
                    continue
                row_text = " | ".join(cells)
                date_match = DATE_REGEX.search(row_text)
                tx_type = classify_transaction(row_text)
                if not date_match or not tx_type:
                    continue

                raw_date = date_match.group(1)
                tx_date = parse_date(raw_date)
                amount = extract_amount(row_text)
                if amount is None or amount <= 0:
                    continue

                person = extract_counterparty(cells, row_text)
                transactions.append({
                    "date_obj": tx_date,
                    "date": tx_date.strftime("%Y-%m-%d") if tx_date else raw_date,
                    "type": tx_type,
                    "person": person,
                    "category": categorize_transaction(person, tx_type),
                    "amount": round(amount, 2),
                    "utr": extract_utr(row_text),
                    "app": app_name,
                })
    return transactions


def parse_upi_statement(pdf_file, selected_app="Auto-Detect", password=None):
    all_lines = []
    page1_preview = ""

    with pdfplumber.open(pdf_file, password=password or None) as pdf:
        for idx, page in enumerate(pdf.pages):
            text = page.extract_text()
            if text:
                if idx == 0:
                    page1_preview = text
                all_lines.extend(text.splitlines())

        detected_app = (
            detect_upi_app(page1_preview)
            if selected_app == "Auto-Detect"
            else selected_app
        )

        transactions = _parse_line_blocks(all_lines, detected_app)
        if not transactions:
            transactions = _parse_pdf_tables(pdf, detected_app)

    return transactions, detected_app, page1_preview
