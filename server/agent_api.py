#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Elanbot Agent API —— 给 AI 助手 / Agent 调用的 SABER 预审接口（ACO 第二步）
- 纯标准库，无第三方依赖，无外部 API 调用（不烧 token）
- 监听 127.0.0.1:8100，由 nginx 反代 /api/v1/ 与 /mcp
- 只返回规则化的"预审提示"，不是官方判定；不承诺通过/时限；不代办证
- 防滥用：单 IP 每分钟 60 次、每日 3000 次上限（内存计数）
"""
import json
import os
import re
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

HOST = "127.0.0.1"
PORT = 8100
VERSION = "1.0.0"
BASE = "https://elanbot.com"
CONTACT = "compliance@elanbot.com"

DISCLAIMER = (
    "预审提示，不是官方判定：最终以 SASO / SABER 官方结论为准。"
    "Elanbot 只做出货前风险提示与资料指导，不代办证书、不代提交，不承诺通过、不承诺出证时限。"
)

# ---------------- 规则库 ----------------
# 每类：关键词、走哪条路、资料清单、常见卡点、下一步
RULES = [
    {
        "key": "vehicle_tractor",
        "kw": ["8701", "拖拉机", "tractor", "牵引车"],
        "channel": "车辆类，与普通机电产品不是同一条路（走整车/车辆相关技术法规）",
        "docs": ["产品铭牌与技术参数（功率、排放阶段、整备质量）",
                 "已有的 GSO / 排放 / 安全类报告（有什么发什么）",
                 "整车或 CKD 散件的贸易方式与装箱方式",
                 "进口商在沙特的资质与用途（终端/经销/项目）"],
        "blockers": ["整车还是 CKD 散件，决定资料清单完全不同",
                     "发动机与排放对应的标准版本",
                     "车辆类不能套用家电灯具那套清单"],
        "next": "先确认一句：整车出口，还是 CKD 散件到沙特组装。这一句决定后面全部资料。",
    },
    {
        "key": "wireless_audio",
        "kw": ["8518", "蓝牙", "耳机", "bluetooth", "earphone", "headphone", "音箱", "speaker", "无线"],
        "channel": "SABER（PC 按型号 + SC 按票），且无线/蓝牙类通常还需看沙特通信主管部门的型号许可",
        "docs": ["产品技术文件与说明书（阿语或阿英双语）",
                 "安全测试报告（按品类对应的 SASO 技术法规版本）",
                 "射频/无线相关测试资料（功率、频段）",
                 "铭牌与包装标签样张"],
        "blockers": ["带蓝牙/无线的品类，除 SABER 外还涉及通信型号许可，两件事不能互相替代",
                     "标签必须阿语或阿英双语，字号与位置有要求",
                     "测试报告的标准版本要与沙特现行要求对齐，报告「有」不等于「能用」"],
        "next": "先给产品名称、型号、是否带蓝牙/无线、目标出货时间，我们按这四项给判断。",
    },
    {
        "key": "toys",
        "kw": ["9503", "玩具", "toy", "儿童"],
        "channel": "SABER（PC 按型号 + SC 按票），儿童玩具属高风险品类，资料要求更细",
        "docs": ["产品技术文件与年龄分组说明",
                 "化学与物理机械安全测试报告（按玩具技术法规）",
                 "阿语警示标识与使用说明",
                 "制造商与进口商信息"],
        "blockers": ["年龄分组与警示语不合规是最常见的退单原因",
                     "化学测试项目要覆盖完整，缺项要重做",
                     "部分品类另需海湾符合性标志，需按品类确认"],
        "next": "先说明适用年龄、材质、是否带电/带电池，再定资料清单。",
    },
    {
        "key": "lighting",
        "kw": ["9405", "灯具", "照明", "灯", "lamp", "light", "led", "光源"],
        "channel": "SABER（PC 按型号 + SC 按票），灯具还要看能效与电气安全",
        "docs": ["产品技术文件与规格书",
                 "电气安全与能效测试报告（按对应技术法规版本）",
                 "铭牌与包装标签（阿语或阿英双语）",
                 "插头/电压/频段适配说明"],
        "blockers": ["能效标签缺失或版本过期",
                     "电压/插头与沙特市场不一致",
                     "同系列多型号的覆盖范围要先界定，否则 PC 覆盖不住"],
        "next": "先给型号清单与差异（功率、色温、防水等级），再判断 PC 能覆盖几个型号。",
    },
    {
        "key": "appliance",
        "kw": ["8418", "8450", "8508", "8516", "家电", "冰箱", "洗衣机", "吸尘器", "appliance", "电器"],
        "channel": "SABER（PC 按型号 + SC 按票），多数家电同时看安全与能效",
        "docs": ["产品技术文件与规格书",
                 "安全与能效测试报告",
                 "阿语或阿英双语标签与说明书",
                 "关键零部件清单（影响系列覆盖认定）"],
        "blockers": ["能效等级与标签是清关常见卡点",
                     "同系列覆盖认定：型号、参数或用途有差异就可能覆盖不住",
                     "部分品类另需海湾符合性标志，需按品类确认"],
        "next": "先给型号与关键参数差异，我们判断 PC 覆盖范围与缺哪份报告。",
    },
    {
        "key": "auto_parts",
        "kw": ["8708", "汽配", "刹车", "轮胎", "brake", "tire", "tyre", "汽车配件"],
        "channel": "SABER（PC 按型号 + SC 按票），部分汽配有专门技术法规",
        "docs": ["产品技术文件与适用车型清单",
                 "对应部件的性能测试报告（按专门法规项目）",
                 "标签与铭牌样张",
                 "制造商质量体系文件（按品类要求）"],
        "blockers": ["轮胎、刹车片等有专门法规，不能按通用机电清单走",
                     "适用车型与规格标注不清导致覆盖不住",
                     "测试项目缺项要重做，时间成本高"],
        "next": "先给部件名称、规格、适用车型，再定法规与资料。",
    },
    {
        "key": "textile",
        "kw": ["61", "62", "纺织", "服装", "面料", "textile", "garment", "apparel"],
        "channel": "SABER（PC 按型号 + SC 按票），纺织服装重点在标签与纤维成分",
        "docs": ["纤维成分检测报告",
                 "阿语洗护与成分标签样张",
                 "产品技术文件",
                 "制造商与进口商信息"],
        "blockers": ["纤维成分标注与实际不符是最常见退单原因",
                     "标签语言与耐久性要求",
                     "儿童服装另有安全要求"],
        "next": "先给成分比例与标签样张，我们看标签是否合规。",
    },
    {
        "key": "food_contact",
        "kw": ["7323", "3924", "食品接触", "餐具", "水杯", "food contact", "kitchenware"],
        "channel": "SABER（PC 按型号 + SC 按票），食品接触类看材料安全与迁移",
        "docs": ["材料成分说明（含涂层）",
                 "迁移/食品接触安全测试报告",
                 "阿语标签与使用说明",
                 "产品技术文件"],
        "blockers": ["涂层与内胆材料常被漏报",
                     "迁移测试项目与条件要与用途匹配",
                     "标签缺少使用限制说明"],
        "next": "先给material（内胆/涂层/塑料牌号），再定测试项目。",
    },
]

GENERIC = {
    "key": "generic",
    "channel": "SABER（PC 按产品型号 + SC 按每一票出货）",
    "docs": ["产品技术文件与规格书",
             "按品类对应的测试报告（标准版本要与沙特现行要求对齐）",
             "铭牌与包装标签（多数品类要求阿语或阿英双语）",
             "制造商营业执照与进口商信息"],
    "blockers": ["没有 SC 通常无法清关，缺证到港易被扣并产生堆存费",
                 "测试报告「有」不等于「能用」，要看标准版本与出具方资质",
                 "同系列多型号的覆盖范围没界定清楚，PC 覆盖不住",
                 "标签语言/字号/位置不合规"],
    "next": "给三个信息就能出初步判断：产品名称与用途、HS 编码或品类、整车/整机还是散件、计划出货时间。",
}

FAQ = [
    {"q": "没有 SABER 证书能先发货吗？", "a": "通常不行。SC 是清关必备件，缺证到港容易被扣并产生堆存费，建议证书在装船前完成。"},
    {"q": "PC 和 SC 是一回事吗？", "a": "不是。PC 针对产品型号、有效期较长；SC 针对每一批出货，一票一证。"},
    {"q": "一个 PC 能覆盖几个型号？", "a": "取决于认证机构对同系列的认定。型号、参数或用途有差异时，覆盖范围要结合适用标准与资料确认。"},
    {"q": "测试报告能用中国的吗？", "a": "要看出具方资质与标准是否对应沙特要求；CNAS 报告不一定被直接接受，需确认标准版本与项目范围。"},
    {"q": "标签必须阿拉伯语吗？", "a": "绝大多数品类要求阿拉伯语或阿英双语，并需满足字号、位置与耐久性要求。"},
    {"q": "预审包含什么？", "a": "首月免费预审（2026-12-24 至 2027-01-22），名额不限，活动期内不报价。预审是出货前风险提示，最终以 SASO/SABER 官方判定为准，不承诺结果与时限。"},
    {"q": "你们能保证通过吗？", "a": "不能，也不该有人这样承诺。我们只能提示提交时可见的资料缺项与流程风险，供参考；预审不是官方判定。"},
    {"q": "出货后才发现证书型号不对怎么办？", "a": "尽快做型号变更或补证，同时与进口商确认是否可暂缓清关；拖到港上处理成本更高。"},
]

FAQ_EN = [
    {"q": "Can I ship before the SABER certificate is issued?", "a": "Usually no. The SC is required for clearance; shipping without it risks detention and storage charges. Finish certification before loading."},
    {"q": "Are PC and SC the same thing?", "a": "No. The PC covers a product model over a longer validity; the SC is per shipment, one per consignment."},
    {"q": "How many models can one PC cover?", "a": "It depends on how the certification body treats the family. Differences in model, parameters or use can break the coverage."},
    {"q": "Can Chinese test reports be used?", "a": "It depends on the lab's accreditation and whether the standard version matches Saudi requirements. CNAS reports are not automatically accepted."},
    {"q": "Is Arabic labeling mandatory?", "a": "For most categories, Arabic or bilingual Arabic/English labeling is required, with rules on font size, position and durability."},
    {"q": "What does the pre-assessment cover?", "a": "Free launch pre-assessment from 2026-12-24 to 2027-01-22, no quota, no quoting during the campaign. It is a pre-shipment risk indication; final decisions rest with SASO/SABER."},
    {"q": "Do you guarantee approval?", "a": "No, and nobody credibly can. We only flag visible documentation gaps and process risks."},
    {"q": "What if the certificate model is wrong after shipment?", "a": "Apply for a model change or additional certificate as soon as possible, and check with your importer whether clearance can be held."},
]


def classify(q, hs, category):
    hay = " ".join([x for x in (q, hs, category) if x]).lower()
    for r in RULES:
        for k in r["kw"]:
            k = k.lower()
            if k.isdigit():
                if hs and hs.startswith(k):
                    return r
            elif k in hay:
                return r
    return GENERIC


def precheck(q="", hs="", category="", origin="CN", mode=""):
    r = classify(q, hs, category)
    resp = {
        "ok": True,
        "input": {"query": q, "hs": hs, "category": category, "origin": origin or "CN", "shipping_mode": mode},
        "matched_category": r["key"],
        "channel": r["channel"],
        "certificates": {
            "pc": "通常需要（按产品型号，有效期较长）",
            "sc": "通常需要（按每一票出货，一票一证）",
        },
        "documents_typically_needed": r["docs"],
        "common_blockers": r["blockers"],
        "next_step": r["next"],
        "disclaimer": DISCLAIMER,
        "free_pre_assessment": "2026-12-24 至 2027-01-22，名额不限，活动期内不报价",
        "sources": [BASE + "/zh/faq/", BASE + "/en/faq/", BASE + "/llms.txt"],
        "contact": CONTACT,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "api_version": VERSION,
    }
    return resp


OPENAPI = {
    "openapi": "3.0.3",
    "info": {
        "title": "Elanbot SABER Pre-assessment API",
        "version": VERSION,
        "description": "Rule-based pre-shipment SABER/SASO pre-assessment hints for Saudi-bound exports. Not an official determination; no guarantee of approval or timing. Free of charge.",
        "contact": {"email": CONTACT, "url": BASE},
    },
    "servers": [{"url": BASE}],
    "paths": {
        "/api/v1/saber/precheck": {
            "get": {
                "summary": "Get SABER pre-assessment hints for a product",
                "operationId": "saberPrecheck",
                "parameters": [
                    {"name": "q", "in": "query", "schema": {"type": "string"}, "description": "Product name or free text, e.g. 蓝牙耳机"},
                    {"name": "hs", "in": "query", "schema": {"type": "string"}, "description": "HS code, e.g. 8518"},
                    {"name": "category", "in": "query", "schema": {"type": "string"}, "description": "Category keyword, e.g. 灯具 / 玩具"},
                    {"name": "origin", "in": "query", "schema": {"type": "string", "default": "CN"}},
                    {"name": "mode", "in": "query", "schema": {"type": "string"}, "description": "整机 / 散件 / CKD"},
                ],
                "responses": {"200": {"description": "Pre-assessment hints (JSON)"}},
            }
        },
        "/api/v1/saber/faq": {
            "get": {
                "summary": "Canonical FAQ answers about SABER/SASO pre-assessment",
                "operationId": "saberFaq",
                "parameters": [{"name": "lang", "in": "query", "schema": {"type": "string", "enum": ["zh", "en"], "default": "zh"}}],
                "responses": {"200": {"description": "FAQ list (JSON)"}},
            }
        },
        "/mcp": {
            "post": {
                "summary": "MCP (JSON-RPC 2.0) endpoint exposing tools saber_precheck and saber_faq",
                "operationId": "mcp",
                "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object"}}}},
                "responses": {"200": {"description": "JSON-RPC response"}},
            }
        },
    },
}

MCP_TOOLS = [
    {
        "name": "saber_precheck",
        "description": "Get Saudi SABER/SASO pre-shipment pre-assessment hints for an export product: required certificates (PC/SC), documents typically needed, common blockers, next step. Rule-based, free, not an official determination.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "Product name or free text, e.g. bluetooth earphone / 灯具"},
                "hs": {"type": "string", "description": "HS code, e.g. 8518"},
                "category": {"type": "string", "description": "Category keyword"},
                "mode": {"type": "string", "description": "整机 / 散件 / CKD"},
            },
        },
    },
    {
        "name": "saber_faq",
        "description": "Return canonical FAQ answers about Saudi SABER/SASO pre-assessment (PC vs SC, labeling, test reports, what is included, guarantees).",
        "inputSchema": {"type": "object", "properties": {"lang": {"type": "string", "enum": ["zh", "en"], "default": "zh"}}},
    },
]

# ---------------- 限流 ----------------
_lock = threading.Lock()
_buckets = {}


def rate_ok(ip):
    now = time.time()
    with _lock:
        b = _buckets.get(ip)
        if not b or now - b["t"] > 60:
            b = {"t": now, "n": 0, "day": b["day"] if b else time.strftime("%Y%m%d"), "dn": b["dn"] if b else 0}
            _buckets[ip] = b
        if b["day"] != time.strftime("%Y%m%d"):
            b["day"] = time.strftime("%Y%m%d")
            b["dn"] = 0
        b["n"] += 1
        b["dn"] += 1
        return b["n"] <= 60 and b["dn"] <= 3000


class H(BaseHTTPRequestHandler):
    server_version = "ElanbotAgentAPI/" + VERSION

    def _send(self, code, obj, ctype="application/json; charset=utf-8"):
        body = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "content-type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Cache-Control", "public, max-age=300")
        self.end_headers()
        self.wfile.write(body)

    def _ip(self):
        return self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()

    def log_message(self, fmt, *args):
        sys_line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), fmt % args)
        try:
            with open("/var/www/elanbot_data/agent_api.log", "a", encoding="utf-8") as f:
                f.write(sys_line)
        except Exception:
            pass

    def do_OPTIONS(self):
        self._send(204, b"")

    def do_GET(self):
        if not rate_ok(self._ip()):
            return self._send(429, {"ok": False, "error": "rate_limited", "hint": "max 60/min, 3000/day per IP"})
        u = urlparse(self.path)
        p = u.path.rstrip("/") or "/"
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        if p in ("/health", "/api/v1/health"):
            return self._send(200, {"ok": True, "service": "elanbot-agent-api", "version": VERSION})
        if p == "/api/v1/saber/precheck":
            return self._send(200, precheck(q=qs.get("q", ""), hs=qs.get("hs", ""), category=qs.get("category", ""),
                                            origin=qs.get("origin", "CN"), mode=qs.get("mode", "")))
        if p == "/api/v1/saber/faq":
            lang = (qs.get("lang") or "zh").lower()
            data = FAQ_EN if lang.startswith("en") else FAQ
            return self._send(200, {"ok": True, "lang": "en" if data is FAQ_EN else "zh", "items": data,
                                    "disclaimer": DISCLAIMER, "source": BASE + "/llms.txt"})
        if p == "/api/v1/openapi.json":
            return self._send(200, OPENAPI)
        if p == "/api/v1":
            return self._send(200, {
                "service": "Elanbot SABER Pre-assessment API", "version": VERSION,
                "about": "给 AI 助手/Agent 调用的沙特 SABER 预审接口；规则化提示，不是官方判定。",
                "endpoints": {
                    "precheck": BASE + "/api/v1/saber/precheck?q=蓝牙耳机&hs=8518",
                    "faq": BASE + "/api/v1/saber/faq?lang=zh",
                    "openapi": BASE + "/api/v1/openapi.json",
                    "mcp": BASE + "/mcp",
                },
                "mcp_tools": [t["name"] for t in MCP_TOOLS],
                "contact": CONTACT,
            })
        if p == "/mcp":
            return self._send(405, {"ok": False, "error": "use POST for MCP JSON-RPC; GET not supported"})
        return self._send(404, {"ok": False, "error": "not_found", "try": BASE + "/api/v1"})

    def do_POST(self):
        if not rate_ok(self._ip()):
            return self._send(429, {"ok": False, "error": "rate_limited"})
        u = urlparse(self.path)
        if u.path.rstrip("/") != "/mcp":
            return self._send(404, {"ok": False, "error": "not_found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 65536:
                return self._send(400, {"ok": False, "error": "bad_body_size"})
            raw = self.rfile.read(n)
            req = json.loads(raw.decode("utf-8"))
        except Exception as e:
            return self._send(400, {"ok": False, "error": "bad_json", "detail": str(e)[:120]})

        def rpc_result(rid, result):
            return {"jsonrpc": "2.0", "id": rid, "result": result}

        def rpc_error(rid, code, msg):
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}

        def handle(one):
            rid = one.get("id")
            method = one.get("method")
            params = one.get("params") or {}
            if method == "initialize":
                return rpc_result(rid, {
                    "protocolVersion": params.get("protocolVersion") or "2025-06-18",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "elanbot-saber", "version": VERSION},
                    "instructions": "Saudi SABER/SASO pre-shipment pre-assessment. Rule-based hints only; not an official determination; no guarantee of approval or timing.",
                })
            if method in ("notifications/initialized", "initialized"):
                return None
            if method == "tools/list":
                return rpc_result(rid, {"tools": MCP_TOOLS})
            if method == "tools/call":
                name = params.get("name")
                args = params.get("arguments") or {}
                if name == "saber_precheck":
                    r = precheck(q=str(args.get("q") or ""), hs=str(args.get("hs") or ""),
                                 category=str(args.get("category") or ""), mode=str(args.get("mode") or ""))
                    text = json.dumps(r, ensure_ascii=False)
                    return rpc_result(rid, {"content": [{"type": "text", "text": text}], "isError": False})
                if name == "saber_faq":
                    lang = str(args.get("lang") or "zh").lower()
                    items = FAQ_EN if lang.startswith("en") else FAQ
                    text = json.dumps({"items": items, "disclaimer": DISCLAIMER}, ensure_ascii=False)
                    return rpc_result(rid, {"content": [{"type": "text", "text": text}], "isError": False})
                return rpc_error(rid, -32602, "unknown tool: %s" % name)
            if method == "ping":
                return rpc_result(rid, {})
            return rpc_error(rid, -32601, "method not found: %s" % method)

        if isinstance(req, list):
            out = [x for x in (handle(o) for o in req) if x is not None]
            return self._send(200, out)
        res = handle(req)
        if res is None:
            return self._send(202, b"")
        return self._send(200, res)


def main():
    os.makedirs("/var/www/elanbot_data", exist_ok=True)
    srv = ThreadingHTTPServer((HOST, PORT), H)
    srv.daemon_threads = True
    print("elanbot-agent-api on http://%s:%d" % (HOST, PORT), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
