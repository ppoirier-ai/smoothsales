"""Validation for dashboard outreach ops: templates, node settings, lead ids."""
import re

NODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
TEMPLATE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
DEAL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
CHANNELS = ("email", "linkedin", "sms", "calendar", "call", "slack", "voice")
HANDLING = ("manual", "automated")
EDIT_ROLES = {"owner", "admin"}
DEFAULT_TEST_SHARE = 20


class OpsError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def require_node_id(value):
    text = str(value or "").strip()
    if not NODE_RE.fullmatch(text):
        raise OpsError(400, "invalid", "Node id is not valid.")
    return text


def require_template_id(value):
    text = str(value or "").strip()
    if not TEMPLATE_RE.fullmatch(text):
        raise OpsError(400, "invalid", "Template id is not valid.")
    return text


def require_deal_id(value):
    text = str(value or "").strip()
    if not DEAL_RE.fullmatch(text):
        raise OpsError(400, "invalid", "Deal id is not valid.")
    return text


def _text(value, field, *, required, maxlen):
    if value is None:
        if required:
            raise OpsError(400, "invalid", "%s is required." % field)
        return None
    if not isinstance(value, str):
        value = str(value)
    text = value.strip() if required else value
    if required and not text.strip():
        raise OpsError(400, "invalid", "%s is required." % field)
    if len(value) > maxlen:
        raise OpsError(400, "invalid", "%s is too long." % field)
    if required:
        return text.strip()
    stripped = value.strip()
    return stripped if stripped else None


def _optional_int(value, field, lo, hi):
    if value is None or value == "":
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise OpsError(400, "invalid", "%s must be an integer." % field)
    if number < lo or number > hi:
        raise OpsError(400, "invalid", "%s must be between %s and %s." % (field, lo, hi))
    return number


def parse_template(payload):
    if not isinstance(payload, dict):
        raise OpsError(400, "invalid", "Template body must be an object.")
    node_id = require_node_id(payload.get("node_id"))
    template_id = require_template_id(payload.get("template_id") or payload.get("id"))
    channel = str(payload.get("channel") or "").strip().lower()
    if channel not in CHANNELS:
        raise OpsError(400, "invalid", "Channel must be one of %s." % ", ".join(CHANNELS))
    active = payload.get("active", True)
    if isinstance(active, str):
        active = active.strip().lower() in {"1", "true", "yes", "on"}
    elif not isinstance(active, bool):
        active = bool(active)
    return {
        "node_id": node_id,
        "template_id": template_id,
        "label": _text(payload.get("label"), "Label", required=True, maxlen=120),
        "channel": channel,
        "trigger": _text(payload.get("trigger"), "Trigger", required=True, maxlen=240),
        "touchpoint": _optional_int(payload.get("touchpoint"), "Touchpoint", 1, 20),
        "day_offset": _optional_int(payload.get("day_offset"), "Day offset", 0, 365),
        "subject": _text(payload.get("subject"), "Subject", required=False, maxlen=240),
        "body": _text(payload.get("body"), "Body", required=True, maxlen=8000),
        "notes": _text(payload.get("notes"), "Notes", required=False, maxlen=1000),
        "active": active,
    }


def parse_node_settings(payload):
    if not isinstance(payload, dict):
        raise OpsError(400, "invalid", "Settings body must be an object.")
    node_id = require_node_id(payload.get("node_id"))
    handling = str(payload.get("handling") or "manual").strip().lower()
    if handling not in HANDLING:
        raise OpsError(400, "invalid", "Handling must be manual or automated.")
    share = payload.get("test_share_pct", None)
    if share is None or share == "":
        share_n = None
    else:
        share_n = _optional_int(share, "Test share", 0, 100)
    live = payload.get("live_dialing", False)
    if isinstance(live, str):
        live = live.strip().lower() in {"1", "true", "yes", "on"}
    else:
        live = bool(live)
    if live:
        raise OpsError(
            400,
            "dialing_disabled",
            "Live dialing requires an external telephony/voice provider and is disabled.",
        )
    return {
        "node_id": node_id,
        "handling": handling,
        "test_share_pct": share_n,
        "live_dialing": False,
    }


def parse_deal_ids(payload, *, allow_many):
    if not isinstance(payload, dict):
        raise OpsError(400, "invalid", "Request body must be an object.")
    if payload.get("deal_id"):
        return [require_deal_id(payload.get("deal_id"))]
    raw = payload.get("deal_ids")
    if not allow_many or raw is None:
        raise OpsError(400, "invalid", "deal_id is required.")
    if not isinstance(raw, list) or not raw:
        raise OpsError(400, "invalid", "deal_ids must be a non-empty array.")
    if len(raw) > 200:
        raise OpsError(400, "invalid", "Too many deal ids.")
    out = []
    seen = set()
    for item in raw:
        deal_id = require_deal_id(item)
        if deal_id not in seen:
            seen.add(deal_id)
            out.append(deal_id)
    return out


def can_edit_config(role):
    return role in EDIT_ROLES
