"""Deploying to hosts: component versions, revisions, jobs and the legacy takeover."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from . import catalog, render, secrets, state, versions
from .models import Host, Revision, Secret, Server, session
from .tunnels import AgentUnavailable
from .tunnels import manager as tunnels

router = APIRouter(prefix="/api")


def _host(db: Session, host_id: int) -> Host:
    host = db.get(Host, host_id)
    if not host:
        raise HTTPException(404, "host not found")
    return host


async def _agent(host: Host, method: str, path: str, **kwargs) -> dict:
    try:
        return await tunnels.request(host, method, path, **kwargs)
    except AgentUnavailable as error:
        raise HTTPException(502, str(error)) from error
    except httpx.HTTPStatusError as error:
        raise HTTPException(502, f"agent: {error.response.text}") from error


# ---------- versions ----------

def _version_view(db: Session) -> list[dict]:
    rows = state.version_rows(db)
    return [{"name": name, "title": c.get("title", name), "kind": c["kind"], "repo": c["repo"],
             "ref": rows[name].ref, "commit": rows[name].commit, "resolved_at": rows[name].resolved_at}
            for name, c in catalog.components().items()]


@router.get("/versions")
def list_versions(db: Session = Depends(session)):
    return {"components": _version_view(db), "image_tag": render.image_tag(state.versions(db))}


async def resolve_all(db: Session, force: bool = False) -> None:
    rows = state.version_rows(db)
    for name, row in rows.items():
        if row.commit and not force:
            continue
        try:
            row.commit = await versions.resolve(catalog.components()[name]["repo"], row.ref)
        except RuntimeError as error:
            raise HTTPException(502, f"{name}: {error}") from error
        row.resolved_at = datetime.now(timezone.utc)
        db.add(row)
    db.commit()


@router.post("/versions/resolve")
async def resolve_versions(db: Session = Depends(session)):
    """Re-resolve every ref (a branch may have moved)."""
    await resolve_all(db, force=True)
    return list_versions(db)


@router.get("/versions/{name}/available")
async def available_versions(name: str):
    component = catalog.components().get(name)
    if not component:
        raise HTTPException(404, "unknown component")
    try:
        return await versions.available(component["repo"])
    except RuntimeError as error:
        raise HTTPException(502, str(error)) from error


class RefBody(BaseModel):
    ref: str


@router.put("/versions/{name}")
async def set_version(name: str, body: RefBody, db: Session = Depends(session)):
    component = catalog.components().get(name)
    if not component or not body.ref.strip():
        raise HTTPException(422, "unknown component or empty ref")
    try:
        commit = await versions.resolve(component["repo"], body.ref.strip())
    except RuntimeError as error:
        raise HTTPException(422, str(error)) from error
    row = state.version_rows(db)[name]
    row.ref, row.commit, row.resolved_at = body.ref.strip(), commit, datetime.now(timezone.utc)
    db.add(row)
    db.commit()
    return list_versions(db)


# ---------- deployment ----------

@router.get("/hosts/{host_id}/deployment")
async def deployment(host_id: int, db: Session = Depends(session)):
    host = _host(db, host_id)
    tag = render.image_spec(state.versions(db))["tag"]
    last = db.exec(select(Revision).where(Revision.host_id == host_id).order_by(Revision.id.desc())).first()
    result = {"image_tag": tag, "last_revision": last.id if last else None}
    try:
        result["agent"] = await tunnels.request(host, "GET", "/deployment")
        result["image_built"] = (await tunnels.request(host, "GET", f"/images/{tag}"))["exists"]
    except (AgentUnavailable, httpx.HTTPError) as error:
        result["agent_error"] = str(error)
    return result


class DeployBody(BaseModel):
    policy: str = "when-empty"  # or "force"


async def _start_apply(db: Session, host: Host, files: dict[str, str], tag_versions: dict[str, str],
                       policy: str, summary: str) -> dict:
    if policy not in ("when-empty", "force"):
        raise HTTPException(422, "policy must be when-empty or force")
    image = render.image_spec(tag_versions)
    revision = Revision(host_id=host.id, created_at=datetime.now(timezone.utc), image_tag=image["tag"],
                        summary=summary, files_enc=secrets.encrypt(json.dumps({"files": files, "versions": tag_versions})))
    db.add(revision)
    db.commit()
    db.refresh(revision)
    job = await _agent(host, "POST", "/apply", json={"files": files, "revision": str(revision.id), "policy": policy,
                                                     "image": image}, timeout=60)
    revision.job_id = job["id"]
    db.add(revision)
    db.commit()
    return {"revision": revision.id, "job": job}


@router.post("/hosts/{host_id}/deploy")
async def deploy(host_id: int, body: DeployBody, db: Session = Depends(session)):
    host = _host(db, host_id)
    await resolve_all(db)
    spec = state.host_spec(db, host)
    missing = [f"{s.name}: {n}" for s in spec.servers if s.enabled
               for n in render.secret_names_for(s) if n in ("rcon_password",) and not s.secrets.get(n)]
    if missing:
        raise HTTPException(409, "set these passwords first (Passwords tab or Import passwords): " + ", ".join(missing))
    files = render.bundle(spec)
    changed = [f["path"] for f in await _diff(host, files) if f["status"] != "same"]
    summary = f"{len(changed)} file(s) changed" if changed else "no file changes"
    result = await _start_apply(db, host, files, spec.versions, body.policy, summary)
    from .files_api import sync_demo_upload

    try:  # g_demo_hostname may have changed: keep the upload prefixes in step
        await sync_demo_upload(db, host)
    except HTTPException as error:
        result["warning"] = f"demo upload not updated: {error.detail}"
    return result


async def _diff(host: Host, files: dict[str, str]) -> list[dict]:
    from .api import diff_files

    try:
        actual = (await tunnels.request(host, "GET", "/files", timeout=60))["files"]
    except (AgentUnavailable, httpx.HTTPError):
        actual = {}
    return diff_files(files, actual)


@router.get("/hosts/{host_id}/jobs/{job_id}")
async def job(host_id: int, job_id: str, db: Session = Depends(session)):
    host = _host(db, host_id)
    view = await _agent(host, "GET", f"/jobs/{job_id}")
    if view["status"] != "running":
        revision = db.exec(select(Revision).where(Revision.job_id == job_id)).first()
        if revision and revision.status != view["status"]:
            revision.status = view["status"]
            db.add(revision)
            db.commit()
    return view


@router.get("/hosts/{host_id}/revisions")
def revisions(host_id: int, db: Session = Depends(session)):
    rows = db.exec(select(Revision).where(Revision.host_id == host_id).order_by(Revision.id.desc()).limit(30)).all()
    return [{"id": r.id, "created_at": r.created_at, "image_tag": r.image_tag, "summary": r.summary, "status": r.status}
            for r in rows]


@router.post("/hosts/{host_id}/revisions/{revision_id}/redeploy")
async def redeploy(host_id: int, revision_id: int, body: DeployBody, db: Session = Depends(session)):
    """Roll back (or forward) to the exact files and image of an earlier revision.
    Panel settings are not changed, so Deploy will show the difference afterwards."""
    host = _host(db, host_id)
    old = db.get(Revision, revision_id)
    if not old or old.host_id != host_id:
        raise HTTPException(404, "revision not found")
    data = json.loads(secrets.decrypt(old.files_enc))
    return await _start_apply(db, host, data["files"], data["versions"], body.policy, f"redeploy of revision {old.id}")


@router.post("/hosts/{host_id}/converge")
async def converge(host_id: int, body: DeployBody, db: Session = Depends(session)):
    """Restart deferred servers now (force) or re-check them (when-empty)."""
    return await _agent(_host(db, host_id), "POST", "/converge", json={"policy": body.policy})


# ---------- legacy takeover ----------

@router.get("/hosts/{host_id}/legacy")
async def legacy(host_id: int, db: Session = Depends(session)):
    host = _host(db, host_id)
    data = await _agent(host, "GET", "/legacy")
    ours = {s.name for s in db.exec(select(Server).where(Server.host_id == host_id)).all()}
    for item in data["servers"]:
        item["in_panel"] = item["name"] in ours
    return data


@router.post("/hosts/{host_id}/legacy/secrets")
async def import_legacy_secrets(host_id: int, db: Session = Depends(session)):
    """Copy passwords and q2stats settings from the legacy servers into the panel."""
    host = _host(db, host_id)
    found = (await _agent(host, "GET", "/legacy/secrets", timeout=60))["servers"]
    imported = {}
    for server in db.exec(select(Server).where(Server.host_id == host_id)).all():
        values = found.get(server.name)
        if not values:
            continue
        allowed = render.secret_names_for(state.server_spec(db, server))
        names = []
        for name, value in values.items():
            if name not in allowed or '"' in value:
                continue
            row = db.exec(select(Secret).where(Secret.server_id == server.id, Secret.name == name)).first()
            row = row or Secret(server_id=server.id, name=name, value_enc="")
            row.value_enc = secrets.encrypt(value)
            db.add(row)
            names.append(name)
        imported[server.name] = sorted(names)
    db.commit()
    return {"imported": imported, "not_in_panel": sorted(set(found) - set(imported))}


class NamesBody(BaseModel):
    names: list[str]


@router.post("/hosts/{host_id}/legacy/takeover")
async def takeover(host_id: int, body: NamesBody, db: Session = Depends(session)):
    return await _agent(_host(db, host_id), "POST", "/legacy/takeover", json=body.model_dump())


@router.post("/hosts/{host_id}/legacy/giveback")
async def giveback(host_id: int, body: NamesBody, db: Session = Depends(session)):
    return await _agent(_host(db, host_id), "POST", "/legacy/giveback", json=body.model_dump())
