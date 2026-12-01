"""Declarative operation table: one definition per studio capability, exposed to the CLI (``artstudio char3d ...``),
the HTTP API (``GET /api/ops``, ``POST /api/ops/<name>``) and — next phase — MCP tools, so the three never drift.

Each Op lists typed params; ``human_only`` ops (approvals) are refused unless the caller is a human: the web UI,
or the CLI with ``--i-am-human``. MCP will never expose them.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .util import StudioError


@dataclass
class Param:
    name: str
    type: str = "str"          # str | int | bool | json | list | path
    required: bool = False
    help: str = ""
    choices: tuple | None = None
    default: Any = None
    human_only: bool = False   # setting this param (truthy) is a human decision


@dataclass
class Op:
    name: str
    cli: tuple[str, str]       # (group, command): artstudio <group> <command>
    summary: str
    params: list[Param]
    handler: Callable[..., Any]
    human_only: bool = False
    mcp: bool = True
    tags: tuple = field(default_factory=tuple)


def _c3(s):
    return s.char3d


P_PROJECT = Param("project", required=True, help="project id")
P_CHAR = Param("character", required=True, help="character id")

OPS: list[Op] = [
    Op("system_health", ("char3d", "health"), "Blender / ComfyUI (+ models) / scipy readiness for the 3D pipeline, with fixes.",
       [Param("skip_models", "bool", help="do not query ComfyUI for model files")],
       lambda s, a: _c3(s).health(check_models=not a.get("skip_models"))),
    Op("char3d_create", ("char3d", "create"), "Create a character with a 3D pipeline from a concept image.",
       [P_PROJECT, Param("name", required=True, help="character name"),
        Param("concept", "path", required=True, help="concept image (also the palette source)"),
        Param("weapon", choices=("staff", "bow", "greatsword"), default="staff"),
        Param("attack_style", choices=("staff_strike", "quick_cast", "none"), default="quick_cast",
              help="staff only: quick_cast reuses Cast_Spell; staff_strike is not implemented yet; none = no attack"),
        Param("grade", choices=("chibi", "witch", "knight", "archer"), default="witch", help="albedo grading profile"),
        Param("palette_profile", choices=("witch", "knight", "archer"), default="witch"),
        Param("actions", "list", help="subset of idle walk attack cast hit death (idle + walk always included)"),
        Param("manual", "bool", help="do not auto-continue deterministic steps after inputs / approvals"),
        Param("character", help="use an existing character id instead of creating one")],
       lambda s, a: _c3(s).create(a["project"], a["name"], Path(a["concept"]), actions=a.get("actions"),
                                  weapon=a.get("weapon") or "staff", attack_style=a.get("attack_style") or "quick_cast",
                                  grade=a.get("grade") or "witch", palette_profile=a.get("palette_profile") or "witch",
                                  auto_continue=not a.get("manual"), character_id=a.get("character"))),
    Op("char3d_status", ("char3d", "status"), "Pipeline nodes, statuses and what it is waiting for.",
       [P_PROJECT, P_CHAR], lambda s, a: _c3(s).status(a["project"], a["character"])),
    Op("char3d_submit", ("char3d", "submit"),
       "Submit the clean A-pose four-view sheet (Front/Left/Back/Right, no black outlines) + standalone weapon image.",
       [P_PROJECT, P_CHAR, Param("sheet", "path", required=True), Param("weapon", "path", required=True),
        Param("note", default=""), Param("source", default="agent", help="agent | upload | codex"),
        Param("test_fixture", "bool", help="mark the inputs as test fixtures (never art)")],
       lambda s, a: _c3(s).submit(a["project"], a["character"], "fourview",
                                  {"sheet": Path(a["sheet"]), "weapon": Path(a["weapon"])}, a.get("note") or "",
                                  a.get("source") or "agent", bool(a.get("test_fixture")))),
    Op("char3d_run", ("char3d", "run"), "Run ready steps until the pipeline waits for an input, a review or a failure.",
       [P_PROJECT, P_CHAR, Param("wait", "bool", help="run in this process instead of queueing a job")],
       lambda s, a: (_c3(s).run(a["project"], a["character"]) if a.get("wait") else
                     s.jobs.submit("char3d_run", {"character_id": a["character"]}, project_id=a["project"],
                                   label=f"3D pipeline {a['character']}"))),
    Op("char3d_rerun", ("char3d", "rerun"), "Rerun one node with parameter overrides; everything downstream becomes stale.",
       [P_PROJECT, P_CHAR, Param("node", required=True, help="e.g. slice, model3d, build, anim_walk, sync"),
        Param("params", "json", help='overrides, e.g. {"slot_order":"front,right,back,left"} or {"pixel_amp":2.4}'),
        Param("no_run", "bool", help="only mark the node; do not queue a run")],
       lambda s, a: _c3(s).rerun(a["project"], a["character"], a["node"], a.get("params"), run=not a.get("no_run"))),
    Op("char3d_set_profile", ("char3d", "profile"), "Update the character profile (weapon, attack_style, grade, rig...).",
       [P_PROJECT, P_CHAR, Param("patch", "json", required=True)],
       lambda s, a: _c3(s).set_profile(a["project"], a["character"], a["patch"])),
    Op("review_queue", ("char3d", "queue"), "Gates waiting for a human (awaiting_review) or reworks for the agent (rejected).",
       [Param("project"), Param("status", choices=("awaiting_review", "rejected", "all"), default="awaiting_review")],
       lambda s, a: _c3(s).review_queue(a.get("project"), a.get("status") or "awaiting_review")),
    Op("review_get", ("char3d", "show"), "What a gate shows (output files, auto-checks) and its review history.",
       [P_PROJECT, P_CHAR, Param("gate", required=True)],
       lambda s, a: _c3(s).review_get(a["project"], a["character"], a["gate"])),
    Op("char3d_review", ("char3d", "review"), "Approve or rework a gate (HUMAN ONLY).",
       [P_PROJECT, P_CHAR, Param("gate", required=True), Param("decision", required=True, choices=("approved", "rejected")),
        Param("reasons", "list", help="reason codes, e.g. clipping silhouette:left"), Param("note", default=""),
        Param("annotations", "json", help='[{"x":0.4,"y":0.2,"direction":"left","frame":3,"note":"..."}]')],
       lambda s, a: _c3(s).review(a["project"], a["character"], a["gate"], a["decision"], a.get("reasons"),
                                  a.get("note") or "", a.get("annotations")),
       human_only=True, mcp=False),
]
# ---------------------------------------------------------------- asset manager (P2)
def _src():
    from .assets import sources
    return sources


def _sources(s, a):
    from .assets import sources as src
    lst = src.sources(s.cfg, mounted_only=not a.get("all"))
    out = {"sources": [x.describe() for x in lst]}
    if a.get("all"):
        out["unrecognised"] = src.unrecognised(s.cfg)
        out["not_installed"] = src.not_installed(s.cfg)
    return out


def _search(s, a):
    from .assets import index
    return index.search(s, a.get("project"), tags=a.get("tags"), type=a.get("type"), source=a.get("source"),
                        character=a.get("character"), status=a.get("status"), ownership=a.get("ownership"),
                        query=a.get("query"), include_source_items=bool(a.get("source_items")), limit=a.get("limit") or 200)


def _asset_get(s, a):
    from .assets import index
    x = s.ws.get_asset(a["project"], a["asset"])
    return {"summary": index.summary(x), "manifest": x, "dir": str(s.ws.asset_dir(a["project"], a["asset"]))}


OPS += [
    Op("source_list", ("assets", "sources"), "Mounted asset sources under assets_local (licence, adapter, item count).",
       [Param("all", "bool", help="also list known sources that are not mounted, with install hints")], _sources),
    Op("source_templates", ("assets", "templates"), "Descriptor templates (known packs) and adapter help for writing source.json.",
       [], lambda s, a: {"templates": _src().templates(),
                         "adapters": _src().adapters_help()}),
    Op("source_apply_template", ("assets", "use-template"),
       "Unrecognised folder → write the matching template as its source.json (HUMAN ONLY).",
       [Param("folder", required=True, help="folder key from `assets sources --all`, e.g. packs/tiny-rpg"),
        Param("template", help="template id (default: the one that matches)"), Param("overwrite", "bool")],
       lambda s, a: _src().apply_template(
           a["folder"], a.get("template"), s.cfg, bool(a.get("overwrite"))), human_only=True, mcp=False),
    Op("source_create", ("assets", "describe"),
       "Unrecognised folder → save a hand-written source.json after checking the adapter reads it (HUMAN ONLY).",
       [Param("folder", required=True), Param("descriptor", "json", required=True,
                                               help='{"id","title","adapter","license","redistributable","config":{...}}'),
        Param("overwrite", "bool")],
       lambda s, a: _src().write_descriptor(
           a["folder"], a["descriptor"], s.cfg, bool(a.get("overwrite"))), human_only=True, mcp=False),
    Op("source_ignore", ("assets", "ignore"), "Unrecognised folder → ignore it (or --undo) (HUMAN ONLY).",
       [Param("folder", required=True), Param("undo", "bool")],
       lambda s, a: _src().ignore_folder(
           a["folder"], s.cfg, bool(a.get("undo"))), human_only=True, mcp=False),
    Op("asset_search", ("assets", "search"), "Search owned + linked assets by tags / type / source / character / status.",
       [Param("project"), Param("tags", "list", help="every tag must match (English)"), Param("type"), Param("source"),
        Param("character"), Param("status"), Param("ownership", choices=("owned", "linked")), Param("query"),
        Param("source_items", "bool", help="also list items of mounted sources not added to the project yet"),
        Param("limit", "int")], _search),
    Op("asset_get", ("assets", "show"), "One asset: summary, full manifest and its folder.",
       [P_PROJECT, Param("asset", required=True)], _asset_get),
    Op("asset_link", ("assets", "link"), "Add mounted source items to a project as linked assets (no frames copied).",
       [P_PROJECT, Param("source", required=True), Param("items", "list"), Param("tags", "list"), Param("query"),
        Param("options", "json"), Param("copy", "bool", help="owned copy instead (redistributable sources only)")],
       lambda s, a: s.import_pack(a["project"], a["source"], a.get("items"), tags=a.get("tags"), query=a.get("query"),
                                  options=a.get("options"), link=not a.get("copy"))),
    Op("asset_fork", ("assets", "fork"), "Editable owned copy of a linked asset (records derived_from).",
       [P_PROJECT, Param("asset", required=True), Param("name")],
       lambda s, a: s.fork_asset(a["project"], a["asset"], a.get("name"))),
    Op("assets_migrate_links", ("assets", "migrate"),
       "Turn pack items copied into a project (before 0.10) into links; copied frames go to the workspace trash. "
       "Without --confirm only reports. HUMAN ONLY with --confirm.",
       [P_PROJECT, Param("confirm", "bool", human_only=True)],
       lambda s, a: s.migrate_pack_links(a["project"], bool(a.get("confirm")))),
]
BY_NAME = {o.name: o for o in OPS}


def coerce(op: Op, raw: dict) -> dict:
    """Validate/convert raw values (strings from argv or JSON from HTTP) into handler arguments."""
    out = {}
    for p in op.params:
        v = raw.get(p.name)
        if v is None or v == "" or v == []:
            if p.required:
                raise StudioError(f"Missing parameter: {p.name}", code="bad_request")
            if p.default is not None:
                out[p.name] = p.default
            continue
        if p.type == "int":
            v = int(v)
        elif p.type == "list" and isinstance(v, list) and len(v) == 1 and isinstance(v[0], str) and "," in v[0]:
            v = [x for x in v[0].split(",") if x]
        elif p.type == "bool":
            v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
        elif p.type == "json" and isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                raise StudioError(f"{p.name} must be JSON", code="bad_request") from None
        elif p.type == "list" and isinstance(v, str):
            v = [x for x in v.replace(",", " ").split() if x]
        if p.choices and v not in p.choices:
            raise StudioError(f"{p.name} must be one of {list(p.choices)}", code="bad_request")
        out[p.name] = v
    return out


def call(studio, name: str, raw: dict, *, human: bool = False):
    op = BY_NAME.get(name)
    if not op:
        raise StudioError(f"Unknown operation {name}", code="bad_request")
    if op.human_only and not human:
        raise StudioError(f"{name} is a human decision (use the studio UI, or the CLI with --i-am-human)",
                          code="human_only")
    args = coerce(op, raw)
    for p in op.params:
        if p.human_only and args.get(p.name) and not human:
            raise StudioError(f"{name} --{p.name} is a human decision (studio UI, or the CLI with --i-am-human)",
                              code="human_only")
    return op.handler(studio, args)


def describe(include_human: bool = True) -> list[dict]:
    return [{"name": o.name, "cli": " ".join(o.cli), "summary": o.summary, "human_only": o.human_only, "mcp": o.mcp,
             "params": [{"name": p.name, "type": p.type, "required": p.required, "help": p.help, "human_only": p.human_only,
                         **({"choices": list(p.choices)} if p.choices else {}),
                         **({"default": p.default} if p.default is not None else {})} for p in o.params]}
            for o in OPS if include_human or not o.human_only]


def add_cli(sub) -> None:
    """Add `<group> <command>` subparsers for every op (argparse)."""
    groups: dict[str, Any] = {}
    for op in OPS:
        g, cmd = op.cli
        if g not in groups:
            gp = sub.add_parser(g, help={"char3d": "3D character pipeline (concept -> 3D -> sprites) with review gates",
                                         "assets": "asset manager: mounted sources, owned + linked assets"}.get(g, g))
            groups[g] = gp.add_subparsers(dest="op_cmd", required=True)
        sp = groups[g].add_parser(cmd, help=op.summary, description=op.summary)
        sp.set_defaults(op_name=op.name)
        for p in op.params:
            flag = "--" + p.name.replace("_", "-")
            kw = {"dest": "op_" + p.name, "help": p.help or None}
            if p.type == "bool":
                sp.add_argument(flag, action="store_true", **kw)
            elif p.type == "list":
                sp.add_argument(flag, nargs="*", **kw)
            else:
                sp.add_argument(flag, required=p.required, choices=p.choices, **kw)
        if op.human_only or any(p.human_only for p in op.params):
            sp.add_argument("--i-am-human", action="store_true", dest="op_human",
                            help="confirm that a person made this decision (agents must not set this)")


def run_cli(studio, args) -> Any:
    raw = {k[3:]: v for k, v in vars(args).items() if k.startswith("op_") and k not in ("op_name", "op_cmd", "op_human")}
    return call(studio, args.op_name, raw, human=bool(getattr(args, "op_human", False)))
