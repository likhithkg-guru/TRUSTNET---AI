from flask import Blueprint, jsonify, render_template, request

from modules.relationship_graph import build_graph, DISCLAIMER
from .helpers import sid

bp = Blueprint("graph", __name__)


@bp.get("/api/graph")
@bp.get("/graph")
def graph_page():
    return render_template("graph.html", page="graph", disclaimer=DISCLAIMER)


@bp.get("/api/graph/data")
def graph_data():
    return jsonify(ok=True, **build_graph(sid(), include_unshared=request.args.get("all") == "1",
                                          include_evidence=request.args.get("evidence") == "1"))
