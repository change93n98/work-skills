"""Shared, per-source automatic routing for search and task review. No background service."""
from contextlib import closing
from pathlib import Path
import hashlib
import json
import os
import socket
import sqlite3
import time

import kb_search as kb

TRANSIENT = frozenset(("feishu_network", "feishu_timeout", "feishu_server", "feishu_rate_limit"))
DENIED = frozenset(("feishu_auth", "feishu_authentication", "feishu_authorization", "feishu_permission"))


def enabled(src):
    return (src.get("type") == "feishu" and (src.get("vault", {}).get("enabled") is True
            or src.get("space_backup", {}).get("enabled") is True)
            and src.get("failover", {}).get("enabled") is True and bool(src.get("catalog")))


def location(src):
    # The aliases of a configured source share a circuit. The catalog's contents
    # are never used as offline evidence. A replaced catalog can keep its route.
    path = Path(src["catalog"]).expanduser().resolve()
    scope = [src.get(k) for k in ("roots", "spaces", "snapshots", "vault", "space_backup", "cli", "wsl")]
    identity = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    return path.with_suffix(".route.sqlite"), identity


def isolated():
    """A restored interface can end network backoff early. Never store its name or address."""
    try:
        return all(name in ("lo", "lo0") for _, name in socket.if_nameindex())
    except (AttributeError, OSError):
        return False


def state(src, previous=None, mode=None, reason="", wait=0):
    path, identity = location(src)
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("""CREATE TABLE IF NOT EXISTS routing (
            id TEXT PRIMARY KEY, mode TEXT, reason TEXT, due REAL, generation INTEGER, isolated INTEGER)""")
        if mode:
            db.execute("""UPDATE routing SET mode=?,reason=?,due=?,isolated=?,generation=generation+1
                          WHERE id=? AND generation=?""",
                       (mode, reason, time.time()+wait, reason=="feishu_network" and isolated(), identity, previous[3]))
        row = db.execute("SELECT mode,reason,due,generation,isolated FROM routing WHERE id=?", (identity,)).fetchone()
        if not row:
            db.execute("INSERT OR IGNORE INTO routing VALUES(?, 'cloud','',0,0,0)", (identity,))
            return ("cloud", "", 0, 0, 0)
        return row


def maintain(src, *, reconnect=False, read_only=False):
    """Consume durable index events, then flush snapshots and pull missing objects."""
    import kb_delta
    data = kb_delta.recent(src, limit=12 if reconnect else 3, catch_up=reconnect)
    if data.get("unavailable"):
        raise kb.SearchError(data["unavailable"])
    if read_only:
        # A search can update local indexes and pull an existing release, never publish.
        # Keep newly observed changes on the existing, authorized task-end outbox.
        if src.get("snapshots", {}).get("enabled"):
            import kb_snapshot
            data["snapshot"] = dict(pending=len(kb_snapshot.pending(src, -1)))
        kb_delta.with_vault(src, data, force=reconnect)
    else:
        kb_delta.with_snapshot(src, data, force=reconnect)
    vault = data.get("vault", {"status":"current"})
    space = data.get("space_backup", {"status":"current"})
    snapshot = data.get("snapshot", {})
    pending = (data.get("pending") or data.get("failed") or data.get("window_limited")
               or snapshot.get("pending") or snapshot.get("error") or vault.get("status") != "current"
               or space.get("status") != "current")
    if space.get("status") == "current" and (reconnect or vault.get("new_objects") or space.get("changed")):
        try:
            import kb_backup_index
            release, _, stats = kb_backup_index.index(src)
            data["standby"] = dict(stats, seq=release["seq"])
        except Exception as exc:
            pending = True
            data["standby"] = dict(error=type(exc).__name__)
    data["sync_status"] = "pending" if pending else "current"
    return data


def route(src, live=None, backup=None):
    """live=None is the RSI refresh path. Authentication failures never authorize fallback."""
    if not enabled(src):
        return live() if live else maintain(src)
    retry = min(300, max(1, int(src["failover"].get("retry_seconds", 15))))
    try:
        previous = state(src)
    except (OSError, sqlite3.Error):
        # A read-only sidecar must not stop a working cloud or a requested offline read.
        previous = ("cloud", "", 0, -1, 0)
    mode, reason, due, generation, was_isolated = previous
    waiting = 0 < due-time.time() <= max(60, retry)+1

    def save(new, why="", delay=0):
        if generation < 0:
            return
        try:
            state(src, previous, new, why, delay)
        except (OSError, sqlite3.Error):
            pass

    def fallback(why):
        try:
            if backup:
                result = backup()
            else:
                import kb_backup_index
                _, release = kb_backup_index.selected(src)
                result = dict(snapshot_seq=release["seq"], snapshot_time=release["created"],
                              sync_status="deferred")
            result.update(mode="backup", reason=why, warnings=["offline_snapshot"])
            if mode != "backup" and why != "offline_requested":
                result["transition"] = "cloud_to_backup"
            return result
        except Exception as exc:
            return dict(status="error", hits=[], mode="unavailable", reason=why,
                        error="backup_unavailable", problem=type(exc).__name__, sync_status="deferred")

    if os.environ.get("KB_REVIEW_OFFLINE"):
        if mode == "denied":
            raise kb.SearchError(reason)
        return fallback("offline_requested")
    if mode == "backup" and waiting and (not was_isolated or isolated()):
        return fallback(reason)

    sync = None
    # A successful live request is authoritative even when catch-up is still pending.
    # On recovery, refresh routing hints *before* the first lookup.
    recover = mode == "backup" or (mode == "pending" and (not waiting or not live))
    try:
        if not live or recover:
            try:
                sync = maintain(src, reconnect=recover, read_only=bool(live))
            except kb.SearchError:
                raise
            except Exception as exc:
                sync = dict(sync_status="pending", error=type(exc).__name__)
                if not live:
                    raise
        result = live() if live else sync
        warnings = set(result.get("warnings", []))
        blocked = warnings & DENIED
        unavailable = warnings & TRANSIENT
        if blocked:
            save("denied", sorted(blocked)[0])
            return dict(result, mode="cloud")
        if unavailable:
            raise kb.SearchError(sorted(unavailable)[0])
    except kb.SearchError as exc:
        why = str(exc)
        if why in DENIED:
            save("denied", why)
        if why not in TRANSIENT or mode == "denied":
            raise
        save("backup", why, max(60, retry) if why == "feishu_rate_limit" else retry)
        return fallback(why)

    if sync:
        if sync["sync_status"] == "pending":
            save("pending", "sync_pending", retry)
        elif mode != "cloud":
            save("cloud")
        if live:
            result["sync"] = sync
    elif mode == "denied":
        save("pending", "recheck")
    elif mode == "pending":
        result["sync"] = dict(sync_status="pending")
    if live and not result.get("hits") and result.get("sync", {}).get("sync_status") == "pending":
        # An indexed miss during catch-up cannot establish a knowledge gap.
        result["status"] = "partial"
        result.setdefault("warnings", []).append("sync_pending")
    result["mode"] = "cloud"
    if mode == "backup":
        result["transition"] = "backup_to_cloud"
    return result


def search(src, q, limit, live, version=None, prefer=""):
    def local():
        import kb_backup_index
        return kb_backup_index.search(src, q, limit, version, prefer)
    return route(src, live, local)
