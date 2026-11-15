"""Jobs: kb's work that outlasts a request (kb add of a web page, datalad get of a file), each a process of
its own, detached, with its output and exit status in files under ``~/.cache/wckb/browser/jobs/``.

A job survives whatever started it (the browser add-on's background page, its native host, a request to
kb web), and anyone can see how it went: :func:`all_jobs` and :meth:`Job.state`.  The exit status is
written last; its file marks the end.
"""

import json
import os
import secrets as pysecrets
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

#: A job without a result after this long is taken as lost.
JOB_LIMIT = 24 * 3600
#: Jobs kept (their files) this long.
JOB_KEEP = 7 * 24 * 3600
#: What a job's process does not inherit: the request names the store, not the shell.
DROPPED_ENV = ("KB_ROOT", "KB_CONTEXT", "KB_COAUTHOR")
#: Runs the command, keeping its output and then its exit status (the status last: it marks the end).
_RUNNER = 'out=$1 err=$2 rc=$3; shift 3; "$@" >"$out" 2>"$err"; echo $? >"$rc.tmp"; mv "$rc.tmp" "$rc"'
#: What each kind of job is, for messages.
KINDS = {"add": "the add", "get": "datalad get"}


def jobs_dir() -> Path:
    from .config import cache_home
    return cache_home() / "browser" / "jobs"


@dataclass
class Job:
    """A job: KIND add (URL, MODE, TARGET) or get (SOURCE item, PATH in it), for the store in STORE."""
    id: str
    url: str
    context: str
    mode: str
    argv: list[str]
    started: float
    pid: int | None = None
    target: str | None = None
    store: str | None = None        # the store's directory
    kind: str = "add"
    source: str | None = None
    path: str | None = None

    @property
    def base(self) -> Path:
        return jobs_dir() / self.id

    def save(self) -> None:
        data = {k: v for k, v in self.__dict__.items() if not k.startswith("_")}
        self.base.with_suffix(".json").write_text(json.dumps(data, indent=1) + "\n")

    @classmethod
    def load(cls, path: Path) -> "Job | None":
        try:
            return cls(**json.loads(path.read_text()))
        except (OSError, ValueError, TypeError):
            return None

    def _alive(self) -> bool:
        if not self.pid:
            return False
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def state(self) -> dict:
        """The job as people see it: state running, done or failed, with the item added or the error."""
        out = {"id": self.id, "kind": self.kind, "url": self.url, "context": self.context, "mode": self.mode,
               "started": self.started, "target": self.target, "store": self.store, "source": self.source,
               "path": self.path}
        what = KINDS.get(self.kind, self.kind)
        rc = self.base.with_suffix(".rc")
        if not rc.exists():
            if self._alive() and time.time() - self.started < JOB_LIMIT:
                return out | {"state": "running"}
            return out | {"state": "failed", "error": f"{what} stopped without a result"}
        code = rc.read_text().strip()
        if code == "0":
            if self.kind != "add":
                return out | {"state": "done"}
            try:
                item = json.loads(self.base.with_suffix(".out").read_text())
                return out | {"state": "done", "item": item.get("id"), "title": item.get("title")}
            except (OSError, ValueError):
                return out | {"state": "done"}
        lines = []
        for name in (".err", ".out"):
            f = self.base.with_suffix(name)
            lines += [x.strip() for x in (f.read_text(errors="replace").splitlines() if f.exists() else [])]
        lines = [x for x in lines if x and not x.startswith("Usage:")]
        why = next((x for x in reversed(lines) if "error" in x.lower() or "fail" in x.lower()), None)
        why = why or (lines[-1] if lines else f"{what} ended with status {code}")
        return out | {"state": "failed", "error": why.removeprefix("Error: ")}


def all_jobs(store: Path | str | None = None) -> list[Job]:
    """The jobs kept, oldest first; with STORE, those for the store in that directory."""
    d = jobs_dir()
    jobs = [j for j in (Job.load(p) for p in d.glob("*.json")) if j] if d.is_dir() else []
    if store is not None:
        jobs = [j for j in jobs if j.store == str(store)]
    return sorted(jobs, key=lambda j: j.started)


def running(store: Path | str, kind: str, **match) -> list[Job]:
    """The jobs of KIND for STORE still running whose fields are as MATCH says."""
    return [j for j in all_jobs(store) if j.kind == kind and all(getattr(j, k) == v for k, v in match.items())
            and j.state()["state"] == "running"]


def _prune() -> None:
    d = jobs_dir()
    for p in d.iterdir() if d.is_dir() else ():
        try:
            if time.time() - p.stat().st_mtime > JOB_KEEP:
                p.unlink()
        except OSError:
            pass


def spawn(argv: list[str], kind: str, *, url: str = "", context: str = "", mode: str = "", **fields) -> Job:
    """Run ARGV as a job of KIND (detached, in /, without DROPPED_ENV), its fields given."""
    d = jobs_dir()
    d.mkdir(parents=True, exist_ok=True)
    _prune()
    job = Job(time.strftime("%Y%m%d-%H%M%S-") + pysecrets.token_hex(3), url, context, mode, argv, time.time(),
              kind=kind, **fields)
    b = job.base
    env = {k: v for k, v in os.environ.items() if k not in DROPPED_ENV}
    proc = subprocess.Popen(["/bin/sh", "-c", _RUNNER, "kb-job", str(b.with_suffix(".out")),
                             str(b.with_suffix(".err")), str(b.with_suffix(".rc")), *argv],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            cwd="/", env=env, start_new_session=True)
    job.pid = proc.pid
    job.save()
    job._proc = proc        # reaped by whoever started it, if it is still there
    return job
