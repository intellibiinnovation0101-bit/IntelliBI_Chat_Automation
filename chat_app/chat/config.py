"""config.yaml of the chat service (a copy of config.example.yaml). Secrets stay in credentials/, never here."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List

import yaml


def base_dir() -> str:
    return os.environ.get("CHAT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass
class Settings:
    host: str = "0.0.0.0"
    port: int = 8650
    public_url: str = "https://chat.intellibi.internal"
    db_path: str = "data/chat.db"
    tls_cert: str = "certs/chat.crt"            # same internal root CA as the portals; empty = plain HTTP (tests and demos only)
    tls_key: str = "certs/chat.key"
    # --- the IntelliBI sign-in (Identity)
    identity_url: str = "https://id.intellibi.internal"
    identity_internal_url: str = ""              # server-to-server address when it differs from identity_url
    identity_public_key: str = "credentials/identity_public.pem"   # PEM of the Identity service's public key (may hold two keys during rotation)
    client_secret_path: str = "credentials/chat_client.secret"     # this service's own client secret at Identity (its hash is in Identity's clients.json)
    verify_tls: bool = True
    directory_file: str = ""                     # tests and demos: a JSON list of people used instead of Identity
    directory_sync_minutes: int = 5
    revocation_poll_seconds: int = 30
    # --- browser access
    allowed_origins: List[str] = field(default_factory=lambda: [
        "https://hr.intellibi.internal", "https://crm.intellibi.internal", "https://ops.intellibi.internal", "https://placement.intellibi.internal",
        "http://crm.intellibi.internal", "http://ops.intellibi.internal", "http://placement.intellibi.internal"])
    ticket_max_age: int = 120                    # a chat ticket is accepted for at most this long after it was issued (it is issued for 90 s)
    renew_minutes: int = 20                      # a connection that has not renewed its ticket within this time is closed
    idle_seconds: int = 90                       # no frame (not even the 25 s ping) for this long closes the connection
    # --- messages
    max_text: int = 4000
    history_page: int = 50
    send_per_minute: int = 90
    typing_gap_seconds: float = 2.0
    popup_settle_seconds: int = 25               # a pop-up card shrinks to a small bubble after this long (it never closes by itself)
    avatar_max_bytes: int = 60000                # a profile picture is a small square picture, stored with the chat data
    retention_years: float = 3.0
    group_max: int = 50                          # people in one group (the person who makes it included)
    pin_max: int = 5                             # pinned messages per conversation
    edit_minutes: int = 15                       # a sender may edit a message for this long
    delete_hours: int = 24                       # a sender may delete a message (for everyone) for this long
    department_groups: bool = True               # one group per department, kept in step with the directory
    announcer_departments: List[str] = field(default_factory=lambda: ["HR"])          # may post announcements (with the designations below)
    announcer_designations: List[str] = field(default_factory=lambda: ["Director"])   # a designation that contains one of these words may post
    # --- attachments (Phase 4)
    attachments_enabled: bool = True
    file_max_mb: int = 20
    files_dir: str = "data/files"                # attachments are stored here under random names (never the person's file name)
    files_per_minute: int = 10                   # uploads per person per minute
    scan_command: List[str] = field(default_factory=list)   # e.g. ["clamscan", "--no-summary", "{file}"]; empty = look for Windows Defender, then ClamAV
    scan_ok_codes: List[int] = field(default_factory=lambda: [0])
    scan_threat_codes: List[int] = field(default_factory=lambda: [1, 2])   # any other result means "could not be scanned" and the file is held back
    scan_timeout: int = 90
    # --- compliance export (Phase 4)
    export_authority_designations: List[str] = field(default_factory=lambda: ["Director"])   # who may ask for an export
    export_second_approvers: List[str] = field(default_factory=list)      # employee IDs who may approve when every Director is a party (optional)
    export_valid_days: int = 7                   # an approved export can be prepared (once) within this many days
    export_reason_min: int = 20                  # shortest written reason
    audit_keep_days: int = 3650
    # --- out of office (Phase 5): HR leave + no punch-in (read from Identity) and the person's own setting
    away_enabled: bool = True
    notice_required: bool = False            # 30-Dec-2026: False = nobody must agree to the first-use notice (it can still be read in Settings); True = the agreement window as in Phase 4
    away_file: str = ""                          # tests and demos: a JSON file {"as_of": <epoch>, "people": [{"emp_id": "E1", "until": "2027-01-03"}]} used instead of Identity
    away_poll_seconds: int = 120
    away_stale_minutes: int = 40                 # HR's list older than this is ignored (nobody is shown away from old information)
    probe_enabled: bool = False                  # an unauthenticated echo socket (/ws/probe) used once to prove WebSocket through the port forward
    backup_keep: int = 14

    def path(self, p: str) -> str:
        return p if os.path.isabs(p) else os.path.join(base_dir(), p)


def load_settings(path: str = "") -> Settings:
    path = path or os.path.join(base_dir(), "config.yaml")
    s = Settings()
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = yaml.safe_load(f) or {}
    except OSError:
        return s
    for k, v in d.items():
        if hasattr(s, k):
            setattr(s, k, v)
    return s
