# -*- coding: utf-8 -*-
"""═══════════════════════════════════════════════════════════════════
INTEGRATION_BOT_PATCH.py — بوابة لوحة تحكم الشركات في تطبيق الشركة
الإصدار v218 (ختم 95) — يُلحق بـ bot.py الخاص بكل شركة.

═══ ماذا يفعل؟ ═══
1) POST /api/integration/config  — يستقبل الدفع من لوحة تحكم الشركات
   (الصلاحيات + الاشتراك) ويخزّنه في جدول app_settings للشركة:
     • key = 'integration_config'   → {features:{...}, subscription:{...}}
     • key = 'app_integration_key'  → مفتاح القبول (X-Integration-Key)
   الأمان: أول دفع يُنشئ المفتاح تلقائياً (bootstrap) إن لم يوجد؛
   بعد ذلك أي دفع بمفتاح مختلف → 401 ومسجَّل في audit_log.
2) GET /api/features — لأي مستخدم داخل تطبيق الشركة: يعيد خريطة
   الميزات المفعلة + حالة الاشتراك (بلا مفاتيح) ليخفي الواجهة
   الأقسام المطفأة.
3) دوال جاهزة للتحقق على الخادم:
     _integration_feature('excel_export')      → قيمة الميزة
     _integration_feature_on('excel_export')   → True/False
   استخدمها داخل معالجات الشركة لتمنع العمل من الأساس، مثال:
     if not await _pwa_run(_integration_feature_on, "excel_export"):
         return _pwa_err(403, "ميزة تصدير Excel غير مفعلة في اشتراكك.")

═══ طريقة التركيب في bot.py الشركة ═══
• الصق محتوى «كتلة الكود» أدناه قبل سطر  async def pwa_manifest_handler.
• أضف المسارين بجوار مسارات اللوحة (بعد مسارات v217):
    app.router.add_post("/api/integration/config", pwa_integration_config_handler)
    app.router.add_get("/api/features", pwa_features_public_handler)
• أعد النشر، ثم في اللوحة: ⚙️ إعدادات الربط ← ضع رابط الخدمة ← 🚀 دفع.
═══════════════════════════════════════════════════════════════════"""

# ═══════════ كتلة الكود — انسخ من هنا ═══════════

# ═══ v218 (ختم 95): بوابة لوحة تحكم الشركات — الدفع الفعلي للصلاحيات والاشتراك ═══

_INTEGRATION_CFG_KEY = "integration_config"
_INTEGRATION_KEY_ROW = "app_integration_key"


def _integration_get():
    """قراءة إعدادات اللوحة — فشل رشيق يعيد قاموساً فارغاً."""
    try:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT value FROM app_settings WHERE key = %s",
                            (_INTEGRATION_CFG_KEY,))
                r = cur.fetchone()
            conn.commit()
            if r and r[0]:
                d = json.loads(r[0])
                return d if isinstance(d, dict) else {}
        except Exception:
            conn.rollback()
            raise
        finally:
            release_connection(conn)
    except Exception as e:
        logging.warning("[INTEGRATION][v218] قراءة الإعدادات فشلت رشيقاً: " + str(e)[:140])
    return {}


def _integration_get_key():
    """مفتاح القبول: المخزَّد أولاً ثم متغير البيئة INTEGRATION_KEY."""
    try:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT value FROM app_settings WHERE key = %s",
                            (_INTEGRATION_KEY_ROW,))
                r = cur.fetchone()
            conn.commit()
            if r and r[0]:
                return str(r[0])
        except Exception:
            conn.rollback()
        finally:
            release_connection(conn)
    except Exception:
        pass
    return str(os.environ.get("INTEGRATION_KEY") or "")


def _integration_set(doc, new_key=None):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS app_settings ("
                        "key TEXT PRIMARY KEY, value TEXT)")
            cur.execute("INSERT INTO app_settings (key, value) VALUES (%s, %s) "
                        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                        (_INTEGRATION_CFG_KEY,
                         json.dumps(doc if isinstance(doc, dict) else {},
                                    ensure_ascii=False)))
            if new_key:
                cur.execute("INSERT INTO app_settings (key, value) VALUES (%s, %s) "
                            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                            (_INTEGRATION_KEY_ROW, str(new_key)))
        conn.commit()
        return True
    except Exception as e:
        conn.rollback()
        logging.warning("[INTEGRATION][v218] حفظ الإعدادات فشل: " + str(e)[:140])
        return False
    finally:
        release_connection(conn)


def _integration_feature(key, default=True):
    """قيمة ميزة من آخر دفع للوحة — الافتراضي مفعّل إن لم يوجد دفع."""
    doc = _integration_get()
    feats = doc.get("features") if isinstance(doc.get("features"), dict) else {}
    v = feats.get(key, default)
    return v


def _integration_feature_on(key):
    v = _integration_feature(key, True)
    return bool(v) if isinstance(v, bool) else bool(int(v or 0))


def _integration_subscription():
    doc = _integration_get()
    s = doc.get("subscription")
    return s if isinstance(s, dict) else {}


async def pwa_integration_config_handler(request):
    """الدفع من لوحة تحكم الشركات — تحقق المفتاح، تخزين، تدقيق."""
    given = request.headers.get("X-Integration-Key", "")
    stored = await _pwa_run(_integration_get_key)
    if stored and given != stored:
        user = {"id": None, "name": "integration:" + (given[:6] or "؟")}
        await _pwa_run(_audit_log, "integration_push_fail", user,
                       details="مفتاح تكامل خاطئ — دفع مرفوض",
                       ip=request.remote or "؟")
        return _pwa_err(401, "مفتاح التكامل غير صحيح.")
    try:
        body = await request.json()
    except Exception:
        return _pwa_err(400, "حمولة غير صالحة.")
    if not isinstance(body, dict) or not isinstance(body.get("features", {}), dict):
        return _pwa_err(400, "حمولة ناقصة — يجب أن تحمل features.")
    doc = {"version": str(body.get("version") or ""),
           "pushed_at": str(body.get("pushed_at") or ""),
           "features": body.get("features") or {},
           "subscription": body.get("subscription") if
                           isinstance(body.get("subscription"), dict) else {}}
    new_key = given if not stored else None
    ok = await _pwa_run(_integration_set, doc, new_key)
    user = {"id": None, "name": "integration:" + (given[:6] or "bootstrap")}
    await _pwa_run(_audit_log, "integration_push_ok" if ok else "integration_push_fail",
                   user, details="دفع من لوحة الشركات: " + str(body.get("version") or "")[:40],
                   ip=request.remote or "؟")
    if not ok:
        return _pwa_err(500, "تعذر حفظ الإعدادات في قاعدة الشركة.")
    return _pwa_jr({"ok": True, "stored": True})


async def pwa_features_public_handler(request):
    """خريطة الميزات لأي مستخدم مسجل داخل تطبيق الشركة — بلا مفاتيح."""
    user, err = _pwa_guard(await _pwa_auth_user(request), None)
    if err:
        return err
    doc = await _pwa_run(_integration_get)
    return _pwa_jr({"ok": True, "features": doc.get("features") or {},
                    "subscription": doc.get("subscription") or {}})

# المسارات — تُضاف بجوار مسارات v217 في تعريف التطبيق:
#   app.router.add_post("/api/integration/config", pwa_integration_config_handler)
#   app.router.add_get("/api/features", pwa_features_public_handler)
#
# مثال إغلاق ميزة على الخادم داخل أي معالج:
#   if not await _pwa_run(_integration_feature_on, "excel_export"):
#       return _pwa_err(403, "ميزة تصدير Excel غير مفعلة في اشتراكك.")
#
# وفي واجهة pwa.html عند التحميل:
#   fetch('/api/features',{credentials:'same-origin'})
#     .then(r=>r.json()).then(d=>{ /* أخفِ الأقسام التي ميزتها false */ });
