# ChromaDB error signatures

Exact or near-exact strings you'll see, what causes them, and the fix. Wording varies slightly
across versions; match on the distinctive part.

## Startup

**`RuntimeError: Your system has an unsupported version of sqlite3. Chroma requires sqlite3 >= 3.35.0.`**
System SQLite is too old (common on older Debian/Ubuntu images, AWS Lambda, some Colab/Streamlit Cloud images).
Fix: `pip install pysqlite3-binary`, then as the first lines of the entrypoint, before any chromadb import:
```python
__import__("pysqlite3")
import sys
sys.modules["sqlite3"] = sys.modules.pop("pysqlite3")
```
Or move to a newer base image (python:3.11-slim and later are fine).

**`sqlite3.OperationalError: no such column: collections.topic`** (or similar `no such column`)
The database was written by a newer Chroma and is being opened by an older one (or the reverse after a
partial migration). Fix: install the version that last wrote it (`pip install chromadb==<that version>`).
Restore from backup if a migration half-ran. Pin the version afterwards.

**`ValueError: You are using a deprecated configuration of Chroma.`**
Pre-0.4 `Settings(chroma_db_impl="duckdb+parquet", persist_directory=...)` code on a modern Chroma.
Fix: `chromadb.PersistentClient(path=...)`. Old DuckDB data needs `pip install chroma-migrate` then `chroma-migrate`.

**`sqlite3.OperationalError: database is locked`** / **`attempt to write a readonly database`**
Several processes writing the same folder, or the folder is mounted read-only / owned by another user.
Fix: one writer process (or a Chroma server + HttpClient); check volume permissions (`chown` to the app user).

## Embeddings

**`InvalidArgumentError: Collection expecting embedding with dimension of 1536, got 384`**
(Older versions: `InvalidDimensionException: Embedding dimension 384 does not match collection dimensionality 1536`.)
The query (or add) used a different embedding model than the collection was built with. Most often:
the collection was built with OpenAI embeddings, then `get_collection()` was called without
`embedding_function=`, so `query_texts` used Chroma's default 384-dim MiniLM model.
Fix: pass the same `embedding_function` to every `get_collection`, or query with `query_embeddings=`.
If you genuinely switched models, re-embed into a new collection.

**`ValueError: An embedding function already exists in the collection configuration, and a new one is provided...`**
/ **`Embedding function name mismatch`** (Chroma >= 1.0 records the EF in the collection config)
You're opening a collection with a different EF than the one stored. Fix: use the original EF, or
create a new collection for the new model.

**`ValueError: Downloaded file .../onnx_models/all-MiniLM-L6-v2/onnx.tar.gz does not match expected SHA256 hash`**
/ timeouts / `PermissionError` under `~/.cache/chroma`
The default embedding model is being downloaded at runtime and the download was blocked, truncated, or
the home directory isn't writable. Fix: pass an explicit `embedding_function` (OpenAI, a sentence-transformers
model baked into the image, etc.), or pre-download during the Docker build. Delete the partial file in
`~/.cache/chroma/onnx_models/` before retrying.

**`openai.AuthenticationError` / `The api_key client option must be set` inside a query**
An OpenAI embedding function was created without the key in that process. Fix: set `OPENAI_API_KEY`
(or pass `api_key=os.environ[...]`) in every process that opens the collection, not just ingestion.

## Data / API usage

**`TypeError: argument 'metadatas': Cannot convert Python object to MetadataValue`**
(Older: `ValueError: Expected metadata value to be a str, int, float or bool, got None`.)
A metadata value is `None`, a dict, or (on versions without array support) a list.
Fix: drop `None` keys (`{k: v for k, v in m.items() if v is not None}`), `json.dumps` nested values,
join lists into a string.

**`ValueError: Expected where to have exactly one operator, got {'a': 1, 'b': 2}`**
Multiple keys in one `where` dict. Fix: `where={"$and": [{"a": 1}, {"b": 2}]}`.

**`Batch size N exceeds maximum batch size M`**
One `add`/`upsert` call too big. Fix: chunk it:
```python
step = client.get_max_batch_size()
for i in range(0, len(ids), step):
    col.upsert(ids=ids[i:i+step], embeddings=embs[i:i+step], documents=docs[i:i+step], metadatas=metas[i:i+step])
```

**`DuplicateIDError: Expected IDs to be unique, found duplicates of: ...`**
The same ID appears twice within one call. Fix: dedupe the batch (keep last) before sending.

**`Add of existing embedding ID: ...`** (warning) or no message at all
`add()` with an ID that already exists **keeps the old record and silently ignores the new one**. Your
"update" never happened. Fix: use `upsert()` for anything that may already exist.

**`Number of requested results 10 is greater than number of elements in index 3, updating n_results = 3`**
Harmless warning, but it usually means the collection is far smaller than you think: wrong path or
wrong collection. Check `count()`.

**`InvalidCollectionException` / `NotFoundError: Collection [name] does not exist`**
Wrong name, wrong path (relative path + different cwd), or wrong tenant/database on a server.
Fix: `client.list_collections()` against the exact path the app uses.

## LangChain

**`AttributeError: 'Chroma' object has no attribute 'persist'`**
Removed. Chroma >= 0.4 persists automatically. Delete the call.

**`LangChainDeprecationWarning: The class Chroma was deprecated in LangChain 0.2.9...`**
Fix: `pip install langchain-chroma`, `from langchain_chroma import Chroma`.

**Retriever returns `[]` with no error**
Usually `collection_name` defaulted to `"langchain"` in one place and was set in another, or
`persist_directory` differs between ingest and app. Fix: same `collection_name` + absolute path everywhere.
