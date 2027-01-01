"""Incremental vector sync into Cloudflare Vectorize using Workers AI embeddings.

Stays strictly inside Cloudflare's $0/month free tier:
- At most 10,000 open jobs indexed (3.84M stored dimensions at 384d, under the 5M ceiling).
- At most 2,000 estimated Neurons spent per run (4 runs/day stay under the 10,000/day ceiling).
- Content-hashed per job so unchanged jobs spend 0 Neurons; closed or dropped jobs are deleted.
- Never raises into the caller: network, auth, or quota failures log a single line and let publishing continue.
"""
import hashlib
import json
from datetime import datetime, timezone

import requests

from .util import redact, secret

MODEL = "@cf/baai/bge-small-en-v1.5"
INDEX_NAME = "shodha-jobs"
DIMENSIONS = 384
MAX_INDEXED_JOBS = 10_000
MAX_NEURONS_PER_RUN = 2_000
FREE_NEURONS_PER_DAY = 10_000  # starts again at midnight UTC
FREE_STORED_DIMENSIONS = 5_000_000
# Cloudflare bills bge-small-en-v1.5 at 1,841 Neurons per 1M input tokens; 2.0 plus len//3 tokens adds ~45% headroom.
NEURONS_PER_1K_TOKENS = 2.0
EMBED_BATCH = 50
DELETE_BATCH = 500
MAX_TEXT_CHARS = 800
STATE_DOC = "vector_sync"
STATE_VERSION = 1

AI_URL = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}"
UPSERT_URL = "https://api.cloudflare.com/client/v4/accounts/{account}/vectorize/v2/indexes/{index}/upsert"
DELETE_URL = "https://api.cloudflare.com/client/v4/accounts/{account}/vectorize/v2/indexes/{index}/delete_by_ids"


def _fnv64(data, offset):
    h = offset
    for byte in data:
        h = ((h ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def vector_id(job_id):
    """Return a Vectorize-safe ID (max 64 UTF-8 bytes), matching site/lib.js vectorId()."""
    raw = job_id.encode("utf-8")
    if len(raw) <= 64:
        return job_id
    return "~" + _fnv64(raw, 0xCBF29CE484222325) + _fnv64(raw + b"\x00", 0x84222325CBF29CE4)


def build_text(job):
    """Compact text fed to the embedding model, capped so every job fits comfortably under 512 tokens."""
    skills = ", ".join((job.get("skills") or [])[:15])
    parts = [
        job.get("title") or "",
        job.get("company") or "",
        " ".join(x for x in (job.get("track"), job.get("level"), job.get("work_mode")) if x and x != "Unspecified"),
        " ".join(x for x in (job.get("city"), job.get("country")) if x),
        f"Skills: {skills}" if skills else "",
        job.get("summary") or "",
        job.get("excerpt") or "",
    ]
    text = " | ".join(p.strip() for p in parts if p and p.strip())
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS].rsplit(" ", 1)[0]
    return text


def content_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def estimate_tokens(text):
    """Cautious token count (English averages ~4 chars/token; //3 over-counts by ~33%)."""
    return len(text) // 3 + 1


def estimate_neurons(texts):
    return sum(estimate_tokens(t) for t in texts) * (NEURONS_PER_1K_TOKENS / 1000.0)


def select_priority_jobs(jobs, max_jobs=MAX_INDEXED_JOBS):
    """Pick up to max_jobs open jobs: for_me first, then remaining open jobs in their existing score order."""
    cap = min(max_jobs, MAX_INDEXED_JOBS)
    priority = [j for j in jobs if j.get("for_me")]
    rest = [j for j in jobs if not j.get("for_me")]
    return (priority + rest)[:cap]


def _http_error(response):
    try:
        errors = response.json().get("errors") or []
        if errors and isinstance(errors[0], dict) and errors[0].get("message"):
            return f"HTTP {response.status_code} {errors[0]['message'][:120]}"
    except ValueError:
        pass
    return f"HTTP {response.status_code}"


def _embed_batch(account_id, api_token, texts, timeout, post):
    url = AI_URL.format(account=account_id, model=MODEL)
    response = post(
        url,
        headers={"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"},
        json={"text": texts},
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Workers AI {_http_error(response)}")
    payload = response.json()
    vectors = (payload.get("result") or {}).get("data")
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise RuntimeError("Workers AI returned an unexpected embedding payload")
    for vec in vectors:
        if not isinstance(vec, list) or len(vec) != DIMENSIONS:
            raise RuntimeError(f"Workers AI returned {len(vec) if isinstance(vec, list) else 'invalid'} dimensions")
    return vectors


def _upsert_batch(account_id, api_token, index_name, items, timeout, post):
    url = UPSERT_URL.format(account=account_id, index=index_name)
    body = "\n".join(json.dumps({"id": vid, "values": vec}, separators=(",", ":")) for vid, vec in items) + "\n"
    response = post(
        url,
        headers={"Authorization": f"Bearer {api_token}", "Content-Type": "application/x-ndjson"},
        data=body.encode("utf-8"),
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Vectorize upsert {_http_error(response)}")
    payload = response.json()
    if payload.get("success") is False:
        raise RuntimeError(f"Vectorize upsert {_http_error(response)}")


def _delete_batch(account_id, api_token, index_name, ids, timeout, post):
    url = DELETE_URL.format(account=account_id, index=index_name)
    response = post(
        url,
        headers={"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"},
        json={"ids": ids},
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Vectorize delete {_http_error(response)}")
    payload = response.json()
    if payload.get("success") is False:
        raise RuntimeError(f"Vectorize delete {_http_error(response)}")


def sync_vectors(
    storage,
    jobs,
    *,
    index_name=INDEX_NAME,
    max_jobs=MAX_INDEXED_JOBS,
    max_neurons=MAX_NEURONS_PER_RUN,
    max_upserts=None,
    timeout=30,
    post=requests.post,
    log=print,
):
    """Delta-sync open jobs into Vectorize within strict free-tier limits. Never raises."""
    account_id = secret("CLOUDFLARE_ACCOUNT_ID")
    api_token = secret("CLOUDFLARE_API_TOKEN")
    if not account_id or not api_token:
        return {"status": "skipped", "note": "CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_TOKEN is not set"}

    selected = select_priority_jobs(jobs, max_jobs=max_jobs)
    desired = {}
    texts_by_vid = {}
    order = []
    for job in selected:
        vid = vector_id(job["id"])
        if vid in desired:
            continue
        text = build_text(job)
        if not text:
            continue
        desired[vid] = content_hash(text)
        texts_by_vid[vid] = text
        order.append(vid)

    saved_doc = storage.load_doc(STATE_DOC) or {}
    same_index = (
        saved_doc.get("version") == STATE_VERSION
        and saved_doc.get("model") == MODEL
        and saved_doc.get("index") == index_name
    )
    synced = dict(saved_doc.get("items") or {}) if same_index else {}

    stale_ids = [vid for vid in synced if vid not in desired]
    to_upsert = [vid for vid in order if synced.get(vid) != desired[vid]]
    if max_upserts is not None:
        to_upsert = to_upsert[: max(0, max_upserts)]

    deleted = 0
    upserted = 0
    neurons_used = 0.0
    capped = False
    dirty = not same_index and bool(saved_doc)
    day = datetime.now(timezone.utc).date().isoformat()
    spent = saved_doc.get("spent") or {}
    spent_before = spent.get("neurons", 0) if spent.get("day") == day else 0  # by the runs before this one, also by hand

    def persist():
        if dirty:
            storage.save_doc(
                STATE_DOC,
                {"version": STATE_VERSION, "model": MODEL, "index": index_name, "items": synced,
                 "spent": {"day": day, "neurons": round(spent_before + neurons_used, 2)}},
            )

    try:
        for i in range(0, len(stale_ids), DELETE_BATCH):
            chunk = stale_ids[i : i + DELETE_BATCH]
            _delete_batch(account_id, api_token, index_name, chunk, timeout, post)
            for vid in chunk:
                synced.pop(vid, None)
            deleted += len(chunk)
            dirty = True
            persist()

        idx = 0
        while idx < len(to_upsert):
            batch_ids = []
            batch_texts = []
            batch_neurons = 0.0
            while idx < len(to_upsert) and len(batch_ids) < EMBED_BATCH:
                vid = to_upsert[idx]
                text = texts_by_vid[vid]
                cost = estimate_neurons([text])
                if neurons_used + batch_neurons + cost > max_neurons:
                    capped = True
                    break
                batch_ids.append(vid)
                batch_texts.append(text)
                batch_neurons += cost
                idx += 1
            if not batch_ids:
                break
            vectors = _embed_batch(account_id, api_token, batch_texts, timeout, post)
            _upsert_batch(account_id, api_token, index_name, list(zip(batch_ids, vectors)), timeout, post)
            for vid in batch_ids:
                synced[vid] = desired[vid]
            upserted += len(batch_ids)
            neurons_used += batch_neurons
            dirty = True
            persist()
            if capped:
                break
    except (requests.RequestException, RuntimeError, ValueError, OSError) as exc:
        persist()
        reason = redact(str(exc) or type(exc).__name__)
        log(f"Vector sync stopped early ({reason}); synced {upserted}, deleted {deleted}, ~{neurons_used:.1f} Neurons.")
        return {
            "status": "failed",
            "note": f"{reason} (upserted {upserted}, deleted {deleted}, ~{neurons_used:.1f} Neurons)",
            "upserted": upserted,
            "deleted": deleted,
            "indexed": len(synced),
            "neurons": round(neurons_used, 2),
            "neurons_today": round(spent_before + neurons_used, 2),
        }

    remaining = sum(1 for vid in order if synced.get(vid) != desired[vid])
    parts = [f"{len(synced)} indexed", f"{upserted} upserted", f"{deleted} deleted", f"~{neurons_used:.1f} Neurons"]
    if capped or remaining:
        parts.append(f"{remaining} waiting for next run")
    note = ", ".join(parts)
    log(f"Vectors: {note}")
    return {
        "status": "ok",
        "note": note,
        "upserted": upserted,
        "deleted": deleted,
        "indexed": len(synced),
        "remaining": remaining,
        "neurons": round(neurons_used, 2),
        "neurons_today": round(spent_before + neurons_used, 2),
    }
