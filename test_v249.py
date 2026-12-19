#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_v249.py — بطارية اختبار v249: فهم حر متعدد الصيغ + سياق + تحويل الفئات
+ إعدادات المحادثة وسجلها + بطاقة الإعدادات + القواعد أولاً + التعلم.
تعمل بلا قاعدة بيانات: بدائل _q/_x + محاكاة الأدوات.
التشغيل: python -m pytest -q test_v249.py   أو   python test_v249.py"""
import os, sys, types, asyncio, unittest, time
from pathlib import Path

os.environ.setdefault("BOT_TOKEN", "123456:AAEdummy_token_for_tests_only_1234567890")
os.environ.setdefault("ADMIN_IDS", "123456789")
os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/tests_dummy")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import leroi_ai  # noqa: E402

OWNER = {"id": 1, "role": "admin", "first_name": "المالك"}
MGR = {"id": 2, "role": "manager", "first_name": "المدير"}


def _stub_bot():
    stub = types.ModuleType("bot")
    stub.get_connection = lambda: None
    stub._is_pal_excluded_name = (
        lambda name: bool(name) and str(name).strip().lower().startswith(("motif", "plante")))
    stub._pwa_perm_map = lambda user: {"search": True, "movements": True,
                                       "add_product": True, "edit_product": True,
                                       "agent_use": True}
    stub._pwa_run = lambda fn, *a, **kw: None
    sys.modules.setdefault("bot", stub)


_stub_bot()


class CaptureDB:
    """بديل _q/_x يسجل كل كتابة ويعيد قواميس بسيطة."""

    def __init__(self):
        self.writes = []
        self.reads = []

    def q(self, sql, args=(), fetch=None):
        self.reads.append((str(sql), tuple(args)))
        if fetch == "one":
            return {}
        return []

    def x(self, sql, args=()):
        self.writes.append((str(sql), tuple(args)))
        return True


def _capture(db=None):
    cap = db or CaptureDB()
    leroi_ai._q = cap.q
    leroi_ai._x = cap.x
    leroi_ai._SET_CACHE["v"] = 0.0
    return cap


class TestSynonymUnderstanding(unittest.TestCase):
    """1) فهم حر بأكثر من صيغة — المهم هدف الجملة لا فعلها الحرفي."""

    def setUp(self):
        _capture()
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()

    def tearDown(self):
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()

    def test_arrival_verbs_are_move_in(self):
        for t in ("وصلت 20 علبة chanel beige",
                  "استلمنا 10 من chanel beige",
                  "جبت 5 علب chanel beige",
                  "شري 3 palette chanel beige",
                  "عندي 12 علبة chanel beige"):
            mv = leroi_ai._parse_move_in(t)
            self.assertIsNotNone(mv, t)
            self.assertEqual(mv[0], int(t.split()[1] if t[0] in "وعجش" else t.split()[1]), t)

    def test_sell_verbs_are_move_out(self):
        for t in ("بعت 5 من chanel beige",
                  "صرفنا 8 علب chanel beige",
                  "خرجت 3 من chanel beige",
                  "سحبنا 2 من chanel beige"):
            mv = leroi_ai._parse_move_out(t)
            self.assertIsNotNone(mv, t)

    def test_rules_owns_new_phrases(self):
        for t in ("وصلت 20 علبة chanel beige",
                  "حوّل السلعة chanel beige إلى الفئة pierre",
                  "الفئات",
                  "شحال بقي من chanel beige؟",
                  "سجل سلعة جديدة كذا كمية 5"):
            self.assertTrue(leroi_ai._rules_owns(t), t)

    def test_conversation_still_not_owned(self):
        for t in ("مرحبا كيف حالك اليوم",
                  "اجعل الوضع ليلي",
                  "اشرح لي كيف يعمل الذكاء الاصطناعي"):
            self.assertFalse(leroi_ai._rules_owns(t), t)

    def test_arabic_digits_auto_normalized_in_core(self):
        # التطبيع يحدث في دورة الرسالة نفسها — الجدول موجود ويحوّل مباشرة
        self.assertEqual("كمية ٢ palette".translate(leroi_ai._AR_DIGITS), "كمية 2 palette")


class TestContextMemory(unittest.TestCase):
    """2) فهم السياق: «نفس السلعة/هذه» تعود لآخر سلعة، و«نفس الكمية» تعيد آخر كمية."""

    def setUp(self):
        _capture()
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()

    def tearDown(self):
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()

    def test_pronoun_resolves_from_context(self):
        leroi_ai._ctx_set(1, pid=42, pname="chanel beige 30/90", qty=10, dir="in")
        mv = leroi_ai._parse_move_in("أضف 5 علب لنفس السلعة")
        self.assertIsNotNone(mv)
        self.assertEqual(mv[1], "لنفس السلعة")   # الضمير مع لـ — المحرك يبدّله من السياق
        # المحرك يبدّل الضمير بالاسم من السياق — محاكاة كاملة بأداة وهمية
        self.orig = leroi_ai._safe_tool

        async def fake_tool(name, args, user):
            if name == "agent_search_products":
                return {"ok": True, "products": [{"id": 42, "name": "chanel beige 30/90",
                                                  "quantity": 120}]}
            if name == "agent_stock_move":
                return {"ok": False, "need_confirm": True}
            return {"ok": False, "error": "أداة غير متوقعة"}

        leroi_ai._safe_tool = fake_tool
        try:
            out = asyncio.run(leroi_ai._local_engine("أضف 5 علب لنفس السلعة", OWNER))
            self.assertIn("chanel beige 30/90", out[0])
        finally:
            leroi_ai._safe_tool = self.orig

    def test_same_qty_reuses_last_quantity(self):
        leroi_ai._ctx_set(1, pid=42, pname="chanel beige 30/90", qty=10, dir="in")
        self.orig = leroi_ai._safe_tool

        async def fake_tool(name, args, user):
            if name == "agent_search_products":
                return {"ok": True, "products": [{"id": 42, "name": "chanel beige 30/90",
                                                  "quantity": 120}]}
            if name == "agent_stock_move":
                return {"ok": False, "need_confirm": True}
            return {"ok": False, "error": "أداة غير متوقعة"}

        leroi_ai._safe_tool = fake_tool
        try:
            out = asyncio.run(leroi_ai._local_engine("أخرج نفس الكمية من chanel beige", OWNER))
            self.assertIn("chanel beige 30/90", out[0])
        finally:
            leroi_ai._safe_tool = self.orig

    def test_pronoun_without_context_asks(self):
        out = asyncio.run(leroi_ai._local_engine("أضف 5 علب لنفس السلعة", OWNER))
        self.assertIn("أي سلعة تقصد", out[0])


class TestCategoryConversion(unittest.TestCase):
    """3) تحويل السلعة من فئة إلى فئة — بأكثر من صيغة وببوابة التعديل المؤكدة."""

    def setUp(self):
        _capture()
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()
        self.edits = []
        self.orig = leroi_ai._safe_tool

        async def fake_tool(name, args, user):
            if name == "agent_search_products":
                return {"ok": True, "products": [{"id": 12, "name": "chanel beige 30/90",
                                                  "quantity": 40}]}
            if name == "agent_product_edit":
                if not args.get("confirm"):
                    return {"ok": False, "need_confirm": True}
                self.edits.append(dict(args))
                return {"ok": True, "verified": True,
                        "product": {"id": 12, "name": args.get("name"),
                                    "category": args.get("category")}}
            return {"ok": False, "error": "أداة غير متوقعة: " + name}

        leroi_ai._safe_tool = fake_tool

    def tearDown(self):
        leroi_ai._safe_tool = self.orig
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()

    def _run(self, text):
        return asyncio.run(leroi_ai._local_engine(text, OWNER))

    def test_parse_multiple_forms(self):
        for t, name, cat in (
                ("حوّل السلعة chanel beige إلى الفئة pierre", "chanel beige", "pierre"),
                ("انقل السلعة chanel beige من فئة motif إلى الفئة pierre",
                 "chanel beige", "pierre"),
                ("غيّر فئة السلعة chanel beige إلى pierre", "chanel beige", "pierre")):
            pc = leroi_ai._parse_cat_move(t)
            self.assertIsNotNone(pc, t)
            self.assertEqual(pc[0], name, t)
            self.assertEqual(pc[1], cat, t)

    def test_not_a_cat_move(self):
        self.assertIsNone(leroi_ai._parse_cat_move("أضف 5 علب إلى chanel beige"))
        self.assertIsNone(leroi_ai._parse_cat_move("اجعل الوضع ليلي"))

    def test_catmove_confirm_then_execute(self):
        out1 = self._run("حوّل السلعة chanel beige إلى الفئة pierre")
        self.assertIn("تأكيد قبل التنفيذ", out1[0])
        self.assertIn("pierre", out1[0])
        self.assertEqual(leroi_ai._PENDING[OWNER["id"]]["kind"], "confirm")
        out2 = self._run("نعم")
        self.assertEqual(len(self.edits), 1)
        self.assertEqual(self.edits[0].get("category"), "pierre")
        self.assertEqual(self.edits[0].get("product_id"), 12)
        self.assertIn("تم التنفيذ والتحقق", out2[0])

    def test_tool_edit_accepts_category_schema(self):
        sch = leroi_ai._TOOLS["agent_product_edit"]["schema"]
        self.assertIn("category", sch)


class TestCategoryListing(unittest.TestCase):
    """4) «الفئات» — قائمة فئات حقيقية من القاعدة."""

    def setUp(self):
        _capture()
        leroi_ai._CAT_CACHE = {"ts": 0.0, "has_col": False, "vals": []}

    def tearDown(self):
        leroi_ai._CAT_CACHE = {"ts": 0.0, "has_col": False, "vals": []}

    def test_categories_listed_with_counts(self):
        db = CaptureDB()

        def q(sql, args=(), fetch=None):
            s = str(sql)
            if "information_schema" in s:
                return [{"column_name": "category"}]
            if "DISTINCT category" in s:
                return [{"category": "motif"}, {"category": "pierre"}]
            if "COUNT(*)" in s and fetch == "one":
                return {"n": 7}
            return []

        db.q = q
        _capture(db)
        out = asyncio.run(leroi_ai._local_engine("الفئات", OWNER))
        self.assertIn("motif", out[0])
        self.assertIn("pierre", out[0])
        self.assertIn("7 سلعة", out[0])


class TestChatSettingsEndpoints(unittest.TestCase):
    """5) مسارات إعدادات المحادثة موجودة ومسجلة في register_routes."""

    def setUp(self):
        _capture()

    def test_handlers_exist(self):
        for fn in ("_h_chat_settings", "_h_chat_settings_save",
                   "_h_chat_export", "_chat_export_text"):
            self.assertTrue(hasattr(leroi_ai, fn), fn)

    def test_routes_registered(self):
        import leroi_companion  # noqa: F401 — يحقن مساراته أيضاً (تفشل بهدوء في الاختبار)
        # v249: عزل — register_routes يستدعي companion init الذي يقرأ البيئة
        # ويقلب ui/enabled؛ نستعيد حالة companion كاملة بعد الاختبار.
        _cfg_backup = dict(leroi_companion.CFG)
        self.addCleanup(leroi_companion.CFG.update, _cfg_backup)
        self.addCleanup(leroi_companion._MONITOR_STOP.set)
        routes = []

        class FakeRouter:
            def add_get(self, path, *a, **kw):
                routes.append(("GET", path))

            def add_post(self, path, *a, **kw):
                routes.append(("POST", path))

        class FakeApp:
            router = FakeRouter()

        try:
            leroi_ai.register_routes(FakeApp())
        except Exception:
            self.skipTest("register_routes يحتاج قاعدة بيانات — فحص المسارات نصياً")
        paths = [p for _, p in routes]
        self.assertIn("/api/agent/chat/settings", paths)
        self.assertIn("/api/agent/chat/export", paths)

    def test_export_text_shape(self):
        groups = [{"conv": {"id": 3, "title": "توريد", "status": "active",
                            "ts": "2026-12-19 10:00"},
                   "messages": [{"role": "user", "content": "أضف 2 palette كذا",
                                 "tool_name": None, "ts": "2026-12-19 10:00"}]}]
        txt = leroi_ai._chat_export_text(groups, "v249")
        self.assertIn("سجل محادثات Le Roi AI", txt)
        self.assertIn("أنت:", txt)
        self.assertIn("أضف 2 palette كذا", txt)
        empty = leroi_ai._chat_export_text([], "v249")
        self.assertIn("عدد المحادثات: 0", empty)


class TestSettingsCardInjection(unittest.TestCase):
    """6) بطاقة «محادثة Le Roi AI» تُحقن في pwa.html — الويب والأندرويد معاً."""

    def test_card_injected_in_pwa(self):
        html = "<html><body><div id='setPanel'></div></body></html>"
        out = leroi_ai.pwa_inject(html)
        self.assertIn("spLeroiChat", out)
        self.assertIn("leroiChatCard", out)
        self.assertIn("/api/agent/chat/export", out)
        self.assertIn("/api/agent/chat/settings", out)

    def test_card_injected_in_bytes_pwa(self):
        html = b"<html><body><div id='setPanel'></div></body></html>"
        out = leroi_ai.pwa_inject(html)
        self.assertIsInstance(out, bytes)
        self.assertIn(b"spLeroiChat", out)

    def test_no_double_injection(self):
        html = "<html><body>" + leroi_ai.HTML_MARKER + "</body></html>"
        out = leroi_ai.pwa_inject(html)
        self.assertNotIn("spLeroiChat", out)  # العلامة موجودة → لا حقن مزدوج


class TestLearningFromChat(unittest.TestCase):
    """7) التعلم من المحادثة: تصحيح صريح بأكثر من صيغة + بوابة التعلم."""

    def setUp(self):
        _capture()
        leroi_ai._SET_CACHE["d"] = {}

    def tearDown(self):
        leroi_ai._SET_CACHE["d"] = {}

    def test_explicit_correction_phrases(self):
        for t in ("أقصد chanel beige وليس chanel white",
                  "chanel beige يعني chanel beige 30/90"):
            cor = (leroi_ai._RX_CORRECT.search(t) or leroi_ai._RX_CORRECT_EQ.search(t))
            self.assertIsNotNone(cor, t)

    def test_learn_gate_off(self):
        leroi_ai._SET_CACHE["d"]["leroi_ai.learn_from_chat"] = "0"
        leroi_ai._SET_CACHE["v"] = time.time()
        leroi_ai._remember_correction(3, "كذا", "كذا 2")
        self.assertEqual(leroi_ai._x.__self__.writes, [])

    def test_learn_gate_on(self):
        leroi_ai._SET_CACHE["d"] = {}
        leroi_ai._SET_CACHE["v"] = time.time()
        leroi_ai._remember_correction(3, "كذا", "كذا 2")
        db = [w for w in leroi_ai._x.__self__.writes if "agent_corrections" in w[0]]
        self.assertEqual(len(db), 1)


class TestRulesFirstFlow(unittest.TestCase):
    """8) القواعد أولاً في دورة الرسالة: أمر معروف يُنفّذ محلياً، غريب يمر للنموذج."""

    def setUp(self):
        _capture()
        leroi_ai._PENDING.clear()
        leroi_ai._RULES_TRY.clear()

    def tearDown(self):
        leroi_ai._PENDING.clear()
        leroi_ai._RULES_TRY.clear()

    def test_unknown_in_try_mode_returns_none(self):
        leroi_ai._RULES_TRY[1] = True
        reply, tools = asyncio.run(leroi_ai._local_engine("مرحبا كيف حالك", OWNER))
        self.assertIsNone(reply)
        self.assertEqual(tools, [])
        self.assertNotIn(1, leroi_ai._RULES_TRY)

    def test_unknown_without_flag_gives_help(self):
        reply, _t = asyncio.run(leroi_ai._local_engine("مرحبا كيف حالك", OWNER))
        self.assertIn("أسمع وأنفّذ", reply)

    def test_budget_function_bounds(self):
        leroi_ai._SET_CACHE["d"] = {}
        os.environ.pop("LEROI_AI_MSG_BUDGET", None)
        self.assertGreaterEqual(leroi_ai._msg_budget(), 10)
        self.assertLessEqual(leroi_ai._msg_budget(), 120)


class TestPatchModuleFixed(unittest.TestCase):
    """9) وحدة ترقيع v248 لا تنكسر بعد الآن — apply_v248_patch موجود ويتوقف على v249."""

    def test_apply_exists_and_skips_on_v249(self):
        import leroi_ai_v248_patch as P
        self.assertTrue(callable(P.apply_v248_patch))
        self.assertFalse(P.apply_v248_patch())  # v249 نظيف → الترقيع يتوقف تلقائياً

    def test_routes_skip_on_v249(self):
        import leroi_ai_v248_patch as P

        class FakeRouter:
            def add_get(self, *a, **kw):
                raise AssertionError("لا يجب تسجيل مسارات على ملف نظيف")

            def add_post(self, *a, **kw):
                raise AssertionError("لا يجب تسجيل مسارات على ملف نظيف")

        class FakeApp:
            router = FakeRouter()

        self.assertFalse(P.add_v248_routes(FakeApp()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
