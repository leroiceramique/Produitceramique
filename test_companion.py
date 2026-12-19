#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_companion.py — بطارية اختبار Le Roi Companion (M2) — معزولة تماماً.
بلا قاعدة بيانات، بلا شبكة، بلا توكن حقيقي. تحاكي وحدة التطبيق وتتحقق من:
الاقتران وتسجيل الأجهزة، الجلسات والدوران وكشف السرقة، idempotency (op_key)،
بوابات الفئات A/B/C، الإيقاف والتأكيد، الخنق لكل جهاز، المسارات العشرة،
حقن الواجهة المتسلسل، النبض الذاتي، والتدقيق الدائم لكل عملية.
التشغيل: python test_companion.py   أو: python -m unittest test_companion -v"""
import asyncio
import datetime
import json
import sys
import types
import unittest

import aiohttp

import leroi_ai          # noqa: E402  (نفس دليل التشغيل)
import leroi_companion   # noqa: E402


# ═══════════════ محاكاة وحدة التطبيق (بديل bot.py في الاختبار) ═══════════════
AUD = []


def install_fake_bot():
    # v249: عزل البطاريات الموحدة — إن وُجدت وحدة bot وهمية مركّبة سلفاً نُثرِيت
    # بدل استبدالها، وسجل التدقيق يُربط وقت التشغيل في Base.setUp لا هنا.
    existing = sys.modules.get("bot")
    fake = (existing if isinstance(existing, types.ModuleType)
            and getattr(existing, "get_connection", None) is not None
            and not hasattr(existing, "__file__")
            else types.ModuleType("bot"))
    fake.psycopg2 = getattr(fake, "psycopg2", None)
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
    fake._audit_log = lambda *a, **k: AUD.append((a[0] if a else "?", str(a[2]) if len(a) > 2 else ""))
    sys.modules["bot"] = fake
    return fake


FAKE = install_fake_bot()
X_LOG = []
Q_FAKE = None
# v249: أصول leroi_ai قبل أي استبدال في الاختبارات — لاستعادتها حرفياً
REAL_RUN_TOOL = leroi_ai.run_tool


def fake_q(sql, args=(), fetch=None):
    if Q_FAKE:
        return Q_FAKE(sql, args, fetch)
    return [] if fetch == "all" else ({} if fetch == "one" else 0)


def fake_x(sql, args=()):
    X_LOG.append((sql, args))
    return True


class Req:
    """طلب وهمي يكفي كل المعالجات — الترويسات كما هي (أشبه بـaiohttp)."""

    def __init__(self, headers=None, body=None, user=None, remote="41.100.1.2"):
        self.headers = dict(headers or {})
        self._body = body
        self._user = user
        self.remote = remote

    async def json(self):
        return self._body


def resp_json(resp):
    return json.loads(resp.text)


FUTURE = datetime.datetime(2099, 1, 1, tzinfo=datetime.timezone.utc)
ADMIN = {"id": 1, "role": "admin", "full_name": "المالك", "username": "owner", "perms": []}
SELLER = {"id": 2, "role": "seller", "full_name": "بائع", "username": "seller",
          "perms": ["agent_use", "search"]}


class Base(unittest.TestCase):
    def setUp(self):
        global Q_FAKE, X_LOG
        Q_FAKE = None
        X_LOG.clear()
        AUD.clear()
        # v249: ربط سجل التدقيق وقت كل اختبار — يبقى صحيحاً حتى لو استبدلت
        # بطارية أخرى وحدة bot الوهمية بعد الاستيراد (التشغيل الموحد).
        FAKE._audit_log = (lambda *a, **k: AUD.append((a[0] if a else "?", str(a[2]) if len(a) > 2 else "")))
        sys.modules["bot"] = FAKE
        leroi_companion._q = fake_q
        leroi_companion._x = fake_x
        leroi_companion.CFG.update({
            "enabled": True, "exec_enabled": False, "keepalive": False,
            "keepalive_sec": 600, "access_ttl": 900, "refresh_ttl": 2592000,
            "pair_ttl": 900, "max_devices": 5, "msg_per_min": 20,
        })
        leroi_companion._THROTTLE.clear()
        leroi_companion._SEED_DONE = True
        leroi_companion._MONITOR_STOP.clear()
        leroi_ai.CFG["enabled"] = True
        leroi_ai.CFG["key"] = ""

    def tearDown(self):
        leroi_companion._MONITOR_STOP.set()


# ═══════════════ 1) الرموز والتجزئة ═══════════════
class TestTokens(Base):
    def test_hash_is_sha256_hex64(self):
        h = leroi_companion._hash_token("abc")
        self.assertEqual(len(h), 64)
        int(h, 16)  # سداسي صالح
        self.assertEqual(h, leroi_companion._hash_token("abc"))

    def test_tokens_unique_and_unrelated_to_hash(self):
        a, b = leroi_companion._new_token(), leroi_companion._new_token()
        self.assertNotEqual(a, b)
        self.assertNotIn(a, leroi_companion._hash_token(a))
        self.assertGreaterEqual(len(a), 32)

    def test_pairing_code_shape(self):
        codes = {leroi_companion._new_pairing_code() for _ in range(20)}
        for c in codes:
            self.assertEqual(len(c), 6)
            self.assertNotRegex(c, r"[O0I1]")  # بلا ملتبسات

    def test_expired_variants(self):
        self.assertFalse(leroi_companion._expired(FUTURE))
        self.assertTrue(leroi_companion._expired(None))
        self.assertTrue(leroi_companion._expired("2020-01-01T00:00:00Z"))
        self.assertFalse(leroi_companion._expired("2099-01-01T00:00:00Z"))

    def test_mask_reused_from_phase1(self):
        s = leroi_companion.mask_secrets("توكن 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw تسريب")
        self.assertNotIn("AAHdqTcv", s)
        self.assertIn("[توكن-مقطوع]", s)


# ═══════════════ 2) الاقتران وإدارة الأجهزة ═══════════════
class TestPairing(Base):
    def test_create_pairing_ok(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"n": 1} if "COUNT(*)" in s else None
        code = leroi_companion._create_pairing(ADMIN)
        self.assertEqual(len(code), 6)
        ins = [x for x in X_LOG if "INSERT INTO companion_devices" in x[0]]
        self.assertEqual(len(ins), 1)
        self.assertIn("'pending'", ins[0][0])
        self.assertIn("pairing_hash", ins[0][0])
        self.assertIn("make_interval(secs", ins[0][0])

    def test_device_limit(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"n": 5} if "COUNT(*)" in s else None
        with self.assertRaises(leroi_companion.CompanionError):
            leroi_companion._create_pairing(ADMIN)

    def test_pairing_allowed_roles(self):
        self.assertTrue(leroi_companion._pairing_allowed(ADMIN))
        self.assertTrue(leroi_companion._pairing_allowed(SELLER))
        self.assertFalse(leroi_companion._pairing_allowed(None))
        self.assertFalse(leroi_companion._pairing_allowed({"id": 3, "role": "customer"}))


class TestRegister(Base):
    def test_wrong_code(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: None
        with self.assertRaises(leroi_companion.CompanionError):
            leroi_companion._register_device("ZZZZZZ", "هاتفي", "SM-A515", "fp123")

    def test_success_returns_raw_once_and_stores_hash(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"id": 7, "user_id": 1, "pairing_expires": FUTURE}
        dev_id, raw = leroi_companion._register_device("ABC234", "هاتفي", "SM-A515", "fp123")
        self.assertEqual(dev_id, 7)
        self.assertNotIn(raw, [str(a) for _, a in X_LOG])  # الخام لا يُخزن
        upd = [x for x in X_LOG if "UPDATE companion_devices SET device_name" in x[0]]
        self.assertEqual(len(upd), 1)
        self.assertTrue(any(leroi_companion._hash_token(raw) in str(a) for _, a in upd))

    def test_missing_expiry_rejected(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"id": 7, "user_id": 1, "pairing_expires": None}
        with self.assertRaises(leroi_companion.CompanionError):
            leroi_companion._register_device("ABC234", "", "", "")


class TestDevicesAdmin(Base):
    def test_revoke_kills_sessions(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"id": 3, "user_id": 1, "device_name": "هاتفي", "status": "active"}
        row = leroi_companion._revoke_device(3, ADMIN)
        self.assertEqual(row["id"], 3)
        self.assertTrue(any("SET status = 'revoked'" in s for s, _ in X_LOG))
        self.assertTrue(any("DELETE FROM companion_sessions" in s for s, _ in X_LOG))

    def test_revoke_denied_for_other_user(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"id": 3, "user_id": 9, "device_name": "غيره", "status": "active"}
        with self.assertRaises(leroi_companion.CompanionError):
            leroi_companion._revoke_device(3, SELLER)

    def test_owner_sees_all_devices(self):
        global Q_FAKE
        seen = {}
        def q(sql, a, f):
            seen["sql"] = sql
            return []
        Q_FAKE = q
        leroi_companion._device_list(ADMIN)
        self.assertIn("LEFT JOIN users u", seen["sql"])
        leroi_companion._device_list(SELLER)
        self.assertIn("WHERE user_id = %s", seen["sql"])


# ═══════════════ 3) الجلسات والدوران وكشف السرقة ═══════════════
class TestSessions(Base):
    def _open_by_token(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: ({"id": 7, "user_id": 1, "status": "active"}
                                  if "token_hash" in s and "FROM companion_devices" in s
                                  else {"id": 1, "full_name": "المالك", "username": "owner",
                                        "role": "admin"})
        dev, access, refresh = leroi_companion._session_open_by_device_token("RAWDEVICE")
        self.assertEqual(dev["id"], 7)
        self.assertNotEqual(access, refresh)
        return access, refresh

    def test_open_by_device_token(self):
        access, refresh = self._open_by_token()
        ins = [x for x in X_LOG if "INSERT INTO companion_sessions" in x[0]]
        self.assertEqual(len(ins), 1)
        stored = json.dumps(ins[0][1], default=str)
        self.assertNotIn(access, stored)
        self.assertIn(leroi_companion._hash_token(access), stored)

    def test_inactive_device_rejected(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"id": 7, "user_id": 1, "status": "revoked"}
        with self.assertRaises(leroi_companion.CompanionError):
            leroi_companion._session_open_by_device_token("RAWDEVICE")

    def _refresh_row(self, rotated):
        return lambda s, a, f: {"id": 11, "device_id": 7, "refresh_rotated": rotated,
                                "refresh_expires": FUTURE, "status": "active", "user_id": 1}

    def test_refresh_rotation(self):
        global Q_FAKE
        Q_FAKE = self._refresh_row(False)
        device_id, access, refresh = leroi_companion._session_refresh("REF1")
        self.assertEqual(device_id, 7)
        rot = [x for x in X_LOG if "SET refresh_rotated = TRUE" in x[0]]
        self.assertEqual(len(rot), 1)

    def test_refresh_reuse_is_theft_signal(self):
        global Q_FAKE
        Q_FAKE = self._refresh_row(True)
        device_id, _, _ = leroi_companion._session_refresh("REF1")
        self.assertIsNone(device_id)  # سقوط كل جلسات الجهاز
        self.assertTrue(any("DELETE FROM companion_sessions" in s for s, _ in X_LOG))

    def test_expired_refresh_is_theft_signal(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"id": 11, "device_id": 7, "refresh_rotated": False,
                                  "refresh_expires": "2020-01-01T00:00:00Z",
                                  "status": "active", "user_id": 1}
        device_id, _, _ = leroi_companion._session_refresh("REF1")
        self.assertIsNone(device_id)


# ═══════════════ 4) مصادقة الجهاز على المسارات ═══════════════
class TestAuthDevice(Base):
    def _q_router(self):
        def q(sql, a, f):
            if "access_hash" in sql:
                return {"session_id": 1, "device_id": 7, "access_expires": FUTURE,
                        "status": "active", "user_id": 1}
            if "FROM users WHERE id" in sql:
                return {"id": 1, "full_name": "المالك", "username": "owner", "role": "admin"}
            return None
        return q

    def test_missing_token_401(self):
        async def go():
            return await leroi_companion._auth_device(Req())
        ctx, err = asyncio.run(go())
        self.assertIsNone(ctx)
        self.assertEqual(err.status, 401)

    def test_bad_token_401(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: None

        async def go():
            return await leroi_companion._auth_device(
                Req(headers={"X-Companion-Token": "bad"}))
        ctx, err = asyncio.run(go())
        self.assertEqual(err.status, 401)

    def test_expired_access_401(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"session_id": 1, "device_id": 7,
                                  "access_expires": "2020-01-01T00:00:00Z",
                                  "status": "active", "user_id": 1}

        async def go():
            return await leroi_companion._auth_device(
                Req(headers={"X-Companion-Token": "t"}))
        ctx, err = asyncio.run(go())
        self.assertEqual(err.status, 401)
        self.assertIn("جدّد", resp_json(err)["error"])

    def test_revoked_device_401(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"session_id": 1, "device_id": 7,
                                  "access_expires": FUTURE,
                                  "status": "revoked", "user_id": 1}

        async def go():
            return await leroi_companion._auth_device(
                Req(headers={"X-Companion-Token": "t"}))
        ctx, err = asyncio.run(go())
        self.assertEqual(err.status, 401)

    def test_valid_token_bearer_fallback(self):
        global Q_FAKE
        Q_FAKE = self._q_router()

        async def go():
            return await leroi_companion._auth_device(
                Req(headers={"Authorization": "Bearer good"}))
        ctx, err = asyncio.run(go())
        self.assertIsNone(err)
        self.assertEqual(ctx["user"]["id"], 1)
        self.assertEqual(ctx["device"]["device_id"], 7)

    def test_missing_user_401(self):
        global Q_FAKE
        def q(sql, a, f):
            if "access_hash" in sql:
                return {"session_id": 1, "device_id": 7, "access_expires": FUTURE,
                        "status": "active", "user_id": 99}
            return None
        Q_FAKE = q

        async def go():
            return await leroi_companion._auth_device(
                Req(headers={"X-Companion-Token": "t"}))
        ctx, err = asyncio.run(go())
        self.assertEqual(err.status, 401)


# ═══════════════ 5) التنفيذ المُقيد — idempotency والفئات ═══════════════
CTX = {"device": {"device_id": 7, "status": "active", "session_id": 1, "user_id": 1},
       "user": ADMIN}


class TestExecute(Base):
    def setUp(self):
        super().setUp()
        self.run_calls = []

        async def fake_run_tool(name, args, user):
            self.run_calls.append(name)
            return {"ok": True, "tool": name, "products": []}

        leroi_ai.run_tool = fake_run_tool

    def tearDown(self):
        # v249: استعادة run_tool الأصلي — الاستبدال الدائم كان يعطّل البطاريات
        # التي تعمل بعد هذه الشعبة في نفس العملية (سلوك وهمي صامت).
        leroi_ai.run_tool = REAL_RUN_TOOL
        super().tearDown()

    def test_unknown_tool_rejected(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: None
        with self.assertRaises(leroi_companion.CompanionError):
            asyncio.run(leroi_companion._execute_action(CTX, "agent_nuke", {}, "op1"))
        self.assertEqual(self.run_calls, [])

    def test_a_class_runs_and_verifies(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: None if "WHERE op_key = %s" in s else {"id": 5}
        out = asyncio.run(leroi_companion._execute_action(
            CTX, "agent_low_stock", {"limit": 5}, "op1"))
        self.assertTrue(out["ok"])
        self.assertEqual(out["cls"], "A")
        self.assertEqual(out["verify"], "سليم")
        self.assertEqual(self.run_calls, ["agent_low_stock"])
        self.assertTrue(any("SET status = %s, result" in s or "UPDATE companion_tasks" in s
                            for s, _ in X_LOG))

    def test_duplicate_opkey_never_reruns(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: ({"id": 4, "status": "done", "result": "{}",
                                   "cls": "A", "title": "agent_low_stock"}
                                  if "WHERE op_key = %s" in s else {"id": 9})
        out = asyncio.run(leroi_companion._execute_action(
            CTX, "agent_low_stock", {"limit": 5}, "op-dup"))
        self.assertTrue(out["duplicate"])
        self.assertIn("لم تُنفَّذ مرة ثانية", out["message"])
        self.assertEqual(self.run_calls, [])

    def test_tool_crash_marks_task_failed(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: None if "WHERE op_key = %s" in s else {"id": 5}

        async def broken(name, args, user):
            raise RuntimeError("db down")
        leroi_ai.run_tool = broken
        with self.assertRaises(leroi_companion.CompanionError):
            asyncio.run(leroi_companion._execute_action(CTX, "agent_low_stock", {}, "op2"))
        updates = [(s, a) for s, a in X_LOG if "UPDATE companion_tasks" in s]
        self.assertTrue(updates)
        self.assertTrue(any("failed" in json.dumps(a, default=str) for _, a in updates))

    def test_missing_op_key_400(self):
        async def go():
            return await leroi_companion._h_execute(Req(
                headers={"X-Companion-Token": "t"},
                body={"tool": "agent_low_stock", "args": {}}))
        self._auth_ok_ctx()
        resp = asyncio.run(go())
        self.assertEqual(resp.status, 400)
        self.assertIn("op_key", resp_json(resp)["error"])

    def _auth_ok_ctx(self):
        global Q_FAKE
        def q(sql, a, f):
            if "access_hash" in sql:
                return {"session_id": 1, "device_id": 7, "access_expires": FUTURE,
                        "status": "active", "user_id": 1}
            if "FROM users WHERE id" in sql:
                return {"id": 1, "full_name": "المالك", "username": "owner", "role": "admin"}
            if "WHERE op_key = %s" in sql:
                return None
            return {"id": 5}
        Q_FAKE = q

    def test_route_b_class_closed_in_m2(self):
        self._auth_ok_ctx()
        async def go():
            return await leroi_companion._h_execute(Req(
                headers={"X-Companion-Token": "t"},
                body={"tool": "agent_low_stock", "args": {}, "op_key": "opA"}))
        resp = asyncio.run(go())
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp_json(resp)["cls"], "A")
        # أداة خارج السجل → رفض صريح
        async def go2():
            return await leroi_companion._h_execute(Req(
                headers={"X-Companion-Token": "t"},
                body={"tool": "delete_everything", "args": {}, "op_key": "opB"}))
        resp2 = asyncio.run(go2())
        self.assertEqual(resp2.status, 400)
        self.assertIn("غير مسجلة", resp_json(resp2)["error"])


# ═══════════════ 6) الإيقاف والتأكيد ═══════════════
class TestStopConfirm(Base):
    def _ctx_auth(self, task_status='pending'):
        def q(sql, a, f):
            if "access_hash" in sql:
                return {"session_id": 1, "device_id": 7, "access_expires": FUTURE,
                        "status": "active", "user_id": 1}
            if "FROM users WHERE id" in sql:
                return {"id": 1, "full_name": "المالك", "username": "owner", "role": "admin"}
            if "FROM companion_tasks WHERE id" in sql:
                return {"id": 9, "user_id": 1, "status": task_status, "cls": "C"}
            return {"id": 9}
        return q

    def test_stop_pending_task(self):
        global Q_FAKE
        Q_FAKE = self._ctx_auth()
        resp = asyncio.run(leroi_companion._h_stop(Req(
            headers={"X-Companion-Token": "t"}, body={"task_id": 9})))
        out = resp_json(resp)
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"], "stopped")

    def test_stop_done_task_no_change(self):
        global Q_FAKE
        def q(sql, a, f):
            if "access_hash" in sql:
                return {"session_id": 1, "device_id": 7, "access_expires": FUTURE,
                        "status": "active", "user_id": 1}
            if "FROM users WHERE id" in sql:
                return {"id": 1, "full_name": "المالك", "username": "owner", "role": "admin"}
            if "FROM companion_tasks WHERE id" in sql:
                return {"id": 9, "user_id": 1, "status": "done", "cls": "A"}
            return {"id": 9}
        Q_FAKE = q
        resp = asyncio.run(leroi_companion._h_stop(Req(
            headers={"X-Companion-Token": "t"}, body={"task_id": 9})))
        self.assertEqual(resp_json(resp)["status"], "done")
        self.assertFalse(any("UPDATE companion_tasks" in s for s, _ in X_LOG))

    def test_confirm_closed_in_m2(self):
        global Q_FAKE
        Q_FAKE = self._ctx_auth('awaiting_confirm')
        resp = asyncio.run(leroi_companion._h_confirm(Req(
            headers={"X-Companion-Token": "t"}, body={"task_id": 9})))
        self.assertEqual(resp.status, 409)

    def test_confirm_wrong_owner_403(self):
        global Q_FAKE
        leroi_companion.CFG["exec_enabled"] = True

        def q(sql, a, f):
            if "access_hash" in sql:
                return {"session_id": 1, "device_id": 7, "access_expires": FUTURE,
                        "status": "active", "user_id": 1}
            if "FROM users WHERE id" in sql:
                return {"id": 1, "full_name": "المالك", "username": "owner", "role": "admin"}
            if "FROM companion_tasks WHERE id" in sql:
                return {"id": 9, "user_id": 42, "status": "awaiting_confirm", "cls": "C"}
            return {"id": 9}
        Q_FAKE = q
        resp = asyncio.run(leroi_companion._h_confirm(Req(
            headers={"X-Companion-Token": "t"}, body={"task_id": 9})))
        self.assertEqual(resp.status, 403)

    def test_confirm_running_when_enabled(self):
        global Q_FAKE
        leroi_companion.CFG["exec_enabled"] = True
        Q_FAKE = self._ctx_auth('awaiting_confirm')
        resp = asyncio.run(leroi_companion._h_confirm(Req(
            headers={"X-Companion-Token": "t"}, body={"task_id": 9})))
        self.assertEqual(resp_json(resp)["status"], "running")


# ═══════════════ 7) الخنق والحراس والجلسة والمحادثة ═══════════════
class TestGuards(Base):
    def test_disabled_503(self):
        leroi_companion.CFG["enabled"] = False
        resp = asyncio.run(leroi_companion._h_status(Req()))
        self.assertEqual(resp.status, 503)
        leroi_companion.CFG["enabled"] = True

    def test_device_throttle(self):
        leroi_companion.CFG["msg_per_min"] = 3
        flags = [leroi_companion._throttle_ok(31) for _ in range(5)]
        self.assertEqual(flags[:3], [True, True, True])
        self.assertFalse(flags[3])
        self.assertFalse(flags[4])

    def test_chat_full_cycle_local(self):
        global Q_FAKE
        captured = {}

        async def fake_handle(user, text, conv):
            captured["user"] = user
            captured["text"] = text
            return {"reply": "لا توجد سلع منخفضة حالياً", "conversation_id": 3,
                    "tools": ["agent_low_stock"], "engine": "local",
                    "tokens": {"in": 0, "out": 0}}
        # v249: استعادة الدالة الحقيقية بعد الاختبار — الاستبدال بلا استعادة
        # كان يسرّب رداً وهمياً إلى كل بطارية تعمل بعده في نفس العملية.
        orig_handle = leroi_ai.handle_message
        leroi_ai.handle_message = fake_handle
        self.addCleanup(setattr, leroi_ai, "handle_message", orig_handle)

        def q(sql, a, f):
            if "access_hash" in sql:
                return {"session_id": 1, "device_id": 7, "access_expires": FUTURE,
                        "status": "active", "user_id": 1}
            if "FROM users WHERE id" in sql:
                return {"id": 1, "full_name": "المالك", "username": "owner", "role": "admin"}
            return None
        Q_FAKE = q
        resp = asyncio.run(leroi_companion._h_chat(Req(
            headers={"X-Companion-Token": "t"},
            body={"text": "شنو السلع الناقصة؟", "conversation_id": 3})))
        out = resp_json(resp)
        self.assertTrue(out["ok"])
        self.assertEqual(out["engine"], "local")
        self.assertEqual(captured["user"]["id"], 1)
        self.assertEqual(captured["text"], "شنو السلع الناقصة؟")
        self.assertTrue(any(a[0] == "companion_chat" for a in AUD))

    def test_chat_throttled_429(self):
        global Q_FAKE
        def q(sql, a, f):
            if "access_hash" in sql:
                return {"session_id": 1, "device_id": 8, "access_expires": FUTURE,
                        "status": "active", "user_id": 1}
            if "FROM users WHERE id" in sql:
                return {"id": 1, "full_name": "المالك", "username": "owner", "role": "admin"}
            return None
        Q_FAKE = q
        leroi_companion.CFG["msg_per_min"] = 1
        leroi_companion._throttle_ok(8)  # الاستهلاك الأول
        resp = asyncio.run(leroi_companion._h_chat(Req(
            headers={"X-Companion-Token": "t"}, body={"text": "س"})))
        self.assertEqual(resp.status, 429)

    def test_session_route_device_then_refresh(self):
        global Q_FAKE
        def q(sql, a, f):
            if "token_hash" in sql and "FROM companion_devices" in sql:
                return {"id": 7, "user_id": 1, "status": "active"}
            if "FROM users WHERE id" in sql:
                return {"id": 1, "full_name": "المالك", "username": "owner", "role": "admin"}
            return None
        Q_FAKE = q
        resp = asyncio.run(leroi_companion._h_session(Req(body={"device_token": "RAW"})))
        out = resp_json(resp)
        self.assertTrue(out["ok"])
        self.assertEqual(out["user"]["role"], "admin")
        self.assertNotIn("RAW", resp.text)  # الجهاز الخام لا يُعاد من أي تخزين
        self.assertTrue(any(a[0] == "companion_session_open" for a in AUD))

    def test_session_route_theft_response(self):
        global Q_FAKE
        def q(sql, a, f):
            if "refresh_hash" in sql:
                return {"id": 11, "device_id": 7, "refresh_rotated": True,
                        "refresh_expires": FUTURE, "status": "active", "user_id": 1}
            return None
        Q_FAKE = q
        resp = asyncio.run(leroi_companion._h_session(Req(body={"refresh_token": "OLD"})))
        self.assertEqual(resp.status, 401)
        self.assertIn("احتمال سرقة", resp_json(resp)["error"])
        self.assertTrue(any(a[0] == "companion_refresh_reuse" for a in AUD))

    def test_pair_code_route_denies_customer(self):
        global Q_FAKE
        resp = asyncio.run(leroi_companion._h_pair_code(Req(
            user={"id": 5, "role": "customer", "perms": []})))
        self.assertEqual(resp.status, 403)

    def test_pair_code_route_admin(self):
        global Q_FAKE
        Q_FAKE = lambda s, a, f: {"n": 0} if "COUNT(*)" in s else None
        resp = asyncio.run(leroi_companion._h_pair_code(Req(user=ADMIN)))
        out = resp_json(resp)
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["code"]), 6)
        self.assertTrue(any(a[0] == "companion_pair_code" for a in AUD))


# ═══════════════ 8) المسارات العشرة + النبض ═══════════════
class TestWiring(Base):
    def test_routes_registered(self):
        app = aiohttp.web.Application()
        leroi_companion.register_routes(app)
        paths = {r.resource.canonical for r in app.router.routes()}
        for want in ("/api/companion/pair/code", "/api/companion/devices/register",
                     "/api/companion/devices", "/api/companion/devices/revoke",
                     "/api/companion/session", "/api/companion/chat",
                     "/api/companion/execute", "/api/companion/confirm",
                     "/api/companion/stop", "/api/companion/status"):
            self.assertIn(want, paths)

    def test_keepalive_thread_lifecycle(self):
        leroi_companion.CFG["keepalive"] = True
        leroi_companion.CFG["self_base"] = "http://127.0.0.1:1"
        started = leroi_companion.start_keepalive()
        self.assertTrue(started)
        self.assertTrue(leroi_companion._KEEPALIVE_THREAD.is_alive())
        again = leroi_companion.start_keepalive()  # لا خيطين
        self.assertFalse(again)
        leroi_companion._MONITOR_STOP.set()

    def test_keepalive_disabled_no_thread(self):
        leroi_companion.CFG["keepalive"] = False
        self.assertFalse(leroi_companion.start_keepalive())

    def test_self_base_derivation(self):
        leroi_companion.CFG["self_base"] = ""
        self.assertTrue(leroi_companion._self_base_url().endswith(("10000",)))
        leroi_companion.CFG["self_base"] = "https://x.onrender.com/"
        self.assertEqual(leroi_companion._self_base_url(), "https://x.onrender.com")

    def test_schema_no_drop(self):
        joined = "\n".join(leroi_companion._SCHEMA)
        self.assertNotIn("DROP", joined)
        self.assertNotIn("ALTER", joined)
        for stmt in leroi_companion._SCHEMA:
            self.assertTrue(stmt.startswith("CREATE TABLE IF NOT EXISTS")
                            or stmt.startswith("CREATE INDEX IF NOT EXISTS")
                            or stmt.startswith("CREATE UNIQUE INDEX IF NOT EXISTS"))
        self.assertIn("REFERENCES users(id)", leroi_companion._SCHEMA[0])


# ═══════════════ 9) حقن الواجهة المتسلسل ═══════════════
class TestInject(Base):
    def test_inject_once_and_chain(self):
        html = "<html><body><p>س</p></body></html>"
        p1 = leroi_ai.pwa_inject(html)
        out = leroi_companion.pwa_inject(p1)
        self.assertEqual(out.count(leroi_ai.HTML_MARKER), 1)
        self.assertEqual(out.count(leroi_companion.HTML_MARKER), 1)
        self.assertEqual(out.count("</body>"), 1)
        out2 = leroi_companion.pwa_inject(out)
        self.assertEqual(out2, out, "الحقن غير idempotent")

    def test_inject_bytes(self):
        html = "<html><body>س</body></html>".encode("utf-8")
        out = leroi_companion.pwa_inject(html)
        self.assertIn(leroi_companion.HTML_MARKER.encode("utf-8"), out)

    def test_inject_guard_weird_html(self):
        html = "<html><body>x</body>y</body>z</html>"
        self.assertEqual(leroi_companion.pwa_inject(html), html)
        self.assertIsNone(leroi_companion.pwa_inject(None))

    def test_snippet_has_no_secrets(self):
        low = leroi_companion._PWA_SNIPPET.lower()
        for bad in ("api_key", "bearer", "token=", "password"):
            self.assertNotIn(bad, low, "مقتطف الواجهة يحوي: " + bad)

    def test_snippet_pair_ttl_rendered(self):
        self.assertIn("15 دقيقة", leroi_companion._PWA_SNIPPET)


if __name__ == "__main__":
    unittest.main(verbosity=2)
