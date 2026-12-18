#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_palette_v247.py — بطارية اختبار سلوك وحدات palette بعد الترقيع الجراحي (v247).
تعمل بلا قاعدة بيانات: بدائل _q/_x + محاكاة مسارات الانتظار.
التشغيل: python -m pytest -q test_palette_v247.py   أو   python test_palette_v247.py"""
import os, sys, types, asyncio, unittest
from pathlib import Path

os.environ.setdefault("BOT_TOKEN", "123456:AAEdummy_token_for_tests_only_1234567890")
os.environ.setdefault("ADMIN_IDS", "123456789")
os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/tests_dummy")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import leroi_ai  # noqa: E402

OWNER = {"id": 1, "role": "admin", "first_name": "المالك"}


class CapDB:
    """بديل _q/_x مع جدول products وهمي."""

    def __init__(self, product):
        self.product = product
        self.writes = []
        self.updates = []

    def q(self, sql, args=(), fetch=None):
        s = str(sql)
        if "FROM products WHERE id" in s and fetch == "one":
            return dict(self.product)
        if "FROM products WHERE id" in s and fetch == "all":
            return [dict(self.product)]
        if fetch == "one":
            return {}
        return []

    def x(self, sql, args=()):
        self.writes.append((sql, tuple(args)))
        s = str(sql)
        if "UPDATE products SET quantity" in s:
            self.updates.append(args)
            if "quantity + " in s:
                self.product["quantity"] += int(args[0])
            elif "quantity - " in s:
                self.product["quantity"] -= int(args[0])
        return True


def _install(product):
    cap = CapDB(product)
    leroi_ai._q = cap.q
    leroi_ai._x = cap.x
    leroi_ai.CFG["write_enabled"] = True
    leroi_ai._PENDING.clear()
    # بديل وحدة bot بنفس عقد _is_pal_excluded_name (ختم 104) — فئات خارج palette
    stub = types.ModuleType("bot")
    stub.get_connection = lambda: None
    stub._is_pal_excluded_name = (
        lambda name: bool(name) and str(name).strip().lower().startswith(("motif", "plante")))
    sys.modules["bot"] = stub
    return cap


def _prod(pid=7, name="carara beige", qty=10, pal=0):
    return {"id": pid, "name": name, "quantity": qty,
            "palette_boxes": pal, "location": "A1", "minimum_stock": 5}


class TestStockMoveGuard(unittest.TestCase):
    """1) الحركة: بلا معامل → سؤال؛ بمعامل → تحويل؛ فئات مستثناة → توضيح."""

    def test_missing_factor_asks_not_records(self):
        cap = _install(_prod(pal=0))
        res = leroi_ai._t_stock_move(
            {"product_id": 7, "direction": "in", "quantity": 2, "palette_units": 2}, OWNER)
        self.assertFalse(res.get("ok"))
        self.assertTrue(res.get("need_palette_factor"))
        self.assertEqual(res.get("product_id"), 7)
        self.assertEqual(res.get("palette_units"), 2)
        self.assertEqual(cap.updates, [])          # لا كتابة صامتة أبداً
        self.assertIn("كم علبة", str(res.get("error")))

    def test_known_factor_converts(self):
        cap = _install(_prod(pal=36))
        res = leroi_ai._t_stock_move(
            {"product_id": 7, "direction": "in", "quantity": 2, "palette_units": 2}, OWNER)
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("qty"), 72)       # 2 × 36
        self.assertEqual(len(cap.updates), 1)
        self.assertEqual(cap.updates[0], (72, 7))

    def test_excluded_category_explained(self):
        cap = _install(_prod(name="motif beige 30/90", pal=0))
        res = leroi_ai._t_stock_move(
            {"product_id": 7, "direction": "in", "quantity": 2, "palette_units": 2}, OWNER)
        self.assertFalse(res.get("ok"))
        self.assertNotIn("need_palette_factor", res)
        self.assertIn("قطعة", str(res.get("error")))
        self.assertEqual(cap.updates, [])


class TestParsers(unittest.TestCase):
    """2) التحليل: palette لا تتحول رقماً علباً في أي مسار تحليل."""

    def test_move_in_with_palette(self):
        got = leroi_ai._parse_move_in("أضف 2 palette إلى كارارا")
        self.assertEqual(got, (2, "كارارا"))

    def test_add_product_palette_qty_zeroed(self):
        ap = leroi_ai._parse_add_product("أضف سلعة جديدة كارارا بياج 60/120 كمية 2 palette")
        self.assertEqual(ap["pal_qty"], 2)
        self.assertEqual(ap["qty"], 0)             # لا تُسجَّل علباً
        self.assertTrue(ap["name"])

    def test_add_product_plain_qty_unchanged(self):
        ap = leroi_ai._parse_add_product("أضف سلعة جديدة كارارا 60/120 كمية 20")
        self.assertEqual(ap["qty"], 20)
        self.assertEqual(ap["pal_qty"], 0)

    def test_palu_regex_variants(self):
        for phrase in ("أضف 2 palette إلى كذا", "أضف 3 باليت إلى كذا", "أضف 1 بلات إلى كذا"):
            self.assertTrue(leroi_ai._RX_PALU.search(phrase), phrase)


class TestPendingFlow(unittest.TestCase):
    """3) الذاكرة: جواب «36» يسجّل المعامل ثم يطلب تأكيد التوريد."""

    def _run_intercept(self, text, pend):
        leroi_ai._PENDING[1] = dict(pend, ts=__import__("time").time())
        return asyncio.run(leroi_ai._pending_intercept(text, OWNER))

    def test_factor_answer_saves_then_asks_confirm(self):
        edits = []

        async def fake_tool(name, args, user):
            edits.append((name, dict(args)))
            if name == "agent_product_edit":
                return {"ok": True, "verified": True, "product": {"id": 7}}
            return {"ok": False, "need_confirm": True, "tool": name}

        _install(_prod(pal=0))
        orig = leroi_ai._safe_tool
        leroi_ai._safe_tool = fake_tool
        try:
            out = self._run_intercept(
                "36",
                {"kind": "await_pal_factor", "product_id": 7, "product_name": "carara beige",
                 "palette_units": 2})
        finally:
            leroi_ai._safe_tool = orig
        self.assertEqual(edits[0][0], "agent_product_edit")
        self.assertEqual(edits[0][1].get("palette"), 36)
        self.assertIn("تأكيد قبل التنفيذ", out["reply"])
        pend = leroi_ai._PENDING[1]
        self.assertEqual(pend["args"]["palette_units"], 2)
        self.assertEqual(pend["args"]["direction"], "in")

    def test_factor_edit_failure_no_movement(self):
        async def fake_tool(name, args, user):
            return {"ok": False, "error": "لا تملك صلاحية التعديل"}

        _install(_prod(pal=0))
        orig = leroi_ai._safe_tool
        leroi_ai._safe_tool = fake_tool
        try:
            out = self._run_intercept(
                "36",
                {"kind": "await_pal_factor", "product_id": 7, "product_name": "carara",
                 "palette_units": 2})
        finally:
            leroi_ai._safe_tool = orig
        self.assertIn("تعذر", out["reply"])
        self.assertIn("حركة", out["reply"])
        self.assertNotIn(1, leroi_ai._PENDING)     # الانتظار أُزيل — بلا حركة ولا معامل

    def test_cancel_words_clear_pending(self):
        _install(_prod(pal=0))
        leroi_ai._PENDING[1] = {"kind": "await_pal_factor", "product_id": 7,
                                "product_name": "carara", "palette_units": 2,
                                "ts": __import__("time").time()}
        out = asyncio.run(leroi_ai._pending_intercept("إلغاء", OWNER))
        self.assertIn("ألغيت", out["reply"])
        self.assertNotIn(1, leroi_ai._PENDING)

    def test_pick_flow_keeps_palette_units(self):
        """الثغرة الأصلية: اختيار من قائمة مرشحين لا يسقط وحدة palette."""
        _install(_prod(pal=36))
        out = self._run_intercept(
            "1",
            {"kind": "await_pick", "choices": [{"id": 7, "name": "carara beige", "quantity": 10}],
             "qty": 2, "direction": "in", "pu": 2, "spoken": "كارارا"})
        pend = leroi_ai._PENDING[1]
        self.assertEqual(pend["args"].get("palette_units"), 2)
        self.assertIn("palette", pend["args"].get("reason", ""))
        self.assertIn("تأكيد قبل التنفيذ", out["reply"])

    def test_new_product_palette_flow_after_create(self):
        """«أضف سلعة جديدة X 2 palette» → إنشاء بكمية صفر ثم سؤال المعامل."""
        created = {}

        async def fake_tool(name, args, user):
            created["name"], created["args"] = name, dict(args)
            return {"ok": True, "verified": True,
                    "product": {"id": 42, "name": args.get("name"), "quantity": 0}}

        _install(_prod(pal=0))
        orig = leroi_ai._safe_tool
        leroi_ai._safe_tool = fake_tool
        try:
            out = self._run_intercept(
                "نعم",
                {"kind": "confirm", "tool": "agent_add_product",
                 "args": {"name": "carara beige 60/120", "quantity": 0, "category": "parquet"},
                 "extra": {"pal_qty": 2}, "label": "carara beige 60/120"})
        finally:
            leroi_ai._safe_tool = orig
        self.assertEqual(created["args"]["quantity"], 0)
        self.assertIn("كم علبة", out["reply"])
        pend = leroi_ai._PENDING[1]
        self.assertEqual(pend["kind"], "await_pal_factor")
        self.assertEqual(pend["product_id"], 42)
        self.assertEqual(pend["palette_units"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
