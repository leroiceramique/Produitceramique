#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_agent_v2_features.py — بطارية اختبار Le Roi AI v246.
معزولة تماماً: بلا قاعدة بيانات، بلا شبكة، بلا توكن — بنمط test_agent_phase.py.
تغطي: بوابة منع النجاح الوهمي، تحقق الفئة، التعلم من التصحيحات ودمجه في المطابقة،
سجل العمليات (الغلاف والخطوات والتصنيف)، بناء استعلام التصفية، التلخيص للتحليل،
وتسجيل إصدار الوكيل عند الإقلاع (لقطة + عدم التكرار).
التشغيل: python test_agent_v2_features.py"""
import asyncio
import gzip
import json
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import leroi_ai  # noqa: E402


# ═══════════════ أدوات المحاكاة ═══════════════
class FakeReq:
    """بديل طلب aiohttp — query قاموس عادي بنفس دلالات get(key, default)."""

    def __init__(self, q=None):
        self.query = dict(q or {})


class CaptureDB:
    """بديل _q/_x — يحفظ الاستعلامات ويعيد صفوفاً مضبوطة لكل جدول."""

    def __init__(self, select_rows=None, select_one=None):
        self.writes = []
        self.reads = []
        self.select_rows = select_rows or []
        self.select_one = select_one

    def q(self, sql, args=(), fetch=None):
        self.reads.append((sql, tuple(args)))
        if fetch == "one":
            return self.select_one
        return list(self.select_rows)

    def x(self, sql, args=()):
        self.writes.append((sql, tuple(args)))
        return True


def patch_db(cap):
    leroi_ai._q = cap.q
    leroi_ai._x = cap.x


OWNER = {"id": 1, "role": "admin", "first_name": "المالك"}


# ═══════════════ 1) بوابة منع النجاح الوهمي ═══════════════
class TestEnforceVerified(unittest.TestCase):

    def test_write_tool_ok_without_verified_is_blocked(self):
        res = leroi_ai._enforce_verified("agent_stock_move", {"ok": True, "message": "تم"})
        self.assertFalse(res["ok"], "أداة كتابة بلا تحقق يجب أن تقلب فشلاً")
        self.assertFalse(res["verified"])
        self.assertIn("التحقق", res["error"])

    def test_write_tool_with_verified_passes(self):
        res = {"ok": True, "verified": True, "message": "تمت والتحقق"}
        self.assertIs(leroi_ai._enforce_verified("agent_add_product", res), res)

    def test_need_confirm_not_blocked(self):
        res = {"ok": False, "need_confirm": True}
        self.assertIs(leroi_ai._enforce_verified("agent_stock_move", res), res)

    def test_read_tool_untouched(self):
        res = {"ok": True, "rows": 3}
        self.assertIs(leroi_ai._enforce_verified("agent_search_products", res), res)


# ═══════════════ 2) تحقق الفئة (Motif/Pierre) ═══════════════
class TestCategoryMatches(unittest.TestCase):

    def setUp(self):
        self._orig = leroi_ai._products_has_category

    def tearDown(self):
        leroi_ai._products_has_category = self._orig

    def test_same_category_matches(self):
        leroi_ai._products_has_category = lambda: True
        self.assertTrue(leroi_ai._category_matches({"category": "motif"}, "motif"))
        self.assertTrue(leroi_ai._category_matches({"category": " Motif "}, "motif"))

    def test_wrong_category_fails(self):
        leroi_ai._products_has_category = lambda: True
        self.assertFalse(leroi_ai._category_matches({"category": "pierre"}, "motif"))
        self.assertFalse(leroi_ai._category_matches({"category": ""}, "motif"),
                         "السجل بلا فئة والمطلوب motif = عدم مطابقة (ثغرة Motif/Pierre)")

    def test_no_expected_or_no_column_matches(self):
        leroi_ai._products_has_category = lambda: True
        self.assertTrue(leroi_ai._category_matches({"category": "motif"}, ""))
        leroi_ai._products_has_category = lambda: False
        self.assertTrue(leroi_ai._category_matches({"category": "أي شيء"}, "motif"))
        self.assertFalse(leroi_ai._category_matches(None, "motif"))


# ═══════════════ 3) التعلم من التصحيحات ═══════════════
class TestCorrections(unittest.TestCase):

    def test_remember_correction_inserts(self):
        cap = CaptureDB()
        patch_db(cap)
        leroi_ai._remember_correction(3, "شانيل بيج", "chanel beige 30/90", scope="product")
        self.assertEqual(len(cap.writes), 1)
        sql, args = cap.writes[0]
        self.assertIn("agent_corrections", sql)
        self.assertIn("ON CONFLICT (spoken, actual)", sql)
        self.assertEqual(args[1], "شانيل بيج")
        self.assertEqual(args[2], "chanel beige 30/90")

    def test_short_or_identical_skipped(self):
        cap = CaptureDB()
        patch_db(cap)
        leroi_ai._remember_correction(1, "ab", "ab")
        leroi_ai._remember_correction(1, "", "chanel")
        self.assertEqual(cap.writes, [])

    def test_rx_correct_patterns(self):
        m = leroi_ai._RX_CORRECT.search("أقصد chanel beige وليس شانيل بيج")
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1).strip(), "chanel beige")
        self.assertEqual(m.group(2).strip(), "شانيل بيج")
        m2 = leroi_ai._RX_CORRECT.search("اقصد Pierre而不是...".replace("而不是", " وليس "))
        self.assertIsNotNone(m2)
        self.assertIsNone(leroi_ai._RX_CORRECT.search("كم بقي من chanel beige؟"))

    def test_rule_learn_replies_and_stores(self):
        cap = CaptureDB()
        patch_db(cap)
        out = asyncio.run(leroi_ai._rule_learn("أقصد chanel beige وليس شانيل بيج", OWNER))
        self.assertIsNotNone(out)
        self.assertIn("تعلّمت", out["reply"])
        self.assertIn("لم يُعدَّل شيء", out["reply"])
        self.assertEqual(len(cap.writes), 1)
        none = asyncio.run(leroi_ai._rule_learn("كم بقي من كذا؟", OWNER))
        self.assertIsNone(none)

    def test_product_aliases_merges_corrections(self):
        cap = CaptureDB(select_rows=[{"spoken": "شانيل بيج", "actual": "chanel beige 30/90"}])
        patch_db(cap)
        orig = leroi_ai._get_setting
        leroi_ai._get_setting = lambda k, d="": "{}"
        self.addCleanup(setattr, leroi_ai, "_get_setting", orig)
        merged = leroi_ai._product_aliases()
        self.assertEqual(merged.get("شانيل بيج"), "chanel beige 30/90")

    def test_owner_setting_beats_learned(self):
        cap = CaptureDB(select_rows=[{"spoken": "شانيل", "actual": "learned-product"}])
        patch_db(cap)
        orig = leroi_ai._get_setting
        leroi_ai._get_setting = lambda k, d="": '{"شانيل": "owner-product"}'
        self.addCleanup(setattr, leroi_ai, "_get_setting", orig)
        merged = leroi_ai._product_aliases()
        self.assertEqual(merged.get("شانيل"), "owner-product")


# ═══════════════ 4) سجل العمليات ═══════════════
class TestLogs(unittest.TestCase):

    def test_log_op_writes_row(self):
        cap = CaptureDB()
        patch_db(cap)
        leroi_ai._log_op(OWNER, "voice", "أضف 50 علبة إلى chanel",
                         {"reply": "تم", "engine": "local", "tools": ["agent_stock_move"]},
                         [{"tool": "agent_stock_move", "ok": True, "verified": True, "err": ""}],
                         0.5, 7)
        self.assertEqual(len(cap.writes), 1)
        sql, args = cap.writes[0]
        self.assertIn("INSERT INTO agent_logs", sql)
        self.assertEqual(args[2], "voice")
        self.assertEqual(args[7], "success")
        self.assertTrue(args[8], "نتيجة النجاح تستلزم verified من خطوة")

    def test_log_op_classifies_fail_and_error(self):
        cap = CaptureDB()
        patch_db(cap)
        leroi_ai._log_op(OWNER, "text", "أمر فاشل", {"reply": "", "tools": []},
                         [{"tool": "agent_add_product", "ok": False, "verified": False, "err": "موجودة"}],
                         0.1, 7)
        self.assertEqual(cap.writes[0][1][7], "fail")
        leroi_ai._log_op(OWNER, "text", "أمر منفجر", {"engine": "-", "error": "ValueError: x", "tools": []},
                         [], 0.1, 7, kind="error")
        self.assertEqual(cap.writes[1][1][7], "error")

    def test_log_failure_never_raises(self):
        cap = CaptureDB()
        patch_db(cap)
        def boom(*a, **k):
            raise RuntimeError("db down")
        cap.x = boom
        leroi_ai._x = cap.x
        leroi_ai._log_op(OWNER, "text", "س", {}, [], 0, None)  # يجب ألا يرفع

    def test_wrapper_logs_and_returns(self):
        cap = CaptureDB()
        patch_db(cap)
        orig_core = leroi_ai._handle_message_core
        orig_log = leroi_ai._log_op
        logged = {}
        leroi_ai._log_op = lambda *a, **k: logged.setdefault("args", a)

        async def fake_core(user, text, conv_id=None):
            res = await leroi_ai._safe_tool("agent_search_products", {"q": "x", "limit": 1}, user)
            return {"reply": "رد", "conversation_id": 5, "engine": "local",
                    "tools": ["agent_search_products"]}

        leroi_ai._handle_message_core = fake_core
        try:
            out = asyncio.run(leroi_ai.handle_message(OWNER, "كم بقي من x؟", None))
        finally:
            leroi_ai._handle_message_core = orig_core
            leroi_ai._log_op = orig_log
        self.assertEqual(out["reply"], "رد")
        self.assertIn("args", logged)
        self.assertEqual(logged["args"][1], "text")  # channel افتراضي

    def test_wrapper_logs_error_and_reraises(self):
        cap = CaptureDB()
        patch_db(cap)
        orig_core = leroi_ai._handle_message_core
        orig_log = leroi_ai._log_op
        kinds = []
        leroi_ai._log_op = lambda *a, **k: kinds.append(k.get("kind"))

        async def boom_core(user, text, conv_id=None):
            raise leroi_ai.AgentError("طلبات كثيرة")

        leroi_ai._handle_message_core = boom_core
        try:
            with self.assertRaises(leroi_ai.AgentError):
                asyncio.run(leroi_ai.handle_message(OWNER, "سلام", None))
        finally:
            leroi_ai._handle_message_core = orig_core
            leroi_ai._log_op = orig_log
        self.assertEqual(kinds, ["error"])

    def test_log_query_filters(self):
        req = FakeReq({"q": "chanel", "result": "fail", "channel": "voice", "days": "30"})
        q = leroi_ai._log_query_from(req)
        sql, params = q["sql"], q["params"]
        self.assertIn("result = %s", sql)
        self.assertIn("channel = %s", sql)
        self.assertIn("ILIKE", sql)
        self.assertEqual(params[-2], 100)  # الحد الافتراضي
        req2 = FakeReq({"limit": "99999"})
        self.assertEqual(leroi_ai._log_query_from(req2)["params"][-2], 500)  # السقف
        req3 = FakeReq({"result": "خطيع"})
        self.assertNotIn("result = %s", leroi_ai._log_query_from(req3)["sql"])  # قيمة غريبة تُتجاهل

    def test_aggregate_logs(self):
        rows = [
            {"result": "success", "input_text": "", "error": ""},
            {"result": "fail", "input_text": "أضف كراتين كراتين", "error": ""},
            {"result": "fail", "input_text": "كراتين كثيرة", "error": ""},
            {"result": "error", "input_text": "سلام", "error": "db down"},
        ]
        agg = leroi_ai._aggregate_logs(rows)
        self.assertEqual(agg["counts"], {"success": 1, "fail": 2, "error": 1, "total": 4})
        words = dict(agg["top"])
        self.assertGreaterEqual(words.get("كراتين", 0), 3)  # بالتطبيع يلتقي الجذر
        self.assertEqual(leroi_ai._aggregate_logs([])["counts"]["total"], 0)
        self.assertIn("لا تعثرات", leroi_ai._analysis_to_text(leroi_ai._aggregate_logs([]), 7))

    def test_norm_ar(self):
        self.assertEqual(leroi_ai._norm_ar("أحمد الإدريسِة"), "احمد الادريسه")


# ═══════════════ 5) إصدارات الوكيل المستقلة ═══════════════
class TestVersioning(unittest.TestCase):

    def test_boot_registers_snapshot_once(self):
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
            f.write("# نسخة اختبار\n")
            tmp = f.name
        cap = CaptureDB()

        def q_stateful(sql, args=(), fetch=None):
            # يحاكي القاعدة: بعد أول إدخال يُعاد صف النسخة المسجلة (اختبار عدم التكرار)
            if "file_sha256" in sql and fetch == "one":
                if any("INSERT INTO agent_versions" in w[0] for w in cap.writes):
                    return {"id": 1, "status": "active"}
            return cap.q(sql, args, fetch)

        leroi_ai._q = q_stateful
        leroi_ai._x = cap.x
        orig_file = leroi_ai.AGENT_FILE
        leroi_ai.AGENT_FILE = tmp
        try:
            leroi_ai._register_version_boot()
            leroi_ai._register_version_boot()  # نفس الملف → لا تكرار
        finally:
            leroi_ai.AGENT_FILE = orig_file
            os.unlink(tmp)
        inserts = [w for w in cap.writes if "INSERT INTO agent_versions" in w[0]]
        self.assertEqual(len(inserts), 1, "نفس الملف يجب أن يسجل مرة واحدة")
        snap = inserts[0][1][2]
        self.assertIsInstance(snap, bytes)
        self.assertIn("نسخة اختبار", gzip.decompress(snap).decode("utf-8"))
        supers = [w for w in cap.writes if "superseded" in w[0]]
        self.assertTrue(supers, "النسخ الأقدم يجب أن توسم superseded")

    def test_boot_flip_existing_to_active(self):
        cap = CaptureDB(select_one={"id": 9, "status": "superseded"})
        patch_db(cap)
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
            f.write("x=1\n")
            tmp = f.name
        orig_file = leroi_ai.AGENT_FILE
        leroi_ai.AGENT_FILE = tmp
        try:
            leroi_ai._register_version_boot()
        finally:
            leroi_ai.AGENT_FILE = orig_file
            os.unlink(tmp)
        self.assertFalse([w for w in cap.writes if "INSERT INTO agent_versions" in w[0]])
        self.assertTrue(any("SET status = 'active'" in w[0] for w in cap.writes))

    def test_mgmt_requires_owner(self):
        cap = CaptureDB()
        patch_db(cap)
        out = asyncio.run(leroi_ai._agent_mgmt_intercept("حلل السجلات",
                                                         {"id": 5, "role": "worker"}))
        self.assertIsNotNone(out)
        self.assertIn("متاحة للمالك فقط", out["reply"])
        self.assertEqual(cap.writes, [])

    def test_separation_app_path_untouched(self):
        """فصل المسارين: منطق إدارة الوكيل لا يكتب في app_version.json أو مسارات APK."""
        cap = CaptureDB()
        patch_db(cap)
        asyncio.run(leroi_ai._agent_mgmt_intercept("وافق على التحديث رقم 3", OWNER))
        for sql, _args in cap.writes:
            self.assertNotIn("app_version", sql)
            self.assertNotIn("app_latest", sql)


# ═══════════════ 6) اقتراح التفسيرات بدل الرفض ═══════════════
class TestSuggestions(unittest.TestCase):

    def test_suggestions_return_dicts_only(self):
        orig = leroi_ai._phonetic_search
        leroi_ai._phonetic_search = lambda q, lim: [
            {"name": "chanel beige", "id": 4, "quantity": 12},
            "قيمة فاسدة",
            {"id": 9},
        ]
        try:
            out = asyncio.run(leroi_ai._suggestions_for("شانيل بيج", OWNER, 3))
        finally:
            leroi_ai._phonetic_search = orig
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["name"], "chanel beige")


if __name__ == "__main__":
    unittest.main(verbosity=2)
