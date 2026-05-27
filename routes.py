"""
机票监控路线 — 新结构按 (trip × hub × dates) 三个维度组织,UI 层直接按这些字段过滤。

TRIPS: 用户视角的"行程类型",目前两种
  - shanghai-rt:     上海往返(标准 round-trip)
  - sanya-pek:       三亚去 / 北京回(open-jaw,两段独立 oneway)

HUBS: 日本端机场候选,UI 让用户选
  - CTS / NRT / HND
  - 默认 CTS(北海道滑雪首选)

SKI_RESORTS: 雪场 → 机场对照表(UI 顶部展示)
"""

# ---- 雪场 → 机场对照(UI 顶部展示) -------------------------------------
SKI_RESORTS = [
    {"region": "北海道", "name": "二世谷 Niseko",          "airport": "CTS"},
    {"region": "北海道", "name": "留寿都 Rusutsu",          "airport": "CTS"},
    {"region": "北海道", "name": "富良野 Furano",           "airport": "AKJ / CTS"},
    {"region": "北海道", "name": "Kiroro",                  "airport": "CTS"},
    {"region": "长野",   "name": "白马 Hakuba",             "airport": "NRT/HND(新干线)/ TOY"},
    {"region": "长野",   "name": "野泽温泉 Nozawa Onsen",   "airport": "NRT/HND"},
    {"region": "长野",   "name": "志贺高原 Shiga Kogen",    "airport": "NRT/HND"},
    {"region": "新潟",   "name": "苗场 Naeba / 神乐 Kagura","airport": "NRT/HND"},
    {"region": "东北",   "name": "安比高原 Appi Kogen",     "airport": "HNA / NRT/HND"},
    {"region": "东北",   "name": "藏王温泉 Zao Onsen",      "airport": "SDJ"},
]

# ---- 日本端机场候选 -----------------------------------------------------
HUBS = [
    {"code": "CTS", "name_cn": "札幌新千岁", "name_en": "Sapporo CTS",  "region": "北海道", "is_default": True},
    {"code": "NRT", "name_cn": "东京成田",   "name_en": "Tokyo Narita", "region": "本州",   "is_default": False},
    {"code": "HND", "name_cn": "东京羽田",   "name_en": "Tokyo Haneda", "region": "本州",   "is_default": False},
]

DEFAULT_HUB = next(h["code"] for h in HUBS if h["is_default"])

# ---- 行程定义 -----------------------------------------------------------
TRIPS = {
    "shanghai-rt": {
        "id":         "shanghai-rt",
        "label":      "上海往返",
        "trip_type":  "round",
        "origin":     "PVG",
        "dest_is_hub": True,
        # 用户可在 UI 下拉里选,默认值就是 default_out / default_back
        "out_dates":  ["2027-02-03", "2027-02-04", "2027-02-05"],
        "back_dates": ["2027-02-13", "2027-02-14", "2027-02-15"],
        "default_out":  "2027-02-04",
        "default_back": "2027-02-14",
    },
    "sanya-pek": {
        "id":        "sanya-pek",
        "label":     "三亚去 / 北京回",
        "trip_type": "openjaw",
        # 两段 oneway, UI 拼装
        "outbound": {
            "origin": "SYX", "dest_is_hub": True,
            "dates":   ["2027-02-08", "2027-02-09", "2027-02-10"],
            "default": "2027-02-09",
        },
        "inbound": {
            "dest": "PEK", "origin_is_hub": True,
            "dates":   ["2027-02-13", "2027-02-14", "2027-02-15"],
            "default": "2027-02-14",
        },
    },
}

AIRPORT_CN = {
    "PVG": "上海浦东", "SHA": "上海虹桥", "SYX": "三亚", "PEK": "北京首都",
    "CTS": "札幌新千岁", "NRT": "东京成田", "HND": "东京羽田",
    "AKJ": "旭川", "TOY": "富山", "HNA": "花卷", "SDJ": "仙台",
}


def expand_queries() -> list[dict]:
    """
    把 TRIPS × HUBS × date matrix 展开成扁平 query 列表,供 scraper 迭代。

    每个 query 长这样:
      {trip_id, hub, leg, origin, dest, out_date, back_date, trip_type}

    leg = None (round-trip) 或 "outbound" / "inbound" (open-jaw)
    """
    queries = []
    for hub in HUBS:
        h = hub["code"]
        # ---- shanghai-rt: PVG ⇄ hub ----
        t = TRIPS["shanghai-rt"]
        for out in t["out_dates"]:
            for back in t["back_dates"]:
                queries.append({
                    "trip_id":   "shanghai-rt",
                    "hub":       h,
                    "leg":       None,
                    "origin":    t["origin"],
                    "dest":      h,
                    "out_date":  out,
                    "back_date": back,
                    "trip_type": "round",
                })
        # ---- sanya-pek outbound: SYX → hub ----
        ob = TRIPS["sanya-pek"]["outbound"]
        for d in ob["dates"]:
            queries.append({
                "trip_id":   "sanya-pek",
                "hub":       h,
                "leg":       "outbound",
                "origin":    ob["origin"],
                "dest":      h,
                "out_date":  d,
                "back_date": None,
                "trip_type": "oneway",
            })
        # ---- sanya-pek inbound: hub → PEK ----
        ib = TRIPS["sanya-pek"]["inbound"]
        for d in ib["dates"]:
            queries.append({
                "trip_id":   "sanya-pek",
                "hub":       h,
                "leg":       "inbound",
                "origin":    h,
                "dest":      ib["dest"],
                "out_date":  d,
                "back_date": None,
                "trip_type": "oneway",
            })
    return queries


def default_query_ids() -> set[str]:
    """只对默认日期的 query 取唯一 id, 用于第一阶段先只抓默认"""
    ids = set()
    for hub in HUBS:
        h = hub["code"]
        t = TRIPS["shanghai-rt"]
        ids.add(query_id("shanghai-rt", h, None, t["origin"], h, t["default_out"], t["default_back"]))
        ob = TRIPS["sanya-pek"]["outbound"]
        ids.add(query_id("sanya-pek", h, "outbound", ob["origin"], h, ob["default"], None))
        ib = TRIPS["sanya-pek"]["inbound"]
        ids.add(query_id("sanya-pek", h, "inbound", h, ib["dest"], ib["default"], None))
    return ids


def query_id(trip_id: str, hub: str, leg: str | None, origin: str, dest: str,
             out_date: str, back_date: str | None) -> str:
    """每个 query 的稳定唯一 id, 当 JSON dict key"""
    leg_s = leg or "rt"
    back_s = back_date or "-"
    return f"{trip_id}|{hub}|{leg_s}|{origin}-{dest}|{out_date}|{back_s}"
