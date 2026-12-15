"""Local metadata inventory. Browser exports retain their own file checksums."""
import hashlib
import re

from runtime import Storage, Configuration, now


class EvidenceManager:
    @staticmethod
    def log(action: str, query: str, status: str):
        if not re.fullmatch("[a-z/-]{1,48}",action):
            return
        reference = hashlib.sha256(query.encode()).hexdigest() if query else None
        with Storage.database("audit") as db:
            db.execute("INSERT INTO records(source,retrieved,sha256,body) VALUES (?,?,?,?)",
                       (action,now(),reference,status[:100]))
            db.execute("DELETE FROM records WHERE rowid <= (SELECT max(rowid)-5000 FROM records)")

    @staticmethod
    def inventory(page: int):
        if not 1<=page<=100000:
            raise ValueError("Invalid vault page.")
        result = dict(enabled=Configuration.evidence, page=page, audit=[], evidence=[])
        for kind in ("audit","evidence"):
            if not (Configuration.directory/(kind+".sqlite3")).exists():
                continue
            with Storage.database(kind) as db:
                value = "body" if kind=="audit" else "length(body)"
                rows = db.execute(f"SELECT rowid,source,retrieved,sha256,{value} FROM records "
                                  "ORDER BY rowid DESC LIMIT 26 OFFSET ?",((page-1)*25,)).fetchall()
                result[kind] = [dict(id=i,source=source,retrieved=stamp,sha256=digest,value=v)
                                for i,source,stamp,digest,v in rows[:25]]
                if len(rows)>25:
                    result["more"]=True
        return result

    @staticmethod
    def original(row_id: int):
        with Storage.database("evidence") as db:
            row = db.execute("SELECT sha256,body FROM records WHERE rowid=?",(row_id,)).fetchone()
        if not row or hashlib.sha256(row[1]).hexdigest()!=row[0]:
            raise ValueError("Missing evidence or SHA-256 mismatch.")
        return row

