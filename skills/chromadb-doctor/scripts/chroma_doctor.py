#!/usr/bin/env python3
"""chroma_doctor.py - read-only ChromaDB health check.

Two modes, usable together:
  --repo PATH   static scan of a Python project for ChromaDB / LangChain-Chroma misuse
  --db PATH     inspect a persisted Chroma directory (the folder holding chroma.sqlite3)

Stdlib only. Never imports chromadb (opening a PersistentClient can run schema
migrations). The SQLite file is opened with mode=ro, so nothing is written.
Exit code 1 if any BLOCKER is found.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

SEVERITY_ORDER = {"BLOCKER": 0, "HIGH": 1, "MEDIUM": 2, "INFO": 3}
SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", "site-packages",
             ".mypy_cache", ".pytest_cache", "dist", "build", ".tox", ".next"}
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DEFAULT_EF_DIM = 384  # all-MiniLM-L6-v2, Chroma's default embedding function
DEPLOY_FILES = ("Dockerfile", "Procfile", "railway.json", "railway.toml", "render.yaml",
                "fly.toml", "app.yaml", "docker-compose.yml", "docker-compose.yaml", "vercel.json")


@dataclass
class Finding:
    severity: str
    code: str
    message: str
    fix: str
    where: list[str] = field(default_factory=list)


@dataclass
class Report:
    environment: dict = field(default_factory=dict)
    collections: list[dict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    def add(self, severity, code, message, fix, where=None):
        for f in self.findings:  # merge same code, collect locations
            if f.code == code and f.message == message:
                if where:
                    f.where.extend(w for w in where if w not in f.where)
                return
        self.findings.append(Finding(severity, code, message, fix, list(where or [])))


# --------------------------------------------------------------------------- environment

def check_environment(rep: Report) -> None:
    ver = sqlite3.sqlite_version
    rep.environment["python"] = sys.version.split()[0]
    rep.environment["sqlite3"] = ver
    try:
        from importlib.metadata import version, PackageNotFoundError
        try:
            rep.environment["chromadb"] = version("chromadb")
        except PackageNotFoundError:
            rep.environment["chromadb"] = "not installed in this interpreter"
        try:
            rep.environment["pysqlite3-binary"] = version("pysqlite3-binary")
        except PackageNotFoundError:
            pass
    except ImportError:
        pass
    if tuple(int(x) for x in ver.split(".")[:3]) < (3, 35, 0):
        rep.add("BLOCKER", "SQLITE_TOO_OLD",
                f"This Python links SQLite {ver}. Chroma requires >= 3.35.0 and will refuse to start "
                "('Your system has an unsupported version of sqlite3').",
                "pip install pysqlite3-binary, then at the very top of your entrypoint (before any "
                "chromadb import): __import__('pysqlite3'); import sys; "
                "sys.modules['sqlite3'] = sys.modules.pop('pysqlite3'). Or use a newer base image "
                "(python:3.11-slim or later ships a recent SQLite).")


# --------------------------------------------------------------------------- repo scan

def iter_files(root: Path, suffixes: tuple[str, ...]):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if fn.endswith(suffixes):
                yield Path(dirpath) / fn


def read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def line_of(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def scan_repo(rep: Report, root: Path) -> None:
    py_files = list(iter_files(root, (".py",)))
    rel = lambda p: str(p.relative_to(root))
    uses_chroma = False
    persistent_used = False
    shim_present = False
    literal_paths: list[tuple[str, str]] = []

    for p in py_files:
        t = read(p)
        if "chroma" not in t.lower():
            continue
        uses_chroma = True
        r = rel(p)

        if re.search(r"sys\.modules\[['\"]sqlite3['\"]\]\s*=", t):
            shim_present = True

        # Ephemeral client: data lives in RAM, gone on restart
        for m in re.finditer(r"chromadb\.(?:Ephemeral)?Client\(\s*\)", t):
            rep.add("HIGH", "EPHEMERAL_CLIENT",
                    "In-memory Chroma client. Every restart or redeploy starts with an empty database.",
                    "Use chromadb.PersistentClient(path=os.environ['CHROMA_PATH']) with the path on a "
                    "mounted volume, or chromadb.HttpClient(...) to a Chroma server.",
                    [f"{r}:{line_of(t, m.start())}"])

        # PersistentClient path analysis
        for m in re.finditer(r"PersistentClient\(\s*(?:path\s*=\s*)?([^,)]*)", t):
            persistent_used = True
            arg = m.group(1).strip()
            loc = f"{r}:{line_of(t, m.start())}"
            lit = re.match(r"""^[rfbu]?['"]([^'"]*)['"]$""", arg)
            if lit:
                path = lit.group(1)
                literal_paths.append((path, loc))
                if not os.path.isabs(path):
                    rep.add("MEDIUM", "RELATIVE_DB_PATH",
                            "Chroma path is relative, so it resolves against the working directory. "
                            "Running from another folder (or a different start command) silently "
                            "creates a new, empty database.",
                            "Build an absolute path: Path(__file__).parent / 'chroma', or better, read it "
                            "from an env var (CHROMA_PATH).", [loc])
            elif arg == "":
                rep.add("MEDIUM", "DEFAULT_DB_PATH",
                        "PersistentClient() with no path writes to ./chroma relative to the working dir.",
                        "Pass an explicit absolute path from an env var.", [loc])

        # Re-ingest duplicates: random IDs + add()
        if re.search(r"\.add\(", t) and re.search(r"uuid\.?uuid4|uuid4\(", t) and ".upsert(" not in t:
            m = re.search(r"\.add\(", t)
            rep.add("HIGH", "RANDOM_IDS_ADD",
                    "Documents are added with random uuid4 IDs. Every re-run of ingestion duplicates the "
                    "whole corpus, so top-k fills with copies of the same chunk.",
                    "Use deterministic IDs (e.g. sha1 of source + chunk index + text) and collection.upsert(). "
                    "Then delete existing duplicates (see references/fixes.md#duplicates).",
                    [f"{r}:{line_of(t, m.start())}"])

        # Collection creation without distance metric
        for m in re.finditer(r"(?:get_or_create_collection|create_collection)\(([^)]*)\)", t, re.S):
            args = m.group(1)
            loc = f"{r}:{line_of(t, m.start())}"
            if "space" not in args and "metadata" not in args and "configuration" not in args:
                rep.add("MEDIUM", "DEFAULT_L2_SPACE",
                        "Collection created without a distance metric, so it uses L2. Most text-embedding "
                        "models are tuned for cosine, and L2 distances confuse score thresholds. The metric "
                        "is fixed at creation and cannot be changed later.",
                        "Create with metadata={'hnsw:space': 'cosine'} (or configuration={'hnsw': "
                        "{'space': 'cosine'}} on Chroma 1.x) and re-index into a new collection.", [loc])
            if "embedding_function" not in args and not re.search(r"embeddings\s*=", t):
                rep.add("MEDIUM", "IMPLICIT_DEFAULT_EF",
                        "No embedding_function and no precomputed embeddings: Chroma falls back to its "
                        "default ONNX model, downloaded (~80 MB) to ~/.cache/chroma on first use. Expect a slow "
                        "first request, failures on read-only or offline containers, and a 384-dim index that "
                        "won't match OpenAI/other embeddings later.",
                        "Pass embedding_function= explicitly on BOTH create and get, and use the same one at "
                        "ingest and query time.", [loc])

        # LangChain specifics
        if re.search(r"from\s+langchain(?:_community)?\.vectorstores(?:\.chroma)?\s+import\s+Chroma", t):
            rep.add("MEDIUM", "LC_DEPRECATED_IMPORT",
                    "Chroma imported from langchain / langchain_community, which is deprecated.",
                    "pip install langchain-chroma; from langchain_chroma import Chroma.", [r])
        for m in re.finditer(r"\.persist\(\s*\)", t):
            rep.add("HIGH", "LC_PERSIST_CALL",
                    ".persist() was removed: Chroma >= 0.4 persists automatically and langchain-chroma has "
                    "no persist method (AttributeError).",
                    "Delete the .persist() call. Pass persist_directory= (or a PersistentClient via client=).",
                    [f"{r}:{line_of(t, m.start())}"])
        for m in re.finditer(r"\bChroma\(([^)]*)\)", t, re.S):
            if "collection_name" not in m.group(1):
                rep.add("MEDIUM", "LC_DEFAULT_COLLECTION",
                        "LangChain Chroma(...) without collection_name uses 'langchain'. If ingestion and the "
                        "app disagree on the name, queries return nothing with no error.",
                        "Set collection_name explicitly in every Chroma(...) / Chroma.from_documents(...) call.",
                        [f"{r}:{line_of(t, m.start())}"])
        for m in re.finditer(r"Chroma\.from_(?:documents|texts)\(", t):
            rep.add("INFO", "LC_FROM_DOCUMENTS",
                    "Chroma.from_documents()/from_texts() adds with fresh IDs each call. Running it on every "
                    "startup re-ingests and duplicates the corpus.",
                    "Run ingestion once (separate script), pass ids=[...] deterministically, or check "
                    "collection count before ingesting.", [f"{r}:{line_of(t, m.start())}"])

    if not uses_chroma:
        rep.add("INFO", "NO_CHROMA_CODE", "No ChromaDB usage found in .py files under this path.",
                "Point --repo at the service folder, or use --db only.")
        return

    # Requirements pinning + sqlite shim
    req_text = ""
    for name in ("requirements.txt", "requirements.in", "pyproject.toml", "Pipfile", "setup.py"):
        for p in root.rglob(name):
            if not any(part in SKIP_DIRS for part in p.parts):
                req_text += "\n" + read(p)
    m = re.search(r"^\s*['\"]?chromadb(?:-client)?\s*([<>=~!]=?[^\s'\",]*)?", req_text, re.M | re.I)
    if m and not (m.group(1) or "").startswith(("==", "~=")):
        rep.add("MEDIUM", "CHROMA_UNPINNED",
                "chromadb is not pinned. On-disk format and client API changed across 0.4 / 0.5 / 0.6 / 1.x; a "
                "fresh build can pull a version that can't read (or silently migrates) your existing data.",
                "Pin the version that built your data: chromadb==<version> (check with pip show chromadb).")
    if "pysqlite3" in req_text.lower() and not shim_present:
        rep.add("HIGH", "SQLITE_SHIM_MISSING",
                "pysqlite3-binary is installed but nothing swaps it in, so Chroma still sees the system SQLite.",
                "First lines of the entrypoint: __import__('pysqlite3'); import sys; "
                "sys.modules['sqlite3'] = sys.modules.pop('pysqlite3')")

    # Deploy context: container disk + multiple workers
    deploy_text, deploy_files = "", []
    for name in DEPLOY_FILES:
        for p in root.rglob(name):
            if not any(part in SKIP_DIRS for part in p.parts):
                deploy_text += "\n" + read(p)
                deploy_files.append(rel(p))
    if deploy_files and literal_paths:
        rep.add("HIGH", "DB_ON_CONTAINER_DISK",
                "The app deploys to a container platform but the Chroma path is hardcoded. Unless that exact "
                "path is a mounted volume, the container filesystem is wiped on every redeploy and your index "
                "disappears.",
                "Mount a persistent volume (Railway: Volume at /data; Render: Disk; Fly: volume), set "
                "CHROMA_PATH=/data/chroma, and read it with os.environ. Re-ingest once after mounting.",
                [loc for _, loc in literal_paths] + deploy_files)
    w = re.search(r"(?:-w|--workers)[\s=]+(\d+)", deploy_text)
    if persistent_used and w and int(w.group(1)) > 1:
        rep.add("HIGH", "MULTI_WORKER_PERSISTENT",
                f"{w.group(1)} worker processes each open their own PersistentClient on the same folder. Writes "
                "from one worker are not seen by others (stale results), and concurrent writes can corrupt the "
                "HNSW index.",
                "Use 1 worker for a read/write app, or run Chroma as a server (chroma run --path /data/chroma) "
                "and connect with chromadb.HttpClient from every worker.", deploy_files)


# --------------------------------------------------------------------------- db inspection

def cols(con, table):
    try:
        return {r[1] for r in con.execute(f"PRAGMA table_info('{table}')")}
    except sqlite3.DatabaseError:
        return set()


def space_and_ef(con, cid, ccols):
    space, ef = None, None
    try:
        row = con.execute("SELECT str_value FROM collection_metadata WHERE collection_id=? AND key='hnsw:space'",
                          (cid,)).fetchone()
        if row:
            space = row[0]
    except sqlite3.DatabaseError:
        pass
    for colname in ("schema_str", "config_json_str"):
        if colname not in ccols:
            continue
        raw = con.execute(f"SELECT {colname} FROM collections WHERE id=?", (cid,)).fetchone()[0]
        try:
            d = json.loads(raw) if raw else {}
        except ValueError:
            continue
        cfg = (d.get("keys", {}).get("#embedding", {}).get("float_list", {})
               .get("vector_index", {}).get("config")) if colname == "schema_str" else None
        if cfg is None and colname == "config_json_str":
            cfg = d.get("hnsw_configuration") or d.get("hnsw") or {}
            ef_cfg = d.get("embedding_function") or {}
            if isinstance(ef_cfg, dict) and ef_cfg.get("name"):
                ef = ef or ef_cfg.get("name")
        if cfg:
            space = space or cfg.get("space")
            efd = cfg.get("embedding_function") or {}
            if isinstance(efd, dict) and efd.get("name"):
                ef = ef or efd.get("name")
    return space or "l2 (default)", ef


def inspect_db(rep: Report, path: Path) -> None:
    db_file = path / "chroma.sqlite3" if path.is_dir() else path
    if not db_file.exists():
        rep.add("BLOCKER", "DB_NOT_FOUND",
                f"No chroma.sqlite3 at {db_file}. Either the path is wrong or the data was never persisted "
                "(in-memory client, or a container disk that was wiped).",
                "Find the real folder: search for chroma.sqlite3 on the machine/volume; compare with the path "
                "your code passes to PersistentClient.")
        return
    root = db_file.parent
    rep.environment["db_path"] = str(root)
    rep.environment["db_size_mb"] = round(sum(f.stat().st_size for f in root.rglob("*") if f.is_file()) / 1e6, 2)

    con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.DatabaseError as e:
        rep.add("BLOCKER", "DB_UNREADABLE", f"chroma.sqlite3 could not be read: {e}",
                "Restore from backup or re-ingest. If the error mentions 'file is not a database', the file is "
                "corrupt or not a Chroma DB.")
        return

    if "collections" not in tables:
        rep.add("BLOCKER", "NOT_A_CHROMA_DB", "chroma.sqlite3 has no 'collections' table.",
                "This is not a Chroma >= 0.4 database. Chroma 0.3 used DuckDB/Parquet and needs the "
                "chroma-migrate tool.")
        return

    if "migrations" in tables:
        try:
            mig = dict(con.execute("SELECT dir, MAX(version) FROM migrations GROUP BY dir").fetchall())
            rep.environment["db_schema_migrations"] = mig
        except sqlite3.DatabaseError:
            pass

    ccols = cols(con, "collections")
    scols = cols(con, "segments")
    seg_coll_col = "collection" if "collection" in scols else None
    queue_rows = 0
    if "embeddings_queue" in tables:
        queue_rows = con.execute("SELECT COUNT(*) FROM embeddings_queue").fetchone()[0]
        rep.environment["embeddings_queue_rows"] = queue_rows

    known_segments = set()
    if scols:
        known_segments = {r[0] for r in con.execute("SELECT id FROM segments")}

    dim_col = "dimension" if "dimension" in ccols else None
    rows = con.execute(f"SELECT id, name{', ' + dim_col if dim_col else ''} FROM collections").fetchall()
    names = [r[1] for r in rows]
    dims = {}

    for row in rows:
        cid, name = row[0], row[1]
        dim = row[2] if dim_col else None
        count, dupes = None, 0
        if seg_coll_col and "embeddings" in tables:
            count = con.execute(
                f"SELECT COUNT(*) FROM embeddings e JOIN segments s ON e.segment_id = s.id "
                f"WHERE s.{seg_coll_col} = ? AND s.scope = 'METADATA'", (cid,)).fetchone()[0]
            if "embedding_metadata" in tables:
                dupes = con.execute(
                    f"SELECT COALESCE(SUM(c - 1), 0) FROM (SELECT COUNT(*) c FROM embedding_metadata m "
                    f"JOIN embeddings e ON m.id = e.id JOIN segments s ON e.segment_id = s.id "
                    f"WHERE s.{seg_coll_col} = ? AND s.scope = 'METADATA' AND m.key = 'chroma:document' "
                    f"GROUP BY m.string_value HAVING c > 1)", (cid,)).fetchone()[0]
        space, ef = space_and_ef(con, cid, ccols)
        info = {"name": name, "id": cid, "count": count, "dimension": dim, "space": space,
                "embedding_function": ef or "not recorded", "duplicate_documents": dupes}
        rep.collections.append(info)
        if dim:
            dims[name] = dim

        if count == 0 and dim is None:
            rep.add("INFO", "EMPTY_COLLECTION", f"Collection '{name}' exists but holds nothing.",
                    "If your app queries this one, ingestion wrote to a different collection name or path.",
                    [name])
        if dupes and count:
            pct = round(100 * dupes / count)
            sev = "HIGH" if pct >= 10 else "MEDIUM"
            rep.add(sev, "DUPLICATE_DOCUMENTS",
                    f"'{name}': {dupes} of {count} records ({pct}%) are exact duplicate texts. Top-k results "
                    "will be the same chunk repeated, crowding out real matches.",
                    "Switch ingestion to deterministic IDs + upsert, then dedupe (references/fixes.md#duplicates).",
                    [name])
        if ef == "default" and dim and dim != DEFAULT_EF_DIM:
            rep.add("HIGH", "EF_DIM_MISMATCH",
                    f"'{name}' stores {dim}-dim vectors but its recorded embedding function is Chroma's default "
                    f"({DEFAULT_EF_DIM}-dim). Any query_texts= call without the right embedding_function fails with "
                    f"'Collection expecting embedding with dimension of {dim}, got {DEFAULT_EF_DIM}'.",
                    "Always pass embedding_function=<the model you ingested with> to get_collection, or query "
                    "with query_embeddings= computed by that model.", [name])
        if space.startswith("l2"):
            rep.add("MEDIUM", "L2_COLLECTION",
                    "Collections using L2 distance. Fine if you never threshold scores, but cosine-tuned text "
                    "embeddings rank and score more predictably with cosine.",
                    "To switch: create a new collection with cosine and re-add (metric is fixed at creation).",
                    [name])

    if len(set(dims.values())) > 1:
        rep.add("INFO", "MIXED_DIMENSIONS",
                "Collections use different embedding sizes: " + ", ".join(f"{n}={d}" for n, d in dims.items()) +
                ". Usually means the embedding model changed between ingests.",
                "Make sure each collection is queried with the same model it was built with.")
    if "langchain" in names and len(names) > 1:
        rep.add("INFO", "LANGCHAIN_DEFAULT_PRESENT",
                "A collection named 'langchain' exists alongside others, a sign some code ran without collection_name.",
                "Check which collection your app actually queries.")
    if queue_rows > 100_000:
        rep.add("MEDIUM", "LARGE_WAL",
                f"embeddings_queue holds {queue_rows:,} rows. chroma.sqlite3 keeps growing on disk.",
                "Upgrade to a version with automatic WAL pruning, or run `chroma vacuum --path <dir>` (1.x; `chroma utils vacuum` on 0.6) "
                "with the app stopped and a backup taken.")

    orphans = [d.name for d in root.iterdir() if d.is_dir() and UUID_RE.match(d.name) and d.name not in known_segments]
    if orphans and known_segments:
        size = sum(f.stat().st_size for d in orphans for f in (root / d).rglob("*") if f.is_file())
        rep.add("INFO", "ORPHAN_SEGMENT_DIRS",
                f"{len(orphans)} segment folder(s) on disk belong to no collection ({size / 1e6:.1f} MB), "
                "usually left behind by deleted collections.",
                "Safe to delete with the app stopped and a backup taken.", orphans[:5])
    con.close()


# --------------------------------------------------------------------------- output

def print_report(rep: Report) -> None:
    print("== ChromaDB Doctor ==")
    for k, v in rep.environment.items():
        print(f"  {k:<22} {v}")
    if rep.collections:
        print("\n== Collections ==")
        print(f"  {'name':<24}{'count':>8}{'dim':>7}  {'space':<14}{'embedding fn':<16}{'dupes':>6}")
        for c in rep.collections:
            print(f"  {c['name'][:23]:<24}{str(c['count']):>8}{str(c['dimension']):>7}  "
                  f"{c['space'][:13]:<14}{str(c['embedding_function'])[:15]:<16}{c['duplicate_documents']:>6}")
    print("\n== Findings ==")
    if not rep.findings:
        print("  No problems found.")
    for f in sorted(rep.findings, key=lambda f: SEVERITY_ORDER[f.severity]):
        print(f"\n[{f.severity}] {f.code}\n  {f.message}\n  Fix: {f.fix}")
        if f.where:
            print("  At: " + ", ".join(f.where[:6]) + (" ..." if len(f.where) > 6 else ""))
    counts = {s: sum(1 for f in rep.findings if f.severity == s) for s in SEVERITY_ORDER}
    print("\nSummary: " + "  ".join(f"{s}={n}" for s, n in counts.items()))


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only ChromaDB health check")
    ap.add_argument("--repo", type=Path, help="project folder to scan")
    ap.add_argument("--db", type=Path, help="persisted Chroma folder (or chroma.sqlite3 file)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args()
    if not a.repo and not a.db:
        ap.error("give --repo, --db, or both")
    rep = Report()
    check_environment(rep)
    if a.repo:
        scan_repo(rep, a.repo.resolve())
    if a.db:
        inspect_db(rep, a.db.resolve())
    if a.json:
        print(json.dumps({"environment": rep.environment, "collections": rep.collections,
                          "findings": [asdict(f) for f in rep.findings]}, indent=2, default=str))
    else:
        print_report(rep)
    return 1 if any(f.severity == "BLOCKER" for f in rep.findings) else 0


if __name__ == "__main__":
    sys.exit(main())
