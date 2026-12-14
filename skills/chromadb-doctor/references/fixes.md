# ChromaDB fix recipes

Back up the persist folder before anything that deletes or rewrites data:
`cp -r /data/chroma /data/chroma.bak-$(date +%F)`

## One place for client + collection

Most mismatch bugs disappear when ingest and query share one module:

```python
# vectorstore.py
import os
import chromadb
from chromadb.utils import embedding_functions

CHROMA_PATH = os.environ.get("CHROMA_PATH", os.path.join(os.path.dirname(__file__), "chroma"))
COLLECTION = os.environ.get("CHROMA_COLLECTION", "kb")

EMBED_FN = embedding_functions.OpenAIEmbeddingFunction(
    api_key=os.environ["OPENAI_API_KEY"], model_name="text-embedding-3-small"
)

_client = chromadb.PersistentClient(path=CHROMA_PATH)

def get_collection():
    return _client.get_or_create_collection(
        name=COLLECTION,
        embedding_function=EMBED_FN,
        metadata={"hnsw:space": "cosine"},  # only applied when the collection is first created
    )
```

Swap the embedding function for whatever the project uses. The point is that there is exactly one.

## Persistence on container platforms

The container filesystem is replaced on every deploy. Only a mounted volume survives.

- **Railway**: service, Volumes, add a volume mounted at `/data`. Set `CHROMA_PATH=/data/chroma`.
- **Render**: add a Disk (paid instances), mount path `/data`, same env var.
- **Fly.io**: `fly volumes create chroma_data`, then in `fly.toml`: `[mounts] source="chroma_data" destination="/data"`.
- **Docker / compose**: `volumes: ["chroma_data:/data"]`.
- **Serverless (Vercel, Lambda, Cloud Run without volumes)**: there is no persistent disk. Use a
  Chroma server (self-hosted on a box with a volume) or Chroma Cloud via `HttpClient`/`CloudClient`.

After mounting, re-run ingestion once, then restart and confirm `count()` is unchanged.

Sanity check at startup (log it, so the next deploy shows where data lives):
```python
col = get_collection()
print(f"[chroma] path={CHROMA_PATH} collection={col.name} count={col.count()}", flush=True)
```
A count of 0 on boot in production is the earliest possible warning.

## Duplicates

**Stop creating them**: deterministic IDs + upsert.

```python
import hashlib

def chunk_id(source: str, idx: int, text: str) -> str:
    return hashlib.sha1(f"{source}|{idx}|{text}".encode()).hexdigest()

col.upsert(ids=[chunk_id(src, i, t) for i, t in enumerate(chunks)],
           documents=chunks, metadatas=[{"source": src, "chunk": i} for i in range(len(chunks))])
```

When a source document changes, delete its old chunks first: `col.delete(where={"source": src})`.

**Remove existing duplicates** (keeps the first ID per identical text). Run after a backup and with
writers stopped:

```python
from collections import defaultdict

col = get_collection()
seen, drop = {}, []
offset, page = 0, 1000
while True:
    batch = col.get(include=["documents"], limit=page, offset=offset)
    if not batch["ids"]:
        break
    for i, doc in zip(batch["ids"], batch["documents"]):
        if doc in seen:
            drop.append(i)
        else:
            seen[doc] = i
    offset += page

print(f"{len(drop)} duplicates of {len(seen) + len(drop)} records")
for i in range(0, len(drop), 500):
    col.delete(ids=drop[i:i + 500])
print("count now", col.count())
```

Show the user the duplicate count and ask before running the delete loop.

## Changing distance metric or embedding model

Both are fixed at creation. Build a new collection and switch over:

```python
old = client.get_collection("kb", embedding_function=OLD_FN)
new = client.get_or_create_collection("kb_v2", embedding_function=NEW_FN,
                                      metadata={"hnsw:space": "cosine"})
offset = 0
while True:
    b = old.get(include=["documents", "metadatas"], limit=500, offset=offset)
    if not b["ids"]:
        break
    new.upsert(ids=b["ids"], documents=b["documents"], metadatas=b["metadatas"])  # re-embeds with NEW_FN
    offset += 500
print(old.count(), new.count())
```

Same model, only changing the metric? Copy vectors instead of re-embedding: add `"embeddings"` to
`include` and pass `embeddings=b["embeddings"]`.

Point the app at `kb_v2` (env var), verify with known-answer queries, and delete `kb` only after the
user confirms.

## Reading distances

- `cosine`: distance = 1 - cosine similarity. 0 is identical, ~1 unrelated, up to 2 opposite.
- `l2`: squared Euclidean. Scale depends on the model and whether vectors are normalized, so fixed
  thresholds like `< 0.5` are meaningless across models.
- `ip`: negative inner product. Lower is more similar.

If the code filters on a score threshold, make sure it was tuned for the metric the collection actually uses.

## Multiple workers / processes

`PersistentClient` is for one process. With gunicorn/uvicorn `--workers N`:

```bash
chroma run --path /data/chroma --host 0.0.0.0 --port 8001   # separate service
```
```python
client = chromadb.HttpClient(host=os.environ["CHROMA_HOST"], port=int(os.environ.get("CHROMA_PORT", 8001)))
```

Read-only apps with a fixed index can get away with several workers, but anything that writes must not.

## Slow first query / default model download

Bake the model into the image so it never downloads at runtime:

```dockerfile
RUN python -c "from chromadb.utils.embedding_functions import DefaultEmbeddingFunction as D; D()(['warmup'])"
```

Or use an explicit API embedding function and drop the local model entirely.

## Disk growth

`chroma.sqlite3` keeps a write-ahead log in `embeddings_queue`. Newer versions prune it automatically.
You can compact with the app stopped and a backup taken:

```bash
chroma vacuum --path /data/chroma   # 1.x CLI; on 0.6.x it was `chroma utils vacuum`
```

Folders named like UUIDs that no collection references (the checker's `ORPHAN_SEGMENT_DIRS`) are left
over from deleted collections and can be removed after a backup.

## Pin the version

```
chromadb==<the version that wrote your data>
```
Check with `pip show chromadb` in the environment that built the index. Upgrade deliberately:
back up, upgrade, open once, verify counts.
