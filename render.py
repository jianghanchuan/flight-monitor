"""
渲染器 — 新版,产出包含 JS 交互的单文件 index.html。

数据流:
  1. 读 data/latest.json (QueryResult 列表,已合并多源)
  2. 按 trip × hub × leg/date_pair 重组成嵌套字典
  3. 每个 query 内部用 flight_key 跨源匹配同一航班
  4. 把整个嵌套字典 + 静态配置(雪场表、hubs)embed 进 HTML 当 JSON
  5. 浏览器 JS 根据用户选择 (hub × tab × dates) 切换显示
"""
from __future__ import annotations
import json
import re
from collections import OrderedDict, defaultdict
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from routes import (
    TRIPS, HUBS, SKI_RESORTS, DEFAULT_HUB, AIRPORT_CN, query_id,
)

ROOT = Path(__file__).parent
DATA = ROOT / "data" / "latest.json"
HISTORY_FILE = ROOT / "data" / "history.jsonl"
OUT = ROOT / "index.html"
TEMPLATE_DIR = ROOT / "templates"

LONG_TRIP_THRESHOLD_HR  = 14
LONG_LAYOVER_THRESHOLD_HR = 9


# ---- 工具函数 -------------------------------------------------------------

def duration_hours(dur: str) -> int:
    m = re.search(r"(\d+)\s*hr", dur or "")
    return int(m.group(1)) if m else 0


def duration_minutes(dur: str) -> int:
    h = re.search(r"(\d+)\s*hr", dur or "")
    m = re.search(r"(\d+)\s*min", dur or "")
    return (int(h.group(1)) if h else 0) * 60 + (int(m.group(1)) if m else 0)


# 航司归一化别名表 — 让 GF 和 Trip 同一家航司能 match 上
AIRLINE_ALIASES = {
    "all nippon airways": "ana", "ana": "ana", "ana wings": "ana",
    "japan airlines": "jal", "jal": "jal",
    "china southern airlines": "china southern", "china southern": "china southern",
    "china eastern airlines": "china eastern", "china eastern": "china eastern",
    "air china limited": "air china", "air china": "air china",
    "spring airlines": "spring", "spring": "spring",
    "xiamen airlines": "xiamenair", "xiamenair": "xiamenair", "xiamen air": "xiamenair",
    "shenzhen airlines": "shenzhen", "shenzhen": "shenzhen",
    "hong kong express airways": "hk express", "hk express": "hk express", "hong kong express": "hk express",
    "cathay pacific": "cathay", "cathay pacific airways": "cathay",
    "korean air": "korean air", "korean air lines": "korean air",
    "asiana airlines": "asiana", "asiana": "asiana",
    "jetstar japan": "jetstar", "jetstar": "jetstar", "jetstar airways": "jetstar",
    "peach aviation": "peach", "peach": "peach",
    "starlux airlines": "starlux", "starlux": "starlux",
    "thai airways": "thai", "thai airways international": "thai",
}


def normalize_airline(s: str) -> str:
    if not s: return ""
    s = re.sub(r"\s+", " ", s.lower().strip())
    if s in AIRLINE_ALIASES: return AIRLINE_ALIASES[s]
    # 多航司联运: "Hong Kong Express, Cathay Pacific" — 拆开归一化再拼回
    if "," in s:
        parts = sorted(normalize_airline(p.strip()) for p in s.split(","))
        return ", ".join(parts)
    return s


def normalize_time(t: str) -> str:
    """'2:20 AM' 或 '14:20' 或 '02:20' → '02:20' 统一 24h"""
    if not t: return ""
    t = t.strip().upper()
    m = re.match(r"(\d{1,2}):(\d{2})\s*(AM|PM)?", t)
    if not m: return t
    h, mn = int(m.group(1)), int(m.group(2))
    suf = m.group(3)
    if suf == "PM" and h < 12: h += 12
    if suf == "AM" and h == 12: h = 0
    return f"{h:02d}:{mn:02d}"


def flight_key(opt: dict) -> tuple:
    """跨源同航班匹配的 key:
       (归一化航司, 24h 起飞时刻, 总时长按 30min 取整桶)
    """
    air = normalize_airline(opt.get("airlines", ""))
    dep = normalize_time(opt.get("depart_time", ""))
    dur_min = duration_minutes(opt.get("duration", ""))
    dur_bucket = round(dur_min / 30) * 30
    return (air, dep, dur_bucket)


# ---- 历史价格 -----------------------------------------------------------

def load_history_low() -> dict[str, dict]:
    """读 history.jsonl, 返回 query_id → {min_cny, days_count, last_seen} 用于"近期最低"标识"""
    out: dict[str, dict] = {}
    if not HISTORY_FILE.exists(): return out
    for line in HISTORY_FILE.read_text().splitlines():
        if not line.strip(): continue
        try: d = json.loads(line)
        except Exception: continue
        qid = d.get("query_id")
        if not qid: continue
        cur = out.setdefault(qid, {"min_cny": 10**9, "days": set(), "last_seen": None})
        if d.get("lowest_cny") and d["lowest_cny"] < cur["min_cny"]:
            cur["min_cny"] = d["lowest_cny"]
        cur["days"].add(d.get("date"))
        cur["last_seen"] = d.get("date")
    # finalize
    for qid, v in out.items():
        v["days_count"] = len(v["days"])
        del v["days"]
        if v["min_cny"] == 10**9: v["min_cny"] = None
    return out


# ---- 重组结构 -----------------------------------------------------------

def build_nested(raw: list[dict], history_low: dict[str, dict]) -> dict:
    """
    把 latest.json 的 query 列表重组成 UI 友好的嵌套结构:
      result = {
        "shanghai-rt": {
          "label": "...",
          "trip_type": "round",
          "hubs": {
            "CTS": {
              "date_pairs": {
                "2027-02-04|2027-02-14": {
                  "out_date": "...", "back_date": "...",
                  "flights": [matched_flight_row, ...],
                  "lowest_cny": int, "lowest_practical_cny": int,
                  "all_warning": bool,
                  "sources": {GF: {url, error}, Trip: {url, error}}
                }
              },
              "default_pair": "...",
              "out_dates": [...], "back_dates": [...],
            },
            ...
          }
        },
        "sanya-pek": {
          "label": "...",
          "trip_type": "openjaw",
          "hubs": {
            "CTS": {
              "outbound": {
                "dates": [...], "default": "...",
                "data": {
                  "2027-02-09": { flights, lowest_cny, sources, ... }
                }
              },
              "inbound": { ... }
            }
          }
        }
      }
    """
    # 先按 trip_id × hub × leg × dates 索引
    indexed: dict = defaultdict(dict)
    for q in raw:
        flights = match_and_collapse(q)
        slot = {
            "query_id":   q["query_id"],
            "out_date":   q["out_date"],
            "back_date":  q["back_date"],
            "flights":    flights,
            "lowest_cny": next((f["lowest_cny"] for f in flights), None),
            "lowest_practical_cny": next((f["lowest_cny"] for f in flights if not f["long_layover"]), None),
            "all_warning": all(f["long_layover"] for f in flights) if flights else False,
            "sources":    q.get("sources", {}),
            "history":    history_low.get(q["query_id"], {}),
        }
        indexed[(q["trip_id"], q["hub"], q.get("leg"))][_date_pair_key(q)] = slot

    # 组装 result
    result = {}
    # shanghai-rt
    sr = TRIPS["shanghai-rt"]
    result["shanghai-rt"] = {
        "label":      sr["label"],
        "trip_type":  "round",
        "out_dates":  sr["out_dates"],
        "back_dates": sr["back_dates"],
        "default_out":  sr["default_out"],
        "default_back": sr["default_back"],
        "origin": sr["origin"],
        "hubs":       {},
    }
    for h in HUBS:
        code = h["code"]
        result["shanghai-rt"]["hubs"][code] = {
            "date_pairs": indexed.get(("shanghai-rt", code, None), {}),
            "default_pair": f"{sr['default_out']}|{sr['default_back']}",
        }
    # sanya-pek
    sp = TRIPS["sanya-pek"]
    result["sanya-pek"] = {
        "label":     sp["label"],
        "trip_type": "openjaw",
        "outbound_origin": sp["outbound"]["origin"],
        "inbound_dest":    sp["inbound"]["dest"],
        "outbound_dates":  sp["outbound"]["dates"],
        "outbound_default": sp["outbound"]["default"],
        "inbound_dates":   sp["inbound"]["dates"],
        "inbound_default": sp["inbound"]["default"],
        "hubs":            {},
    }
    for h in HUBS:
        code = h["code"]
        result["sanya-pek"]["hubs"][code] = {
            "outbound": indexed.get(("sanya-pek", code, "outbound"), {}),
            "inbound":  indexed.get(("sanya-pek", code, "inbound"), {}),
        }
    return result


def _date_pair_key(q: dict) -> str:
    if q["back_date"]: return f"{q['out_date']}|{q['back_date']}"
    return q["out_date"]


def match_and_collapse(query_record: dict) -> list[dict]:
    """
    在一个 query 内部把多源 options 按 flight_key 聚合成"匹配航班行"。

    返回:
      [
        {
          airline, depart_time, arrive_time, duration, stops, stop_detail,
          long_layover: bool,
          prices: {"Google Flights": {cny, native, url}, "Trip.com": {cny, native, url}},
          lowest_cny: int, lowest_source: str,
        },
        ...
      ]
    按 lowest_cny 升序。同源若有多个 match 同 key,取该源价格最低那条。
    """
    options = query_record.get("options", [])
    sources_meta = query_record.get("sources", {})
    by_key: dict[tuple, dict] = {}
    for o in options:
        # 给每个 option 算 long_layover (用于显示)
        long_lay = (
            o.get("max_layover_hr", 0) >= LONG_LAYOVER_THRESHOLD_HR
            or duration_hours(o.get("duration", "")) >= LONG_TRIP_THRESHOLD_HR
        )
        key = flight_key(o)
        entry = by_key.setdefault(key, {
            "airline":     o.get("airlines", ""),
            "depart_time": o.get("depart_time", ""),
            "arrive_time": o.get("arrive_time", ""),
            "duration":    o.get("duration", ""),
            "stops":       o.get("stops", 0),
            "stop_detail": o.get("stop_detail", ""),
            "long_layover": long_lay,
            "prices":      {},
        })
        src = o.get("source", "?")
        src_url = sources_meta.get(src, {}).get("url") or query_record.get("url", "")
        # 同源多条取最低
        existing = entry["prices"].get(src)
        if existing is None or o["price_cny"] < existing["cny"]:
            entry["prices"][src] = {
                "cny":    o["price_cny"],
                "native": o.get("price_native", ""),
                "url":    src_url,
            }
        # 补充更完整字段(如果之前是空)
        for k in ("airline", "depart_time", "arrive_time", "duration", "stop_detail"):
            if not entry.get(k):
                src_key = "airlines" if k == "airline" else k
                v = o.get(src_key, "")
                if v: entry[k] = v
        # 重新 evaluate long_layover (用所有源里最长的 layover)
        max_lay = max(o.get("max_layover_hr", 0),
                      0 if not entry.get("max_layover_hr") else entry["max_layover_hr"])
        entry["max_layover_hr"] = max_lay
        entry["long_layover"] = (
            max_lay >= LONG_LAYOVER_THRESHOLD_HR
            or duration_hours(entry["duration"]) >= LONG_TRIP_THRESHOLD_HR
        )

    # 计算每个 entry 的 lowest
    rows = []
    for entry in by_key.values():
        if not entry["prices"]: continue
        lowest_src = min(entry["prices"].keys(), key=lambda s: entry["prices"][s]["cny"])
        entry["lowest_cny"]    = entry["prices"][lowest_src]["cny"]
        entry["lowest_source"] = lowest_src
        rows.append(entry)
    rows.sort(key=lambda r: r["lowest_cny"])
    return rows


# ---- 渲染 ---------------------------------------------------------------

def render(data_path: Path = DATA, out_path: Path = OUT) -> Path:
    raw = json.loads(data_path.read_text())
    history_low = load_history_low()
    nested = build_nested(raw, history_low)

    # 收集所有数据源(用于 chip)
    all_sources = sorted({
        s for r in raw for s in (r.get("sources") or {}).keys()
    })
    sources_label = " · ".join(all_sources) if all_sources else "—"

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html"]),
    )
    tpl = env.get_template("dashboard.html")
    html = tpl.render(
        data_json=json.dumps(nested, ensure_ascii=False),
        ski_resorts=SKI_RESORTS,
        hubs=HUBS,
        default_hub=DEFAULT_HUB,
        sources_label=sources_label,
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )
    out_path.write_text(html, encoding="utf-8")
    print(f"Rendered → {out_path}")
    return out_path


if __name__ == "__main__":
    render()
