"""ResolveAI local demo: durable simulated support cases and follow-ups."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DATA_DIR = ROOT / "data"
DB_PATH = Path(os.environ.get("RESOLVEAI_DB_PATH", DATA_DIR / "resolveai.sqlite3"))
PORT = int(os.environ.get("PORT", "8000"))
FOLLOWUP_SECONDS = max(1, int(os.environ.get("FOLLOWUP_INTERVAL_SECONDS", "2")))
DEMO_EVIDENCE_SECONDS = 24
MAX_BODY_BYTES = 64 * 1024
_scheduler_stop = threading.Event()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def stamp(value: datetime | None = None) -> str:
    return (value or now_utc()).isoformat(timespec="seconds").replace("+00:00", "Z")


@contextmanager
def database():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database() -> None:
    with database() as db:
        db.executescript(
            """
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS customers (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES customers(id),
                item TEXT NOT NULL,
                amount_cents INTEGER NOT NULL,
                status TEXT NOT NULL,
                expected_delivery_at TEXT,
                delivery_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS payments (
                id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES customers(id),
                order_id TEXT REFERENCES orders(id),
                amount_cents INTEGER NOT NULL,
                status TEXT NOT NULL,
                settlement_at TEXT,
                idempotency_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cases (
                id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES customers(id),
                order_id TEXT REFERENCES orders(id),
                payment_id TEXT REFERENCES payments(id),
                issue_type TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL,
                priority TEXT NOT NULL,
                assigned_agent TEXT NOT NULL,
                resolution_summary TEXT,
                memory_enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                resolved_at TEXT
            );
            CREATE TABLE IF NOT EXISTS actions (
                id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL REFERENCES cases(id),
                kind TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                result TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS commitments (
                id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL REFERENCES cases(id),
                promised_action TEXT NOT NULL,
                responsible_party TEXT NOT NULL,
                due_at TEXT NOT NULL,
                next_check_at TEXT NOT NULL,
                status TEXT NOT NULL,
                reminder_count INTEGER NOT NULL DEFAULT 0,
                max_reminders INTEGER NOT NULL DEFAULT 3,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL REFERENCES cases(id),
                agent TEXT NOT NULL,
                event_type TEXT NOT NULL,
                summary TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS notifications (
                id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL REFERENCES cases(id),
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL REFERENCES cases(id),
                issue_type TEXT NOT NULL,
                summary TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(case_id)
            );
            CREATE INDEX IF NOT EXISTS idx_cases_status ON cases(status, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_events_case ON events(case_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_commitments_due ON commitments(status, next_check_at);
            CREATE INDEX IF NOT EXISTS idx_memories_issue ON memories(issue_type, created_at DESC);
            """
        )
        if db.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 0:
            seed_demo_data(db)


def seed_demo_data(db: sqlite3.Connection) -> None:
    created = stamp(now_utc() - timedelta(days=3))
    resolved = stamp(now_utc() - timedelta(days=3) + timedelta(minutes=18))
    db.execute(
        "INSERT OR IGNORE INTO customers VALUES (?, ?, ?, ?)",
        ("cust-history", "Maya Chen", "maya@example.test", created),
    )
    db.execute(
        """INSERT OR IGNORE INTO cases
           (id, customer_id, issue_type, title, description, status, priority,
            assigned_agent, resolution_summary, memory_enabled, created_at, updated_at, resolved_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            "CASE-PAST-001",
            "cust-history",
            "payment_mismatch",
            "Payment captured without an order",
            "A gateway charge completed but no order was created.",
            "resolved",
            "normal",
            "Atlas",
            "A simulated refund was queued, then closed after the payment ledger confirmed settlement.",
            1,
            created,
            resolved,
            resolved,
        ),
    )
    db.execute(
        "INSERT OR IGNORE INTO memories VALUES (?, ?, ?, ?, ?)",
        (
            "memory-history-001",
            "CASE-PAST-001",
            "payment_mismatch",
            "For a captured payment with no linked order, verify the payment ledger first, queue one idempotent simulated refund, and close only after settlement evidence appears.",
            resolved,
        ),
    )
    db.execute(
        "INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?, ?, ?)",
        (
            "event-history-001",
            "CASE-PAST-001",
            "Atlas",
            "verified_resolution",
            "Closed after payment settlement evidence was confirmed. This saved experience can guide similar cases.",
            resolved,
        ),
    )


def row_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


def money(cents: int | None) -> str | None:
    return f"₹{(cents or 0) / 100:,.2f}" if cents is not None else None


def case_summary(db: sqlite3.Connection, case_id: str) -> dict | None:
    row = db.execute(
        """SELECT c.*, cu.name AS customer_name, cu.email AS customer_email,
                  o.item AS order_item, o.status AS order_status,
                  o.expected_delivery_at AS expected_delivery_at,
                  p.status AS payment_status, p.amount_cents AS payment_amount_cents
           FROM cases c JOIN customers cu ON cu.id = c.customer_id
           LEFT JOIN orders o ON o.id = c.order_id
           LEFT JOIN payments p ON p.id = c.payment_id
           WHERE c.id = ?""",
        (case_id,),
    ).fetchone()
    if not row:
        return None
    result = dict(row)
    result["payment_amount"] = money(result.pop("payment_amount_cents"))
    result["memory_enabled"] = bool(result["memory_enabled"])
    return result


def list_cases(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute(
        """SELECT c.*, cu.name AS customer_name, cu.email AS customer_email,
                  o.item AS order_item, p.status AS payment_status
           FROM cases c JOIN customers cu ON cu.id = c.customer_id
           LEFT JOIN orders o ON o.id = c.order_id
           LEFT JOIN payments p ON p.id = c.payment_id
           ORDER BY CASE c.status WHEN 'awaiting_verification' THEN 0
                                  WHEN 'investigating' THEN 1
                                  WHEN 'escalated' THEN 2 ELSE 3 END,
                    c.updated_at DESC"""
    ).fetchall()
    output = []
    for row in rows:
        item = dict(row)
        item["memory_enabled"] = bool(item["memory_enabled"])
        output.append(item)
    return output


def case_detail(db: sqlite3.Connection, case_id: str) -> dict | None:
    item = case_summary(db, case_id)
    if not item:
        return None
    item["timeline"] = [
        dict(row)
        for row in db.execute(
            "SELECT agent, event_type, summary, created_at FROM events WHERE case_id = ? ORDER BY created_at, rowid",
            (case_id,),
        )
    ]
    item["commitments"] = [
        dict(row)
        for row in db.execute(
            "SELECT promised_action, responsible_party, due_at, next_check_at, status, reminder_count, max_reminders FROM commitments WHERE case_id = ? ORDER BY created_at",
            (case_id,),
        )
    ]
    item["actions"] = [
        dict(row)
        for row in db.execute(
            "SELECT kind, result, created_at FROM actions WHERE case_id = ? ORDER BY created_at",
            (case_id,),
        )
    ]
    return item


def add_event(db: sqlite3.Connection, case_id: str, agent: str, event_type: str, summary: str) -> None:
    db.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
        (str(uuid4()), case_id, agent, event_type, summary, stamp()),
    )


def add_notification(db: sqlite3.Connection, case_id: str, title: str, body: str) -> None:
    db.execute(
        "INSERT INTO notifications VALUES (?, ?, ?, ?, 0, ?)",
        (str(uuid4()), case_id, title, body, stamp()),
    )


def classify(description: str) -> tuple[str, str]:
    text = description.casefold()
    payment_terms = ("payment", "paid", "charge", "charged", "refund", "transaction", "billing", "money")
    delivery_terms = ("delivery", "deliver", "shipment", "shipping", "courier", "tracking", "package", "parcel", "arrived")
    if any(term in text for term in payment_terms):
        return "payment_mismatch", "Payment needs review"
    if any(term in text for term in delivery_terms):
        return "delayed_delivery", "Delivery needs review"
    return "general", "Customer request needs review"


def create_case(
    description: str,
    scenario: str | None = None,
    memory_enabled: bool = True,
    customer_name: str = "Alex Morgan",
    customer_email: str = "alex@example.test",
    order_id: str | None = None,
) -> dict:
    description = " ".join(description.strip().split())
    if len(description) < 5:
        raise ValueError("Add a short description so the agents can classify the case.")
    if len(description) > 2000:
        raise ValueError("The case description must be 2,000 characters or fewer.")
    issue_type, title = classify(description)
    if scenario in {"payment_mismatch", "delayed_delivery"}:
        issue_type = scenario
        title = "Payment captured without an order" if scenario == "payment_mismatch" else "Delivery is running late"
    if issue_type == "payment_mismatch":
        customer_name, customer_email = "Maya Chen", f"maya-{uuid4().hex[:5]}@example.test"
    elif issue_type == "delayed_delivery":
        customer_name, customer_email = "Liam Park", f"liam-{uuid4().hex[:5]}@example.test"
    else:
        customer_name = (customer_name.strip() or "Alex Morgan")[:80]
        customer_email = (customer_email.strip() or f"alex-{uuid4().hex[:5]}@example.test")[:120]
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", customer_email):
            raise ValueError("Enter a valid email address for this demo customer.")

    case_id = f"CASE-{uuid4().hex[:6].upper()}"
    created = stamp()
    with database() as db:
        customer = db.execute("SELECT id FROM customers WHERE email = ?", (customer_email,)).fetchone()
        if customer:
            customer_id = customer["id"]
        else:
            customer_id = f"cust-{uuid4().hex[:8]}"
            db.execute(
                "INSERT INTO customers VALUES (?, ?, ?, ?)",
                (customer_id, customer_name, customer_email, created),
            )
        linked_order_id = None
        if order_id:
            order = db.execute("SELECT id FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not order:
                raise ValueError("That demo order could not be found.")
            linked_order_id = order["id"]
        db.execute(
            """INSERT INTO cases
               (id, customer_id, order_id, issue_type, title, description, status,
                priority, assigned_agent, memory_enabled, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'investigating', ?, 'Atlas', ?, ?, ?)""",
            (
                case_id,
                customer_id,
                linked_order_id,
                issue_type,
                title,
                description,
                "high" if issue_type == "payment_mismatch" else "normal",
                1 if memory_enabled else 0,
                created,
                created,
            ),
        )
        add_event(db, case_id, "Atlas", "case_received", f"Classified as {title.casefold()}; checking current demo records.")
        if memory_enabled:
            memory = db.execute(
                "SELECT summary FROM memories WHERE issue_type = ? ORDER BY created_at DESC LIMIT 1",
                (issue_type,),
            ).fetchone()
            if memory:
                add_event(db, case_id, "Atlas", "memory_recalled", "Matched one saved, redacted resolution from a similar case. Current records remain authoritative.")
        add_event(db, case_id, "Atlas", "delegated", "Assigned the evidence check to Nexus. Local demo agents are running in this process.")

        payment_id = None
        if issue_type == "payment_mismatch":
            payment_id = f"PAY-{uuid4().hex[:6].upper()}"
            amount_cents = 149900
            settled_at = stamp(now_utc() + timedelta(seconds=DEMO_EVIDENCE_SECONDS))
            db.execute(
                "INSERT INTO payments VALUES (?, ?, NULL, ?, 'refund_pending', ?, ?, ?)",
                (payment_id, customer_id, amount_cents, settled_at, f"refund:{case_id}", created),
            )
            db.execute("UPDATE cases SET payment_id = ? WHERE id = ?", (payment_id, case_id))
            db.execute(
                "INSERT INTO actions VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid4()), case_id, "simulated_refund", f"refund:{case_id}", "Refund request queued in the local payment simulator.", created),
            )
            add_event(db, case_id, "Nexus", "evidence_checked", f"Payment {payment_id} is captured for ₹1,499.00 and has no linked order.")
            add_event(db, case_id, "Nexus", "action_executed", "Queued one idempotent simulated refund. No real payment provider was contacted.")
            due = stamp(now_utc() + timedelta(seconds=10))
            db.execute(
                "INSERT INTO commitments VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, 3, ?)",
                (str(uuid4()), case_id, "Confirm the simulated refund has settled", "Sentinel", due, due, created),
            )
            db.execute("UPDATE cases SET status = 'awaiting_verification', resolution_summary = ?, updated_at = ? WHERE id = ?", ("Refund queued; waiting for payment ledger evidence.", stamp(), case_id))
            add_event(db, case_id, "Sentinel", "commitment_created", "Scheduled a settlement check. Reminders are persisted and continue while the local server is running.")
            add_notification(db, case_id, "Payment review started", "The simulated refund is queued. ResolveAI will check for settlement evidence.")
        elif issue_type == "delayed_delivery":
            order_id = f"ORD-{uuid4().hex[:6].upper()}"
            delivery_at = stamp(now_utc() + timedelta(seconds=DEMO_EVIDENCE_SECONDS + 8))
            db.execute(
                "INSERT INTO orders VALUES (?, ?, ?, ?, 'delayed', ?, ?, ?)",
                (order_id, customer_id, "Wireless headphones", 299900, stamp(now_utc() - timedelta(days=1)), delivery_at, created),
            )
            db.execute("UPDATE cases SET order_id = ? WHERE id = ?", (order_id, case_id))
            db.execute(
                "INSERT INTO actions VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid4()), case_id, "logistics_ticket", f"ticket:{case_id}", "Opened a simulated courier follow-up ticket.", created),
            )
            add_event(db, case_id, "Nexus", "evidence_checked", f"Order {order_id} is late. The latest courier event is a missed hub scan.")
            add_event(db, case_id, "Nexus", "action_executed", "Opened a simulated logistics ticket. No courier service was contacted.")
            due = stamp(now_utc() + timedelta(seconds=10))
            db.execute(
                "INSERT INTO commitments VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, 3, ?)",
                (str(uuid4()), case_id, "Confirm the package has been delivered", "Sentinel", due, due, created),
            )
            db.execute("UPDATE cases SET status = 'awaiting_verification', resolution_summary = ?, updated_at = ? WHERE id = ?", ("Courier follow-up ticket opened; waiting for delivery evidence.", stamp(), case_id))
            add_event(db, case_id, "Sentinel", "commitment_created", "Scheduled an order-status check. Reminders are persisted and continue while the local server is running.")
            add_notification(db, case_id, "Delivery follow-up started", "A simulated courier ticket is open. ResolveAI will check for delivery evidence.")
        else:
            db.execute("UPDATE cases SET status = 'escalated', updated_at = ? WHERE id = ?", (stamp(), case_id))
            add_event(db, case_id, "Nexus", "escalated", "This request needs a human because the demo has no verified business record or safe action for it.")
            add_notification(db, case_id, "Human review needed", "The request was saved and escalated. No payment or order action was taken.")
        result = case_detail(db, case_id)
    return result


def has_verified_evidence(db: sqlite3.Connection, case: sqlite3.Row) -> bool:
    if case["issue_type"] == "payment_mismatch" and case["payment_id"]:
        row = db.execute("SELECT status FROM payments WHERE id = ?", (case["payment_id"],)).fetchone()
        return bool(row and row["status"] == "refunded")
    if case["issue_type"] == "delayed_delivery" and case["order_id"]:
        row = db.execute("SELECT status FROM orders WHERE id = ?", (case["order_id"],)).fetchone()
        return bool(row and row["status"] == "delivered")
    return False


def run_scheduler_once() -> None:
    current = now_utc()
    current_stamp = stamp(current)
    with database() as db:
        refunds = db.execute(
            "SELECT id FROM payments WHERE status = 'refund_pending' AND settlement_at <= ?",
            (current_stamp,),
        ).fetchall()
        for payment in refunds:
            db.execute("UPDATE payments SET status = 'refunded' WHERE id = ? AND status = 'refund_pending'", (payment["id"],))
            case = db.execute("SELECT id FROM cases WHERE payment_id = ?", (payment["id"],)).fetchone()
            if case:
                add_event(db, case["id"], "Payment simulator", "evidence_received", "Payment ledger now reports the simulated refund as settled.")
        delivered = db.execute(
            "SELECT id FROM orders WHERE status = 'delayed' AND delivery_at <= ?",
            (current_stamp,),
        ).fetchall()
        for order in delivered:
            db.execute("UPDATE orders SET status = 'delivered' WHERE id = ? AND status = 'delayed'", (order["id"],))
            case = db.execute("SELECT id FROM cases WHERE order_id = ?", (order["id"],)).fetchone()
            if case:
                add_event(db, case["id"], "Courier simulator", "evidence_received", "Courier status now reports delivery. This is simulated order evidence.")

        due = db.execute(
            """SELECT cm.*, c.issue_type, c.payment_id, c.order_id, c.memory_enabled, c.status AS case_status
               FROM commitments cm JOIN cases c ON c.id = cm.case_id
               WHERE cm.status = 'pending' AND cm.next_check_at <= ?
               ORDER BY cm.next_check_at""",
            (current_stamp,),
        ).fetchall()
        for commitment in due:
            case = db.execute("SELECT * FROM cases WHERE id = ?", (commitment["case_id"],)).fetchone()
            if not case or case["status"] == "resolved":
                continue
            if has_verified_evidence(db, case):
                db.execute("UPDATE commitments SET status = 'verified' WHERE id = ?", (commitment["id"],))
                resolved_at = stamp()
                summary = (
                    "Payment settlement was confirmed in the local ledger; the case closed after verification."
                    if case["issue_type"] == "payment_mismatch"
                    else "Delivery was confirmed in the local order record; the case closed after verification."
                )
                db.execute(
                    "UPDATE cases SET status = 'resolved', resolution_summary = ?, updated_at = ?, resolved_at = ? WHERE id = ?",
                    (summary, resolved_at, resolved_at, case["id"]),
                )
                add_event(db, case["id"], "Sentinel", "verified", "Authoritative demo record matches the promised outcome.")
                add_event(db, case["id"], "Atlas", "verified_resolution", "Closed the case after Sentinel reported verified evidence.")
                if case["memory_enabled"]:
                    db.execute(
                        "INSERT OR IGNORE INTO memories VALUES (?, ?, ?, ?, ?)",
                        (str(uuid4()), case["id"], case["issue_type"], summary, resolved_at),
                    )
                    add_event(db, case["id"], "Atlas", "memory_retained", "Saved a short resolution summary for future similar demo cases.")
                add_notification(db, case["id"], "Case resolved", summary)
            elif commitment["reminder_count"] < commitment["max_reminders"]:
                next_count = commitment["reminder_count"] + 1
                next_check = stamp(current + timedelta(seconds=10))
                db.execute(
                    "UPDATE commitments SET reminder_count = ?, due_at = ?, next_check_at = ? WHERE id = ?",
                    (next_count, next_check, next_check, commitment["id"]),
                )
                add_event(db, case["id"], "Sentinel", "follow_up_reminder", f"Reminder {next_count} of {commitment['max_reminders']}: the promised outcome is not verified yet.")
                add_notification(db, case["id"], "Follow-up reminder", f"Reminder {next_count}: waiting for verified evidence before this case can close.")
            else:
                db.execute("UPDATE commitments SET status = 'escalated' WHERE id = ?", (commitment["id"],))
                db.execute("UPDATE cases SET status = 'escalated', updated_at = ? WHERE id = ?", (stamp(), case["id"]))
                add_event(db, case["id"], "Sentinel", "escalated", "Three checks found no evidence. Escalated for human review instead of closing without proof.")
                add_notification(db, case["id"], "Case escalated", "ResolveAI could not verify the promised outcome after three checks.")


def scheduler_loop() -> None:
    while not _scheduler_stop.wait(FOLLOWUP_SECONDS):
        try:
            run_scheduler_once()
        except Exception as exc:  # Keep the server alive and expose the fault in its console.
            print(f"[scheduler] {type(exc).__name__}: {exc}", flush=True)


def bootstrap_data() -> dict:
    with database() as db:
        cases = list_cases(db)
        notifications = [
            dict(row)
            for row in db.execute(
                "SELECT n.id, n.case_id, n.title, n.body, n.read, n.created_at, c.title AS case_title FROM notifications n JOIN cases c ON c.id = n.case_id ORDER BY n.created_at DESC LIMIT 12"
            )
        ]
        open_count = sum(item["status"] in {"investigating", "awaiting_verification", "escalated"} for item in cases)
        waiting = sum(item["status"] == "awaiting_verification" for item in cases)
        resolved = sum(item["status"] == "resolved" for item in cases)
        active_commitments = db.execute("SELECT COUNT(*) FROM commitments WHERE status = 'pending'").fetchone()[0]
        memory_count = db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        latest_events = [
            dict(row)
            for row in db.execute(
                "SELECT e.case_id, e.agent, e.event_type, e.summary, e.created_at, c.title AS case_title FROM events e JOIN cases c ON c.id = e.case_id ORDER BY e.created_at DESC, e.rowid DESC LIMIT 9"
            )
        ]
    return {
        "mode": "local demo",
        "integrations": {"band": "not configured", "hindsight": "not configured", "agent_runtime": "local deterministic workflows"},
        "stats": {"open_cases": open_count, "awaiting_verification": waiting, "pending_commitments": active_commitments, "resolved_cases": resolved, "memories": memory_count},
        "cases": cases,
        "notifications": notifications,
        "activity": latest_events,
    }


class ResolveHandler(BaseHTTPRequestHandler):
    server_version = "ResolveAI/0.1"

    def log_message(self, format: str, *args) -> None:
        return

    def send_json(self, status: int, data: dict | list) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def read_json(self) -> dict:
        size = int(self.headers.get("Content-Length", "0"))
        if size > MAX_BODY_BYTES:
            raise ValueError("Request body is too large.")
        if size == 0:
            return {}
        value = json.loads(self.rfile.read(size).decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object.")
        return value

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/health":
            self.send_json(200, {"status": "ok", "mode": "local demo", "scheduler": "running", "database": "sqlite"})
        elif path == "/api/bootstrap":
            self.send_json(200, bootstrap_data())
        elif path == "/api/cases":
            with database() as db:
                self.send_json(200, {"cases": list_cases(db)})
        elif path == "/api/notifications":
            with database() as db:
                items = [dict(row) for row in db.execute("SELECT * FROM notifications ORDER BY created_at DESC LIMIT 50")]
                self.send_json(200, {"notifications": items})
        elif path.startswith("/api/cases/"):
            case_id = path.removeprefix("/api/cases/")
            with database() as db:
                item = case_detail(db, case_id)
            if item:
                self.send_json(200, {"case": item})
            else:
                self.send_json(404, {"error": {"code": "not_found", "message": "Case not found."}})
        elif path == "/" or path.startswith("/static/"):
            self.serve_static(path)
        else:
            self.send_json(404, {"error": {"code": "not_found", "message": "Route not found."}})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            body = self.read_json()
            if path == "/api/demo/trigger":
                scenario = body.get("scenario")
                if scenario not in {"payment_mismatch", "delayed_delivery"}:
                    raise ValueError("Choose a supported demo scenario.")
                description = (
                    "I was charged, but no order confirmation arrived. Please check whether the payment can be returned."
                    if scenario == "payment_mismatch"
                    else "My package is late and tracking has not changed since the missed hub scan."
                )
                item = create_case(description, scenario, bool(body.get("memory_enabled", True)))
                self.send_json(201, {"case": item})
            elif path == "/api/cases":
                item = create_case(
                    str(body.get("description", "")),
                    memory_enabled=bool(body.get("memory_enabled", True)),
                    customer_name=str(body.get("customer_name", "Alex Morgan")),
                    customer_email=str(body.get("customer_email", "alex@example.test")),
                    order_id=body.get("order_id"),
                )
                self.send_json(201, {"case": item})
            elif path == "/api/demo/reset":
                with database() as db:
                    for table in ("notifications", "events", "commitments", "actions", "memories", "cases", "payments", "orders", "customers"):
                        db.execute(f"DELETE FROM {table}")
                    seed_demo_data(db)
                self.send_json(200, {"ok": True, "message": "Local demo data reset."})
            elif path.startswith("/api/cases/") and path.endswith("/advance"):
                case_id = path.removeprefix("/api/cases/").removesuffix("/advance").strip("/")
                with database() as db:
                    case = db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
                    if not case:
                        self.send_json(404, {"error": {"code": "not_found", "message": "Case not found."}})
                        return
                    if case["payment_id"]:
                        db.execute("UPDATE payments SET status = 'refunded', settlement_at = ? WHERE id = ?", (stamp(), case["payment_id"]))
                        add_event(db, case_id, "Payment simulator", "evidence_received", "Manual demo control published a settled refund record.")
                    elif case["order_id"]:
                        db.execute("UPDATE orders SET status = 'delivered', delivery_at = ? WHERE id = ?", (stamp(), case["order_id"]))
                        add_event(db, case_id, "Courier simulator", "evidence_received", "Manual demo control published a delivered order record.")
                    else:
                        raise ValueError("This case has no simulated payment or delivery to advance.")
                    db.execute(
                        "UPDATE commitments SET due_at = ?, next_check_at = ? WHERE case_id = ? AND status = 'pending'",
                        (stamp(), stamp(), case_id),
                    )
                run_scheduler_once()
                with database() as db:
                    item = case_detail(db, case_id)
                self.send_json(200, {"case": item})
            else:
                self.send_json(404, {"error": {"code": "not_found", "message": "Route not found."}})
        except ValueError as exc:
            self.send_json(422, {"error": {"code": "invalid_request", "message": str(exc)}})
        except json.JSONDecodeError:
            self.send_json(400, {"error": {"code": "invalid_json", "message": "Request body must be valid JSON."}})
        except Exception as exc:
            print(f"[request] {type(exc).__name__}: {exc}", flush=True)
            self.send_json(500, {"error": {"code": "internal_error", "message": "The local demo could not complete that request."}})

    def serve_static(self, path: str) -> None:
        relative = "index.html" if path == "/" else path.removeprefix("/static/")
        target = (STATIC / relative).resolve()
        if STATIC.resolve() not in target.parents or not target.is_file():
            self.send_error(404)
            return
        payload = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(payload)


def main() -> None:
    initialize_database()
    scheduler = threading.Thread(target=scheduler_loop, name="resolveai-followups", daemon=True)
    scheduler.start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), ResolveHandler)
    server.daemon_threads = True
    print(f"ResolveAI local demo is ready at http://127.0.0.1:{PORT}", flush=True)
    print(f"SQLite data: {DB_PATH}", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("Stopping ResolveAI local demo...", flush=True)
    finally:
        _scheduler_stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
