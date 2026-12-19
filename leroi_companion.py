#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Le Roi Companion — المرحلة الثانية (M2): طبقة الأجهزة والجلسات على خادم الشركة.
════════════════════════════════════════════════════════════════
نطاق هذه المرحلة (المجاني فقط — صفر تكلفة شهرية):
  • أجهزة مرتبطة بحساب معتمد: رمز اقتران أحادي الاستخدام من لوحة المالك،
    تسجيل جهاز، سرد، إبطال فوري — كل جهاز في قاعدة شركته حصراً.
  • جلسات قصيرة العمر: رمز وصول (15 د) + رمز تجديد (30 يوم) بدوران إلزامي،
    وإعادة استخدام رمز مُدار تُسقط كل جلسات الجهاز (إشارة سرقة).
  • محادثة صوتية/نصية تعيد استخدام محرك المرحلة الأولى كاملاً (القواعد المحلية
    أولاً — بلا مفتاح وبتكلفة صفر — ثم glm-4.5-flash المجاني عند الحاجة).
  • تنفيذ مُقيد: idempotency إلزامية برموز op_key، بوابة فئة A تعمل،
    فئة B/C مغلقة حتى المرحلة الخامسة (COMPANION_EXEC_ENABLED=0 افتراضياً).
  • نبض ذاتي مجاني يمنع نوم خدمة Render المجانية (خارج قاعدة البيانات كلياً).
  • فشل Companion لا يوقف البوت ولا الواجهة أبداً: كل نقطة محمية بtry/except.
المصدر الوحيد للحقيقة في الجلسات: الخادم. الجهاز لا يقرر شيئاً.
════════════════════════════════════════════════════════════════"""
import asyncio
import hashlib
import json
import logging
import os
import secrets
import sys
import threading
import time
from collections import deque

import aiohttp
from aiohttp import web

_LOG = logging.getLogger("leroi_companion")
MARK = "[LEROI-COMPANION-P1]"
COMPANION_VERSION = "c1.0"

# ═══════════════ 1) التكوين من البيئة ═══════════════
CFG = {
    "enabled": True,
    "exec_enabled": False,        # فئة B/C — تُفتح بعد اختبارات المرحلة الخامسة
    "keepalive": True,            # النبض الذاتي المجاني ضد نوم Render
    "keepalive_sec": 600,
    "self_base": "",              # فارغ = اشتقاق تلقائي (WEBHOOK_URL أو منفذ محلي)
    "monitor_enabled": False,     # المراقبة الاستباقية — المرحلة السابعة
    "ui": True,                   # v237: حقن زر اقتران الأجهزة في الواجهة —
                                  # القيمة من البيئة COMPANION_UI_ENABLED افتراضياً «0»
                                  # (لا يوجد تطبيق Companion لدي المالك — الزر يربكه)،
                                  # والمسارات والنبض يبقيان يعملان.
    "access_ttl": 900,            # رمز وصول: 15 دقيقة
    "refresh_ttl": 2592000,       # رمز تجديد: 30 يوماً
    "pair_ttl": 900,              # رمز الاقتران: 15 دقيقة، استعمال واحد
    "max_devices": 5,             # أقصى أجهزة نشطة لكل حساب
    "msg_per_min": 20,            # خنق لكل جهاز فوق الخنق العام للمستخدم
}


def _read_env():
    def _s(name, default):
        v = os.getenv(name, "").strip()
        return v if v else default

    def _i(name, default):
        try:
            return int(float(os.getenv(name, "").strip() or default))
        except (TypeError, ValueError):
            return default

    CFG["enabled"] = _s("COMPANION_ENABLED", "1") not in ("0", "false", "no")
    CFG["exec_enabled"] = _s("COMPANION_EXEC_ENABLED", "0") in ("1", "true", "yes")
    # v237: واجهة اقتران الأجهزة مطفأة افتراضياً — لا يوجد تطبيق Companion لدى
    # المالك، وزر «أنشئ رمزاً ثم أضفه» يربكه. الإبقاء على المسارات والنبض.
    CFG["ui"] = _s("COMPANION_UI_ENABLED", "0") in ("1", "true", "yes")
    CFG["keepalive"] = _s("COMPANION_KEEPALIVE", "1") not in ("0", "false", "no")
    CFG["keepalive_sec"] = max(60, _i("COMPANION_KEEPALIVE_SEC", 600))
    CFG["self_base"] = _s("COMPANION_SELF_BASE", "")
    CFG["monitor_enabled"] = _s("COMPANION_MONITOR_ENABLED", "0") in ("1", "true", "yes")
    CFG["access_ttl"] = max(60, _i("COMPANION_ACCESS_TTL", 900))
    CFG["refresh_ttl"] = max(3600, _i("COMPANION_REFRESH_TTL", 2592000))
    CFG["pair_ttl"] = max(120, _i("COMPANION_PAIR_TTL", 900))
    CFG["max_devices"] = max(1, _i("COMPANION_MAX_DEVICES_PER_USER", 5))
    CFG["msg_per_min"] = max(3, _i("COMPANION_MSG_PER_MIN", 20))


# ═══════════════ 2) وصول محايد إلى وحدة التطبيق (نمط المرحلة الأولى) ═══════════════
def _bot():
    m = sys.modules.get("__main__")
    if m is not None and hasattr(m, "get_connection"):
        return m
    return sys.modules.get("bot")


class CompanionError(Exception):
    """خطأ Companion برسالة عربية جاهزة للمستخدم."""


# قناع الأسرار وتنظيف النص: إعادة استخدام من المرحلة الأولى، وبديل محلي عند الغياب
try:
    import leroi_ai as _leroi_ai
    mask_secrets = _leroi_ai.mask_secrets
    clean_text = _leroi_ai.clean_text
    _HAS_AGENT = True
except Exception:  # الوحدة تعمل حتى لو غابت الطبقة الأولى
    _HAS_AGENT = False
    import re as _re

    _SECRET_RES_P1 = (
        (_re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"), "[توكن-مقطوع]"),
        (_re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "[مفتاح-مقطوع]"),
        (_re.compile(r"postgres(ql)?://[^\s'\"<>]+"), "postgresql://[اتصال-مقطوع]"),
    )
    _CTRL_RX_C = _re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

    def mask_secrets(text):
        if not text:
            return text
        out = str(text)
        for rx, rep in _SECRET_RES_P1:
            out = rx.sub(rep, out)
        return out

    def clean_text(text, cap=2000):
        t = _CTRL_RX_C.sub(" ", str(text or "")).strip()
        return t[:cap]


# ═══════════════ 3) طبقة قاعدة البيانات الرقيقة (نمط التطبيق نفسه) ═══════════════
def _q(sql, args=(), fetch=None):
    bot = _bot()
    pg = getattr(bot, "psycopg2", None)
    conn = bot.get_connection()
    try:
        factory = pg.extras.RealDictCursor if pg else None
        with conn.cursor(cursor_factory=factory) as cur:
            cur.execute(sql, args)
            if fetch == "one":
                row = cur.fetchone()
                return dict(row) if row else None
            if fetch == "all":
                return [dict(r) for r in cur.fetchall()]
            return cur.rowcount
    finally:
        bot.release_connection(conn)


def _x(sql, args=()):
    bot = _bot()
    pg = getattr(bot, "psycopg2", None)
    conn = bot.get_connection()
    try:
        with conn.cursor(cursor_factory=(pg.extras.RealDictCursor if pg else None)) as cur:
            cur.execute(sql, args)
        conn.commit()
        return True
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        bot.release_connection(conn)


_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS companion_devices (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_name VARCHAR(120) DEFAULT '',
    device_model VARCHAR(120) DEFAULT '',
    fingerprint VARCHAR(128) DEFAULT '',
    status VARCHAR(12) NOT NULL DEFAULT 'pending'
      CHECK (status IN ('pending','active','revoked')),
    pairing_hash VARCHAR(64),
    pairing_expires TIMESTAMPTZ,
    token_hash VARCHAR(64) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen TIMESTAMPTZ)""",
    """CREATE TABLE IF NOT EXISTS companion_sessions (
    id BIGSERIAL PRIMARY KEY,
    device_id BIGINT NOT NULL REFERENCES companion_devices(id) ON DELETE CASCADE,
    access_hash VARCHAR(64) UNIQUE,
    refresh_hash VARCHAR(64) UNIQUE,
    refresh_rotated BOOLEAN NOT NULL DEFAULT FALSE,
    access_expires TIMESTAMPTZ NOT NULL,
    refresh_expires TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS companion_tasks (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    device_id BIGINT,
    op_key VARCHAR(80),
    cls VARCHAR(2) NOT NULL DEFAULT 'A' CHECK (cls IN ('A','B','C')),
    kind VARCHAR(20) NOT NULL DEFAULT 'execute',
    title VARCHAR(200) DEFAULT '',
    payload TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
      CHECK (status IN ('pending','running','awaiting_confirm','done','failed','stopped','rejected')),
    result TEXT,
    verify TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_companion_devices_user ON companion_devices (user_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_companion_sessions_device ON companion_sessions (device_id)",
    "CREATE INDEX IF NOT EXISTS idx_companion_sessions_access ON companion_sessions (access_hash)",
    "CREATE INDEX IF NOT EXISTS idx_companion_sessions_refresh ON companion_sessions (refresh_hash)",
    "CREATE INDEX IF NOT EXISTS idx_companion_tasks_user ON companion_tasks (user_id, created_at DESC)",
    # منع تكرار العملية: مفتاح op_key فريد لكل عملية غير موقوفة (نمط op_key في v229)
    """CREATE UNIQUE INDEX IF NOT EXISTS uq_companion_tasks_opkey
       ON companion_tasks (op_key)
       WHERE op_key IS NOT NULL AND status <> 'stopped'""",
]


def _seed_schema():
    bot = _bot()
    conn = bot.get_connection()
    try:
        with conn.cursor() as cur:
            for i, stmt in enumerate(_SCHEMA, 1):
                try:
                    cur.execute("SAVEPOINT leroi_c%d" % i)
                    cur.execute(stmt)
                except Exception as e:  # لا raise أبداً — فلسفة الزرع الحالية
                    cur.execute("ROLLBACK TO SAVEPOINT leroi_c%d" % i)
                    _LOG.warning("%s schema stmt %d failed: %r", MARK, i, e)
        conn.commit()
    finally:
        bot.release_connection(conn)


# ═══════════════ 4) أسرار ورموز — التجزئة جانب الخادم حصراً ═══════════════
def _hash_token(raw):
    """sha256 سداسي 64 حرفاً — نفس نمط pwa_sessions/pwa_remember في التطبيق."""
    return hashlib.sha256(str(raw).encode("utf-8")).hexdigest()


def _new_token():
    return secrets.token_urlsafe(32)


def _new_pairing_code():
    """رمز اقتران مقروء: 6 محارف من أبجدية بلا ملتبسات."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


# ═══════════════ 5) الخنق لكل جهاز + بوابة التمكين ═══════════════
_THROTTLE = {}


def _throttle_ok(device_id):
    dq = _THROTTLE.setdefault(device_id, deque())
    now = time.time()
    while dq and now - dq[0] > 60.0:
        dq.popleft()
    if len(dq) >= max(1, int(CFG["msg_per_min"])):
        return False
    dq.append(now)
    return True


def _guard_enabled():
    if not CFG["enabled"]:
        return _json({"error": "Le Roi Companion معطّل حالياً من الإعدادات"}, 503)
    return None


# ═══════════════ 6) الاقتران وإدارة الأجهزة ═══════════════
def _pairing_allowed(user):
    """من يحق له اقتران جهاز بحسابه: المالك/المديرون، أو من يملك agent_use."""
    if not user:
        return False
    if str(user.get("role") or "") == "admin":
        return True
    try:
        if _HAS_AGENT and _leroi_ai._agent_allowed(user):
            return True
    except Exception:
        pass
    try:
        perms = _bot()._pwa_perm_map(user) or set()
        if isinstance(perms, dict):
            perms = {k for k, v in perms.items() if v}
        return bool({"agent_use", "agent_admin"} & set(perms))
    except Exception:
        return False


def _is_owner_level(user):
    if not user:
        return False
    if str(user.get("role") or "") == "admin":
        return True
    try:
        if _HAS_AGENT and _leroi_ai._is_owner_level(user):
            return True
    except Exception:
        pass
    try:
        perms = _bot()._pwa_perm_map(user) or set()
        if isinstance(perms, dict):
            perms = {k for k, v in perms.items() if v}
        return "agent_admin" in set(perms)
    except Exception:
        return False


def _create_pairing(user):
    uid = user.get("id") or 0
    n = _q("SELECT COUNT(*) AS n FROM companion_devices WHERE user_id = %s "
           "AND status = 'active'", (uid,), fetch="one") or {}
    if int(n.get("n") or 0) >= int(CFG["max_devices"]):
        raise CompanionError("بلغت الحد الأقصى للأجهزة المرتبطة بحسابك (%s). "
                             "أبطِل جهازاً أولاً." % CFG["max_devices"])
    code = _new_pairing_code()
    _x("INSERT INTO companion_devices (user_id, device_name, status, pairing_hash, "
       "pairing_expires) VALUES (%s, %s, 'pending', %s, NOW() + make_interval(secs => %s))",
       (uid, clean_text("جهاز جديد", 120), _hash_token(code), int(CFG["pair_ttl"])))
    return code


def _register_device(code, device_name, device_model, fingerprint):
    code = clean_text(code, 12).upper()
    row = _q("SELECT id, user_id, pairing_expires FROM companion_devices "
             "WHERE pairing_hash = %s AND status = 'pending'",
             (_hash_token(code),), fetch="one")
    if not row:
        raise CompanionError("رمز الاقتران غير صحيح أو مستهلك — أنشئ رمزاً جديداً.")
    if not row.get("pairing_expires"):
        raise CompanionError("رمز الاقتران منتهي — أنشئ رمزاً جديداً.")
    # التوكن الخام يُنشأ هنا ويُعاد مرة واحدة — لا يُخزن أبداً إلا مجزّأً (sha256)
    raw = _new_token()
    _x("UPDATE companion_devices SET device_name = %s, device_model = %s, "
       "fingerprint = %s, status = 'active', pairing_hash = NULL, "
       "pairing_expires = NULL, token_hash = %s, last_seen = NOW() WHERE id = %s",
       (clean_text(device_name, 120), clean_text(device_model, 120),
        clean_text(fingerprint, 128), _hash_token(raw), row["id"]))
    return row["id"], raw


def _revoke_device(device_id, user):
    row = _q("SELECT id, user_id, device_name, status FROM companion_devices WHERE id = %s",
             (int(device_id),), fetch="one")
    if not row:
        raise CompanionError("الجهاز غير موجود")
    if row["user_id"] != (user.get("id") or 0) and not _is_owner_level(user):
        raise CompanionError("لا تملك صلاحية إبطال هذا الجهاز")
    _x("UPDATE companion_devices SET status = 'revoked' WHERE id = %s", (row["id"],))
    _x("DELETE FROM companion_sessions WHERE device_id = %s", (row["id"],))
    return row


def _device_list(user):
    if _is_owner_level(user):
        return _q("SELECT d.id, d.user_id, u.username, d.device_name, d.device_model, "
                  "d.status, d.created_at, d.last_seen FROM companion_devices d "
                  "LEFT JOIN users u ON u.id = d.user_id "
                  "ORDER BY d.created_at DESC LIMIT 100", fetch="all") or []
    return _q("SELECT id, device_name, device_model, status, created_at, last_seen "
              "FROM companion_devices WHERE user_id = %s ORDER BY created_at DESC LIMIT 50",
              (user.get("id") or 0,), fetch="all") or []


# ═══════════════ 7) الجلسات — وصول قصير + تجديد بدوران ═══════════════
def _open_session(device_id):
    access, refresh = _new_token(), _new_token()
    _x("INSERT INTO companion_sessions (device_id, access_hash, refresh_hash, "
       "access_expires, refresh_expires) VALUES (%s, %s, %s, "
       "NOW() + make_interval(secs => %s), NOW() + make_interval(secs => %s))",
       (device_id, _hash_token(access), _hash_token(refresh),
        int(CFG["access_ttl"]), int(CFG["refresh_ttl"])))
    # نظافة دورية: جلسات منتهية كلياً لهذا الجهاز
    _x("DELETE FROM companion_sessions WHERE device_id = %s AND refresh_expires < NOW()",
       (device_id,))
    return access, refresh


def _session_open_by_device_token(raw):
    row = _q("SELECT id, user_id, status FROM companion_devices WHERE token_hash = %s",
             (_hash_token(clean_text(raw, 80)),), fetch="one")
    if not row or row["status"] != "active":
        raise CompanionError("رمز الجهاز غير صحيح أو الجهاز مُبطَل")
    access, refresh = _open_session(row["id"])
    _x("UPDATE companion_devices SET last_seen = NOW() WHERE id = %s", (row["id"],))
    return row, access, refresh


def _session_refresh(raw):
    h = _hash_token(clean_text(raw, 80))
    row = _q("SELECT s.id, s.device_id, s.refresh_rotated, s.refresh_expires, "
             "d.status, d.user_id FROM companion_sessions s "
             "JOIN companion_devices d ON d.id = s.device_id "
             "WHERE s.refresh_hash = %s", (h,), fetch="one")
    if not row or row["status"] != "active":
        raise CompanionError("رمز التجديد غير صحيح أو الجهاز مُبطَل — سجّل الدخول مجدداً")
    if row["refresh_rotated"] or not row["refresh_expires"] or \
            _expired(row["refresh_expires"]):
        # إعادة استخدام رمز مُدار = إشارة سرقة: سقوط كل جلسات الجهاز فوراً
        _x("DELETE FROM companion_sessions WHERE device_id = %s", (row["device_id"],))
        return None, row["device_id"], row["user_id"]
    _x("UPDATE companion_sessions SET refresh_rotated = TRUE WHERE id = %s", (row["id"],))
    access, refresh = _open_session(row["device_id"])
    _x("UPDATE companion_devices SET last_seen = NOW() WHERE id = %s", (row["device_id"],))
    return (row["device_id"], access, refresh)


def _expired(ts):
    """مقارنة انتهاء صلاحية تعمل مع Postgres dict واختبارات السلسلة الزمنية."""
    if ts is None:
        return True
    if hasattr(ts, "timestamp"):
        return ts.timestamp() < time.time()
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp() < time.time()
    except Exception:
        return True


async def _auth_device(request):
    """مصادقة الجهاز برمز الوصول — تُعيد (سياق، None) أو (None، استجابة خطأ)."""
    raw = request.headers.get("X-Companion-Token") or ""
    if not raw:
        authz = request.headers.get("Authorization") or ""
        if authz.lower().startswith("bearer "):
            raw = authz[7:].strip()
    if not raw:
        return None, _json({"error": "رمز الجلسة مفقود — افتح جلسة أولاً"}, 401)
    row = _q("SELECT s.id AS session_id, s.device_id, s.access_expires, "
             "d.status, d.user_id FROM companion_sessions s "
             "JOIN companion_devices d ON d.id = s.device_id "
             "WHERE s.access_hash = %s", (_hash_token(clean_text(raw, 80)),), fetch="one")
    if not row or row["status"] != "active":
        return None, _json({"error": "رمز غير صالح — افتح جلسة جديدة"}, 401)
    if _expired(row.get("access_expires")):
        return None, _json({"error": "انتهت صلاحية جلسة الوصول — جدّد برمز التجديد"}, 401)
    user = _q("SELECT id, full_name, username, role FROM users WHERE id = %s",
              (row["user_id"],), fetch="one")
    if not user:
        return None, _json({"error": "الحساب المرتبط غير موجود"}, 401)
    _x("UPDATE companion_devices SET last_seen = NOW() WHERE id = %s", (row["device_id"],))
    return {"device": row, "user": user}, None


# ═══════════════ 8) التنفيذ المُقيد — idempotency وبوابات الفئات ═══════════════
def _task_find_by_opkey(op_key):
    return _q("SELECT id, status, result, cls, title FROM companion_tasks "
              "WHERE op_key = %s AND status <> 'stopped' ORDER BY id DESC LIMIT 1",
              (clean_text(op_key, 80),), fetch="one")


def _task_insert(ctx, cls, kind, title, payload, op_key, status="pending"):
    _x("INSERT INTO companion_tasks (user_id, device_id, op_key, cls, kind, title, "
       "payload, status) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
       (ctx["user"]["id"], ctx["device"]["device_id"], op_key, cls, kind,
        clean_text(title, 200), mask_secrets(json.dumps(payload or {}, ensure_ascii=False))[:4000],
        status))
    row = _q("SELECT id FROM companion_tasks WHERE user_id = %s AND op_key = %s "
             "ORDER BY id DESC LIMIT 1", (ctx["user"]["id"], op_key), fetch="one") if op_key \
        else _q("SELECT id FROM companion_tasks WHERE user_id = %s ORDER BY id DESC LIMIT 1",
                (ctx["user"]["id"],), fetch="one")
    return (row or {}).get("id")


def _task_finish(task_id, status, result, verify=""):
    _x("UPDATE companion_tasks SET status = %s, result = %s, verify = %s, "
       "updated_at = NOW() WHERE id = %s",
       (status, mask_secrets(str(result))[:4000], mask_secrets(str(verify))[:2000], task_id))


def _classify_tool(name):
    """فئة الأداة من سجل الوكيل: A قراءة، B كتابة (v236). المجهول = None."""
    if _HAS_AGENT and name in _leroi_ai._TOOLS:
        try:
            return str(_leroi_ai._TOOLS[name].get("cls") or "A")
        except Exception:
            return "A"
    return None


async def _execute_action(ctx, tool, args, op_key):
    """تنفيذ آمن: A فوراً عبر أدوات المرحلة الأولى، B/C مغلقة حتى المرحلة الخامسة."""
    tool = clean_text(tool, 60)
    if not tool:
        raise CompanionError("حدد العملية المطلوبة")
    cls = _classify_tool(tool)
    if cls is None:
        raise CompanionError("عملية غير مسجلة: «%s» — قائمة العمليات عبر /api/companion/status" % tool)
    if cls == "B" and not CFG["exec_enabled"]:
        raise CompanionError("عمليات الكتابة من نقطة /execute مغلقة (COMPANION_EXEC_ENABLED=0) — "
                             "استخدم /chat وستُطبق بوابة التأكيد والصلاحيات نفسها")
    dup = _task_find_by_opkey(op_key) if op_key else None
    if dup:
        # منع التكرار الإلزامي (بند 8 من اختبارات المواصفة)
        return {"ok": True, "duplicate": True, "task_id": dup["id"],
                "status": dup["status"], "result": dup.get("result"),
                "message": "سُجلت مسبقاً — لم تُنفَّذ مرة ثانية"}
    task_id = _task_insert(ctx, cls, "execute", tool, {"tool": tool, "args": args},
                           op_key, status="running")
    if not _HAS_AGENT:
        _task_finish(task_id, "failed", "طبقة الأدوات (المرحلة الأولى) غير متاحة")
        raise CompanionError("طبقة الأدوات غير متاحة على هذا الخادم")
    try:
        res = await _leroi_ai.run_tool(tool, args or {}, ctx["user"])
    except _leroi_ai.AgentError as e:
        _task_finish(task_id, "rejected", str(e))
        raise CompanionError(str(e))
    except Exception as e:
        _LOG.warning("%s execute %s failed: %r", MARK, tool, e)
        _task_finish(task_id, "failed", "تعذر تنفيذ العملية على قاعدة البيانات")
        raise CompanionError("تعذر تنفيذ العملية على قاعدة البيانات")
    verify = "سليم" if res.get("ok") else "فشل الأداة — راجع النتيجة"
    _task_finish(task_id, "done" if res.get("ok") else "failed",
                 json.dumps(res, ensure_ascii=False, default=str), verify)
    return {"ok": bool(res.get("ok")), "duplicate": False, "task_id": task_id,
            "cls": cls, "tool": tool, "result": res, "verify": verify}


def _b_class_reject():
    return _json({"ok": False, "error":
                  "عمليات الكتابة (فئة B/C) مغلقة في هذه المرحلة — تُفعّل بعد اختبارات "
                  "المرحلة الخامسة عبر COMPANION_EXEC_ENABLED=1"}, 403)


# ═══════════════ 9) المراقبة الاستباقية (هيكل للمرحلة السابعة — مطفأ افتراضياً) ═══════════════
_MONITOR_STOP = threading.Event()


def _monitor_once():
    """فحص واحد: نواقص + طلبات معلقة — التنبيه عبر جدول notifications الحالي."""
    low = _q("SELECT COUNT(*) AS n FROM products WHERE quantity <= minimum_stock",
             fetch="one") or {}
    pend = _q("SELECT (SELECT COUNT(*) FROM extraction_requests WHERE status='pending') AS ex, "
              "(SELECT COUNT(*) FROM incoming_orders WHERE status='pending') AS sup",
              fetch="one") or {}
    return {"low_stock": int(low.get("n") or 0),
            "pending_extractions": int(pend.get("ex") or 0),
            "pending_supplies": int(pend.get("sup") or 0)}


# ═══════════════ 10) النبض الذاتي المجاني — ضد نوم خدمة Render ═══════════════
"""
لماذا؟ الخطة المجانية على Render توقف الخدمة بعد 15 دقيقة بلا حركة دخول،
والاستيقاظ يستغرق نحو دقيقة — أمر صوتي أول بعد الخمول فشل تجربة. البوت
يدرج إلى تلغرام (حركة خارجة لا تحسب)، فنبضة ذاتية كل 10 دقائق إلى /health
تحافظ على الخدمة مستيقظة بمقابل صفر. تُشتغل في خيط منفصل بجلسة خاصة،
لا تمس قاعدة البيانات إطلاقاً، وأي فشل يُسجل تحذيراً فقط. مفتاح الإيقاف:
COMPANION_KEEPALIVE=0 (متغير البيئة) — ويُوثق للمالك أن أول إقلاع بعد
إعادة نشر بلا أي حركة خارجية يحتاج طلباً خارجياً واحداً للاستيقاظ.
"""
_KEEPALIVE_THREAD = None


def _self_base_url():
    if CFG["self_base"]:
        return CFG["self_base"].rstrip("/")
    webhook = os.getenv("WEBHOOK_URL", "").strip()
    if webhook:
        return webhook.rstrip("/")
    port = os.getenv("PORT", "").strip() or "10000"
    return "http://127.0.0.1:" + port


def _keepalive_worker(base_url, interval):
    async def _run():
        ok = fail = 0
        async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=20)) as s:
            while not _MONITOR_STOP.is_set():
                try:
                    async with s.get(base_url + "/health") as r:
                        body = (await r.text())[:120]
                        ok += 1
                        if ok % 6 == 1:
                            _LOG.info("%s keepalive ok x%d: %s", MARK, ok, body[:60])
                except Exception as e:
                    fail += 1
                    if fail % 3 == 1:
                        _LOG.warning("%s keepalive fail x%d: %r", MARK, fail, e)
                await asyncio.sleep(max(60, int(interval)))
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_run())
    except Exception as e:
        _LOG.warning("%s keepalive thread ended: %r", MARK, e)
    finally:
        loop.close()


def start_keepalive():
    global _KEEPALIVE_THREAD
    if not CFG["keepalive"] or (_KEEPALIVE_THREAD and _KEEPALIVE_THREAD.is_alive()):
        return False
    base = _self_base_url()
    _KEEPALIVE_THREAD = threading.Thread(
        target=_keepalive_worker, args=(base, CFG["keepalive_sec"]),
        name="leroi-companion-keepalive", daemon=True)
    _KEEPALIVE_THREAD.start()
    _LOG.info("%s keepalive started → %s every %ss", MARK, base, CFG["keepalive_sec"])
    return True


# ═══════════════ 11) مسارات HTTP ═══════════════
def _json(data, status=200):
    return web.json_response(data, status=status,
                             dumps=lambda d: json.dumps(d, ensure_ascii=False, default=str))


async def _body_json(request):
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return None


async def _h_pair_code(request):
    e = _guard_enabled()
    if e:
        return e
    bot = _bot()
    user, err = bot._pwa_guard(await bot._pwa_auth_user(request), None)
    if err:
        return err
    if not _pairing_allowed(user):
        return _json({"error": "غير مصرح لك باقتران جهاز"}, 403)
    try:
        code = _create_pairing(user)
    except CompanionError as ex:
        return _json({"ok": False, "error": str(ex)}, 409)
    except Exception as ex:
        _LOG.warning("%s pairing failed: %r", MARK, ex)
        return _json({"error": "تعذر إنشاء رمز الاقتران"}, 500)
    await _audit(request, user, "companion_pair_code", "")
    return _json({"ok": True, "code": code,
                  "ttl_sec": int(CFG["pair_ttl"]),
                  "hint": "استخدمه مرة واحدة خلال المدة من تطبيق Companion"})


async def _h_register(request):
    e = _guard_enabled()
    if e:
        return e
    body = await _body_json(request)
    if body is None:
        return _json({"error": "جسم الطلب ليس JSON صالحاً"}, 400)
    code = body.get("code") or ""
    if not code:
        return _json({"error": "رمز الاقتران مفقود"}, 400)
    try:
        device_id, raw = _register_device(code, body.get("device_name") or "",
                                          body.get("device_model") or "",
                                          body.get("fingerprint") or "")
    except CompanionError as ex:
        return _json({"ok": False, "error": str(ex)}, 403)
    except Exception as ex:
        _LOG.warning("%s register failed: %r", MARK, ex)
        return _json({"error": "تعذر تسجيل الجهاز"}, 500)
    row = _q("SELECT user_id FROM companion_devices WHERE id = %s", (device_id,), fetch="one") or {}
    await _audit(request, {"id": row.get("user_id"), "role": ""}, "companion_device_register",
                 "device_id=%s" % device_id)
    return _json({"ok": True, "device_id": device_id, "device_token": raw,
                  "note": "احفظ الرمز الآن — يُعرض مرة واحدة فقط ولا يمكن استعادته"})


async def _h_devices(request):
    e = _guard_enabled()
    if e:
        return e
    bot = _bot()
    user, err = bot._pwa_guard(await bot._pwa_auth_user(request), None)
    if err:
        return err
    try:
        return _json({"ok": True, "devices": _device_list(user)})
    except Exception as ex:
        _LOG.warning("%s device list failed: %r", MARK, ex)
        return _json({"error": "تعذر جلب قائمة الأجهزة"}, 500)


async def _h_revoke(request):
    e = _guard_enabled()
    if e:
        return e
    bot = _bot()
    user, err = bot._pwa_guard(await bot._pwa_auth_user(request), None)
    if err:
        return err
    body = await _body_json(request)
    if body is None:
        return _json({"error": "جسم الطلب ليس JSON صالحاً"}, 400)
    try:
        row = _revoke_device(body.get("device_id"), user)
    except CompanionError as ex:
        return _json({"ok": False, "error": str(ex)}, 403)
    except Exception as ex:
        _LOG.warning("%s revoke failed: %r", MARK, ex)
        return _json({"error": "تعذر إبطال الجهاز"}, 500)
    await _audit(request, user, "companion_device_revoke",
                 "device_id=%s name=%s" % (row["id"], row.get("device_name")))
    return _json({"ok": True, "revoked": row["id"]})


async def _h_session(request):
    e = _guard_enabled()
    if e:
        return e
    body = await _body_json(request)
    if body is None:
        return _json({"error": "جسم الطلب ليس JSON صالحاً"}, 400)
    try:
        if body.get("refresh_token"):
            out = _session_refresh(body["refresh_token"])
            device_id, access, refresh = out
            if device_id is None:
                await _audit(request, {"id": out[2], "role": ""}, "companion_refresh_reuse",
                             "device_id=%s — سُقطت كل جلسات الجهاز" % out[1])
                return _json({"ok": False, "error":
                              "رمز تجديد مستهلك — احتمال سرقة: أُبطلت كل جلسات الجهاز، "
                              "أعد الاقتران من لوحة المالك"}, 401)
            await _audit(request, {"id": 0, "role": ""}, "companion_session_refresh",
                         "device_id=%s" % device_id)
            return _json({"ok": True, "access_token": access,
                          "expires_in": int(CFG["access_ttl"]), "refresh_token": refresh,
                          "rotated": True})
        raw = body.get("device_token") or ""
        if not raw:
            return _json({"error": "أرسل device_token أو refresh_token"}, 400)
        dev, access, refresh = _session_open_by_device_token(raw)
        user = _q("SELECT id, full_name, username, role FROM users WHERE id = %s",
                  (dev["user_id"],), fetch="one") or {}
        await _audit(request, user, "companion_session_open", "device_id=%s" % dev["id"])
        return _json({"ok": True, "access_token": access,
                      "expires_in": int(CFG["access_ttl"]), "refresh_token": refresh,
                      "user": {"id": user.get("id"), "name": user.get("full_name"),
                               "role": user.get("role")}})
    except CompanionError as ex:
        return _json({"ok": False, "error": str(ex)}, 401)
    except Exception as ex:
        _LOG.warning("%s session failed: %r", MARK, ex)
        return _json({"error": "تعذر فتح الجلسة"}, 500)


async def _h_chat(request):
    e = _guard_enabled()
    if e:
        return e
    ctx, err = await _auth_device(request)
    if err:
        return err
    if not _HAS_AGENT:
        return _json({"error": "محرك الوكيل (المرحلة الأولى) غير متاح على هذا الخادم"}, 503)
    if not _leroi_ai.CFG.get("enabled", True):
        return _json({"error": "وكيل Le Roi AI معطّل من الإعدادات"}, 503)
    if not _throttle_ok(ctx["device"]["device_id"]):
        return _json({"ok": False, "error": "طلبات كثيرة من هذا الجهاز — انتظر دقيقة"}, 429)
    body = await _body_json(request)
    if body is None:
        return _json({"error": "جسم الطلب ليس JSON صالحاً"}, 400)
    text = clean_text(body.get("text") or "", 2000)
    if not text:
        return _json({"error": "النص فارغ"}, 400)
    try:
        out = await _leroi_ai.handle_message(ctx["user"], text, body.get("conversation_id"))
        await _audit(request, ctx["user"], "companion_chat",
                     "engine=%s tools=%s" % (out.get("engine"), ",".join(out.get("tools") or [])[:120]))
        return _json({"ok": True, **out})
    except _leroi_ai.AgentError as ex:
        msg = str(ex)
        code = 429 if ("دقيقة" in msg or "حصة" in msg or "ميزانية" in msg) else 400
        return _json({"ok": False, "error": msg}, code)
    except Exception as ex:
        _LOG.warning("%s chat failed: %r", MARK, ex)
        return _json({"ok": False, "error": "خلل غير متوقع في Companion — التطبيق الأساسي سليم"}, 500)


async def _h_execute(request):
    e = _guard_enabled()
    if e:
        return e
    ctx, err = await _auth_device(request)
    if err:
        return err
    body = await _body_json(request)
    if body is None:
        return _json({"error": "جسم الطلب ليس JSON صالحاً"}, 400)
    tool = body.get("tool") or ""
    args = body.get("args") or {}
    op_key = body.get("op_key") or ""
    if not op_key:
        return _json({"ok": False, "error":
                      "op_key إلزامي لكل عملية — أعد الإرسال بمفتاح فريد مستقر "
                      "عند إعادة المحاولة"}, 400)
    if _classify_tool(tool) != "A" and not CFG["exec_enabled"]:
        # فئة غير معروفة أو B/C — كلها مغلقة قبل المرحلة الخامسة
        if _classify_tool(tool) is None:
            return _json({"ok": False, "error":
                          "عملية غير مسجلة: «%s»" % clean_text(tool, 40)}, 400)
        return _b_class_reject()
    try:
        out = await _execute_action(ctx, tool, args, op_key)
        await _audit(request, ctx["user"], "companion_execute",
                     "%s op_key=%s dup=%s" % (tool, clean_text(op_key, 40), out.get("duplicate")))
        return _json(out)
    except CompanionError as ex:
        return _json({"ok": False, "error": str(ex)}, 400)
    except Exception as ex:
        _LOG.warning("%s execute route failed: %r", MARK, ex)
        return _json({"error": "خلل غير متوقع في التنفيذ"}, 500)


async def _h_confirm(request):
    e = _guard_enabled()
    if e:
        return e
    ctx, err = await _auth_device(request)
    if err:
        return err
    if not CFG["exec_enabled"]:
        return _json({"ok": False, "error":
                      "لا توجد مهام تتطلب تأكيداً — فئة C مغلقة حتى المرحلة الخامسة"}, 409)
    body = await _body_json(request)
    if body is None:
        return _json({"error": "جسم الطلب ليس JSON صالحاً"}, 400)
    task_id = int(body.get("task_id") or 0)
    row = _q("SELECT id, user_id, status, cls FROM companion_tasks WHERE id = %s",
             (task_id,), fetch="one")
    if not row or row["user_id"] != ctx["user"]["id"]:
        return _json({"ok": False, "error": "المهمة غير موجودة أو ليست لك"}, 403)
    if row["status"] != "awaiting_confirm":
        return _json({"ok": False, "error": "المهمة ليست في حالة انتظار تأكيد"}, 409)
    _task_finish(row["id"], "running", "تم التأكيد من الجهاز — بدء التنفيذ")
    await _audit(request, ctx["user"], "companion_confirm", "task_id=%s" % row["id"])
    return _json({"ok": True, "task_id": row["id"], "status": "running"})


async def _h_stop(request):
    e = _guard_enabled()
    if e:
        return e
    ctx, err = await _auth_device(request)
    if err:
        return err
    body = await _body_json(request)
    if body is None:
        return _json({"error": "جسم الطلب ليس JSON صالحاً"}, 400)
    task_id = int(body.get("task_id") or 0)
    row = _q("SELECT id, user_id, status FROM companion_tasks WHERE id = %s",
             (task_id,), fetch="one")
    if not row or row["user_id"] != ctx["user"]["id"]:
        return _json({"ok": False, "error": "المهمة غير موجودة أو ليست لك"}, 403)
    if row["status"] in ("done", "failed", "stopped", "rejected"):
        return _json({"ok": True, "task_id": row["id"], "status": row["status"],
                      "note": "المهمة انتهت بالفعل — لا تغيير"})
    _task_finish(row["id"], "stopped", "أوقفها المستخدم من الجهاز")
    await _audit(request, ctx["user"], "companion_stop", "task_id=%s" % row["id"])
    return _json({"ok": True, "task_id": row["id"], "status": "stopped"})


async def _h_status(request):
    e = _guard_enabled()
    if e:
        return e
    ctx, err = await _auth_device(request)
    if err:
        return err
    user = ctx["user"]
    dev = ctx["device"]
    agent = {}
    if _HAS_AGENT:
        agent = {"model": _leroi_ai.CFG.get("model"),
                 "engine": "llm" if _leroi_ai.CFG.get("key") else "local-rules",
                 "key_present": bool(_leroi_ai.CFG.get("key")),
                 "tools": sorted(_leroi_ai._TOOLS.keys())}
    return _json({"ok": True, "version": COMPANION_VERSION,
                  "device": {"id": dev["device_id"], "status": dev["status"]},
                  "user": {"id": user.get("id"), "name": user.get("full_name"),
                           "role": user.get("role")},
                  "exec_enabled": bool(CFG["exec_enabled"]),
                  "keepalive": bool(CFG["keepalive"]),
                  "monitor_enabled": bool(CFG["monitor_enabled"]),
                  "limits": {"access_ttl": int(CFG["access_ttl"]),
                             "msg_per_min": int(CFG["msg_per_min"]),
                             "max_devices": int(CFG["max_devices"])},
                  "agent": agent})


async def _audit(request, user, action, details):
    """تدقيق دائم لكل عملية Companion — فشل التدقيق لا يفشل العملية."""
    try:
        ip = request.remote or ""
        await _bot()._pwa_run(_bot()._audit_log, action, user, details, ip)
    except Exception as e:
        _LOG.warning("%s audit write failed (%s): %r", MARK, action, e)


def register_routes(app):
    """تسجيل مسارات Companion على تطبيق aiohttp الحالي + تشغيل النبض."""
    _ensure_seeded()
    app.router.add_post("/api/companion/pair/code", _h_pair_code)
    app.router.add_post("/api/companion/devices/register", _h_register)
    app.router.add_get("/api/companion/devices", _h_devices)
    app.router.add_post("/api/companion/devices/revoke", _h_revoke)
    app.router.add_post("/api/companion/session", _h_session)
    app.router.add_post("/api/companion/chat", _h_chat)
    app.router.add_post("/api/companion/execute", _h_execute)
    app.router.add_post("/api/companion/confirm", _h_confirm)
    app.router.add_post("/api/companion/stop", _h_stop)
    app.router.add_get("/api/companion/status", _h_status)
    try:
        start_keepalive()
    except Exception as e:
        _LOG.warning("%s keepalive start deferred: %r", MARK, e)
    _LOG.info("%s routes registered: 10 (M2) + keepalive=%s exec=%s ui=%s", MARK,
              CFG["keepalive"], CFG["exec_enabled"], CFG.get("ui", True))


# ═══════════════ 12) حقن لوحة الاقتران في الواجهة (نمط v83/P1) ═══════════════
HTML_MARKER = "<!-- LEROI-COMPANION-P1 -->"

_PWA_SNIPPET = HTML_MARKER + """
<style>
#leroiCmpBtn{position:fixed;left:14px;bottom:148px;z-index:99989;width:44px;height:44px;border-radius:12px;
border:none;background:#1c2e4a;color:#c5a15a;font-size:18px;box-shadow:0 3px 10px rgba(0,0,0,.3);cursor:pointer}
#leroiCmpOv{position:fixed;inset:0;z-index:99992;display:none;background:rgba(10,18,30,.55);
align-items:center;justify-content:center;padding:16px}
#leroiCmpOv.open{display:flex}
.leroiCmpCard{background:#fff;border-radius:16px;max-width:420px;width:100%;padding:18px;direction:rtl;
font-family:inherit;box-shadow:0 12px 40px rgba(0,0,0,.35)}
.leroiCmpCard h3{margin:0 0 6px;color:#1c2e4a;font-size:16px}
.leroiCmpCard p{font-size:13px;color:#5c6672;margin:4px 0;line-height:1.7}
.leroiCmpCode{font-size:34px;font-weight:700;letter-spacing:6px;color:#1c2e4a;background:#f0f3f8;
border-radius:10px;text-align:center;padding:12px;margin:10px 0;direction:ltr}
.leroiCmpList{max-height:180px;overflow-y:auto;font-size:12.5px;color:#232a33;margin:8px 0}
.leroiCmpList div{padding:5px 8px;border-bottom:1px solid #eef1f5;display:flex;justify-content:space-between;gap:8px}
.leroiCmpList button{background:#7a3a2e;color:#fff;border:none;border-radius:6px;padding:2px 10px;font-size:11px;cursor:pointer}
.leroiCmpRow{display:flex;gap:8px;margin-top:10px}
.leroiCmpRow button{flex:1;border:none;border-radius:10px;padding:10px;font-size:14px;cursor:pointer;font-family:inherit}
#leroiCmpGen{background:#1c2e4a;color:#fff}
#leroiCmpClose{background:#eef1f5;color:#1c2e4a}
</style>
<button id="leroiCmpBtn" aria-label="أجهزة Companion">📱</button>
<div id="leroiCmpOv" role="dialog" aria-label="أجهزة Companion">
  <div class="leroiCmpCard">
    <h3>أجهزة Le Roi Companion</h3>
    <p>اقترن هاتفك بتطبيق Companion: أنشئ رمزاً ثم أدخله في التطبيق خلال 15 دقيقة (استعمال واحد).</p>
    <div id="leroiCmpCode" style="display:none"></div>
    <div id="leroiCmpList" style="display:none"></div>
    <div class="leroiCmpRow">
      <button id="leroiCmpGen">إنشاء رمز ربط</button>
      <button id="leroiCmpClose">إغلاق</button>
    </div>
  </div>
</div>
<script>
(function(){
"use strict";
var OV=document.getElementById("leroiCmpOv"),CODE=document.getElementById("leroiCmpCode"),
LIST=document.getElementById("leroiCmpList"),BTN=document.getElementById("leroiCmpBtn"),
GEN=document.getElementById("leroiCmpGen"),CLS=document.getElementById("leroiCmpClose");
function tok(){try{return localStorage.getItem("ceram_sess")||""}catch(e){return ""}}
function req(path,opts){opts=opts||{};var h=Object.assign({},opts.headers||{});
var t=tok();if(t)h["X-Session-Token"]=t;
return fetch((window.CERAM_API_ROOT||"")+path,Object.assign({credentials:"same-origin"},opts,{headers:h}))
.then(function(r){return r.json().then(function(d){return{ok:r.ok,status:r.status,d:d}})})}
function esc(s){var d=document.createElement("div");d.textContent=String(s==null?"":s);return d.innerHTML}
function loadList(){LIST.style.display="block";LIST.innerHTML="جارٍ الجلب…";
req("/api/companion/devices").then(function(r){
if(!r.ok||!r.d||!r.d.ok){LIST.innerHTML=esc((r.d&&r.d.error)||"تعذر جلب الأجهزة");return}
if(!(r.d.devices||[]).length){LIST.innerHTML="لا أجهزة مرتبطة بعد.";return}
LIST.innerHTML="";r.d.devices.forEach(function(x){
var row=document.createElement("div");
row.innerHTML="<span>"+esc(x.device_name)+" · "+esc(x.status)+"</span>";
if(x.status==="active"){var b=document.createElement("button");b.textContent="إبطال";
b.onclick=function(){if(!confirm("إبطال "+esc(x.device_name)+"؟ ستنقطع جلساته فوراً"))return;
req("/api/companion/devices/revoke",{method:"POST",headers:{"Content-Type":"application/json"},
body:JSON.stringify({device_id:x.id})}).then(loadList)};row.appendChild(b)}
LIST.appendChild(row)})}).catch(function(){LIST.innerHTML="تعذر الاتصال"})}
GEN.addEventListener("click",function(){
req("/api/companion/pair/code",{method:"POST"}).then(function(r){
if(!r.ok||!r.d||!r.d.ok){alert((r.d&&r.d.error)||("فشل ("+r.status+")"));return}
CODE.style.display="block";CODE.textContent=r.d.code;
CODE.title="صالح {{TTL_MIN}} دقيقة — استعمال واحد";loadList()})
.catch(function(){alert("تعذر الاتصال")})});
BTN.addEventListener("click",function(){if(!tok()){alert("سجّل الدخول أولاً");return}
OV.classList.add("open");CODE.style.display="none";loadList()});
CLS.addEventListener("click",function(){OV.classList.remove("open")});
})();
</script>""".replace("{{TTL_MIN}}", str(max(1, int(CFG["pair_ttl"]) // 60)))


def pwa_inject(html):
    """حقن لوحة الأجهزة مرة واحدة بالضبط — يدعم bytes ونصاً، وأي شذوذ يعيد HTML كما هو.
    v237: الحقن معطل افتراضياً (COMPANION_UI_ENABLED=0) — لا يوجد تطبيق Companion
    لدى المالك فزر الاقتران يربكه؛ المسارات والنبض الذاتي يبقيان يعملان كما هما."""
    try:
        if not html or not CFG["enabled"] or not CFG.get("ui", True):
            return html
        if isinstance(html, bytes):
            mb, eb = HTML_MARKER.encode("utf-8"), b"</body>"
            if mb in html:
                return html
            n = html.count(eb)
            if n != 1:
                _LOG.warning("%s pwa inject skipped (</body> x%s)", MARK, n)
                return html
            return html.replace(eb, _PWA_SNIPPET.encode("utf-8") + eb, 1)
        if HTML_MARKER in html:
            return html
        n = html.count("</body>")
        if n != 1:
            _LOG.warning("%s pwa inject skipped (</body> x%s)", MARK, n)
            return html
        return html.replace("</body>", _PWA_SNIPPET + "</body>", 1)
    except Exception as e:
        _LOG.warning("%s pwa inject failed: %r", MARK, e)
        return html


# ═══════════════ 13) التهيئة والزرع المؤجل ═══════════════
_SEED_DONE = False


def _ensure_seeded():
    global _SEED_DONE
    if _SEED_DONE:
        return
    try:
        _seed_schema()
        _SEED_DONE = True
        _LOG.info("%s schema seeded", MARK)
    except Exception as e:
        _LOG.warning("%s schema seed deferred: %r", MARK, e)


def init(cfg=None):
    """تُستدعى من bot.py داخل try/except وقت الاستيراد — لا ترفع أبداً."""
    try:
        _read_env()
        if cfg and isinstance(cfg, dict):
            CFG.update({k: v for k, v in cfg.items() if k in CFG})
        if not CFG["enabled"]:
            _LOG.info("%s disabled by env (COMPANION_ENABLED=0)", MARK)
            return False
        _LOG.info("%s Companion loaded — %s | exec=%s keepalive=%s(%ss) monitor=%s",
                  MARK, COMPANION_VERSION, CFG["exec_enabled"], CFG["keepalive"],
                  CFG["keepalive_sec"], CFG["monitor_enabled"])
        return True
    except Exception as e:
        _LOG.warning("%s init failed (companion disabled, app unaffected): %r", MARK, e)
        return False


# ═══════════════ v248: ترقيع الوكيل — القواعد أولاً + إعدادات المحادثة وسجلها ═══════════════
# الوحدة leroi_ai_v248_patch تُطبَّق على leroi_ai المحمّل (v247): القواعد أولاً
# في أوامر المخزون بلا انتظار النموذج، إصلاح palette، مسارات الإعدادات والسجل،
# وحقن بطاقة «محادثة Le Roi AI» في لوحة الإعدادات (الويب والأندرويد معاً).
# تتوقف تلقائياً على الملف النظيف v248+، وفشلها لا يمس Companion ولا الوكيل.
try:
    from leroi_ai_v248_patch import apply_v248_patch as _v248_apply
    from leroi_ai_v248_patch import add_v248_routes as _v248_add_routes
    _v248_apply()
    _orig_register_routes = register_routes

    def register_routes(app):
        _orig_register_routes(app)
        try:
            _v248_add_routes(app)
        except Exception as _e248r:
            _LOG.warning("%s v248 routes skipped: %r", MARK, _e248r)
except Exception as _e248:
    _LOG.warning("%s v248 patch skipped (agent unaffected): %r", MARK, _e248)