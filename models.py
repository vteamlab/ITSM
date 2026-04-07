from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text

from database import Base


class UserDB(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    display_name = Column(String, nullable=False)
    email = Column(String, nullable=False)
    role = Column(String, default="agent")        # "admin" | "agent"
    avatar_color = Column(String, default="#6366f1")
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class TicketDB(Base):
    __tablename__ = "tickets"

    id = Column(Integer, primary_key=True, index=True)
    jira_key = Column(String, unique=True, index=True, nullable=False)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    ticket_type = Column(String, nullable=False)   # e.g. "VPN Issue"
    priority = Column(String, nullable=False)       # P1 | P2 | P3 | P4
    status = Column(String, default="queued")       # queued | assigned | resolved
    assignee_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    reporter = Column(String, nullable=True)
    jira_url = Column(String, nullable=True)
    resolution = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    assigned_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)


class KnowledgeBaseDB(Base):
    __tablename__ = "knowledge_base"

    id = Column(Integer, primary_key=True, index=True)
    ticket_type = Column(String, unique=True, index=True, nullable=False)
    resolution = Column(Text, nullable=False)
    resolved_count = Column(Integer, default=0)
    last_updated = Column(DateTime, default=datetime.utcnow)


class ActivityLogDB(Base):
    __tablename__ = "activity_log"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    action = Column(String, nullable=False)         # "assigned" | "resolved" | "created"
    ticket_id = Column(Integer, nullable=True)
    message = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
