#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_palette_v248.py — بطارية اختبار v248: القواعد أولاً + إعدادات المحادثة + سجلها.
تعمل بلا قاعدة بيانات: بدائل _q/_x + محاكاة الأدوات.
التشغيل: python -m pytest -q test_palette_v248.py   أو   python test_palette_v248.py"""
import os, sys, types, asyncio, unittest, time
from pathlib import Path

os.environ.setdefault("BOT_TOKEN", "123456:AAEdummy_token_for_tests_only_1234567890")
os.environ.setdefault("ADMIN_IDS", "123456789")
os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/tests_dummy")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import leroi_ai  # noqa: E402

OWNER = {"id": 1, "role": "admin", "first_name": "المالك"}


def _stub_bot():
    stub = types.ModuleType("bot")
    stub.get_connection = lambda: None
    stub._is_pal_excluded_name = (
        lambda name: bool(name) and str(name).strip().lower().startswith(("motif", "plante")))
    sys.modules["bot"] = stub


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


class TestRulesOwnsGate(unittest.TestCase):
    """1) بوابة «القواعد أولاً»: أوامر المخزون فقط — لا التحيات ولا الكلام العام."""

    def setUp(self):
        _capture()

    def test_inventory_commands_owned(self):
        for t in ("أضف سلعة جديدة carara beige كمية 2 palette",
                  "أضف 2 palette إلى chanel beige",
                  "أضف 5 علب إلى chanel beige",
                  "أخرج 3 من carara beige",
                  "تراجع",
                  "تقرير آخر 7 أيام",
                  "كم بقي من chanel beige 30/90؟",
                  "شنو الطلبات المعلقة؟",
                  "كم السلع الناقصة؟",
                  "سجل الحركة",
                  "غيّر سعر chanel beige إلى 1450",
                  "جرد السلعة كذا الكمية الفعلية 34",
                  "فاتورة للزبون يوسف: 10 من كذا",
                  "من العمال المتاحون؟",
                  "احذف السلعة كذا",
                  "التعارضات"):
            self.assertTrue(leroi_ai._rules_owns(t), t)

    def test_conversation_not_owned(self):
        for t in ("مرحبا كيف حالك اليوم",
                  "شكرا لك",
                  "من أنت؟",
                  "اشرح لي كيف يعمل الذكاء الاصطناعي",
                  "اجعل الوضع ليلي",
                  ""):
            self.assertFalse(leroi_ai._rules_owns(t), t)

    def test_arabic_indic_digits_in_commands(self):
        self.assertTrue(leroi_ai._rules_owns("أضف سلعة جديدة كذا كمية ٢ palette".translate(leroi_ai._AR_DIGITS)))


class TestLocalEngineRulesFirst(unittest.TestCase):
    """2) المحرك المحلي في مسار «القواعد أولاً»: نص غير معروف لا يُرد منه إطلاقاً."""

    def setUp(self):
        _capture()
        leroi_ai._PENDING.clear()

    def tearDown(self):
        leroi_ai._RULES_TRY.clear()

    def test_unknown_text_returns_none_marker(self):
        leroi_ai._RULES_TRY[1] = True
        reply, tools = asyncio.run(leroi_ai._local_engine("مرحبا كيف حالك", OWNER))
        self.assertIsNone(reply)      # إشارة صريحة: النموذج يتسلم الحوار
        self.assertEqual(tools, [])
        self.assertNotIn(1, leroi_ai._RULES_TRY)   # العلامة تُنظَّف

    def test_unknown_text_without_flag_gives_help(self):
        reply, _tools = asyncio.run(leroi_ai._local_engine("مرحبا كيف حالك", OWNER))
        self.assertIn("أسمع وأنفّذ", reply)   # مسار الارتداد القديم لم يتغير


class TestRulesOnlyPaletteEndToEnd(unittest.TestCase):
    """3) سيناريو المالك كاملاً بالقواعد فقط (بلا نموذج — الوكيل مهلة):
    «أضف سلعة جديدة X كمية 2 palette» → تأكيد → إنشاء بكمية صفر → سؤال المعامل
    → جواب «36» → حفظ المعامل + تأكيد توريد 72 علبة → «نعم» → تنفيذ."""

    def setUp(self):
        _capture()
        leroi_ai._PENDING.clear()
        self.moves, self.edits, self.creates = [], [], []
        self.orig = leroi_ai._safe_tool

        async def fake_tool(name, args, user):
            if name == "agent_add_product":
                if not args.get("confirm"):
                    return {"ok": False, "need_confirm": True, "tool": name}
                self.creates.append(dict(args))
                return {"ok": True, "verified": True,
                        "product": {"id": 42, "name": args.get("name"), "quantity": 0}}
            if name == "agent_product_edit":
                self.edits.append(dict(args))
                return {"ok": True, "verified": True, "product": {"id": args.get("product_id")}}
            if name == "agent_stock_move":
                if not args.get("confirm"):
                    return {"ok": False, "need_confirm": True, "tool": name}
                self.moves.append(dict(args))
                return {"ok": True, "verified": True, "qty": 72}
            return {"ok": False, "error": "أداة غير متوقعة: " + name}

        leroi_ai._safe_tool = fake_tool

    def tearDown(self):
        leroi_ai._safe_tool = self.orig
        leroi_ai._PENDING.clear()

    def _run(self, text):
        return asyncio.run(leroi_ai._local_engine(text, OWNER))

    def test_full_palette_new_product_rules_flow(self):
        # الخطوة 1: الطلب الأول — تأكيد يُظهر palette بشفافية (لا كمية 0 غامضة)
        out1 = self._run("أضف سلعة جديدة carara beige 60/120 كمية 2 palette")
        self.assertIn("تأكيد قبل التنفيذ", out1[0])
        self.assertIn("carara beige 60/120", out1[0])
        self.assertIn("2 palette", out1[0])
        self.assertIn("معامل الـ palette", out1[0])
        self.assertEqual(leroi_ai._PENDING[1]["kind"], "confirm")
        self.assertEqual(leroi_ai._PENDING[1]["extra"].get("pal_qty"), 2)
        # الخطوة 2: «نعم» → إنشاء بكمية صفر ثم سؤال المعامل (لا تسجيل علباً)
        out2 = self._run("نعم")
        self.assertEqual(self.creates[0]["quantity"], 0)
        self.assertNotIn("palette", self.creates[0]["name"].lower())
        self.assertIn("كم علبة", out2[0])
        pend = leroi_ai._PENDING[1]
        self.assertEqual(pend["kind"], "await_pal_factor")
        self.assertEqual(pend["palette_units"], 2)
        self.assertEqual(pend["product_id"], 42)
        # الخطوة 3: جواب «36» → حفظ المعامل ثم تأكيد توريد بالتحويل 2×36
        out3 = self._run("36")
        self.assertEqual(len(self.edits), 1)
        self.assertEqual(self.edits[0].get("palette"), 36)
        self.assertIn("تم حفظ المعامل", out3[0])
        self.assertIn("72 علبة", out3[0])
        pend = leroi_ai._PENDING[1]
        self.assertEqual(pend["kind"], "confirm")
        self.assertEqual(pend["tool"], "agent_stock_move")
        self.assertEqual(pend["args"]["palette_units"], 2)
        self.assertEqual(pend["args"]["quantity"], 2)
        # الخطوة 4: «نعم» → تنفيذ الحركة (الأداة تحول 2×36=72)
        out4 = self._run("نعم")
        self.assertEqual(len(self.moves), 1)
        self.assertEqual(self.moves[0]["palette_units"], 2)
        self.assertIn("تم التنفيذ", out4[0])
        self.assertEqual(leroi_ai._PENDING.get(1), None)

    def test_cancel_at_factor_question_writes_nothing(self):
        self._run("أضف سلعة جديدة كارارا كمية 2 palette")
        self._run("نعم")
        out = self._run("إلغاء")
        self.assertIn("ألغيت", out[0])
        # الإنشاء تم بالتأكيد الأول — الإلغاء عند سؤال المعامل يمنع حفظ المعامل
        # والحركة معاً: لا تعديل ولا حركة بعد الإلغاء.
        self.assertEqual(self.edits, [])
        self.assertEqual(self.moves, [])
        self.assertEqual(leroi_ai._PENDING.get(1), None)

    def test_bad_factor_answer_reasks(self):
        self._run("أضف سلعة جديدة كارارا كمية 2 palette")
        self._run("نعم")
        out = self._run("كم علبة؟")
        self.assertIn("اكتب عدد العلب", out[0])
        self.assertEqual(self.edits, [])
        self.assertEqual(leroi_ai._PENDING[1]["kind"], "await_pal_factor")


class TestNameNotPollutedByPaletteWord(unittest.TestCase):
    """4) إصلاح v248: كلمة palette لا تدخل اسم السلعة في أي صيغة."""

    def test_kmiya_form_name_clean(self):
        ap = leroi_ai._parse_add_product("أضف سلعة جديدة carara beige كمية 2 palette")
        self.assertEqual(ap["pal_qty"], 2)
        self.assertEqual(ap["name"], "carara beige")
        self.assertNotIn("palette", ap["name"].lower())

    def test_bare_form_name_clean(self):
        ap = leroi_ai._parse_add_product("أضف سلعة جديدة carara beige 2 palette")
        self.assertEqual(ap["pal_qty"], 2)
        self.assertEqual(ap["name"], "carara beige")

    def test_arabic_digits_form_name_clean(self):
        t = "أضف سلعة جديدة كارارا بيج كمية ٢ palette".translate(leroi_ai._AR_DIGITS)
        ap = leroi_ai._parse_add_product(t)
        self.assertEqual(ap["pal_qty"], 2)
        self.assertNotIn("palette", ap["name"].lower())


class TestChatSettings(unittest.TestCase):
    """5) إعدادات المحادثة: القواعد أولاً + المهلة + التعلم + حفظ السجل."""

    def setUp(self):
        _capture()
        os.environ.pop("LEROI_AI_MSG_BUDGET", None)

    def _set(self, key, val):
        leroi_ai._SET_CACHE["d"][key] = val
        leroi_ai._SET_CACHE["v"] = time.time()

    def test_defaults_all_on(self):
        leroi_ai._SET_CACHE["d"] = {}
        self.assertTrue(leroi_ai._rules_first_on())
        self.assertTrue(leroi_ai._learn_on())
        self.assertTrue(leroi_ai._save_log_on())

    def test_flags_can_be_disabled(self):
        self._set("leroi_ai.rules_first", "0")
        self._set("leroi_ai.learn_from_chat", "false")
        self._set("leroi_ai.save_chat_log", "no")
        self.assertFalse(leroi_ai._rules_first_on())
        self.assertFalse(leroi_ai._learn_on())
        self.assertFalse(leroi_ai._save_log_on())
        leroi_ai._SET_CACHE["d"] = {}

    def test_msg_budget_default_25(self):
        leroi_ai._SET_CACHE["d"] = {}
        self.assertEqual(leroi_ai._msg_budget(), 25.0)

    def test_msg_budget_cfg_dynamic_smaller_wins(self):
        leroi_ai._SET_CACHE["d"] = {}
        saved = leroi_ai.CFG["msg_budget"]
        leroi_ai.CFG["msg_budget"] = 0.04
        try:
            self.assertEqual(leroi_ai._msg_budget(), 0.04)
        finally:
            leroi_ai.CFG["msg_budget"] = saved

    def test_msg_budget_setting_override(self):
        self._set("leroi_ai.msg_budget", "60")
        self.assertEqual(leroi_ai._msg_budget(), 60.0)
        self._set("leroi_ai.msg_budget", "500")
        self.assertEqual(leroi_ai._msg_budget(), 120.0)   # حد أقصى
        leroi_ai._SET_CACHE["d"] = {}

    def test_chat_settings_public_shape(self):
        leroi_ai._SET_CACHE["d"] = {}
        st = leroi_ai._chat_settings_public()
        for k in ("rules_first", "msg_budget", "learn_from_chat",
                  "save_chat_log", "write_enabled", "engine", "version"):
            self.assertIn(k, st)
        self.assertRegex(str(st["version"]), r"^v2\d\d$")   # v249+ — الإصدار مرن

    def test_save_chat_log_off_skips_storage(self):
        self._set("leroi_ai.save_chat_log", "0")
        leroi_ai._db_add_msg(9, "user", "رسالة")
        cap = leroi_ai._q and None
        # البديل يسجل الكتابات — لا إدراج يجب أن يحدث
        self.assertEqual(leroi_ai._x.__self__.writes, [])   # noqa: قاعدة بديلة
        leroi_ai._SET_CACHE["d"] = {}

    def test_save_chat_log_on_stores(self):
        leroi_ai._SET_CACHE["d"] = {}
        leroi_ai._db_add_msg(9, "user", "رسالة تجربة")
        db = leroi_ai._x.__self__ if hasattr(leroi_ai._x, "__self__") else None
        self.assertTrue(db is None or any("agent_messages" in s for s, _ in db.writes))


class TestLearningGate(unittest.TestCase):
    """6) بوابة التعلم من المحادثة — الإيقاف يوقف حفظ التصحيحات كلياً."""

    def setUp(self):
        _capture()
        leroi_ai._SET_CACHE["d"] = {}

    def test_learn_on_saves(self):
        leroi_ai._remember_correction(3, "شانيل بيج", "chanel beige 30/90", scope="product")
        db = [w for w in leroi_ai._x.__self__.writes if "agent_corrections" in w[0]]
        self.assertEqual(len(db), 1)

    def test_learn_off_skips(self):
        leroi_ai._SET_CACHE["d"]["leroi_ai.learn_from_chat"] = "0"
        leroi_ai._SET_CACHE["v"] = time.time()
        leroi_ai._remember_correction(3, "شانيل بيج", "chanel beige 30/90", scope="product")
        self.assertEqual(leroi_ai._x.__self__.writes, [])


class TestChatExportFormat(unittest.TestCase):
    """7) تنسيق سجل المحادثات نصاً — قابل للحفظ والقراءة على الجهاز."""

    def test_export_text_contains_all_parts(self):
        groups = [{"conv": {"id": 7, "title": "توريد palette", "status": "open",
                            "ts": "2026-12-19 10:00"},
                   "messages": [{"role": "user", "content": "أضف سلعة جديدة كمية 2 palette",
                                 "tool_name": None, "ts": "2026-12-19 10:00"},
                                {"role": "agent", "content": "كم علبة في الـ palette؟",
                                 "tool_name": None, "ts": "2026-12-19 10:01"}]}]
        txt = leroi_ai._chat_export_text(groups, "v248")
        self.assertIn("سجل محادثات Le Roi AI", txt)
        self.assertIn("v248", txt)
        self.assertIn("محادثة #7", txt)
        self.assertIn("توريد palette", txt)
        self.assertIn("أنت:", txt)
        self.assertIn("Le Roi AI:", txt)
        self.assertIn("كم علبة في الـ palette؟", txt)

    def test_export_text_empty_messages_safe(self):
        txt = leroi_ai._chat_export_text([], "v248")
        self.assertIn("عدد المحادثات: 0", txt)


class TestDigitsNormalization(unittest.TestCase):
    """8) أرقام الصوت العربية-الهندية تُطبَّع قبل التحليل."""

    def test_translation_table(self):
        self.assertEqual("كمية ٢ palette".translate(leroi_ai._AR_DIGITS), "كمية 2 palette")
        self.assertEqual("٣٦".translate(leroi_ai._AR_DIGITS), "36")


if __name__ == "__main__":
    unittest.main(verbosity=2)
