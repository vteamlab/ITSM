import os
import json
from pathlib import Path


class Config:
    SECRET_KEY: str = os.getenv("SECRET_KEY", "itsm-demo-secret-key-change-in-production")
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480  # 8 hours

    DATABASE_URL: str = "sqlite:///./itsm.db"

    # Jira connection — set via env vars or jira_config.json
    JIRA_URL: str = os.getenv("JIRA_URL", "")
    JIRA_EMAIL: str = os.getenv("JIRA_EMAIL", "")
    JIRA_TOKEN: str = os.getenv("JIRA_API_TOKEN", "")
    JIRA_PROJECT: str = os.getenv("JIRA_PROJECT", "ITSM")

    _config_file = Path("jira_config.json")
    if _config_file.exists():
        try:
            _cfg = json.loads(_config_file.read_text())
            JIRA_URL = _cfg.get("url", JIRA_URL)
            JIRA_EMAIL = _cfg.get("email", JIRA_EMAIL)
            JIRA_TOKEN = _cfg.get("token", JIRA_TOKEN)
            JIRA_PROJECT = _cfg.get("project", JIRA_PROJECT)
        except Exception:
            pass

    JIRA_ENABLED: bool = bool(JIRA_URL and JIRA_EMAIL and JIRA_TOKEN)

    MAX_TICKETS_PER_AGENT: int = 2
    AUTO_ASSIGN_INTERVAL: int = 5    # seconds between auto-assign checks
    JIRA_POLL_INTERVAL: int = 30     # seconds between real Jira polls
    MOCK_TICKET_INTERVAL: int = 20   # seconds between mock ticket generation
