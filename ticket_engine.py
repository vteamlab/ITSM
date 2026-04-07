"""Core auto-assignment engine and ticket business logic."""

from datetime import datetime

from sqlalchemy.orm import Session

from config import Config
from models import ActivityLogDB, KnowledgeBaseDB, TicketDB, UserDB


class TicketEngine:
    # ------------------------------------------------------------------
    # Auto-assignment
    # ------------------------------------------------------------------

    def run_auto_assign(self, db: Session) -> list[dict]:
        """Assign queued tickets to every agent that has capacity.

        Returns a list of {"ticket": TicketDB, "agent": UserDB} dicts.
        """
        assignments: list[dict] = []
        agents = (
            db.query(UserDB)
            .filter(UserDB.role == "agent", UserDB.is_active == True)
            .all()
        )
        for agent in agents:
            new = self._fill_agent(db, agent)
            assignments.extend(new)
        if assignments:
            db.commit()
        return assignments

    def run_auto_assign_for_agent(self, db: Session, agent_id: int) -> list[dict]:
        """Fill a single agent's slot after they resolved a ticket."""
        agent = db.query(UserDB).filter(UserDB.id == agent_id).first()
        if not agent:
            return []
        assignments = self._fill_agent(db, agent)
        if assignments:
            db.commit()
        return assignments

    def _fill_agent(self, db: Session, agent: UserDB) -> list[dict]:
        assignments: list[dict] = []
        active_count = (
            db.query(TicketDB)
            .filter(TicketDB.assignee_id == agent.id, TicketDB.status == "assigned")
            .count()
        )
        while active_count < Config.MAX_TICKETS_PER_AGENT:
            ticket = self._next_queued_ticket(db)
            if not ticket:
                break
            self._assign(db, ticket, agent)
            assignments.append({"ticket": ticket, "agent": agent})
            active_count += 1
        return assignments

    def _next_queued_ticket(self, db: Session) -> TicketDB | None:
        for priority in ("P1", "P2", "P3", "P4"):
            ticket = (
                db.query(TicketDB)
                .filter(TicketDB.status == "queued", TicketDB.priority == priority)
                .order_by(TicketDB.created_at)
                .first()
            )
            if ticket:
                return ticket
        return None

    def _assign(self, db: Session, ticket: TicketDB, agent: UserDB) -> None:
        ticket.status = "assigned"
        ticket.assignee_id = agent.id
        ticket.assigned_at = datetime.utcnow()
        db.add(
            ActivityLogDB(
                user_id=agent.id,
                action="assigned",
                ticket_id=ticket.id,
                message=f"Auto-assigned {ticket.jira_key} [{ticket.priority}] → {agent.display_name}",
                created_at=datetime.utcnow(),
            )
        )

    # ------------------------------------------------------------------
    # Knowledge Base helpers
    # ------------------------------------------------------------------

    def has_known_resolution(self, db: Session, ticket_type: str) -> bool:
        return (
            db.query(KnowledgeBaseDB)
            .filter(KnowledgeBaseDB.ticket_type == ticket_type)
            .first()
        ) is not None

    def get_kb_entry(self, db: Session, ticket_type: str) -> KnowledgeBaseDB | None:
        return (
            db.query(KnowledgeBaseDB)
            .filter(KnowledgeBaseDB.ticket_type == ticket_type)
            .first()
        )

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    def get_stats(self, db: Session) -> dict:
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        return {
            "total_queued": db.query(TicketDB).filter(TicketDB.status == "queued").count(),
            "total_active": db.query(TicketDB).filter(TicketDB.status == "assigned").count(),
            "total_resolved": db.query(TicketDB).filter(TicketDB.status == "resolved").count(),
            "resolved_today": db.query(TicketDB).filter(
                TicketDB.status == "resolved",
                TicketDB.resolved_at >= today_start,
            ).count(),
            "p1_count": db.query(TicketDB).filter(TicketDB.status == "queued", TicketDB.priority == "P1").count(),
            "p2_count": db.query(TicketDB).filter(TicketDB.status == "queued", TicketDB.priority == "P2").count(),
            "kb_entries": db.query(KnowledgeBaseDB).count(),
        }
