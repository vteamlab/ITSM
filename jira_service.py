"""Jira integration — uses real Jira if configured, otherwise generates mock tickets."""

import random
from datetime import datetime

from sqlalchemy.orm import Session

from config import Config
from models import TicketDB

# ---------------------------------------------------------------------------
# Ticket templates (used in demo mode)
# ---------------------------------------------------------------------------
TICKET_TEMPLATES = [
    {"type": "VPN Issue",           "titles": ["VPN not connecting from home", "Cannot access corporate VPN", "VPN drops intermittently", "VPN tunnel timing out after 5 minutes"]},
    {"type": "Email Issue",         "titles": ["Outlook not syncing emails", "Cannot send attachments >10 MB", "Calendar not syncing to mobile", "Missing emails after O365 migration"]},
    {"type": "Password Reset",      "titles": ["Account locked out after 3 attempts", "Forgot domain password", "Password expired – cannot log in", "MFA token not working"]},
    {"type": "Printer Issue",       "titles": ["Shared printer showing offline", "Print jobs stuck in queue", "Cannot install network printer driver", "Printer producing blank pages"]},
    {"type": "Performance Issue",   "titles": ["Laptop extremely slow at startup", "Teams video calls freezing every few minutes", "High CPU usage from svchost.exe", "RAM usage at 95% constantly"]},
    {"type": "Software Error",      "titles": ["Office 365 activation failing", "Adobe Acrobat crashes on launch", "SAP connection timeout error", "AutoCAD license server unreachable"]},
    {"type": "Network Drive Issue", "titles": ["Z: drive not mapping on login", "Cannot access shared folder", "Network drive permissions error", "DFS namespace path not resolving"]},
    {"type": "BSOD / System Crash", "titles": ["BSOD: IRQL_NOT_LESS_OR_EQUAL", "System restarts randomly with no warning", "Blue screen: MEMORY_MANAGEMENT", "Kernel panic on startup"]},
    {"type": "Access Denied",       "titles": ["Cannot access SharePoint folder", "AD group missing required permissions", "Blocked from accessing network share", "Admin rights not being applied"]},
    {"type": "Hardware Failure",    "titles": ["Laptop battery not charging past 5%", "Monitor flickering and going black", "USB ports not recognising devices", "Keyboard keys intermittently failing"]},
]

REPORTERS = [
    "John Davies", "Sarah Mitchell", "Mike Torres", "Emma Wilson",
    "James Lee", "Priya Nair", "Tom Bradley", "Lisa Kowalski",
    "Ahmed Hassan", "Chloe Berger",
]

PRIORITY_WEIGHTS = [("P1", 0.10), ("P2", 0.25), ("P3", 0.40), ("P4", 0.25)]


def _random_priority() -> str:
    r = random.random()
    cumulative = 0.0
    for priority, weight in PRIORITY_WEIGHTS:
        cumulative += weight
        if r < cumulative:
            return priority
    return "P4"


class JiraService:
    def __init__(self) -> None:
        self._jira = None
        if Config.JIRA_ENABLED:
            try:
                from jira import JIRA  # type: ignore
                self._jira = JIRA(
                    server=Config.JIRA_URL,
                    basic_auth=(Config.JIRA_EMAIL, Config.JIRA_TOKEN),
                )
                print(f"[Jira] Connected to {Config.JIRA_URL}")
            except Exception as exc:
                print(f"[Jira] Connection failed ({exc}). Running in demo mode.")
                self._jira = None

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------

    def fetch_new_tickets(self, db: Session) -> list[TicketDB]:
        """Return newly ingested TicketDB rows (already added to session)."""
        if self._jira:
            return self._fetch_from_jira(db)
        return self._generate_mock_tickets(db)

    def create_manual_ticket(self, db: Session, data: dict) -> TicketDB:
        ticket = self._make_mock_ticket(
            db,
            ticket_type=data.get("ticket_type"),
            priority=data.get("priority"),
        )
        if data.get("title"):
            ticket.title = data["title"]
        db.add(ticket)
        return ticket

    def seed_initial_tickets(self, db: Session) -> None:
        seeds = [
            ("VPN Issue", "P1"),
            ("BSOD / System Crash", "P1"),
            ("Email Issue", "P2"),
            ("Hardware Failure", "P2"),
            ("Password Reset", "P2"),
            ("Printer Issue", "P3"),
            ("Network Drive Issue", "P3"),
            ("Performance Issue", "P3"),
            ("Access Denied", "P3"),
            ("Software Error", "P4"),
            ("Performance Issue", "P4"),
        ]
        for t_type, prio in seeds:
            t = self._make_mock_ticket(db, t_type, prio)
            db.add(t)
            db.flush()  # flush each ticket so _next_key sees the key before the next iteration

    def resolve_in_jira(self, jira_key: str) -> None:
        """Optionally transition the issue to Done in Jira."""
        if not self._jira:
            return
        try:
            transitions = self._jira.transitions(jira_key)
            done_id = next(
                (t["id"] for t in transitions if t["name"].lower() in {"done", "resolved", "close", "closed"}),
                None,
            )
            if done_id:
                self._jira.transition_issue(jira_key, done_id)
        except Exception as exc:
            print(f"[Jira] resolve error for {jira_key}: {exc}")

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    def _next_key(self, db: Session) -> str:
        rows = db.query(TicketDB.jira_key).all()
        nums = []
        for (key,) in rows:
            if key and key.startswith("ITSM-"):
                try:
                    nums.append(int(key.split("-")[1]))
                except ValueError:
                    pass
        next_num = (max(nums) + 1) if nums else 101
        return f"ITSM-{next_num}"

    def _make_mock_ticket(self, db: Session, ticket_type: str | None = None, priority: str | None = None) -> TicketDB:
        template = (
            next((t for t in TICKET_TEMPLATES if t["type"] == ticket_type), None)
            or random.choice(TICKET_TEMPLATES)
        )
        return TicketDB(
            jira_key=self._next_key(db),
            title=random.choice(template["titles"]),
            ticket_type=template["type"],
            priority=priority or _random_priority(),
            status="queued",
            reporter=random.choice(REPORTERS),
            jira_url="#",
            created_at=datetime.utcnow(),
        )

    def _generate_mock_tickets(self, db: Session) -> list[TicketDB]:
        """50 % chance of producing 1–2 tickets per poll cycle."""
        if random.random() > 0.5:
            return []
        new_tickets: list[TicketDB] = []
        for _ in range(random.randint(1, 2)):
            t = self._make_mock_ticket(db)
            db.add(t)
            new_tickets.append(t)
        db.commit()
        return new_tickets

    def _fetch_from_jira(self, db: Session) -> list[TicketDB]:
        try:
            existing_keys = {row.jira_key for row in db.query(TicketDB.jira_key).all()}
            issues = self._jira.search_issues(
                f"project = {Config.JIRA_PROJECT} AND status != Done ORDER BY created DESC",
                maxResults=20,
            )
            priority_map = {"Highest": "P1", "High": "P2", "Medium": "P3", "Low": "P4", "Lowest": "P4"}
            new_tickets: list[TicketDB] = []
            for issue in issues:
                if issue.key in existing_keys:
                    continue
                jira_prio = getattr(getattr(issue.fields, "priority", None), "name", "Medium")
                t = TicketDB(
                    jira_key=issue.key,
                    title=issue.fields.summary,
                    description=getattr(issue.fields, "description", "") or "",
                    ticket_type=getattr(issue.fields.issuetype, "name", "General Issue"),
                    priority=priority_map.get(jira_prio, "P3"),
                    status="queued",
                    reporter=getattr(getattr(issue.fields, "reporter", None), "displayName", "Unknown"),
                    jira_url=f"{Config.JIRA_URL}/browse/{issue.key}",
                    created_at=datetime.utcnow(),
                )
                db.add(t)
                new_tickets.append(t)
            if new_tickets:
                db.commit()
            return new_tickets
        except Exception as exc:
            print(f"[Jira] fetch error: {exc}")
            return []
