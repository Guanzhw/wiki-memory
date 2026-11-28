"""Shared, durable authorization for official Luna Responses physical sends."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time

LIMIT = 12_400_000_000
MODEL = "gpt-6-luna"
EXPIRES = 1796054400  # 2026-12-01 00:00 Asia/Shanghai (the original credit expiry)
HERE = Path(__file__).resolve().parent
DEFAULT_OLD_LEDGER = Path("/workspace/wiki-eval-timing/usage.sqlite3")
DEFAULT_LEDGER = HERE / "budget.sqlite3"
CALIBRATION = HERE / "calibrated-holds.json"
CALIBRATION_SHA256 = "adeb35fadbc190c109751e9f825af4639c1ec886153c162df0b8ac172945bceb"


class CapacityBusy(Exception):
    """Not sent. Existing live requests may settle and free temporary headroom."""


class BudgetExhausted(Exception):
    """Not sent. Even the balance net of currently confirmed work cannot cover this send."""


class BudgetFrozen(Exception):
    """No send. Investigate conflicting or indeterminate dispatch evidence."""


def _rates(tokens):
    return (250, 750) if tokens > 272000 else (125, 500)


def upper(input_tokens, output_tokens):
    ir, orate = _rates(input_tokens)
    return input_tokens * ir + output_tokens * orate


def _proc_identity(pid):
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        proc = Path(f"/proc/{pid}/stat").read_text()
        # Everything from field 3 follows the final right parenthesis (comm may contain spaces).
        fields = proc.split(") ")[-1].split()
        if fields[0] == "Z":
            return None
        return boot + ":" + fields[19]
    except (OSError, IndexError):
        return None


def _integer(value, lo, hi):
    return type(value) is int and lo <= value <= hi


class Budget:
    def __init__(self, path=DEFAULT_LEDGER, old_ledger=DEFAULT_OLD_LEDGER, calibration=None):
        self.path, self.old = Path(path).resolve(), Path(old_ledger).resolve()
        prod = self.old == DEFAULT_OLD_LEDGER.resolve()
        if prod and self.path != DEFAULT_LEDGER.resolve():
            raise ValueError("the prepaid workspace uses one shared fast ledger")
        if calibration is None and prod and CALIBRATION.is_file():
            calibration = CALIBRATION
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._hold = None
        # v1-v3 take this lock exclusively for their whole stage. Fast proxy processes
        # share it as readers while coordinating new charges in their own common DB.
        if prod:
            self._hold = (self.old.parent/"usage.lock").open("a")
            try:
                fcntl.flock(self._hold, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                self.close()
                raise CapacityBusy("a historical host owns the prepaid ledger") from exc
        try:
            historical, proof = self._historical(calibration, prod)
            with self._db() as db:
                db.executescript("""
                CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, upper_nanos INTEGER, proof TEXT);
                CREATE TABLE IF NOT EXISTS sends(
                  id TEXT PRIMARY KEY, model TEXT NOT NULL, estimated_input INTEGER NOT NULL, max_output INTEGER NOT NULL,
                  request_hash TEXT NOT NULL, held_nanos INTEGER NOT NULL, status TEXT NOT NULL, pid INTEGER NOT NULL,
                  proc_identity TEXT NOT NULL, started REAL NOT NULL, ended REAL, response_id TEXT UNIQUE,
                  actual_input INTEGER, actual_output INTEGER, cached_input INTEGER, cost_nanos INTEGER, detail TEXT
                );
                """)
                db.execute("BEGIN IMMEDIATE")
                row=db.execute("SELECT upper_nanos,proof FROM history WHERE id=1").fetchone()
                if row and tuple(row)!=(historical, proof):
                    raise BudgetFrozen("historical budget changed; reconcile receipts before continuing")
                if not row: db.execute("INSERT INTO history VALUES(1,?,?)",(historical,proof))
                db.commit()
            self.historical=historical
        except BaseException:
            self.close()
            raise

    def close(self):
        if self._hold:
            self._hold.close()
            self._hold=None

    @contextlib.contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            yield db
        finally:
            if db.in_transaction: db.rollback()
            db.close()

    def _historical(self, calibration, prod):
        with contextlib.closing(sqlite3.connect(f"file:{self.old}?mode=ro",uri=True)) as old:
            high, last, count = old.execute("SELECT coalesce(sum(json_extract(detail,'$.nanodollars')),0), max(rowid), count(*) FROM wire").fetchone()
            if not _integer(high,0,LIMIT):
                raise BudgetFrozen("historical total invalid or exceeds authorization")
            if old.execute("SELECT 1 FROM wire WHERE event='v2_stop' LIMIT 1").fetchone():
                raise BudgetFrozen("unresolved prior v2 stop")
            if old.execute("""SELECT 1 FROM wire WHERE json_extract(detail,'$.version')=2 AND event IN ('dispatch','billing')
                             GROUP BY stage,invocation HAVING count(CASE WHEN event='dispatch' THEN 1 END)
                             !=count(CASE WHEN event='billing' THEN 1 END) LIMIT 1""").fetchone():
                raise BudgetFrozen("unmatched prior v2 generation")
            pin=None
            if calibration is not None:
                b=Path(calibration).read_bytes()
                pin=hashlib.sha256(b).hexdigest()
                if prod and pin != CALIBRATION_SHA256:
                    raise BudgetFrozen("unverified legacy-hold calibration")
                cal=json.loads(b)
                if cal.get("model")!=MODEL:
                    raise BudgetFrozen("wrong calibration model")
                seen=set()
                for item in cal["holds"]:
                    rid=item["rowid"]
                    if rid in seen: raise BudgetFrozen("duplicate calibration")
                    seen.add(rid)
                    row=old.execute("SELECT stage,event,detail FROM wire WHERE rowid=?",(rid,)).fetchone()
                    if (not row or row[0]!=item["old_stage"] or row[1]!="dispatch"
                        or json.loads(row[2]).get("nanodollars")!=item["old_reserve"]
                        or old.execute("SELECT 1 FROM wire WHERE stage=? AND event='billing'",(row[0],)).fetchone()
                        or item["outcome"]!="unconfirmed" or item["max_output_tokens"]!=128000
                        or item["count_method"]!="official Responses input_tokens"
                        or not _integer(item["exact_input_tokens"],0,1050000)
                        or upper(item["exact_input_tokens"],128000)!=item["reserve_nanos"]
                        or not 0 < item["reserve_nanos"] <= item["old_reserve"]):
                        raise BudgetFrozen("unmatched legacy reserve")
                    high-=item["old_reserve"]-item["reserve_nanos"]
            return high,json.dumps([str(self.old),last,count,pin],separators=(",",":"))

    def try_reserve(self, call_id, model, exact_input_tokens, max_output_tokens=128000, request_hash=""):
        if not isinstance(call_id,str) or not call_id or model!=MODEL or not _integer(exact_input_tokens,0,1050000) or not _integer(max_output_tokens,1,128000):
            raise ValueError("invalid model or token bounds")
        now=time.time()
        if now>=EXPIRES: raise BudgetExhausted("credit expired")
        reserve=upper(exact_input_tokens,max_output_tokens)
        pid=os.getpid()
        owner=_proc_identity(pid)
        if not owner: raise BudgetFrozen("cannot identify the sending proxy")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM sends WHERE id=?",(call_id,)).fetchone():
                raise BudgetFrozen("duplicate physical dispatch ID")
            if db.execute("SELECT 1 FROM sends WHERE status='unknown' LIMIT 1").fetchone():
                raise BudgetFrozen("unresolved fast generation; reserve retained")
            active=db.execute("SELECT pid,proc_identity,held_nanos FROM sends WHERE status='reserved'").fetchall()
            if any(_proc_identity(p)!=birth for p,birth,_ in active):
                raise BudgetFrozen("sending process disappeared before settlement; reserve retained")
            spent=db.execute("SELECT coalesce(sum(cost_nanos),0) FROM sends WHERE status='settled'").fetchone()[0]
            if self.historical+spent+reserve>LIMIT:
                raise BudgetExhausted("full potential response exceeds remaining authorized funds")
            if self.historical+spent+sum(row[2] for row in active)+reserve>LIMIT:
                raise CapacityBusy("await settlement of an active generation")
            db.execute("""INSERT INTO sends(id,model,estimated_input,max_output,request_hash,held_nanos,status,pid,proc_identity,started)
                          VALUES(?,?,?,?,?,?,'reserved',?,?,?)""",(call_id,model,exact_input_tokens,max_output_tokens,request_hash,reserve,pid,owner,now))
            db.commit()
        return reserve

    reserve = try_reserve

    def settle(self,call_id,response_id,model,input_tokens,output_tokens,cached_tokens=0):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT model,estimated_input,max_output,status,held_nanos FROM sends WHERE id=?",(call_id,)).fetchone()
            if not row or row[3]!="reserved": raise BudgetFrozen("settlement has no open dispatch")
            valid=(model==row[0] and isinstance(response_id,str) and response_id
                   and _integer(input_tokens,0,row[1]) and _integer(output_tokens,0,row[2])
                   and _integer(cached_tokens,0,input_tokens)
                   and not db.execute("SELECT 1 FROM sends WHERE response_id=?",(response_id,)).fetchone())
            if not valid:
                db.execute("UPDATE sends SET status='unknown',ended=?,detail='invalid provider receipt' WHERE id=?",(time.time(),call_id))
                db.commit()
                raise BudgetFrozen("invalid or duplicate provider receipt; full reserve retained")
            cost=upper(input_tokens,output_tokens)
            if cost>row[4]: raise BudgetFrozen("cost above reserve")
            db.execute("""UPDATE sends SET status='settled',ended=?,response_id=?,actual_input=?,actual_output=?,cached_input=?,cost_nanos=?
                          WHERE id=?""",(time.time(),response_id,input_tokens,output_tokens,cached_tokens,cost,call_id))
            db.commit()
        return cost

    def fail(self,call_id,classification,definitely_unsent=False):
        if type(definitely_unsent) is not bool or not isinstance(classification,str):
            raise ValueError("invalid transport classification")
        status="unsent" if definitely_unsent else "unknown"
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("UPDATE sends SET status=?,ended=?,detail=? WHERE id=? AND status='reserved'",
                          (status,time.time(),classification,call_id)).rowcount!=1:
                raise BudgetFrozen("missing or previously settled failed dispatch")
            db.commit()

    def status(self):
        with self._db() as db:
            rows=db.execute("SELECT status,count(*),sum(held_nanos),sum(coalesce(cost_nanos,0)) FROM sends GROUP BY status").fetchall()
        costs=sum(row[3] for row in rows if row[0]=="settled")
        held=sum(row[2] for row in rows if row[0] in ("unknown","reserved"))
        return {"limit_nanos":LIMIT,"historical_upper_nanos":self.historical,"settled_upper_nanos":costs,
                "held_nanos":held,"free_nanos":LIMIT-self.historical-costs-held,
                "counts":{row[0]:row[1] for row in rows}}
