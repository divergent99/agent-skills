---
name: chromadb-doctor
description: Diagnose and fix ChromaDB problems in RAG apps - vectors that vanish after a redeploy, "Collection expecting embedding with dimension of X, got Y", duplicate chunks flooding results, empty query results, sqlite3 version errors, slow first queries, and LangChain Chroma breakage. Use when a Chroma-backed chatbot or retriever returns nothing, returns junk, errors, or loses its data.
---

# ChromaDB Doctor

You are fixing a ChromaDB-backed app (raw `chromadb` or LangChain's `Chroma`). Nearly every Chroma
problem in practice comes from a short list: data written somewhere that doesn't survive, an
embedding model that doesn't match the index, random IDs that duplicate the corpus on every ingest,
the wrong distance metric, the wrong collection name, or an old SQLite. Find which one with
evidence, fix the smallest thing, and prove it with a query.

## Ground rules

- Diagnose read-only first. The checker never imports chromadb and opens the SQLite file read-only.
- **Back up before any destructive step**: copy the whole persist folder (`cp -r chroma chroma.bak`)
  before deleting collections, deduping, vacuuming, or changing Chroma versions.
- Never `delete_collection` or wipe a folder without the user's explicit go-ahead.
- Don't upgrade or downgrade `chromadb` against an existing database without a backup. Newer
  versions migrate the on-disk schema, and older versions can't read it afterwards.
- Never print API keys. Refer to env vars by name.

## Step 1: Collect evidence

1. **The symptom**, in one of these buckets: data gone after restart/redeploy · error on query or
   add · results empty · results irrelevant or repeated · slow or hanging · disk growing.
2. **The exact error / traceback**, if any.
3. **The code** that creates the client, the collection, ingests, and queries. Usually 1-3 files.
4. **Where it runs**: local, Docker, Railway/Render/Fly/etc., and the start command (worker count matters).
5. **The persist folder** (the one containing `chroma.sqlite3`), if it's reachable.

## Step 2: Run the checker

```bash
python scripts/chroma_doctor.py --repo <project-folder> --db <persist-folder>
```

Either flag works alone. `--json` for machine-readable output. Exit code 1 means a BLOCKER.
Needs Python 3.9+, stdlib only, no network, writes nothing.

It prints the environment (Python, SQLite, installed chromadb, schema migration level), a
collections table (count, dimension, distance metric, recorded embedding function, duplicate
texts), then findings by severity:

| Severity | Meaning |
|---|---|
| BLOCKER | Chroma won't start or the data isn't there. Fix first. |
| HIGH | Causing wrong/missing results now, or will lose data on next deploy. |
| MEDIUM | Degrades retrieval quality or breaks under specific conditions. |
| INFO | Context worth knowing. |

If you can't run scripts, do the same checks by reading the code against
`references/error-signatures.md`.

## Step 3: Match symptom to cause

Cross-check the checker's findings with the error and symptom. For an error string the checker
didn't explain, look it up in `references/error-signatures.md`. Quick map:

| Symptom | Usually | Checker codes |
|---|---|---|
| Data gone after redeploy/restart | In-memory client, or path on container disk with no volume | `EPHEMERAL_CLIENT`, `DB_ON_CONTAINER_DISK`, `DB_NOT_FOUND` |
| "expecting embedding with dimension of X, got Y" | Query uses a different embedding model than ingest | `EF_DIM_MISMATCH`, `IMPLICIT_DEFAULT_EF`, `MIXED_DIMENSIONS` |
| Same chunk repeated in top-k | Re-ingestion with random IDs | `RANDOM_IDS_ADD`, `DUPLICATE_DOCUMENTS`, `LC_FROM_DOCUMENTS` |
| Empty results, no error | Wrong collection name or wrong path (different cwd) | `LC_DEFAULT_COLLECTION`, `RELATIVE_DB_PATH`, `EMPTY_COLLECTION` |
| Relevant docs ranked low / thresholds misbehave | L2 distance with cosine-tuned embeddings, or bad chunks | `DEFAULT_L2_SPACE`, `L2_COLLECTION` |
| Stale or inconsistent results across requests | Several workers each holding a PersistentClient | `MULTI_WORKER_PERSISTENT` |
| "unsupported version of sqlite3" | System SQLite < 3.35 | `SQLITE_TOO_OLD`, `SQLITE_SHIM_MISSING` |
| First query takes 30s+, or fails in container | Default ONNX model downloading at runtime | `IMPLICIT_DEFAULT_EF` |

Where the checker and the runtime error disagree, the error wins: it shows what actually ran.

## Step 4: Fix

Apply the matching recipe from `references/fixes.md`. The usual ones:

- **Persistence**: `PersistentClient(path=os.environ["CHROMA_PATH"])`, with that path on a mounted
  volume (Railway Volume at `/data`, Render Disk, Fly volume, Docker named volume). Re-ingest once.
- **Embedding mismatch**: define the embedding function in one module and pass it to *both*
  `create`/`get_or_create_collection` and every `get_collection`. Or query with
  `query_embeddings=` computed by the ingest model. Changing models means re-indexing into a new collection.
- **Duplicates**: deterministic IDs (hash of source + chunk index + text) and `upsert()`, then
  dedupe the existing collection with the script in `references/fixes.md#duplicates`.
- **Distance metric**: it's fixed at creation. Create a new collection with cosine, copy or re-embed into it,
  swap the name in config, then delete the old one after the user confirms.
- **Multiple workers**: one worker, or run `chroma run --path /data/chroma` and use `HttpClient` everywhere.
- **SQLite**: `pysqlite3-binary` plus the `sys.modules` swap at the very top of the entrypoint,
  or a newer base image.
- **LangChain**: `from langchain_chroma import Chroma`, explicit `collection_name`, remove `.persist()`,
  and don't call `from_documents` on every startup.

Change one cause at a time when more than one is plausible, so the next run tells you which mattered.

## Step 5: Verify

1. Re-run the checker. Expect no BLOCKER/HIGH findings that you've addressed.
2. Run a known-answer query: pick a document you know is in the corpus, query with a phrase from it,
   and confirm it comes back in the top 3 with a sensible distance. Show the result.
3. Check `collection.count()` matches the expected number of chunks (no duplicates, nothing missing).
4. For persistence fixes: restart the process (or redeploy) and run the same query again. Data must survive.

## Output to the user

End with:

```
Cause:      <one line, tied to an error line or checker finding>
Fixed:      <files changed and what changed>
Verified:   <known-answer query result, count, restart test>
Still open: <anything not verified, e.g. volume not yet mounted in the dashboard>
```

## Out of scope

- Chroma Cloud account, billing, or hosted-service outages.
- Retrieval quality problems that are really chunking or prompt problems: if Chroma returns the right
  chunks and the LLM still answers badly, say so and stop. That's generation, not the vector store.
- Migrating to a different vector database. You can note when Chroma is a poor fit (e.g. many
  writer processes at high volume) but don't do the migration unasked.
