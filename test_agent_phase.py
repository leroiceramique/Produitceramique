#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_agent_phase1.py — بطارية اختبار Le Roi AI (المرحلة الأولى، قراءة فقط).
معزولة تماماً: بلا قاعدة بيانات، بلا شبكة، بلا توكن. تحاكي وحدة التطبيق وتتحقق من:
الصلاحيات، الحصص والسقوف، قناع الأسرار، تحقق مدخلات الأدوات، سلامة السجل (قراءة فقط)،
دورة الرسالة كاملة (نموذج محاكى + قواعد محلية)، تسجيل المسارات، وحقن الواجهة.
التشغيل: python test_agent_phase1.py   أو: python -m unittest test_agent_phase1 -v"""
import asyncio
import inspect
import json
import re
import sys
import time
import types
import unittest


import leroi_ai  # noqa: E402


# ═══════════════ محاكاة وحدة التطبيق (بديل bot.py في الاختبار) ═══════════════
def install_fake_bot():
    fake = types.ModuleType("bot")
    fake.psycopg2 = None
    fake.get_connection = lambda: None
    fake.release_connection = lambda conn: None
    fake._pwa_perm_map = lambda u: set(u.get("perms", []))
    fake._pwa_guard = lambda u, x: (u, None)

    async def _auth_ok(request):
        return getattr(request, "_user", None)

    async def fake_run(fn, *a, **k):
        return fn(*a, **k)

    fake._pwa_auth_user = _auth_ok
    fake._pwa_run = fake_run
    fake._audit_log = lambda *a, **k: None
    sys.modules["bot"] = fake
    return fake


FAKE = install_fake_bot()
X_LOG = []          # سجل كتابات _x في الاختبار
Q_FAKE = None       # دالة قراءة بديلة تضبطها كل شعبة


def fake_q(sql, args=(), fetch=None):
    if Q_FAKE:
        return Q_FAKE(sql, args, fetch)
    return [] if fetch == "all" else ({} if fetch == "one" else 0)


ADMIN = {"id": 1, "role": "admin", "name": "المالك"}
SELLER = {"id": 2, "role": "seller", "name": "بائع", "perms": ["search"]}
GRANTED = {"id": 3, "role": "seller", "name": "مصرح", "perms": ["agent_use", "search"]}


class Base(unittest.TestCase):
    def setUp(self):
        global Q_FAKE, X_LOG
        Q_FAKE = None
        X_LOG = []
        leroi_ai._q = fake_q
        leroi_ai._x = lambda sql, args=(): X_LOG.append((sql[:60], args)) or True
        leroi_ai.CFG["enabled"] = True
        leroi_ai.CFG["key"] = ""
        leroi_ai.CFG["msg_per_min"] = 12
        leroi_ai._THROTTLE.clear()
        leroi_ai._PENDING.clear()
        leroi_ai._SEED_DONE = False
        leroi_ai._SET_CACHE = {"v": 0.0, "d": {}}


# ═══════════════ 1) قناع الأسرار ═══════════════
class TestMask(Base):
    def test_bot_token(self):
        s = leroi_ai.mask_secrets("conn 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw failed")
        self.assertNotIn("AAHdqTcv", s)
        self.assertIn("[توكن-مقطوع]", s)

    def test_api_keys(self):
        s = leroi_ai.mask_secrets("key sk-AbCdEf123456789012345 and gsk_1234567890abcdef")
        self.assertNotIn("AbCdEf123456789012345", s)
        self.assertNotIn("1234567890abcdef", s)

    def test_postgres_url(self):
        s = leroi_ai.mask_secrets("postgresql://user:pass@host/db")
        self.assertNotIn("pass@host", s)

    def test_kv(self):
        s = leroi_ai.mask_secrets("API_KEY: Zm9vYmFyMTIzNDU2Nzg5")
        self.assertNotIn("Zm9vYmFy", s)

    def test_clean_text(self):
        self.assertEqual(le_roi_clean := leroi_ai.clean_text("a\x00b\x1fc", 10), "a b c")
        self.assertEqual(len(le_roi_clean := leroi_ai.clean_text("x" * 99, 10)), 10)


# ═══════════════ 2) تحقق مدخلات الأدوات ═══════════════
class TestArgs(Base):
    def test_missing_required(self):
        with self.assertRaises(le := leroi_ai.AgentError):
            leroi_ai.validate_args("agent_search_products", {})

    def test_unknown_key(self):
        with self.assertRaises(le := leroi_ai.AgentError):
            leroi_ai.validate_args("agent_search_products", {"q": "سemento", "hacked": 1})

    def test_bad_type(self):
        with self.assertRaises(le := leroi_ai.AgentError):
            leroi_ai.validate_args("agent_product_detail", {"product_id": "abc"})

    def test_out_of_range(self):
        with self.assertRaises(le := leroi_ai.AgentError):
            leroi_ai.validate_args("agent_search_products", {"q": "س", "limit": 999})
        with self.assertRaises(le := leroi_ai.AgentError):
            leroi_ai.validate_args("agent_product_detail", {"product_id": 0})

    def test_ok_and_coercion(self):
        out = leroi_ai.validate_args("agent_product_detail", {"product_id": "12"})
        self.assertEqual(out, {"product_id": 12})
        out = leroi_ai.validate_args("agent_search_products", {"q": "  سمنت  "})
        self.assertEqual(out["q"], "سمنت")


# ═══════════════ 3) سلامة السجل — قراءة فقط بالضبط ═══════════════
class TestRegistry(Base):
    def test_twelve_tools(self):
        """v236: 9 أدوات قراءة أصيلة + تقرير + أداة كتابة (إضافة سلعة، حركة كمية)."""
        self.assertEqual(len(leroi_ai._TOOLS), 12)
        self.assertEqual(len(set(leroi_ai._TOOLS)), 12)

    def test_write_tools_flagged_class_b(self):
        """v236: أدوات الكتابة موسومة B وقراءتها A — بوابة التأكيد والصلاحية."""
        self.assertEqual(leroi_ai._TOOLS["agent_stock_move"]["cls"], "B")
        self.assertEqual(leroi_ai._TOOLS["agent_add_product"]["cls"], "B")
        self.assertEqual(leroi_ai._TOOLS["agent_report"]["cls"], "A")
        for name, meta in leroi_ai._TOOLS.items():
            if meta.get("cls", "A") == "B":
                self.assertTrue(meta.get("write"))
            else:
                self.assertNotIn("write", meta)

    def test_no_writes_in_read_tools(self):
        """v236: أدوات القراءة الأصيلة الـ 10 تبقى بلا أي كتابة — الكتابة في فئة B فقط."""
        read_names = [n for n, m in leroi_ai._TOOLS.items() if m.get("cls", "A") == "A"]
        self.assertEqual(len(read_names), 10)
        for name in read_names:
            src = inspect.getsource(leroi_ai._TOOLS[name]["run"])
            for bad in ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE "):
                self.assertNotIn(bad, src, "الأداة %s تحوي %s" % (name, bad))

    def test_schema_ddl_only_new_tables(self):
        joined = "\n".join(leroi_ai._SCHEMA)
        self.assertNotIn("DROP", joined)
        self.assertNotIn("ALTER", joined)
        for stmt in leroi_ai._SCHEMA:
            self.assertTrue(stmt.startswith("CREATE TABLE IF NOT EXISTS")
                            or stmt.startswith("CREATE INDEX IF NOT EXISTS"))
        self.assertIn("REFERENCES users(id)", leroi_ai._SCHEMA[0])

    def test_owner_tools_flagged(self):
        self.assertTrue(leroi_ai._TOOLS["agent_audit_search"]["owner"])
        self.assertTrue(leroi_ai._TOOLS["agent_system_status"]["owner"])
        self.assertFalse(leroi_ai._TOOLS["agent_search_products"]["owner"])

    def test_llm_specs_shape(self):
        specs = leroi_ai.tool_specs_for_llm()
        self.assertEqual(len(specs), 12)
        s = specs[0]
        self.assertEqual(s["type"], "function")
        self.assertIn("parameters", s["function"])

    def test_write_gate_needs_confirm(self):
        """v236: أداة كتابة بلا confirm تعيد need_confirm ولا تلمس قاعدة البيانات."""
        async def _run():
            out = await leroi_ai.run_tool("agent_stock_move",
                                          {"product_id": 3, "direction": "in", "quantity": 2},
                                          {"id": 1, "role": "admin"})
            return out
        out = asyncio.run(_run())
        self.assertTrue(out.get("need_confirm"))
        self.assertFalse(out.get("ok", True))

    def test_unknown_tool_rejected(self):
        with self.assertRaises(le := leroi_ai.AgentError):
            leroi_ai.validate_args("agent_nuke_database", {})


# ═══════════════ 4) الصلاحيات ═══════════════
class TestPerms(Base):
    def test_admin_allowed(self):
        self.assertTrue(leroi_ai._agent_allowed(ADMIN))

    def test_plain_seller_denied(self):
        self.assertFalse(leroi_ai._agent_allowed(SELLER))

    def test_agent_use_grant(self):
        self.assertTrue(leroi_ai._agent_allowed(GRANTED))

    def test_none_denied(self):
        self.assertFalse(leroi_ai._agent_allowed(None))

    def test_owner_tools_for_admin_only(self):
        self.assertTrue(leroi_ai._is_owner_level(ADMIN))
        self.assertFalse(leroi_ai._is_owner_level(SELLER))

    def test_owner_tool_rejects_seller(self):
        async def go():
            return await leroi_ai.run_tool("agent_audit_search", {"q": "x"}, SELLER)
        with self.assertRaises(leroi_ai.AgentError):
            asyncio.run(go())


# ═══════════════ 5) الحصص والسقوف والخنق ═══════════════
class TestBudget(Base):
    def test_over_daily_in(self):
        global Q_FAKE
        leroi_ai._SET_CACHE = {"v": time.time(), "d": {"leroi_ai.daily_in": "100"}}
        Q_FAKE = lambda sql, args, fetch: ({"tin": 500, "tout": 0} if "tokens_in" in sql
                                           else {"c": 0}) if fetch == "one" else []
        ok, why = leroi_ai._budget_ok(1)
        self.assertFalse(ok)
        self.assertIn("حصتك", why)

    def test_over_month_budget(self):
        global Q_FAKE
        Q_FAKE = lambda sql, args, fetch: ({"tin": 0, "tout": 0} if "tokens_in" in sql
                                           else {"c": 99.0}) if fetch == "one" else []
        ok, why = leroi_ai._budget_ok(1)
        self.assertFalse(ok)
        self.assertIn("ميزانية", why)

    def test_under_caps_ok(self):
        global Q_FAKE
        Q_FAKE = lambda sql, args, fetch: ({"tin": 1, "tout": 1} if "tokens_in" in sql
                                           else {"c": 0.1}) if fetch == "one" else []
        ok, why = leroi_ai._budget_ok(1)
        self.assertTrue(ok)
        self.assertEqual(why, "")

    def test_throttle(self):
        leroi_ai.CFG["msg_per_min"] = 3
        flags = [leroi_ai._throttle_ok(9) for _ in range(5)]
        self.assertEqual(flags[:3], [True, True, True])
        self.assertFalse(flags[3])
        self.assertFalse(flags[4])


# ═══════════════ 6) دورة الرسالة — قواعد محلية ونموذج محاكى ═══════════════
class TestFlow(Base):
    def setUp(self):
        super().setUp()
        leroi_ai._SET_CACHE = {"v": 0.0, "d": {}}
        global Q_FAKE
        Q_FAKE = self._q
        self.saved_run_tool = leroi_ai.run_tool
        self.saved_llm = leroi_ai._llm

    def tearDown(self):
        leroi_ai.run_tool = self.saved_run_tool
        leroi_ai._llm = self.saved_llm  # v236.1: لا تسريب حالة بين الشعب

    def _q(self, sql, args, fetch):
        if "FROM agent_conversations WHERE user_id" in sql:
            return {"id": 77}
        if "tokens_in" in sql:
            return {"tin": 0, "tout": 0}
        if "SUM(cost_usd)" in sql:
            return {"c": 0.0}
        if "FROM agent_messages" in sql:
            return []
        return {"tin": 0, "tout": 0} if fetch == "one" else []

    def test_local_engine_flow(self):
        async def fake_tool(name, args, user):
            return {"ok": True, "tool": name, "low_stock": [{"name": "سمنت 50كغ", "quantity": 2,
                                                             "minimum_stock": 10}]}
        leroi_ai.run_tool = fake_tool
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "شنو السلع التي قاربت على النفاد؟", None))
        self.assertEqual(out["engine"], "local")
        self.assertIn("سمنت 50كغ", out["reply"])
        self.assertIn("agent_low_stock", out["tools"])
        roles = [sql_args for sql_args in X_LOG if "agent_messages" in sql_args[0]]
        self.assertTrue(any("user" in str(a) for _, a in roles))
        self.assertTrue(any("agent" in str(a) for _, a in roles))

    def test_unknown_intent_gives_capabilities(self):
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "مرحبا", None))
        self.assertIn("أستطيع الآن", out["reply"])

    def test_llm_tool_cycle(self):
        leroi_ai.CFG["key"] = "test-key"
        calls = {"n": 0}

        async def fake_llm(messages, tools):
            calls["n"] += 1
            if calls["n"] == 1:
                return ({"content": None, "tool_calls": [{"id": "c1", "function": {
                    "name": "agent_stats_today", "arguments": "{}"}}]},
                    {"prompt_tokens": 100, "completion_tokens": 20})
            return ({"content": "حصيلة اليوم: 3 حركات"}, {"prompt_tokens": 120, "completion_tokens": 30})

        async def fake_tool(name, args, user):
            return {"ok": True, "tool": name, "today": {"movements_today": 3}}

        leroi_ai._llm = fake_llm
        leroi_ai.run_tool = fake_tool
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "ملخص اليوم", None))
        self.assertEqual(out["engine"], "llm")
        self.assertIn("3 حركات", out["reply"])
        self.assertIn("agent_stats_today", out["tools"])
        self.assertEqual(out["tokens"]["in"], 220)
        tool_rows = [a for s, a in X_LOG if "agent_messages" in s and "tool" in json.dumps(a, default=str)]
        self.assertTrue(tool_rows)

    def test_llm_failure_falls_back_to_rules(self):
        leroi_ai.CFG["key"] = "test-key"

        async def broken_llm(messages, tools):
            raise leroi_ai.LLMError("http-500")

        async def fake_tool(name, args, user):
            return {"ok": True, "tool": name, "pending": []}

        leroi_ai._llm = broken_llm
        leroi_ai.run_tool = fake_tool
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "الطلبات المعلقة", None))
        self.assertEqual(out["engine"], "local")

    def test_empty_message_rejected(self):
        with self.assertRaises(le := leroi_ai.AgentError):
            asyncio.run(leroi_ai.handle_message(ADMIN, "   ", None))

    def test_tool_failure_is_reported_not_raised(self):
        async def broken_tool(name, args, user):
            raise RuntimeError("db down")

        leroi_ai.run_tool = broken_tool
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "الطلبات المعلقة", None))
        self.assertIn("تعذر", out["reply"])

    def test_content_tool_fallback_protocol(self):
        msg = {"content": '{"tool": "agent_low_stock", "args": {"limit": 5}}'}
        call = leroi_ai._parse_content_tool(msg)
        self.assertEqual(call["function"]["name"], "agent_low_stock")
        self.assertIsNone(le_roi_none := leroi_ai._parse_content_tool({"content": "نص عادي"}))


# ═══════════════ 7) المسارات وحقن الواجهة ═══════════════
class TestWiring(Base):
    def test_routes_registered(self):
        import aiohttp
        app = aiohttp.web.Application()
        leroi_ai._ensure_seeded = lambda: None
        leroi_ai.register_routes(app)
        paths = {r.resource.canonical for r in app.router.routes()}
        for want in ("/api/agent/status", "/api/agent/message", "/api/agent/conversations",
                     "/api/agent/history/{cid}", "/api/agent/usage", "/api/agent/diag"):
            self.assertIn(want, paths)

    def test_pwa_inject_once(self):
        html = "<html><body><p>س</p></body></html>"
        out1 = leroi_ai.pwa_inject(html)
        self.assertEqual(out1.count(leroi_ai.HTML_MARKER), 1)
        out2 = leroi_ai.pwa_inject(out1)
        self.assertEqual(out2, out1, "الحقن غير idempotent")

    def test_pwa_inject_guard_weird_html(self):
        html = "<html><body>x</body>y</body>z</html>"
        self.assertEqual(le_roi_same := leroi_ai.pwa_inject(html), html)
        self.assertEqual(le_roi_none := leroi_ai.pwa_inject(None), None)

    def test_snippet_has_no_secrets(self):
        low = leroi_ai._PWA_SNIPPET.lower()
        for bad in ("api_key", "bearer", "token=", "password"):
            self.assertNotIn(bad, low, "مقتطف الواجهة يحوي: " + bad)

    def test_snippet_uses_session_token_header(self):
        self.assertIn("X-Session-Token", leroi_ai._PWA_SNIPPET)
        self.assertIn("ceram_sess", leroi_ai._PWA_SNIPPET)

    def test_disabled_guard(self):
        leroi_ai.CFG["enabled"] = False
        resp = leroi_ai._guard_enabled()
        self.assertEqual(resp.status, 503)
        leroi_ai.CFG["enabled"] = True
        self.assertIsNone(le_roi_ok := leroi_ai._guard_enabled())

    def test_masking_in_reply_path(self):
        # رد الأداة يحمل سراً → يجب أن يُقطع قبل الحفظ
        secret_reply = "تم: توكن 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
        masked = leroi_ai.mask_secrets(secret_reply)
        self.assertNotIn("AAHdqTcv", masked)
        self.assertNotIn(le_roi_raw := secret_reply, masked)


# ═══════════════ 8) الصمود v236.1 — لا «خلل غير متوقع» مهما فشل ═══════════════
class TestResilience(Base):
    """انحدار خلل الإنتاج: أخطاء النقل كانت تتسرب فوق LLMError وتظهر
    «خلل غير متوقع في الوكيل» — الآن كل فشل يعود رداً محلياً منظماً."""

    def _boom_session(self, exc):
        import aiohttp

        class BoomSession:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            def post(self, *a, **k):
                raise exc

        return aiohttp, BoomSession

    def test_llm_once_wraps_client_error(self):
        import aiohttp
        aiohttp, Boom = self._boom_session(aiohttp.ClientError("conn reset"))
        orig = aiohttp.ClientSession
        aiohttp.ClientSession = Boom
        try:
            with self.assertRaises(leroi_ai.LLMError):
                asyncio.run(leroi_ai._llm_once(
                    {"name": "glm", "key": "k", "base": "https://x", "model": "m"}, [], None))
        finally:
            aiohttp.ClientSession = orig

    def test_llm_once_wraps_timeout(self):
        import aiohttp
        aiohttp, Boom = self._boom_session(asyncio.TimeoutError())
        orig = aiohttp.ClientSession
        aiohttp.ClientSession = Boom
        try:
            with self.assertRaises(leroi_ai.LLMError):
                asyncio.run(leroi_ai._llm_once(
                    {"name": "glm", "key": "k", "base": "https://x", "model": "m"}, [], None))
        finally:
            aiohttp.ClientSession = orig

    def test_llm_never_leaks_non_llm_error(self):
        async def broken_once(p, messages, tools):
            raise RuntimeError("unexpected leak")

        saved = leroi_ai._llm_once
        leroi_ai._llm_once = broken_once
        try:
            leroi_ai.CFG["key"] = "test-key"
            with self.assertRaises(leroi_ai.LLMError):
                asyncio.run(leroi_ai._llm([{"role": "user", "content": "س"}], None))
        finally:
            leroi_ai._llm_once = saved

    def test_transport_leak_falls_back_to_local_reply(self):
        """أخطر سيناريو إنتاج: فشل شبكة غير LLMError → رد محلي بدل 500."""
        leroi_ai.CFG["key"] = "test-key"

        async def leaking_llm(messages, tools):
            raise RuntimeError("simulated transport leak")

        async def fake_tool(name, args, user):
            return {"ok": True, "tool": name, "pending": []}

        saved = (leroi_ai._llm, leroi_ai.run_tool)
        leroi_ai._llm, leroi_ai.run_tool = leaking_llm, fake_tool
        try:
            out = asyncio.run(leroi_ai.handle_message(ADMIN, "الطلبات المعلقة", None))
        finally:
            leroi_ai._llm, leroi_ai.run_tool = saved
        self.assertEqual(out["engine"], "local")
        self.assertTrue(out["reply"])

    def test_db_failure_degrades_to_reply_without_save(self):
        """جداول الوكيل ناقصة أو قاعدة بيانات متعطلة → رد صالح وconversation_id=0."""
        def raiser(sql, args=(), fetch=None):
            raise RuntimeError("agent_messages missing")

        saved_q, saved_x = leroi_ai._q, leroi_ai._x
        leroi_ai._q, leroi_ai._x = raiser, raiser
        try:
            out = asyncio.run(leroi_ai.handle_message(ADMIN, "مرحبا", None))
        finally:
            leroi_ai._q, leroi_ai._x = saved_q, saved_x
        self.assertTrue(out["reply"])
        self.assertEqual(out["conversation_id"], 0)
        self.assertEqual(out["engine"], "local")

    def test_db_failure_still_answers_stock_query(self):
        """سؤال مخزون مع قاعدة بيانات معطلة → رسالة عربية منظمة لا انهيار."""
        def raiser(sql, args=(), fetch=None):
            raise RuntimeError("db down")

        saved_q, saved_x = leroi_ai._q, leroi_ai._x
        leroi_ai._q, leroi_ai._x = raiser, raiser
        try:
            out = asyncio.run(leroi_ai.handle_message(ADMIN, "كم بقي من السلعة سمنت؟", None))
        finally:
            leroi_ai._q, leroi_ai._x = saved_q, saved_x
        self.assertIn("تعذر", out["reply"])

    def test_generic_error_message_is_diagnosable(self):
        """أي تسريب مستقبلي يرجع بنوع الخطأ بين قوسين ليقرأه المطور من الشاشة."""
        class FakeReq:
            _user = ADMIN

            async def json(self):
                return {"text": "س"}

        saved = leroi_ai.handle_message

        async def boom(user, text, conv_id=None):
            raise RuntimeError("boom-diag")

        leroi_ai.handle_message = boom
        try:
            resp = asyncio.run(leroi_ai._h_message(FakeReq()))
        finally:
            leroi_ai.handle_message = saved
        self.assertEqual(resp.status, 500)
        body = json.loads(resp.text)
        self.assertIn("RuntimeError", body["error"])
        self.assertIn("التطبيق الأساسي سليم", body["error"])

    def test_greeting_added_once_only(self):
        """منع تكرار الترحيب عند إعادة فتح اللوحة (خلل الشاشة في اللقطة)."""
        self.assertIn("if(!M.children.length)add(", leroi_ai._PWA_SNIPPET)

    def test_agent_version_bumped(self):
        """الإصدار يظهر في /api/agent/status للتأكد من وصول الرفع إلى Render."""
        self.assertEqual(leroi_ai.AGENT_VERSION, "p2.2")


# ═══════════════ v237: القواعد المحلية الموسعة — كتابة بتأكيد وتوضيح ═══════════════
class TestLocalWrites(Base):
    """بلاغات المالك: «أضف 50 علبة الى chanel beige» و«اضف سلعة جديدة داخل فئة»
    و«كم بقي» كانت ترجع رسالة القدرات — الآن تُنفَّذ أو تُوضَّح في المحرك المحلي."""

    def setUp(self):
        super().setUp()
        self.saved_run_tool = leroi_ai.run_tool
        self.calls = []

        async def fake_tool(name, args, user):
            self.calls.append((name, dict(args)))
            if name == "agent_search_products":
                return {"ok": True, "products": [{"id": 42, "name": "chanel beige 30/90",
                                                  "quantity": 100, "location": "المخزن"}],
                        "count": 1, "query": args.get("q")}
            if name == "agent_stock_move":
                if not args.get("confirm"):
                    return {"ok": False, "need_confirm": True, "tool": name}
                return {"ok": True, "verified": True, "message": "الكمية الآن: 150"}
            if name == "agent_add_product":
                if not args.get("confirm"):
                    return {"ok": False, "need_confirm": True, "tool": name}
                return {"ok": True, "verified": True, "message": "أُضيفت"}
            if name == "agent_report":
                return {"ok": True, "days": args.get("days", 7), "report": "تقرير آخر %s أيام" % args.get("days", 7)}
            return {"ok": True, "tool": name}

        leroi_ai.run_tool = fake_tool

    def tearDown(self):
        leroi_ai.run_tool = self.saved_run_tool
        super().tearDown()

    def test_add_boxes_to_existing_product_needs_confirm(self):
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "أضف 50 علبة الى chanel beige 30/90", None))
        self.assertIn("تأكيد", out["reply"])
        self.assertIn("chanel beige 30/90", out["reply"])
        pend = leroi_ai._PENDING.get(ADMIN["id"])
        self.assertEqual(pend["tool"], "agent_stock_move")
        self.assertEqual(pend["args"]["quantity"], 50)
        self.assertEqual(pend["args"]["direction"], "in")

    def test_confirm_yes_executes_and_verifies(self):
        leroi_ai._PENDING[ADMIN["id"]] = {"kind": "confirm", "tool": "agent_stock_move",
                                          "args": {"product_id": 42, "direction": "in",
                                                   "quantity": 50}, "ts": time.time(), "label": "س"}
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "نعم", None))
        self.assertIn("تم التنفيذ والتحقق", out["reply"])
        self.assertNotIn(ADMIN["id"], leroi_ai._PENDING)

    def test_cancel_does_not_execute(self):
        leroi_ai._PENDING[ADMIN["id"]] = {"kind": "confirm", "tool": "agent_stock_move",
                                          "args": {"product_id": 42, "direction": "out",
                                                   "quantity": 5}, "ts": time.time(), "label": "س"}
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "إلغاء", None))
        self.assertIn("ألغيت", out["reply"])
        names = [n for n, _ in self.calls]
        self.assertNotIn("agent_stock_move", names)

    def test_add_product_in_category_asks_name(self):
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "اضف سلعة جديدة داخل فئة motif", None))
        self.assertIn("اسم السلعة", out["reply"])
        pend = leroi_ai._PENDING.get(ADMIN["id"])
        self.assertEqual(pend["kind"], "await_name")

    def test_await_name_then_confirm_flow(self):
        leroi_ai._PENDING[ADMIN["id"]] = {"kind": "await_name", "ts": time.time()}
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "motif beige 30/90", None))
        self.assertIn("تأكيد", out["reply"])
        pend = leroi_ai._PENDING.get(ADMIN["id"])
        self.assertEqual(pend["args"]["name"], "motif beige 30/90")

    def test_bare_how_much_left_asks_which_product(self):
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "كم بقي", None))
        self.assertIn("أي سلعة", out["reply"])

    def test_report_days(self):
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "أعطني تقرير آخر 7 أيام", None))
        self.assertIn("تقرير", out["reply"])
        self.assertIn("agent_report", out["tools"])

    def test_move_out_asks_confirm(self):
        out = asyncio.run(leroi_ai.handle_message(ADMIN, "أخرج 5 من السلعة chanel beige", None))
        self.assertIn("تأكيد", out["reply"])
        pend = leroi_ai._PENDING.get(ADMIN["id"])
        self.assertEqual(pend["args"]["direction"], "out")
        self.assertEqual(pend["args"]["quantity"], 5)

    def test_write_disabled_blocks_local_writes(self):
        leroi_ai.CFG["write_enabled"] = False
        try:
            out = asyncio.run(leroi_ai.handle_message(ADMIN, "أضف سلعة سمنت كمية 10", None))
        finally:
            leroi_ai.CFG["write_enabled"] = True
        self.assertIn("معطلة", out["reply"])
        self.assertNotIn(ADMIN["id"], leroi_ai._PENDING)


if __name__ == "__main__":
    unittest.main(verbosity=2)
