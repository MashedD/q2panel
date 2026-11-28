"""Resolve component refs (tags, branches, commits) to commits with `git ls-remote`."""
from __future__ import annotations

import asyncio
import os
import re

COMMIT = re.compile(r"^[0-9a-f]{40}$")


async def ls_remote(repo: str, *patterns: str) -> dict[str, str]:
    """ref name -> commit; annotated tags are peeled to the commit they point at."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    process = await asyncio.create_subprocess_exec(
        "git", "ls-remote", repo, *patterns, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env)
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=30)
    except asyncio.TimeoutError:
        process.kill()
        raise RuntimeError(f"git ls-remote {repo} timed out")
    if process.returncode != 0:
        raise RuntimeError(f"git ls-remote {repo} failed: {err.decode().strip()}")
    refs: dict[str, str] = {}
    for line in out.decode().splitlines():
        commit, name = line.split("\t", 1)
        if name.endswith("^{}"):
            refs[name[:-3]] = commit  # peeled tag wins
        else:
            refs.setdefault(name, commit)
    return refs


async def resolve(repo: str, ref: str) -> str:
    if COMMIT.fullmatch(ref):
        return ref
    # Glob patterns also return the peeled "^{}" lines, so annotated tags resolve
    # to their commit rather than to the tag object.
    refs = await ls_remote(repo, "refs/tags/*", "refs/heads/*")
    for name in (f"refs/tags/{ref}", f"refs/heads/{ref}"):
        if name in refs:
            return refs[name]
    if re.fullmatch(r"[0-9a-f]{7,39}", ref):
        raise RuntimeError(f"{ref} looks like a short commit; use the full 40-character commit id")
    raise RuntimeError(f"{ref} not found in {repo}")


def _version_key(tag: str) -> tuple:
    return tuple(int(p) if p.isdigit() else -1 for p in re.split(r"[.\-]", tag.lstrip("v")))


async def available(repo: str) -> dict:
    """Release tags (newest first) and branch heads."""
    refs = await ls_remote(repo, "refs/tags/*", "refs/heads/*")
    tags = sorted((n[10:] for n in refs if n.startswith("refs/tags/")), key=_version_key, reverse=True)
    branches = sorted(n[11:] for n in refs if n.startswith("refs/heads/"))
    return {"tags": [{"name": t, "commit": refs[f"refs/tags/{t}"]} for t in tags[:15]],
            "branches": [{"name": b, "commit": refs[f"refs/heads/{b}"]} for b in branches]}
