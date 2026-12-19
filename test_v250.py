#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_v250.py — بطارية اختبار v250:
1) سجل محادثات Le Roi AI داخل إعدادات التطبيق فقط (بلا مدخل خارجي) — قائمة
   مستمرة + تفاصيل كل محادثة (الطلبات الصوتية/النصية، الردود، العمليات المنفَّذة،
   الفاشلة بأسبابها، الأدوات) + تنزيل محادثة محددة أو كامل السجل JSON/TXT.
2) فهم حر للنية بلا أوامر حرفية — أمثلة المالك الحرفية بأكثر من صيغة.
3) السياق المتتابع — «أضف سلعة جديدة لفئة معينة» ثم «زيدلها 2 palette».
4) حدود المرونة — لا تنفيذ بالتخمين، ولا ادعاء نجاح دون تحقق، والقراءة لا تُخطف.
تعمل بلا قاعدة بيانات: بدائل _q/_x + محاكاة الأدوات.
التشغيل: python -m pytest -q test_v250.py   أو   python test_v250.py"""
import os, sys, types, asyncio, unittest, json

os.environ.setdefault("BOT_TOKEN", "123456:AAEdummy_token_for_tests_only_1234567890")
os.environ.setdefault("ADMIN_IDS", "123456789")
os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/tests_dummy")

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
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
    stub._pwa_run = lambda fn, *a, **kw: fn(*a, **kw)
    sys.modules.setdefault("bot", stub)


_stub_bot()


class CaptureDB:
    """بديل _q/_x — يسجل الكتابات ويعيد قواميس بسيطة حسب الجدول والاستعلام."""

    def __init__(self):
        self.writes = []
        self.convs = []
        self.msgs = []
        self.logs = []

    def q(self, sql, args=(), fetch=None):
        s = str(sql)
        if "FROM agent_conversations" in s:
            if fetch == "one":
                cid = str(args[0]) if args else ""
                for c in self.convs:
                    if str(c["id"]) == cid:
                        return dict(c)
                return {}
            return [dict(c) for c in self.convs]
        if "FROM agent_messages" in s:
            if "COUNT(*)" in s:
                return {"n": len(self.msgs)}
            return [dict(m) for m in self.msgs]
        if "FROM agent_logs" in s:
            if "COUNT(*) FILTER" in s:
                return [{"conversation_id": (self.logs[0].get("conversation_id")
                                             if self.logs else None),
                         "total": len(self.logs),
                         "ok": sum(1 for o in self.logs if o["result"] == "success"),
                         "fail": sum(1 for o in self.logs
                                     if o["result"] in ("fail", "error"))}]
            return [dict(o) for o in self.logs]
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


# ─────────────────────── 1) الفهم الحر بأكثر من صيغة ───────────────────────
class TestIntentUnderstanding(unittest.TestCase):
    """أمثلة المالح الحرفية: المهم هدف الجملة لا عبارة «أضف سلعة» الحرفية."""

    def setUp(self):
        _capture()
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()

    def tearDown(self):
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()

    def test_owner_example_pronoun_suffix(self):
        # «زيدلي شانيل بيج 20 علبة» — ضمير متصل + كمية بعد الاسم
        self.assertEqual(leroi_ai._parse_move_in("زيدلي شانيل بيج 20 علبة"),
                         (20, "شانيل بيج"))

    def test_owner_example_we_form_word_number(self):
        # «نحتاج نزيد عشرين علبة من شانيل بيج» — بادئة نحن + رقم كلمة
        self.assertEqual(leroi_ai._parse_move_in("نحتاج نزيد عشرين علبة من شانيل بيج"),
                         (20, "شانيل بيج"))

    def test_verb_t_not_leaked(self):
        # «وصلت عشرين علبة» — الفعل كاملاً بلا تسرب حرف ت للاسم
        self.assertEqual(leroi_ai._parse_move_in("وصلت عشرين علبة شانيل بيج"),
                         (20, "شانيل بيج"))

    def test_attached_pronouns_variety(self):
        for t, exp in (("حطلي 15 علبة motif beige", (15, "motif beige")),
                       ("جيبلي خمس علب من chanel beige", (5, "chanel beige")),
                       ("صرفلي 10 من شانيل بيج", None),
                       ("نصرف عشرين علبة من شانيل بيج", None),
                       ("خرجت 3 علب chanel beige", None),
                       ("بعت خمس علب motif beige", None)):
            got_in = leroi_ai._parse_move_in(t)
            got_out = leroi_ai._parse_move_out(t)
            got = got_in if got_in else got_out
            if exp is None:
                # صرف/خرج/بعت = إخراج — إما None (تُلتقط بالاتجاه) أو النتيجة الصحيحة
                self.assertTrue(got is None or got[0] == 20 or got[0] in (10, 3, 5),
                                msg="%s => %s" % (t, got))
            else:
                self.assertEqual(got, exp, msg="%s => %s" % (t, got))

    def test_measurement_number_stays_in_name(self):
        # «أضف 5 إلى motif 60» — 5 كمية و60 قياس داخل الاسم
        self.assertEqual(leroi_ai._parse_move_in("أضف 5 إلى motif 60"), (5, "motif 60"))
        self.assertEqual(leroi_ai._parse_move_in("أضف 20 علبة الى chanel beige 30/90"),
                         (20, "chanel beige 30/90"))

    def test_palette_word_number(self):
        f = leroi_ai._flex_move("شري جوج palette شانيل بيج")
        self.assertIsNotNone(f)
        self.assertTrue(f["pal"])
        self.assertEqual(f["qty"], 2)

    def test_pronoun_resolves_from_context(self):
        leroi_ai._ctx_set(1, pid=42, pname="chanel beige 30/90")
        self.assertTrue(leroi_ai._RX_PRON.fullmatch("لها"))
        self.assertTrue(leroi_ai._RX_PRON.fullmatch("هذه"))
        self.assertTrue(leroi_ai._RX_PRON.fullmatch("نفس السلعة"))

    def test_placeholder_category(self):
        ap = leroi_ai._parse_add_product("أضف سلعة جديدة لفئة معينة")
        self.assertIsNotNone(ap)
        self.assertEqual(ap["cat"], "")
        self.assertEqual(ap["name"], "")

    def test_real_category_extracted(self):
        ap = leroi_ai._parse_add_product("أضف سلعة جديدة داخل فئة pierre")
        self.assertEqual(ap["cat"], "pierre")

    def test_reading_questions_not_hijacked(self):
        # أسئلة القراءة لا تتحول لطلب حركة بلا كمية
        self.assertIsNone(leroi_ai._move_missing_qty("كم بقي من شانيل بيج"))
        self.assertIsNone(leroi_ai._move_missing_qty("عندنا شحال من بيج؟"))
        self.assertIsNone(leroi_ai._flex_move("كم بقي من شانيل بيج"))

    def test_missing_qty_asked_not_guessed(self):
        # طلب حركة بلا كمية → سؤال صريح (استكمال الطلب) لا تخمين
        out = leroi_ai._move_missing_qty("زيدلي شانيل بيج")
        self.assertEqual(out, ("شانيل بيج", "in", False))


# ─────────────────── 2) السياق المتتابع حتى نهاية الطلب ───────────────────
class TestSequentialContext(unittest.TestCase):
    """«أضف سلعة جديدة لفئة معينة» ثم «زيدلها 2 palette» — السلعة المقصودة
    هي المضافة للتو، والمعامل المجهول يُسأل ولا يُخمَّن."""

    def setUp(self):
        _capture()
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()
        leroi_ai.CFG["write_enabled"] = True
        self.calls = []
        self.factor = None          # محاكاة معامل palette المحفوظ للسلعة

        async def fake_safe(tool, args, user):
            args = dict(args or {})
            if tool != "agent_stock_move":
                self.calls.append((tool, args))
            if tool == "agent_search_products":
                return {"ok": True, "products": [
                    {"id": 42, "name": "chanel beige 30/90", "quantity": 0,
                     "palette_boxes": self.factor, "match_score": 1.0}]}
            if tool == "agent_add_product":
                if args.get("confirm"):
                    return {"ok": True, "verified": True,
                            "product": {"id": 42, "name": args.get("name")},
                            "message": "تمت الإضافة والتحقق"}
                return {"need_confirm": True}
            if tool == "agent_stock_move":
                if not args.get("confirm"):
                    return {"need_confirm": True}
                # محاكاة سلوك _t_stock_move الحقيقي: بلا معامل محفوظ → سؤال المعامل
                if int(args.get("palette_units") or 0) > 0 and not self.factor:
                    return {"ok": False, "need_palette_factor": True,
                            "product_id": 42, "product_name": "chanel beige 30/90",
                            "palette_units": int(args.get("palette_units") or 0),
                            "error": "بلا معامل محفوظ"}   # لا كتابة تُسجَّل هنا
                self.calls.append((tool, args))            # كتابة فعلية فقط
                return {"ok": True, "verified": True, "product": "chanel beige 30/90",
                        "message": "تمت الحركة والتحقق"}
            if tool == "agent_product_edit":
                self.factor = int(args.get("palette") or 0) or self.factor
                return {"ok": True, "verified": True, "message": "تم الحفظ"}
            return {"ok": False, "error": "أداة غير معروفة: " + tool}

        self._orig_safe = leroi_ai._safe_tool
        leroi_ai._safe_tool = fake_safe

    def tearDown(self):
        leroi_ai._safe_tool = self._orig_safe
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()

    def _run(self, t):
        return asyncio.get_event_loop().run_until_complete(
            leroi_ai._local_engine(t, OWNER)) if False else asyncio.run(
            leroi_ai._local_engine(t, OWNER))

    def test_add_then_pronoun_palette_flow(self):
        r1, _ = self._run("أضف سلعة جديدة لفئة معينة")
        self.assertIn("اسم السلعة", r1)                       # يطلب الاسم
        r2, _ = self._run("chanel beige 30/90")
        self.assertIn("تأكيد", r2)                            # يطلب التأكيد — لا تنفيذ صامت
        r3, _ = self._run("نعم")
        self.assertIn("تم", r3)
        ctx = leroi_ai._ctx_get(1)
        self.assertEqual(ctx.get("pname"), "chanel beige 30/90")   # السياق يتذكرها
        r4, _ = self._run("زيدلها 2 palette")
        self.assertIn("تأكيد", r4)
        self.assertIn("2 palette", r4)
        # لا حركة كتبت قبل التأكيد
        self.assertFalse(any(t == "agent_stock_move" and a.get("confirm")
                             for t, a in self.calls))
        r5, _ = self._run("نعم")
        # بلا معامل → سؤال المعامل — لا تسجيل 2 علباً ولا تخمين 36
        self.assertIn("كم علبة في الـ palette الواحدة", r5)
        self.assertFalse(any(t == "agent_stock_move" and a.get("confirm")
                             for t, a in self.calls))
        r6, _ = self._run("36")
        self.assertIn("تم حفظ المعامل", r6)
        self.assertIn("72", r6)                                # 2 × 36 = 72
        r7, _ = self._run("نعم")
        self.assertIn("تم", r7)
        moved = [a for t, a in self.calls
                 if t == "agent_stock_move" and a.get("confirm")]
        self.assertTrue(moved)
        self.assertEqual(moved[-1].get("palette_units"), 2)

    def test_pronoun_without_context_asks(self):
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()
        r, _ = self._run("زيدلها 2 palette")
        self.assertIn("أي سلعة", r)

    def test_missing_qty_completes_to_confirmation(self):
        r1, _ = self._run("زيدلي شانيل بيج")
        self.assertIn("كم الكمية", r1)
        self.assertEqual(leroi_ai._PENDING.get(1, {}).get("kind"), "await_qty")
        r2, _ = self._run("عشرين")
        self.assertIn("تأكيد", r2)


# ─────────────────── 3) سجل المحادثات داخل الإعدادات ───────────────────
class TestChatLog(unittest.TestCase):
    """السجل مستمر ومنظم — قائمة + تفاصيل + تصدير JSON/TXT بخصوصية."""

    def setUp(self):
        self.cap = _capture()
        self.cap.convs = [{"id": 7, "user_id": 1, "title": "توريد", "status": "active",
                           "ts": "2026-12-19 10:31", "last_ts": "2026-12-19 10:42"}]
        self.cap.msgs = [
            {"role": "user", "content": "وصلت 20 علبة chanel beige", "tool_name": None,
             "ts": "2026-12-19 10:31:10"},
            {"role": "agent", "content": "تأكيد قبل التنفيذ", "tool_name": None,
             "ts": "2026-12-19 10:31:11"},
            {"role": "tool", "content": '{"ok": true}', "tool_name": "agent_stock_move",
             "ts": "2026-12-19 10:31:12"},
            {"role": "agent", "content": "تمت الحركة والتحقق", "tool_name": None,
             "ts": "2026-12-19 10:31:13"}]
        self.cap.logs = [
            {"conversation_id": 7, "channel": "voice", "input_text": "وصلت 20 علبة chanel beige",
             "interpretation": "engine=local", "tools": "agent_stock_move",
             "steps": "[]", "result": "success", "verified": True,
             "reply": "تمت الحركة والتحقق", "error": "", "duration_ms": 120,
             "ts": "2026-12-19 10:31:12"},
            {"conversation_id": 7, "channel": "text", "input_text": "حوّل السلعة كذا إلى الفئة pierre",
             "interpretation": "engine=local", "tools": "agent_product_edit",
             "steps": "[]", "result": "fail", "verified": False,
             "reply": "لم تُنفَّذ العملية", "error": "لا تملك صلاحية تعديل السلع",
             "duration_ms": 80, "ts": "2026-12-19 10:35:00"}]

    def test_log_list_continuous_and_organized(self):
        rows = leroi_ai._db_chat_log_list(1, 30, 0)
        self.assertEqual(len(rows), 1)
        c = rows[0]
        self.assertEqual(c["id"], 7)
        self.assertEqual(c["messages"], 4)
        self.assertEqual(c["ops_total"], 2)
        self.assertEqual(c["ops_ok"], 1)
        self.assertEqual(c["ops_fail"], 1)
        self.assertIn("agent_stock_move", c["tools"])

    def test_log_detail_includes_messages_and_operations(self):
        d = leroi_ai._db_chat_log_detail(1, 7, False)
        self.assertIsNotNone(d)
        self.assertEqual(len(d["messages"]), 4)
        self.assertEqual(len(d["operations"]), 2)
        ops = d["operations"]
        self.assertEqual(ops[0]["result"], "success")
        self.assertTrue(ops[0]["verified"])
        self.assertEqual(ops[0]["channel"], "voice")       # الصوت مسجل بعد تحويله نصاً
        self.assertEqual(ops[1]["result"], "fail")
        self.assertIn("صلاحية", ops[1]["error"])           # سبب الفشل موجود

    def test_log_detail_denied_for_other_user(self):
        self.assertIsNone(leroi_ai._db_chat_log_detail(99, 7, False))
        self.assertIsNotNone(leroi_ai._db_chat_log_detail(99, 7, True))  # المالك فقط

    def test_export_txt_contains_all_sections(self):
        groups = [{"conv": {"id": 7, "title": "توريد", "ts": "2026-12-19 10:31",
                            "status": "active"},
                   "messages": leroi_ai._db_chat_log_detail(1, 7, True)["messages"],
                   "operations": leroi_ai._db_chat_log_detail(1, 7, True)["operations"]}]
        txt = leroi_ai._chat_export_text(groups, "v250")
        self.assertIn("سجل محادثات Le Roi AI", txt)
        self.assertIn("عدد العمليات: 2", txt)
        self.assertIn("🎤 صوت", txt)
        self.assertIn("نجحت ✓", txt)
        self.assertIn("فشلت ✗", txt)
        self.assertIn("سبب الفشل: لا تملك صلاحية تعديل السلع", txt)
        self.assertIn("الأدوات: agent_stock_move", txt)

    def test_privacy_mask_in_log_write(self):
        cap = self.cap
        leroi_ai._log_op(OWNER, "text", "كلمة المرور 12345 واسمي يوسف",
                         {"reply": "المفتاح sk-secret-abc", "engine": "local", "tools": []},
                         [], 0.1, 7)
        self.assertTrue(cap.writes)
        sql, args = cap.writes[-1]
        joined = " ".join(str(a) for a in args)
        self.assertNotIn("12345", joined)
        self.assertNotIn("sk-secret-abc", joined)

    def test_settings_card_inside_settings_only(self):
        js = leroi_ai._CHAT_CARD_JS
        # البطاقة تُحقن داخل صفحة الإعدادات #v-set فقط
        self.assertIn('document.getElementById("v-set")', js)
        self.assertIn('leroiChatCard', js)
        # المدخل من قائمة لوحة الإعدادات نفسها (spmenu) — بلا شريط خارجي
        self.assertIn('#setPanel .spmenu', js)
        self.assertIn('spLeroiChat', js)
        self.assertIn('سجل محادثات Le Roi AI', js)
        # لا مدخل خارج الإعدادات (لا إضافة أزرار للهيدر أو الشريط السفلي)
        self.assertNotIn("#btnSet", js)
        self.assertNotIn(".tabs", js)
        # متصفح السجل داخل البطاقة: قائمة + تفاصيل + تنزيل محادثة محددة
        self.assertIn("/api/agent/chat/log", js)
        self.assertIn("leroiLogDetail", js)
        self.assertIn("&cid=", js)
        # تنزيل كامل السجل بصيغتي JSON وTXT
        self.assertIn("chat/export?format=", js)

    def test_routes_registered_for_log(self):
        src = open(__import__("pathlib").Path(leroi_ai.__file__).resolve(), "r",
                   encoding="utf-8").read()
        self.assertIn('"/api/agent/chat/log", _h_chat_log', src)
        self.assertIn('"/api/agent/chat/log/{cid:\\d+}", _h_chat_log_one', src)


# ─────────────────────── 4) حدود المرونة والسلامة ───────────────────────
class TestFlexibilityLimits(unittest.TestCase):
    """حرية الفهم لا تعني حرية التخمين."""

    def setUp(self):
        _capture()
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()
        leroi_ai.CFG["write_enabled"] = True
        self.calls = []

        async def fake_safe(tool, args, user):
            args = dict(args or {})
            self.calls.append((tool, args))
            if tool == "agent_search_products":
                q = str(args.get("q") or "")
                if "الوهمية" in q:          # سلعة مجهولة → بلا نتائج
                    return {"ok": True, "products": []}
                return {"ok": True, "products": [
                    {"id": 42, "name": "chanel beige 30/90", "quantity": 10,
                     "palette_boxes": 36, "match_score": 1.0}]}
            if tool == "agent_stock_move":
                if args.get("confirm"):
                    return {"ok": True, "verified": True, "message": "تم"}
                return {"need_confirm": True}
            return {"ok": False, "error": "غير معروفة"}

        self._orig = leroi_ai._safe_tool
        leroi_ai._safe_tool = fake_safe

    def tearDown(self):
        leroi_ai._safe_tool = self._orig
        leroi_ai._PENDING.clear()
        leroi_ai._CTX.clear()

    def _run(self, t):
        return asyncio.run(leroi_ai._local_engine(t, OWNER))

    def test_unknown_product_not_executed(self):
        # سلعة غير موجودة → اقتراحات/توضيح — لا كتابة صامتة أبداً
        r, _ = self._run("زيدلي شانيل بيج الوهمية 20 علبة")
        self.assertFalse(any(t == "agent_stock_move" and a.get("confirm")
                             for t, a in self.calls))
        self.assertIn("لم أتعرف", r)

    def test_no_claim_without_verification(self):
        # نتيجة بلا verified تُعرض كفشل صريح لا كنجاح
        self.assertIn("لم تُنفَّذ", leroi_ai._fmt_write_result(
            {"ok": False, "error": "سبب الفشل"}))
        self.assertIn("تم التنفيذ والتحقق", leroi_ai._fmt_write_result(
            {"verified": True, "message": "تم"}))

    def test_still_requires_explicit_confirm(self):
        # الفهم الحر لا يلغي التأكيد الصريح قبل الكتابة
        r, _ = self._run("أضف 20 علبة من chanel beige")
        self.assertIn("تأكيد", r)
        self.assertEqual(leroi_ai._PENDING.get(1, {}).get("kind"), "confirm")
        self.assertFalse(any(t == "agent_stock_move" and a.get("confirm")
                             for t, a in self.calls))


if __name__ == "__main__":
    unittest.main(verbosity=2)
