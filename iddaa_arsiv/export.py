"""CSV / JSON yedek çıktıları (git'te okunabilir, SQLite bozulsa bile geri kurulabilir)."""
from __future__ import annotations

import csv
import json
from pathlib import Path


def _dump(conn, sql: str, csv_path: Path, json_path: Path | None = None) -> int:
    cur = conn.execute(sql)
    cols = [c[0] for c in cur.description]
    rows = cur.fetchall()
    tmp = csv_path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows([tuple(r) for r in rows])
    tmp.replace(csv_path)  # atomik: yarım dosya kalmaz
    if json_path:
        tmpj = json_path.with_suffix(".tmp")
        tmpj.write_text(json.dumps([dict(zip(cols, r)) for r in rows], ensure_ascii=False, indent=0),
                        encoding="utf-8")
        tmpj.replace(json_path)
    return len(rows)


def export_all(conn, export_dir: Path) -> dict:
    export_dir.mkdir(parents=True, exist_ok=True)
    return {
        "matches": _dump(conn, "SELECT * FROM matches ORDER BY kickoff_utc, match_id",
                         export_dir / "matches.csv", export_dir / "matches.json"),
        "odds_snapshots": _dump(conn, "SELECT * FROM odds_snapshots ORDER BY id",
                                export_dir / "odds_snapshots.csv"),
        "closing_markets": _dump(conn, "SELECT * FROM closing_markets ORDER BY match_id, market, "
                                 "line, outcome", export_dir / "closing_markets.csv"),
    }


def import_csv(conn, export_dir: Path) -> dict:
    """CSV yedekten veritabanını yeniden kur (SQLite dosyası kaybolursa)."""
    out = {}
    for table in ("matches", "odds_snapshots", "closing_markets"):
        path = export_dir / f"{table}.csv"
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as f:
            r = csv.reader(f)
            cols = next(r)
            n = 0
            conn.execute("BEGIN")
            for row in r:
                vals = [None if v == "" else v for v in row]
                sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
                if table == "matches":  # biten maçın skoru vb. güncellenmiş olabilir -> UPSERT
                    sql += " ON CONFLICT(match_id) DO UPDATE SET " + ", ".join(
                        f"{c}=excluded.{c}" for c in cols if c != "match_id")
                elif table == "closing_markets":  # kapanmamış maçta oran değişmiş olabilir
                    sql = sql.replace("INSERT INTO", "INSERT OR REPLACE INTO", 1)
                else:
                    sql = sql.replace("INSERT INTO", "INSERT OR IGNORE INTO", 1)
                conn.execute(sql, vals)
                n += 1
            conn.execute("COMMIT")
        out[table] = n
    return out
