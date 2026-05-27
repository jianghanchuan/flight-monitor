"""
多源主入口:并行跑 Google Flights + Trip.com, 合并后输出 dashboard。

用法:
  python run.py                  # 只跑默认日期(每个 hub 一个 trip)
  python run.py --matrix         # 跑日期矩阵(更慢)
  python run.py --gf-only        # 只 Google Flights
  python run.py --trip-only      # 只 Trip.com
  python run.py --only QUERY_ID  # 指定 query_id 精确跑
"""
from __future__ import annotations
import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from routes import expand_queries, default_query_ids, query_id, TRIPS, HUBS, SKI_RESORTS, DEFAULT_HUB
from scraper import scrape_queries_gf, dump_json
from trip_com import scrape_queries_trip
from render import render

ROOT = Path(__file__).parent
DATA = ROOT / "data"
HISTORY = DATA / "history.jsonl"


def merge_sources(*source_pairs: tuple[str, list]) -> list[dict]:
    """把多个 (source_name, QueryResult 列表) 按 query_id 合并 options。"""
    by_qid: dict[str, dict] = {}
    for source_name, src_results in source_pairs:
        for r in src_results:
            d = asdict(r) if hasattr(r, "__dataclass_fields__") else r
            qid = d["query_id"]
            if qid not in by_qid:
                by_qid[qid] = {
                    "query_id":   d["query_id"],
                    "trip_id":    d["trip_id"],
                    "hub":        d["hub"],
                    "leg":        d["leg"],
                    "origin":     d["origin"],
                    "dest":       d["dest"],
                    "out_date":   d["out_date"],
                    "back_date":  d["back_date"],
                    "trip_type":  d["trip_type"],
                    "scraped_at": d["scraped_at"],
                    "url":        d.get("url"),
                    "options":    [],
                    "sources":    {},
                }
            by_qid[qid]["sources"][source_name] = {
                "url":          d.get("url"),
                "scraped_at":   d.get("scraped_at"),
                "error":        d.get("error"),
                "option_count": len(d.get("options", [])),
            }
            for o in d.get("options", []):
                by_qid[qid]["options"].append(o)

    for r in by_qid.values():
        r["options"].sort(key=lambda o: o["price_cny"] or 9_999_999)

    return list(by_qid.values())


def append_history(merged: list[dict]) -> None:
    """每次跑完往 history.jsonl 追加一行,后续 trend / 最低价比对用。

    每行格式: {date, query_id, trip_id, hub, leg, out_date, back_date, lowest_cny, source_lowest: {GF: ¥, Trip: ¥}}
    """
    today = datetime.now().strftime("%Y-%m-%d")
    lines = []
    for r in merged:
        if not r["options"]: continue
        # 各 source 最低价
        by_src: dict[str, int] = {}
        for o in r["options"]:
            src = o.get("source", "?")
            if src not in by_src or o["price_cny"] < by_src[src]:
                by_src[src] = o["price_cny"]
        lines.append(json.dumps({
            "date":        today,
            "query_id":    r["query_id"],
            "trip_id":     r["trip_id"],
            "hub":         r["hub"],
            "leg":         r["leg"],
            "out_date":    r["out_date"],
            "back_date":   r["back_date"],
            "lowest_cny":  min(by_src.values()) if by_src else None,
            "by_source":   by_src,
        }, ensure_ascii=False))
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    with HISTORY.open("a") as f:
        for l in lines: f.write(l + "\n")
    print(f"History: appended {len(lines)} entries → {HISTORY}")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gf-only",   action="store_true")
    parser.add_argument("--trip-only", action="store_true")
    parser.add_argument("--matrix",    action="store_true", help="跑全日期矩阵, 否则只跑默认日期")
    parser.add_argument("--only",      help="逗号分隔的 query_id 精确指定")
    parser.add_argument("--headed",    action="store_true")
    args = parser.parse_args()

    all_queries = expand_queries()
    if args.only:
        wanted = set(args.only.split(","))
        queries = [q for q in all_queries
                   if query_id(q["trip_id"], q["hub"], q["leg"], q["origin"], q["dest"],
                               q["out_date"], q["back_date"]) in wanted]
    elif args.matrix:
        queries = all_queries
    else:
        # 默认: 只跑默认日期(每个 hub × trip 一个 query, 共 3 hub × 3 leg = 9)
        defaults = default_query_ids()
        queries = [q for q in all_queries
                   if query_id(q["trip_id"], q["hub"], q["leg"], q["origin"], q["dest"],
                               q["out_date"], q["back_date"]) in defaults]

    print(f"Total queries to scrape: {len(queries)}")

    gf_results, trip_results = [], []
    if not args.trip_only:
        print("\n" + "=" * 60 + "\nSource 1: Google Flights\n" + "=" * 60)
        gf_results = await scrape_queries_gf(queries, headless=not args.headed)
        dump_json(gf_results, DATA / "gf_latest.json")

    if not args.gf_only:
        print("\n" + "=" * 60 + "\nSource 2: Trip.com\n" + "=" * 60)
        trip_results = await scrape_queries_trip(queries, headless=not args.headed)
        dump_json(trip_results, DATA / "trip_latest.json")

    print("\n" + "=" * 60 + "\nMerging & rendering\n" + "=" * 60)
    merged = merge_sources(
        ("Google Flights", gf_results),
        ("Trip.com",       trip_results),
    )
    merged_path = DATA / "latest.json"
    merged_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2))
    print(f"Merged → {merged_path} ({sum(len(r['options']) for r in merged)} options total)")

    append_history(merged)
    render(data_path=merged_path)
    print("Done.")


if __name__ == "__main__":
    asyncio.run(main())
