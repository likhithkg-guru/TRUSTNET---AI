"""Safe schema initialisation / upgrade for SQLite.

`db.create_all()` creates missing tables but never alters existing ones. This helper adds any columns that
newer models define but an older database lacks (ALTER TABLE ... ADD COLUMN). It never drops or rewrites data.
"""
from sqlalchemy import inspect, text

from .db import db


def ensure_schema():
    db.create_all()
    insp = inspect(db.engine)
    added = []
    for table in db.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            coltype = col.type.compile(db.engine.dialect)
            default = ""
            if col.default is not None and getattr(col.default, "is_scalar", False):
                v = col.default.arg
                default = " DEFAULT " + (str(int(v)) if isinstance(v, bool) else
                                         (repr(v) if isinstance(v, str) else str(v)))
            elif not col.nullable:
                default = " DEFAULT 0" if "INT" in coltype.upper() or "BOOL" in coltype.upper() else " DEFAULT ''"
            with db.engine.begin() as conn:
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {coltype}{default}'))
            added.append(f"{table.name}.{col.name}")
    return added
