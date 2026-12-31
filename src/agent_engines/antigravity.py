"""Antigravity CLI (`agy`) as a standalone one-shot driver (host.OneShotDriver): one headless stream-json turn with
read-only permissions (scoped git metadata reads; commands, writes, network and MCP tools denied), and the reply read
back from its result event. agy takes no system prompt of its own here, so a spec's system prompt and JSON Schema go
into the message."""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
from typing import Any

from . import limits as recognise
from . import wording
from .caps import CAPS
from .cloudreceipts import linked
from .git import GIT_SAFE
from .host import AskResult, Completed, Host, Invocation, LocalHost, SessionSpec, ask
from .oneshot import add_structured, checked, message

EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "ultra": "max", "max": "max"}
MODEL_EFFORT = re.compile(r"-(?:none|low|medium|high|xhigh|max)$")
SIGNATURES = wording.SIGNATURES["antigravity"]  # agy's limit wording (wording.py)


GIT_RUNS_PROGRAMS = ("hooks", "config", "config.worktree")  # in a git folder: what makes git run a program
GIT_READ_DENY_PARTS = ("config", "config.worktree")  # may hold embedded remote credentials/tokens
# Valid agy permission action(target) rules (agy 1.6.x ignores bare names like "read_file" or "*").
# Keep legacy write(*)/edit(*) alongside write_file(*) so writes, edits, commands, URLs and MCP tools stay denied.
DECIDER_DENY_ACTIONS = ("command(*)", "write_file(*)", "write(*)", "edit(*)", "read_url(*)", "execute_url(*)", "mcp(*)")
READ_ONLY_DENY_ACTIONS = (
    "write_file(*)",
    "write(*)",
    "edit(*)",
)  # a read-only run (a review, plan mode): no file writes
PROMPT_ONLY_DENY_ACTIONS = ("read_file(*)", *DECIDER_DENY_ACTIONS)


def git_dirs(cwd: str) -> list[str]:
    """The git folders a thread's folder commits into: its own (.git, or .git/worktrees/<name> for a worktree) and the
    repository's shared one, as absolute paths with forward slashes; [] when the folder is no git repository."""
    if not cwd or not pathlib.Path(cwd).is_dir():
        return []
    try:
        r = subprocess.run(
            ["git", "-C", cwd, *GIT_SAFE, "rev-parse", "--absolute-git-dir", "--git-common-dir"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    lines = [x.strip() for x in r.stdout.splitlines() if x.strip()] if r.returncode == 0 else []
    out: list[str] = []
    for x in lines[:2]:
        p = pathlib.Path(x) if pathlib.Path(x).is_absolute() else pathlib.Path(cwd) / x
        s = str(p.resolve()).replace("\\", "/")
        if s not in out:
            out.append(s)
    return out


def _trusted_gitdir(dotgit: pathlib.Path, gdir: pathlib.Path) -> str:
    """What the folder a .git file names is, when git itself made it so: "worktree" when it is <common>/worktrees/<name>
    and its own gitdir file names this .git file back; "submodule" when it is inside the .git/modules folder of a
    repository above this one; '' for anything else (a .git file anybody can write must not open an unrelated folder)."""
    if not gdir.is_dir() or linked(gdir):
        return ""
    back = gdir / "gitdir"
    # git keeps a worktree's folder in <repository>/.git/worktrees/<name>: a worktrees/<name> folder anywhere else (one
    # inside the repository's own files, say) would grant its parent, the repository root, to every read
    if (
        gdir.parent.name == "worktrees"
        and gdir.parent.parent.name == ".git"
        and not linked(gdir.parent)
        and not linked(gdir.parent.parent)
        and back.is_file()
    ):
        try:
            named = pathlib.Path(back.read_text(encoding="utf-8", errors="replace").strip())
            named = named if named.is_absolute() else gdir / named  # worktree.useRelativePaths
            if named.resolve() == dotgit.resolve():
                return "worktree"
        except OSError:
            return ""
    for above in dotgit.parent.parents:
        modules = above / ".git" / "modules"
        try:
            if (
                modules.is_dir()
                and not linked(above / ".git")  # a symlink, junction or reparse point that points elsewhere: no grant
                and not linked(modules)
                and gdir.is_relative_to(modules.resolve())
            ):
                return "submodule"
        except OSError:
            continue
    return ""


def _git_read_targets(cwd: str) -> tuple[list[str], list[str]]:
    """Scoped read_file(<path>) allow/deny rules for a repository's git metadata (HEAD, refs, logs), resolved directly
    on disk without spawning git. Ordinary workspace files are already readable via trustedWorkspaces without granting
    broad read_file(<cwd>), which would weaken agy's built-in secret/credential protections."""
    if not cwd:
        return [], []
    try:
        here = pathlib.Path(cwd).resolve()
    except OSError:
        return [], []
    if not here.is_dir():
        return [], []
    allow: list[str] = []
    dirs: list[str] = []
    for parent in (here, *here.parents):
        dotgit = parent / ".git"
        if (dotgit.is_dir() or dotgit.is_file()) and linked(dotgit):
            break  # a .git folder or file that is a symlink, junction or reparse point: no grant
        if dotgit.is_dir():
            try:
                dirs.append(str(dotgit.resolve()).replace("\\", "/"))
            except OSError:
                pass
            break
        if dotgit.is_file():
            allow.append(f"read_file({str(dotgit).replace(chr(92), '/')})")
            try:
                lines = dotgit.read_text(encoding="utf-8", errors="replace").splitlines()
                first = lines[0].strip() if lines else ""
            except OSError:
                first = ""
            if first.lower().startswith("gitdir:"):
                raw = first.split(":", 1)[1].strip()
                gdir = pathlib.Path(raw)
                if not gdir.is_absolute():
                    gdir = parent / gdir
                try:
                    gdir_res = gdir.resolve()
                except OSError:
                    break
                kind = _trusted_gitdir(dotgit, gdir_res)
                if not kind:
                    break  # a .git file naming a folder that is no worktree or submodule of it: no grant
                dirs.append(str(gdir_res).replace("\\", "/"))
                commondir_file = gdir_res / "commondir"
                if kind == "worktree" and commondir_file.is_file():
                    try:
                        raw_common = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
                    except OSError:
                        raw_common = ""
                    if raw_common:
                        cdir = pathlib.Path(raw_common)
                        if not cdir.is_absolute():
                            cdir = gdir_res / cdir
                        try:
                            cdir_res = cdir.resolve()
                            # a worktree's shared folder is the one that holds it (<common>/worktrees/<name>)
                            cdir_s = str(cdir_res).replace("\\", "/")
                            if cdir_res == gdir_res.parent.parent and cdir_s not in dirs:
                                dirs.append(cdir_s)
                        except OSError:
                            pass
            break
    for d in dirs:
        rule = f"read_file({d})"
        if rule not in allow:
            allow.append(rule)
    deny = [f"read_file({d}/{part})" for d in dirs for part in GIT_READ_DENY_PARTS]
    return allow, deny


def decider_permissions(cwd: str) -> dict[str, list[str]]:
    """Read-only agy session permissions for decider calls: allow scoped git metadata reads inside the thread's
    repository/worktree while keeping commands, writes, edits, network/MCP tools, git configs and secret files denied."""
    allow, git_deny = _git_read_targets(cwd)
    return {"allow": allow, "deny": [*DECIDER_DENY_ACTIONS, *git_deny]}


class Antigravity:
    caps = CAPS["antigravity"]

    DECIDER_PREFIX = (
        "Do not run shell commands or modify files; reply directly from the prompt (or read-only file "
        "inspection if needed).\n\n"
    )

    def invocation(self, spec: SessionSpec, host: Host) -> Invocation:
        """One headless agy stream-json turn with read-only permissions, the prompt as one user line on stdin. A spec
        with a session_id resumes that conversation; a spec without a model leaves agy its own model and effort."""
        checked(session_id=spec.session_id, model=spec.model)
        exe = host.which("agy")
        if not exe:
            raise RuntimeError("agy (the Antigravity CLI) was not found on this PC")
        settings: dict[str, Any] = {"permissions": decider_permissions(spec.cwd)}
        if spec.cwd:
            settings["trustedWorkspaces"] = [spec.cwd]
        argv = [
            exe,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--disable-slash-commands",
            *(["--conversation", spec.session_id] if spec.session_id else []),
            *(["--model", spec.model] if spec.model else []),
            # agy's own model with its own effort; a slug that ends in its effort takes none
            *(
                ["--effort", EFFORT.get(spec.effort, "low")]
                if spec.model and not MODEL_EFFORT.search(spec.model)
                else []
            ),
            "--settings",
            json.dumps(settings),
            "-p=",
        ]
        text = self.DECIDER_PREFIX + message(spec.prompt, spec.system_prompt, spec.json_schema)
        line = json.dumps({"event": "user", "message": {"content": text}})
        return Invocation(argv, spec.cwd, stdin=line + "\n", timeout=spec.timeout)

    def reply(self, spec: SessionSpec, done: Completed) -> AskResult:
        """The reply from agy's stream-json result event: its response, or its error read as a usage limit or an
        account notice when it is one (denied actions say which)."""
        err_text = ""
        for raw in (done.stdout or "").splitlines():
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(ev, dict) or ev.get("event") != "result":
                continue
            body = ev.get("result")
            body = body if isinstance(body, dict) else {}
            if body.get("status", "SUCCESS") == "SUCCESS":
                resp = str(body.get("response") or "")
                if resp.strip():
                    info: dict[str, Any] = {}
                    add_structured(info, resp, spec.json_schema)
                    return AskResult(resp, info)
                denied = body.get("denied_actions") or []
                denied = denied if isinstance(denied, list) else [denied]
                err_text = str(body.get("error") or (f"denied actions: {denied}" if denied else ""))
            else:
                err_text = str(body.get("error") or body.get("response") or "")
        err_text = (err_text or (done.stderr or "")).strip()
        sig = recognise.classify("antigravity", err_text) if err_text else {}
        if sig.get("kind") in ("limit", "quota"):
            return AskResult("", {"usage_limit": sig.get("when") or "unknown time", "error": "usage limit"})
        if sig:
            return AskResult("", {"error": err_text[:300], "account": sig["kind"]})
        if err_text:
            return AskResult("", {"error": err_text[:300]})
        if done.returncode:
            return AskResult("", {"error": f"exit {done.returncode}"})
        return AskResult("", {"error": "Antigravity gave no answer"})

    def ask(
        self, prompt: str, cwd: str, *, effort: str = "low", model: str = "", host: Host | None = None
    ) -> tuple[str, dict[str, Any]]:
        """The read-only one-shot call as (reply, info), through host (a LocalHost when none is given)."""
        spec = SessionSpec(prompt=prompt, cwd=cwd, model=model, effort=effort)
        return ask(self, spec, host if host is not None else LocalHost()).pair()


ENGINE = Antigravity()
