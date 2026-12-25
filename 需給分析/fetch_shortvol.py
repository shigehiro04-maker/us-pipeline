#!/usr/bin/env python3
"""FINRA の日々の空売り出来高（Daily Short Sale Volume、無料・登録不要・非営利の利用）を取って data/shortvol/日付.csv.gz にためる。
  取引所の外（証券会社の店内・ダークプールなど）で成立し FINRA に報告された分だけで、全体の出来高ではない。
  直近60営業日のうち、まだ無い日だけを取る。当日分は米東部の夜に出るので、朝の更新では前の営業日までになる。
  1日分が取れなくても止まらない（次の更新で取り直す）。run_site.sh の需給の前に呼ばれる。"""
import csv, gzip, sys, time
from pathlib import Path
import requests

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "data" / "shortvol"
DAYS = 60


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with open(BASE / "tickers" / "tse_tickers.csv", encoding="utf-8-sig") as f:
        codes = {r["code"] for r in csv.DictReader(f)}
    ref = next(p for p in (BASE / "data" / "prices" / f"{c}.csv" for c in ("AAPL", "MSFT", "KO")) if p.exists())
    days = [x.split(",", 1)[0] for x in ref.read_text(encoding="utf-8").strip().splitlines()[1:]][-DAYS:]
    n = err = 0
    for d in days:
        p = OUT / f"{d}.csv.gz"
        if p.exists():
            continue
        try:
            r = requests.get(f"https://cdn.finra.org/equity/regsho/daily/CNMSshvol{d.replace('-', '')}.txt", timeout=60)
            time.sleep(0.4)
        except requests.RequestException as e:
            err += 1
            print("取得に失敗", d, str(e)[:100])
            if err >= 3:
                break
            continue
        if r.status_code != 200 or not r.text.startswith("Date|Symbol"):
            print("まだ公表されていません", d, r.status_code)
            continue
        rows = []
        for ln in r.text.splitlines()[1:]:
            q = ln.split("|")
            if len(q) >= 5 and q[1].replace("/", ".") in codes:
                rows.append(f"{q[1].replace('/', '.')},{float(q[2]):.0f},{float(q[4]):.0f}")
        if len(rows) < 1000:
            print("銘柄が少なすぎるので使いません", d, len(rows))
            continue
        with gzip.open(p, "wt", encoding="utf-8") as f:
            f.write("code,short,total\n" + "\n".join(rows) + "\n")
        n += 1
    print(f"日々の空売り出来高: {n}日分を追加、手元 {len(list(OUT.glob('*.csv.gz')))}日分")
    return 0


if __name__ == "__main__":
    sys.exit(main())
