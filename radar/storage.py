"""Where job data lives: Postgres when DB_SERVICE_URI is set, JSON files in data/ otherwise.

Both classes have the same methods, so the rest of the code does not care which one it gets.
"""
import gzip
import json
import threading
import time
from contextlib import contextmanager, nullcontext

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .util import load_json, save_json, secret


INDEX = ("company", "title", "city", "country", "track", "level", "url", "first_seen", "closed_at")


class StorageError(Exception):
    """The database cannot be used. The message never includes the address or login."""


class JsonStorage:
    name = "JSON files"

    def __init__(self, data_dir, cache_dir):
        self.data, self.cache = data_dir, cache_dir

    def load_company(self, cid):
        return load_json(self.data / "jobs" / f"{cid}.json", {})

    def save_company(self, cid, value):
        save_json(self.data / "jobs" / f"{cid}.json", value)

    def outlines(self, cids, fields):
        """{company id: its saved value}, with only these fields of each job."""
        found = {cid: self.load_company(cid) for cid in cids}
        return {cid: {**value, "jobs": {k: {f: j[f] for f in fields if j.get(f) is not None} for k, j in value["jobs"].items()}} for cid, value in found.items() if value}

    def description_titles(self, cids):
        """{company id: {ext id: title}} of the saved texts."""
        return {cid: {k: d.get("title") for k, d in self.load_descriptions(cid).items()} for cid in cids}

    def employer_links(self):
        """Open jobs whose board links to the employer, with only what it takes to look that employer up."""
        return [{k: j.get(k) for k in ("id", "company", "url", "company_url")} for j in self.open_jobs() if j.get("company_url")]

    def read_ahead(self, cids, with_texts=()):
        """Fetch several companies at once, where that saves time."""

    def together(self):
        """Save everything written inside the block at once, where the storage can."""
        return nullcontext()

    def company_ids(self):
        return sorted(p.stem for p in (self.data / "jobs").glob("*.json"))

    def open_jobs(self):
        return [j for cid in self.company_ids() for j in self.load_company(cid)["jobs"].values() if not j.get("closed_at")]

    def closed_jobs(self, since):
        """Jobs closed at or after a time, for the trends. Without those that only left with their feed, see pipeline.retire."""
        return [j for cid in self.company_ids() for j in self.load_company(cid)["jobs"].values() if (j.get("closed_at") or "") >= since and not j.get("retired")]

    def index(self):
        """Every job, open or closed, with only the fields needed to find one."""
        return [{"id": f"{cid}:{ext_id}", **{k: j.get(k) for k in INDEX}} for cid in self.company_ids() for ext_id, j in self.load_company(cid)["jobs"].items()]

    def save_run(self, taken_at, value):
        save_json(self.data / "runs" / f"{taken_at.replace(':', '')}.json", value, compact=True)

    def load_runs(self, last):
        return [load_json(p) for p in sorted((self.data / "runs").glob("*.json"))[-last:]]

    def load_doc(self, name):
        return load_json(self.data / f"{name}.json", {})

    def save_doc(self, name, value):
        save_json(self.data / f"{name}.json", value)

    def save_snapshot(self, day, value):
        save_json(self.data / "snapshots" / f"{day}.json", value, compact=True)

    def snapshot_days(self):
        return sorted(p.stem for p in (self.data / "snapshots").glob("*.json"))

    def load_snapshots(self, days):
        return [load_json(self.data / "snapshots" / f"{day}.json") for day in days]

    # Full texts stay out of data/, because that folder is public.
    def _cache_path(self, cid):
        return self.cache / f"{cid}.json.gz"

    def load_descriptions(self, cid):
        try:
            return json.loads(gzip.decompress(self._cache_path(cid).read_bytes()))
        except (OSError, ValueError, EOFError):
            return {}

    def save_descriptions(self, cid, items):
        self.cache.mkdir(parents=True, exist_ok=True)
        self._cache_path(cid).write_bytes(gzip.compress(json.dumps(items, ensure_ascii=False).encode()))

    def take_lease(self, holder, now, until):
        """Whether this run may write. Another run's lease blocks it until that lease ends."""
        path = self.cache / "run-lease.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        held = load_json(path, {})
        if held.get("holder") != holder:
            if held.get("until", "") > now:
                return False
            path.unlink(missing_ok=True)
            try:
                path.touch(exist_ok=False)
            except FileExistsError:  # another run was faster
                return False
        save_json(path, {"holder": holder, "until": until})
        return True

    def end_lease(self, holder):
        path = self.cache / "run-lease.json"
        if load_json(path, {}).get("holder") == holder:
            path.unlink()

    def applications(self):
        """None: the applications are only in the database."""
        return None

    def close(self):
        pass


SCHEMA = """
create schema if not exists {s};
create table if not exists {s}.jobs (
    company_id text not null,
    ext_id text not null,
    record jsonb not null,
    company text generated always as (record->>'company') stored,
    title text generated always as (record->>'title') stored,
    track text generated always as (record->>'track') stored,
    level text generated always as (record->>'level') stored,
    region text generated always as (record->>'region') stored,
    country text generated always as (record->>'country') stored,
    city text generated always as (record->>'city') stored,
    min_years integer generated always as ((record->>'min_years')::integer) stored,
    visa text generated always as (record->>'visa') stored,
    skills jsonb generated always as (record->'skills') stored,
    url text generated always as (record->>'url') stored,
    first_seen text generated always as (record->>'first_seen') stored,
    last_seen text generated always as (record->>'last_seen') stored,
    closed_at text generated always as (record->>'closed_at') stored,
    primary key (company_id, ext_id)
);
create index if not exists jobs_open on {s}.jobs (company_id) where closed_at is null;
create table if not exists {s}.companies (company_id text primary key, extra jsonb not null);
create table if not exists {s}.descriptions (
    company_id text not null, ext_id text not null, detail jsonb not null, primary key (company_id, ext_id)
);
create table if not exists {s}.documents (name text primary key, value jsonb not null, updated_at timestamptz not null default now());
create table if not exists {s}.snapshots (day date primary key, value jsonb not null);
create table if not exists {s}.trend_runs (taken_at timestamptz primary key, value jsonb not null);
""" + "".join(f"alter table {{s}}.jobs add column if not exists {name} {kind} generated always as ({value}) stored;\n" for name, kind, value in (
    ("work_mode", "text", "record->>'work_mode'"),
    ("remote_scope", "text", "record->>'remote_scope'"),
    ("salary_raw", "text", "record->>'salary_raw'"),
    ("salary_min", "numeric", "(record->>'salary_min')::numeric"),
    ("salary_max", "numeric", "(record->>'salary_max')::numeric"),
    ("salary_currency", "text", "record->>'salary_currency'"),
    ("salary_period", "text", "record->>'salary_period'"),
    ("salary_usd_annual_est", "numeric", "(record->>'salary_usd_annual_est')::numeric"),
    ("company_type", "text", "record->>'company_type'"),
    ("investor_tags", "jsonb", "record->'investor_tags'"),
))


class PostgresStorage:
    """One connection shared by all threads. Free plans allow only a few.

    Every write sets a full value, so repeating one after a lost connection is safe.
    """

    name = "Postgres"

    def __init__(self, uri, schema="job_radar", sleep=time.sleep, create=True):
        if not schema.isidentifier():
            raise ValueError("bad schema name")
        self._uri, self._schema, self._sleep = uri, schema, sleep
        self._lock = threading.Lock()
        self._conn = None
        self._loaded = {}
        self._ahead = {}  # rows read_ahead has fetched, each used once
        self._held = None  # writes that together() sends as one transaction
        self.db_seconds, self.db_requests = 0.0, 0  # for radar/timing.py. A transaction counts as one request
        if create:
            self._run(lambda cur: cur.execute(SCHEMA.format(s=schema)), write=False)  # several statements, one request

    def _connect(self):
        for attempt in range(3):
            try:
                return psycopg.connect(self._uri, connect_timeout=20, application_name="job-radar", keepalives_idle=30, autocommit=True)
            except psycopg.OperationalError:
                if attempt < 2:
                    self._sleep(5 * (attempt + 1))
        raise StorageError("The database did not answer. If it is asleep or stopped, start it in the Layerbase console. "
                           "Otherwise check DB_SERVICE_URI.")

    def _run(self, work, write=True):
        """Writes run in one transaction, sent as a batch because each round trip to a distant server is slow."""
        if write and self._held is not None:
            return self._held.append(work)
        with self._lock:
            start = time.monotonic()
            try:
                return self._send(work, write)
            finally:
                self.db_seconds += time.monotonic() - start
                self.db_requests += 1

    def _send(self, work, write):
        for attempt in (1, 2):
            if self._conn is None or self._conn.closed:
                self._conn = self._connect()
            try:
                if not write:
                    with self._conn.cursor() as cur:
                        return work(cur)
                with self._conn.pipeline(), self._conn.transaction(), self._conn.cursor() as cur:
                    return work(cur)
            except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
                self._conn.close()
                if attempt == 2:
                    raise StorageError(f"Lost the database connection ({type(exc).__name__}).") from None
            except psycopg.Error as exc:
                raise StorageError(f"The database refused a request ({type(exc).__name__}).") from None

    def _query(self, sql, args=()):
        return self._run(lambda cur: cur.execute(sql.format(s=self._schema), args).fetchall(), write=False)

    def _sync(self, cur, table, column, cid, before, after):
        """Write only the rows that changed."""
        changed = [(cid, k, Jsonb(v)) for k, v in after.items() if before.get(k) != v]
        if changed:
            cur.executemany(f"insert into {self._schema}.{table} (company_id, ext_id, {column}) values (%s, %s, %s) "
                            f"on conflict (company_id, ext_id) do update set {column} = excluded.{column}", changed)
        gone = [k for k in before if k not in after]
        if gone:
            cur.execute(f"delete from {self._schema}.{table} where company_id = %s and ext_id = any(%s)", (cid, gone))

    @contextmanager
    def together(self):
        """One transaction for all writes inside the block, so a source is saved whole or not at all. For one thread only: loads inside see the state before it."""
        self._held = []
        try:
            yield
            held, self._held = self._held, None
            if held:
                self._run(lambda cur: [work(cur) for work in held])
        except BaseException:
            self._loaded.clear()  # it already counts these writes as done
            raise
        finally:
            self._held = None

    def read_ahead(self, cids, with_texts=()):
        """Fetch several companies in a few requests instead of two for each."""
        self._ahead = {("jobs", cid): [] for cid in cids} | {("descriptions", cid): [] for cid in with_texts}
        for cid, ext_id, record in self._query("select company_id, ext_id, record from {s}.jobs where company_id = any(%s) "
                                               "union all select company_id, null, extra from {s}.companies where company_id = any(%s)", (list(cids), list(cids))):
            self._ahead["jobs", cid].append((ext_id, record))
        for cid, ext_id, detail in self._query("select company_id, ext_id, detail from {s}.descriptions where company_id = any(%s)", (list(with_texts),)):
            self._ahead["descriptions", cid].append((ext_id, detail))

    def outlines(self, cids, fields):
        shape = ", ".join(f"'{f}', record->'{f}'" for f in fields)
        found = {cid: {"jobs": {}, **extra} for cid, extra in self._query("select company_id, extra from {s}.companies where company_id = any(%s)", (list(cids),))}
        for cid, ext_id, job in self._query(f"select company_id, ext_id, jsonb_strip_nulls(jsonb_build_object({shape})) from {{s}}.jobs where company_id = any(%s)", (list(cids),)):
            found.setdefault(cid, {"jobs": {}})["jobs"][ext_id] = job
        return found

    def description_titles(self, cids):
        found = {cid: {} for cid in cids}
        for cid, ext_id, title in self._query("select company_id, ext_id, detail->>'title' from {s}.descriptions where company_id = any(%s)", (list(cids),)):
            found[cid][ext_id] = title
        return found

    def employer_links(self):
        return [dict(zip(("id", "company", "url", "company_url"), row)) for row in self._query(
            "select company_id || ':' || ext_id, company, url, record->>'company_url' from {s}.jobs where closed_at is null and record->>'company_url' <> '' order by company_id, ext_id")]

    def load_company(self, cid):
        # The row without an ext_id carries the company's extra fields.
        rows = self._ahead.pop(("jobs", cid), None)
        if rows is None:
            rows = self._query("select ext_id, record from {s}.jobs where company_id = %s "
                               "union all select null, extra from {s}.companies where company_id = %s", (cid, cid))
        jobs = {ext_id: value for ext_id, value in rows if ext_id is not None}
        self._loaded["jobs", cid] = json.loads(json.dumps(jobs))
        return {"jobs": jobs, **next((value for ext_id, value in rows if ext_id is None), {})}

    def save_company(self, cid, value):
        jobs = value["jobs"]
        extra = {k: v for k, v in value.items() if k != "jobs"}
        before = self._loaded.get(("jobs", cid))
        if before is None:
            before = self.load_company(cid)["jobs"]

        def work(cur):
            self._sync(cur, "jobs", "record", cid, before, jobs)
            cur.execute(f"insert into {self._schema}.companies values (%s, %s) on conflict (company_id) do update set extra = excluded.extra", (cid, Jsonb(extra)))
        self._run(work)
        self._loaded["jobs", cid] = json.loads(json.dumps(jobs))

    def company_ids(self):
        return [r[0] for r in self._query("select company_id from {s}.companies order by 1")]

    def open_jobs(self):
        return [r[0] for r in self._query("select record from {s}.jobs where closed_at is null order by company_id, ext_id")]

    def closed_jobs(self, since):
        return [r[0] for r in self._query("select record from {s}.jobs where closed_at >= %s and not record ? 'retired' order by company_id, ext_id", (since,))]

    def index(self):
        rows = self._query(f"select company_id || ':' || ext_id, {', '.join(INDEX)} from {{s}}.jobs order by company_id, ext_id")
        return [dict(zip(("id", *INDEX), row)) for row in rows]

    def save_run(self, taken_at, value):
        self._run(lambda cur: cur.execute(
            f"insert into {self._schema}.trend_runs values (%s, %s) on conflict (taken_at) do update set value = excluded.value", (taken_at, Jsonb(value))))

    def load_runs(self, last):
        return [r[0] for r in self._query("select value from (select taken_at, value from {s}.trend_runs order by taken_at desc limit %s) x order by taken_at", (last,))]

    def load_doc(self, name):
        rows = self._query("select value from {s}.documents where name = %s", (name,))
        return rows[0][0] if rows else {}

    def save_doc(self, name, value):
        self._run(lambda cur: cur.execute(
            f"insert into {self._schema}.documents (name, value) values (%s, %s) on conflict (name) do update set value = excluded.value, updated_at = now()",
            (name, Jsonb(value))))

    def take_lease(self, holder, now, until):
        """Whether this run may write. One statement, so two runs can never both get it."""
        return bool(self._query("insert into {s}.documents as d (name, value) values ('run_lease', %s) on conflict (name) do update set value = excluded.value, updated_at = now() "
                                "where d.value->>'holder' = %s or d.value->>'until' <= %s returning name", (Jsonb({"holder": holder, "until": until}), holder, now)))

    def end_lease(self, holder):
        self._query("delete from {s}.documents where name = 'run_lease' and value->>'holder' = %s returning name", (holder,))

    def save_snapshot(self, day, value):
        self._run(lambda cur: cur.execute(
            f"insert into {self._schema}.snapshots values (%s, %s) on conflict (day) do update set value = excluded.value", (day, Jsonb(value))))

    def snapshot_days(self):
        return [r[0].isoformat() for r in self._query("select day from {s}.snapshots order by day")]

    def load_snapshots(self, days):
        return [r[0] for r in self._query("select value from {s}.snapshots where day = any(%s::date[]) order by day", (list(days),))]

    def load_descriptions(self, cid):
        rows = self._ahead.pop(("descriptions", cid), None)
        rows = dict(self._query("select ext_id, detail from {s}.descriptions where company_id = %s", (cid,)) if rows is None else rows)
        self._loaded["descriptions", cid] = json.loads(json.dumps(rows))
        return rows

    def save_descriptions(self, cid, items):
        before = self._loaded.get(("descriptions", cid))
        if before is None:
            before = self.load_descriptions(cid)
        self._run(lambda cur: self._sync(cur, "descriptions", "detail", cid, before, items))
        self._loaded["descriptions", cid] = json.loads(json.dumps(items))

    @contextmanager
    def read_only(self):
        """A cursor with dict rows in a transaction that Postgres itself keeps from writing.

        Not sent through _run: one attempt is enough, and the caller wants the original error type.
        """
        with self._lock:
            if self._conn is None or self._conn.closed:
                self._conn = self._connect()
            with self._conn.transaction(), self._conn.cursor(row_factory=dict_row) as cur:
                cur.execute("set transaction read only")
                # Layerbase rejects these two in the startup options, so they are set for this transaction only.
                cur.execute("set local statement_timeout = '30s'")
                cur.execute("set local idle_in_transaction_session_timeout = '30s'")
                yield cur

    def read(self, sql, args=()):
        with self.read_only() as cur:
            return cur.execute(sql, args).fetchall()

    def applications(self):
        """Job applications logged by setu, newest first. Its schema `autofill` is only ever read."""
        # The hash comes from pdf_blobs, so it is null when the PDF itself was not saved.
        return self.read("select a.id, a.company, a.role_title, a.job_url, a.applied_at, a.shodha_job_id, a.job_description, b.sha256 as pdf_sha256 "
                         "from autofill.applications a left join autofill.pdf_blobs b on b.sha256 = a.pdf_sha256 "
                         "order by a.applied_at desc, a.id desc")

    def close(self):
        if self._conn:
            self._conn.close()


def open_storage(data_dir, cache_dir, create=True):
    uri = secret("DB_SERVICE_URI")
    return PostgresStorage(uri, create=create) if uri else JsonStorage(data_dir, cache_dir)


def copy_all(source, target):
    """Copy everything between two storages. Returns (companies, jobs, snapshots)."""
    jobs = 0
    for cid in source.company_ids():
        value = source.load_company(cid)
        jobs += len(value["jobs"])
        target.save_company(cid, value)
        descriptions = source.load_descriptions(cid)
        if descriptions:
            target.save_descriptions(cid, descriptions)
    for name in ("health", "state", "insights", "jsearch_usage", "llm_usage", "startup_feeds", "boards", "telegram", "workday", "alerts", "separated", "stale_alerts", "vector_sync"):
        value = source.load_doc(name)
        if value:
            target.save_doc(name, value)
    days = source.snapshot_days()
    for day, value in zip(days, source.load_snapshots(days)):
        target.save_snapshot(day, value)
    for value in source.load_runs(100_000):
        target.save_run(value["at"], value)
    return len(source.company_ids()), jobs, len(days)
