from flask import abort, request, session

from database.db import db
from database.models import Incident


def sid():
    return session.get("sid")


def get_incident_or_404(incident_id, write=False):
    """Demo incidents are readable by everyone (read-only); private incidents only by the creating session."""
    inc = db.session.get(Incident, incident_id)
    if not inc:
        abort(404, "Incident not found.")
    if inc.is_demo:
        if write:
            abort(403, "Synthetic demo incidents are read-only.")
        return inc
    if inc.owner_sid != sid():
        abort(404, "Incident not found.")
    return inc


def json_body():
    return request.get_json(silent=True) or {}
