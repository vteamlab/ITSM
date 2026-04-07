"""ITSM Agent Dashboard — FastAPI backend."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from auth import create_access_token, get_password_hash, verify_password, verify_token
from config import Config
from database import Base, SessionLocal, engine, get_db
from jira_service import JiraService
from models import ActivityLogDB, KnowledgeBaseDB, TicketDB, UserDB
from ticket_engine import TicketEngine

# ---------------------------------------------------------------------------
# WebSocket connection manager
# ---------------------------------------------------------------------------

class WSManager:
    def __init__(self) -> None:
        self._connections: dict[int, list[WebSocket]] = {}

    async def connect(self, ws: WebSocket, user_id: int) -> None:
        await ws.accept()
        self._connections.setdefault(user_id, []).append(ws)

    def disconnect(self, ws: WebSocket, user_id: int) -> None:
        conns = self._connections.get(user_id, [])
        if ws in conns:
            conns.remove(ws)

    async def broadcast(self, message: dict) -> None:
        dead: list[tuple[int, WebSocket]] = []
        for uid, conns in list(self._connections.items()):
            for ws in conns:
                try:
                    await ws.send_json(message)
                except Exception:
                    dead.append((uid, ws))
        for uid, ws in dead:
            self.disconnect(ws, uid)

    async def send_to_user(self, user_id: int, message: dict) -> None:
        for ws in list(self._connections.get(user_id, [])):
            try:
                await ws.send_json(message)
            except Exception:
                pass

    def online_user_ids(self) -> list[int]:
        return [uid for uid, conns in self._connections.items() if conns]


ws_manager = WSManager()
jira_service = JiraService()
ticket_engine = TicketEngine()

# ---------------------------------------------------------------------------
# Background tasks
# ---------------------------------------------------------------------------

async def _auto_assign_loop() -> None:
    """Periodically assign queued tickets to agents with capacity."""
    while True:
        await asyncio.sleep(Config.AUTO_ASSIGN_INTERVAL)
        db = SessionLocal()
        try:
            assignments = ticket_engine.run_auto_assign(db)
            for a in assignments:
                t, agent = a["ticket"], a["agent"]
                ticket_data = _serialize_ticket(t, db)
                await ws_manager.broadcast({"type": "ticket_assigned", "ticket": ticket_data, "agent_id": agent.id, "agent_name": agent.display_name})
                await ws_manager.send_to_user(agent.id, {"type": "my_ticket_assigned", "ticket": ticket_data})
            if assignments:
                await ws_manager.broadcast({"type": "stats_update", "stats": ticket_engine.get_stats(db)})
        except Exception as exc:
            print(f"[auto-assign] {exc}")
        finally:
            db.close()


async def _jira_poll_loop() -> None:
    """Poll Jira (or generate mock tickets) on a timer."""
    await asyncio.sleep(8)  # brief startup delay
    interval = Config.JIRA_POLL_INTERVAL if Config.JIRA_ENABLED else Config.MOCK_TICKET_INTERVAL
    while True:
        await asyncio.sleep(interval)
        db = SessionLocal()
        try:
            new_tickets = jira_service.fetch_new_tickets(db)
            for t in new_tickets:
                await ws_manager.broadcast({
                    "type": "ticket_new",
                    "ticket": _serialize_ticket(t, db),
                })
            if new_tickets:
                await ws_manager.broadcast({"type": "stats_update", "stats": ticket_engine.get_stats(db)})
        except Exception as exc:
            print(f"[jira-poll] {exc}")
        finally:
            db.close()


# ---------------------------------------------------------------------------
# App lifespan (startup / shutdown)
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    _seed_database()
    asyncio.create_task(_auto_assign_loop())
    asyncio.create_task(_jira_poll_loop())
    yield


app = FastAPI(title="ITSM Agent Dashboard", lifespan=lifespan)
templates = Jinja2Templates(directory="templates")

# ---------------------------------------------------------------------------
# Database seed
# ---------------------------------------------------------------------------

def _seed_database() -> None:
    db = SessionLocal()
    try:
        users = [
            {"username": "admin",  "password": "admin123",  "display_name": "Admin User",    "email": "admin@itsm.local",  "role": "admin", "avatar_color": "#6366f1"},
            {"username": "alice",  "password": "alice123",  "display_name": "Alice Chen",     "email": "alice@itsm.local",  "role": "agent", "avatar_color": "#3b82f6"},
            {"username": "bob",    "password": "bob123",    "display_name": "Bob Martinez",   "email": "bob@itsm.local",    "role": "agent", "avatar_color": "#8b5cf6"},
            {"username": "carol",  "password": "carol123",  "display_name": "Carol Smith",    "email": "carol@itsm.local",  "role": "agent", "avatar_color": "#14b8a6"},
            {"username": "david",  "password": "david123",  "display_name": "David Kumar",    "email": "david@itsm.local",  "role": "agent", "avatar_color": "#f97316"},
        ]
        for u in users:
            if not db.query(UserDB).filter(UserDB.username == u["username"]).first():
                db.add(UserDB(
                    username=u["username"],
                    password_hash=get_password_hash(u["password"]),
                    display_name=u["display_name"],
                    email=u["email"],
                    role=u["role"],
                    avatar_color=u["avatar_color"],
                ))

        kb_entries = [
            {"ticket_type": "VPN Issue",           "resolved_count": 12, "resolution": "1. Restart Cisco AnyConnect / GlobalProtect service\n2. Run: ipconfig /flushdns\n3. Clear VPN credential cache\n4. Reconnect using correct server URL\n5. If persists — reinstall VPN client"},
            {"ticket_type": "Email Issue",          "resolved_count": 8,  "resolution": "1. Remove and re-add Exchange/O365 account in Outlook\n2. Check autodiscover settings\n3. Verify mailbox quota not exceeded\n4. Run: outlook.exe /cleanprofile\n5. Restart Microsoft Exchange Autodiscover service"},
            {"ticket_type": "Password Reset",       "resolved_count": 24, "resolution": "1. Open Active Directory Users & Computers\n2. Locate user account → Right-click → Reset Password\n3. Enable 'User must change password at next logon'\n4. Unlock account if locked\n5. Notify user via secondary contact"},
            {"ticket_type": "Printer Issue",        "resolved_count": 6,  "resolution": "1. Stop print spooler: net stop spooler\n2. Clear queue: del /Q /F /S %systemroot%\\System32\\spool\\PRINTERS\\*\n3. Start spooler: net start spooler\n4. Remove and re-add printer\n5. Update or reinstall printer driver"},
            {"ticket_type": "Performance Issue",    "resolved_count": 3,  "resolution": "1. Run Disk Cleanup and Defragment (HDD only)\n2. Disable startup programs via Task Manager\n3. Run: sfc /scannow to repair system files\n4. Check for memory-heavy processes and terminate\n5. Run a full malware scan"},
        ]
        for k in kb_entries:
            if not db.query(KnowledgeBaseDB).filter(KnowledgeBaseDB.ticket_type == k["ticket_type"]).first():
                db.add(KnowledgeBaseDB(**k))

        db.commit()

        if db.query(TicketDB).count() == 0:
            jira_service.seed_initial_tickets(db)
            db.commit()
    except Exception as exc:
        print(f"[seed] {exc}")
        db.rollback()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------

def _token_from_request(request: Request) -> str:
    return request.headers.get("Authorization", "").removeprefix("Bearer ").strip()


def _user_from_token(token: str, db: Session) -> UserDB | None:
    try:
        payload = verify_token(token)
        user_id = payload.get("sub")
        if not user_id:
            return None
        return db.query(UserDB).filter(UserDB.id == int(user_id)).first()
    except Exception:
        return None


def _require_user(request: Request, db: Session = Depends(get_db)) -> UserDB:
    user = _user_from_token(_token_from_request(request), db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


# ---------------------------------------------------------------------------
# Serialization helper
# ---------------------------------------------------------------------------

def _serialize_ticket(ticket: TicketDB, db: Session) -> dict:
    has_kb = ticket_engine.has_known_resolution(db, ticket.ticket_type)
    assignee = db.query(UserDB).filter(UserDB.id == ticket.assignee_id).first() if ticket.assignee_id else None
    elapsed_min = None
    if ticket.assigned_at:
        elapsed_min = int((datetime.utcnow() - ticket.assigned_at).total_seconds() / 60)
    return {
        "id": ticket.id,
        "jira_key": ticket.jira_key,
        "title": ticket.title,
        "description": ticket.description or "",
        "ticket_type": ticket.ticket_type,
        "priority": ticket.priority,
        "status": ticket.status,
        "assignee_id": ticket.assignee_id,
        "assignee_name": assignee.display_name if assignee else None,
        "reporter": ticket.reporter or "System",
        "jira_url": ticket.jira_url or "#",
        "resolution": ticket.resolution or "",
        "created_at": ticket.created_at.isoformat(),
        "assigned_at": ticket.assigned_at.isoformat() if ticket.assigned_at else None,
        "resolved_at": ticket.resolved_at.isoformat() if ticket.resolved_at else None,
        "has_known_resolution": has_kb,
        "elapsed_minutes": elapsed_min,
    }


# ---------------------------------------------------------------------------
# Page routes
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def root():
    return RedirectResponse(url="/login")


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html")


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page(request: Request):
    return templates.TemplateResponse(request=request, name="dashboard.html")


# ---------------------------------------------------------------------------
# Auth API
# ---------------------------------------------------------------------------

@app.post("/api/auth/login")
async def api_login(request: Request, db: Session = Depends(get_db)):
    data = await request.json()
    user = db.query(UserDB).filter(UserDB.username == data.get("username", "")).first()
    if not user or not verify_password(data.get("password", ""), user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    token = create_access_token({"sub": str(user.id)})
    return {
        "token": token,
        "user": {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name,
            "email": user.email,
            "role": user.role,
            "avatar_color": user.avatar_color,
        },
    }


@app.get("/api/auth/me")
async def api_me(request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    return {"id": user.id, "username": user.username, "display_name": user.display_name, "email": user.email, "role": user.role, "avatar_color": user.avatar_color}


# ---------------------------------------------------------------------------
# Ticket API
# ---------------------------------------------------------------------------

@app.get("/api/tickets/my")
async def api_my_tickets(request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    tickets = (
        db.query(TicketDB)
        .filter(TicketDB.assignee_id == user.id, TicketDB.status == "assigned")
        .order_by(TicketDB.assigned_at)
        .all()
    )
    return [_serialize_ticket(t, db) for t in tickets]


@app.get("/api/tickets/bucket")
async def api_buckets(request: Request, db: Session = Depends(get_db)):
    _require_user(request, db)
    result: dict[str, list] = {"P1": [], "P2": [], "P3": [], "P4": []}
    for priority in ("P1", "P2", "P3", "P4"):
        tickets = (
            db.query(TicketDB)
            .filter(TicketDB.status == "queued", TicketDB.priority == priority)
            .order_by(TicketDB.created_at)
            .all()
        )
        result[priority] = [_serialize_ticket(t, db) for t in tickets]
    return result


@app.post("/api/tickets/{ticket_id}/resolve")
async def api_resolve_ticket(ticket_id: int, request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    data = await request.json()

    ticket = db.query(TicketDB).filter(TicketDB.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if ticket.assignee_id != user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="Not your ticket")

    resolution = data.get("resolution", "")
    apply_known = data.get("apply_known", False)

    # Resolve via KB or manual notes
    if apply_known:
        kb = ticket_engine.get_kb_entry(db, ticket.ticket_type)
        if kb:
            resolution = kb.resolution
            kb.resolved_count += 1
            kb.last_updated = datetime.utcnow()
    elif resolution:
        kb = ticket_engine.get_kb_entry(db, ticket.ticket_type)
        if kb:
            kb.resolution = resolution
            kb.resolved_count += 1
            kb.last_updated = datetime.utcnow()
        else:
            db.add(KnowledgeBaseDB(ticket_type=ticket.ticket_type, resolution=resolution, resolved_count=1, last_updated=datetime.utcnow()))

    ticket.status = "resolved"
    ticket.resolution = resolution
    ticket.resolved_at = datetime.utcnow()

    db.add(ActivityLogDB(
        user_id=user.id,
        action="resolved",
        ticket_id=ticket.id,
        message=f"{user.display_name} resolved {ticket.jira_key} ({ticket.ticket_type})",
        created_at=datetime.utcnow(),
    ))
    db.commit()

    # Sync to Jira if enabled
    jira_service.resolve_in_jira(ticket.jira_key)

    # Broadcast resolution
    await ws_manager.broadcast({
        "type": "ticket_resolved",
        "ticket_id": ticket.id,
        "jira_key": ticket.jira_key,
        "agent_id": user.id,
        "agent_name": user.display_name,
        "ticket_type": ticket.ticket_type,
    })

    # Immediately re-fill this agent's slot
    new_assignments = ticket_engine.run_auto_assign_for_agent(db, user.id)
    for a in new_assignments:
        t_data = _serialize_ticket(a["ticket"], db)
        await ws_manager.broadcast({"type": "ticket_assigned", "ticket": t_data, "agent_id": user.id, "agent_name": user.display_name})
        await ws_manager.send_to_user(user.id, {"type": "my_ticket_assigned", "ticket": t_data})

    await ws_manager.broadcast({"type": "stats_update", "stats": ticket_engine.get_stats(db)})
    return {"success": True, "message": f"{ticket.jira_key} resolved"}


@app.post("/api/tickets/create")
async def api_create_ticket(request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    data = await request.json()
    ticket = jira_service.create_manual_ticket(db, data)
    db.commit()
    t_data = _serialize_ticket(ticket, db)
    await ws_manager.broadcast({"type": "ticket_new", "ticket": t_data})
    await ws_manager.broadcast({"type": "stats_update", "stats": ticket_engine.get_stats(db)})
    return t_data


# ---------------------------------------------------------------------------
# Agents / Users API
# ---------------------------------------------------------------------------

@app.get("/api/agents")
async def api_agents(request: Request, db: Session = Depends(get_db)):
    _require_user(request, db)
    online = set(ws_manager.online_user_ids())
    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    agents = db.query(UserDB).filter(UserDB.role == "agent").all()
    result = []
    for agent in agents:
        active_tickets = db.query(TicketDB).filter(TicketDB.assignee_id == agent.id, TicketDB.status == "assigned").all()
        resolved_today = db.query(TicketDB).filter(
            TicketDB.assignee_id == agent.id,
            TicketDB.status == "resolved",
            TicketDB.resolved_at >= today_start,
        ).count()
        result.append({
            "id": agent.id,
            "username": agent.username,
            "display_name": agent.display_name,
            "role": agent.role,
            "avatar_color": agent.avatar_color,
            "active_count": len(active_tickets),
            "resolved_today": resolved_today,
            "is_online": agent.id in online,
            "tickets": [_serialize_ticket(t, db) for t in active_tickets],
        })
    return result


# ---------------------------------------------------------------------------
# Stats / KB / Activity API
# ---------------------------------------------------------------------------

@app.get("/api/stats")
async def api_stats(request: Request, db: Session = Depends(get_db)):
    _require_user(request, db)
    return ticket_engine.get_stats(db)


@app.get("/api/kb")
async def api_kb(request: Request, db: Session = Depends(get_db)):
    _require_user(request, db)
    entries = db.query(KnowledgeBaseDB).order_by(KnowledgeBaseDB.resolved_count.desc()).all()
    return [{"id": e.id, "ticket_type": e.ticket_type, "resolution": e.resolution, "resolved_count": e.resolved_count, "last_updated": e.last_updated.isoformat() if e.last_updated else None} for e in entries]


@app.get("/api/kb/{ticket_type:path}")
async def api_kb_entry(ticket_type: str, request: Request, db: Session = Depends(get_db)):
    _require_user(request, db)
    entry = db.query(KnowledgeBaseDB).filter(KnowledgeBaseDB.ticket_type == ticket_type).first()
    if not entry:
        raise HTTPException(status_code=404)
    return {"ticket_type": entry.ticket_type, "resolution": entry.resolution, "resolved_count": entry.resolved_count}


@app.get("/api/activity")
async def api_activity(request: Request, db: Session = Depends(get_db)):
    _require_user(request, db)
    logs = db.query(ActivityLogDB).order_by(ActivityLogDB.created_at.desc()).limit(50).all()
    users = {u.id: u.display_name for u in db.query(UserDB).all()}
    return [{"id": l.id, "message": l.message, "action": l.action, "created_at": l.created_at.isoformat(), "user_name": users.get(l.user_id, "System")} for l in logs]


# ---------------------------------------------------------------------------
# WebSocket endpoint
# ---------------------------------------------------------------------------

@app.websocket("/ws/{token}")
async def websocket_endpoint(websocket: WebSocket, token: str):
    db = SessionLocal()
    try:
        user = _user_from_token(token, db)
        if not user:
            await websocket.close(code=4001)
            return

        await ws_manager.connect(websocket, user.id)
        await websocket.send_json({
            "type": "connected",
            "user_id": user.id,
            "stats": ticket_engine.get_stats(db),
        })

        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                    if msg.get("type") == "ping":
                        await websocket.send_json({"type": "pong"})
                except Exception:
                    pass
        except WebSocketDisconnect:
            ws_manager.disconnect(websocket, user.id)
    finally:
        db.close()
