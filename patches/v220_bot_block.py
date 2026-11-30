# -*- coding: utf-8 -*-
# ═══ v220 (ختم 96): الفرض الفعلي لميزات لوحة الشركات + قفل انتهاء الاشتراك ═══
# الإصلاح الجوهري لمشكلة «اللوحة لا تتحكم في التطبيقات»: بوابة v218 كانت تخزّن
# إعدادات اللوحة في app_settings ولا أحد ينفذها. منذ v220 كل طلب PWA يمر عبر
# وسيط الفرض قبل وصوله لمعالجه:
#   1) اشتراك منتهٍ → التطبيق مقفول كاملاً: صفحة قفل للمتصفح و403 للـAPI
#      عدا مسارات الدخول والجلسة والهوية وبوابة اللوحة.
#   2) ميزة مطفأة من اللوحة → 403 فوري على مساراتها من الخادم نفسه
#      (الفروض على الخادم — التلاعب بالواجهة لا يجدين شيء).
#   3) الحدود الرقمية: أقصى عمال وأقصى منتجات تُفرض عند الإضافة.
#   4) بلا أي دفع سابق: كل شيء مفعّل — النسخة المستقلة القابلة للبيع تعمل كما هي.
# الكاش: قراءة واحدة كل 15 ثانية كحد أقصى، ويُبطل فوراً بعد أي دفع جديد من
# اللوحة — التحكم يصل خلال الطلب التالي مباشرة.

_INTEGRATION_CACHE = {"doc": None, "ts": 0.0}
_INTEGRATION_TTL_SEC = 15.0

# مسارات تمر دائماً حتى مع اشتراك منتهٍ — دخول/جلسة/هوية/تحديث APK/بوابة اللوحة
_INTEGRATION_OPEN_PREFIXES = (
    "/health", "/api/login", "/api/logout", "/api/me", "/api/features",
    "/api/integration/config", "/api/status", "/api/setup", "/api/changepass",
    "/api/profile", "/api/theme/set", "/api/auth/sso", "/api/remember/login",
    "/api/forgot", "/api/resets", "/api/login/otp", "/api/bug/report",
    "/app/version.json", "/app/latest.apk", "/app_version.json", "/app_latest.apk",
)

# خريطة الفرض: ميزة كتالوج اللوحة → قواعد (METHOD، بادئة المسار) — أول تطابق يفوز
_INTEGRATION_ROUTE_MAP = {
    "inventory_read":  (("GET", "/api/products"), ("GET", "/api/product/")),
    "inventory_write": (("POST", "/api/qty"), ("POST", "/api/products/create"),
                        ("POST", "/api/products/edit"), ("POST", "/api/products/archive"),
                        ("POST", "/api/products/purge")),
    "movement":        (("GET", "/api/movements"), ("POST", "/api/movement/delete"),
                        ("GET", "/api/movements/last")),
    "orders":          (("GET", "/api/incoming"), ("POST", "/api/incoming/create"),
                        ("POST", "/api/incoming/advance"), ("GET", "/api/pending"),
                        ("POST", "/api/pending/delete")),
    "readings":        (("GET", "/api/oil"), ("POST", "/api/oil/reading"),
                        ("POST", "/api/oil/change"), ("GET", "/api/oil/app")),
    "reports":         (("GET", "/api/stats"), ("GET", "/api/audit")),
    "excel_export":    (("POST", "/api/export/movements"), ("GET", "/api/pages/export")),
    "photo_upload":    (("POST", "/api/products/photo"), ("POST", "/api/incoming/receipt")),
    "alerts_pulse":    (("GET", "/api/low"),),
    "google_login":    (("GET", "/api/auth/google/"), ("POST", "/api/auth/google/")),
    "workers_mgmt":    (("GET", "/api/workers"), ("POST", "/api/workers/"),
                        ("GET", "/api/advances"), ("POST", "/api/advances/")),
}

_INTEGRATION_LOCKED_HTML = (
    "<!doctype html><html dir=\"rtl\" lang=\"ar\"><head><meta charset=\"utf-8\">"
    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
    "<title>انتهى الاشتراك</title><style>"
    "body{font-family:system-ui,Tahoma,sans-serif;background:#f4f6fa;display:flex;"
    "align-items:center;justify-content:center;min-height:100vh;margin:0}"
    ".box{background:#fff;border:1px solid #e3e6ec;border-radius:18px;padding:34px 30px;"
    "max-width:420px;text-align:center;box-shadow:0 8px 30px rgba(27,37,89,.10)}"
    ".ic{font-size:44px}h1{font-size:19px;margin:10px 0 8px}p{font-size:14px;color:#6d7280;"
    "line-height:1.9;margin:0}</style></head><body><div class=\"box\">"
    "<div class=\"ic\">⏳</div><h1>انتهى اشتراك هذا التطبيق</h1>"
    "<p>وصلت إلى نهاية مدة الاشتراك.<br>للتجديد أو إعادة التفعيل تواصل مع "
    "مزوّد الخدمة.</p></div></body></html>"
)


def _integration_doc_cached():
    """آخر إعدادات اللوحة مع كاش قصير — أقل ضربة للقاعدة، وتحديث فوري بعد الدفع."""
    now = time.time()
    if _INTEGRATION_CACHE["doc"] is not None and \
            now - _INTEGRATION_CACHE["ts"] < _INTEGRATION_TTL_SEC:
        return _INTEGRATION_CACHE["doc"]
    try:
        doc = _integration_get()
    except Exception as _cch_e:
        logging.warning("[INTEGRATION][v220] قراءة الكاش فشلت رشيقاً: " + repr(_cch_e)[:160])
        return _INTEGRATION_CACHE["doc"] or {}
    _INTEGRATION_CACHE["doc"] = doc if isinstance(doc, dict) else {}
    _INTEGRATION_CACHE["ts"] = now
    return _INTEGRATION_CACHE["doc"]


def _integration_feature_from(doc, key, default=True):
    """قيمة ميزة من وثيقة اللوحة الجاهزة (بلا قراءة قاعدة إضافية)."""
    feats = (doc.get("features")
             if isinstance(doc, dict) and isinstance(doc.get("features"), dict) else {})
    v = feats.get(key, default)
    if isinstance(v, bool):
        return v
    try:
        return bool(int(v or 0))
    except (TypeError, ValueError):
        return bool(default)


def _integration_sub_state(doc):
    """حالة الاشتراك من آخر دفع: (منتهي؟، التسمية، الأيام المتبقية).
    بلا خطة = تطبيق مستقل بلا إدارة اشتراك → لا قفل أبداً."""
    sub = doc.get("subscription") if isinstance(doc, dict) else None
    if not isinstance(sub, dict):
        return (False, "", None)
    plan = str(sub.get("plan") or "").strip()
    if not plan:
        return (False, "", None)
    label = str(sub.get("label") or plan)
    if plan == "permanent":
        return (False, label, None)
    days = None
    end = str(sub.get("end_date") or "").strip()
    if end:
        try:
            days = (datetime.date.fromisoformat(end) - datetime.date.today()).days
        except (ValueError, TypeError):
            days = None
    if days is not None and days < 0:
        return (True, label, days)
    if str(sub.get("status") or "").strip().lower() == "expired":
        return (True, label, days)
    return (False, label, days)


def _integration_route_feature(method, path):
    """أول ميزة تملك هذا المسار — None إن كان المسار بلا فرض."""
    for feat, rules in _INTEGRATION_ROUTE_MAP.items():
        for m, pref in rules:
            if (m is None or m == method) and path.startswith(pref):
                return feat
    return None


def _integration_count_rows(table, where=""):
    """عدّ أسجل جدول — (-1) عند فشل العدّ كي لا نمنع أحداً رشيقاً."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM " + table +
                        ((" WHERE " + where) if where else ""))
            r = cur.fetchone()
        conn.commit()
        return int(r[0]) if r else 0
    except Exception as _cnt_e:
        try:
            conn.rollback()
        except Exception:
            pass
        logging.warning("[INTEGRATION][v220] فشل عدّ " + table + ": " + repr(_cnt_e)[:160])
        return -1
    finally:
        release_connection(conn)


def _integration_limit_hit(doc, limit_key, table, where, label):
    """رسالة تجاوز الحد الرقمي إن بُلغ الحد، أو None عند السماح."""
    feats = (doc.get("features")
             if isinstance(doc, dict) and isinstance(doc.get("features"), dict) else {})
    if limit_key not in feats:
        return None
    try:
        max_n = int(feats.get(limit_key) or 0)
    except (TypeError, ValueError):
        return None
    if max_n <= 0:
        return None
    n = _integration_count_rows(table, where)
    if n < 0 or n < max_n:
        return None
    return ("📦 بلغ التطبيق الحد الأقصى في اشتراكه: " + str(max_n) + label +
            " — للرفع تواصل مع مزوّد الخدمة.")


async def _integration_gate_middleware(request, handler):
    """v220: وسيط الفرض الفعلي على كل طلبات PWA — فشل رشيق دائماً: أي خطأ
    غير متوقع يعالج الطلب عادياً حتى لا يوقف هذا الوسيط التطبيق أبداً."""
    try:
        if request.method == "OPTIONS":
            return await handler(request)
        path = request.path
        doc = await _pwa_run(_integration_doc_cached)
        expired, _sub_label, _sub_days = _integration_sub_state(doc)
        if expired:
            if path.startswith(_INTEGRATION_OPEN_PREFIXES):
                return await handler(request)
            if path.startswith("/api/"):
                return _pwa_err(403, "⏳ انتهى اشتراك هذا التطبيق — للتجديد أو "
                                     "إعادة التفعيل تواصل مع مزوّد الخدمة.")
            return web.Response(body=_INTEGRATION_LOCKED_HTML, status=403,
                                content_type="text/html", charset="utf-8")
        feat = _integration_route_feature(request.method, path)
        if feat and not _integration_feature_from(doc, feat, True):
            return _pwa_err(403, "🔒 هذه الميزة غير مفعلة في اشتراك التطبيق "
                                 "([" + str(feat) + "]) — تواصل مع مزوّد الخدمة "
                                 "لتفعيلها.")
        if request.method == "POST" and path == "/api/workers/add":
            msg = await _pwa_run(_integration_limit_hit, doc, "max_workers",
                                 "workers", "COALESCE(active, TRUE) = TRUE", " عامل")
            if msg:
                return _pwa_err(403, msg)
        elif request.method == "POST" and path == "/api/products/create":
            msg = await _pwa_run(_integration_limit_hit, doc, "max_products",
                                 "products", "COALESCE(archived, FALSE) = FALSE", " سلعة")
            if msg:
                return _pwa_err(403, msg)
        return await handler(request)
    except Exception as _gate_e:
        logging.warning("[INTEGRATION][v220] تجاوز رشيق في وسيط الفرض: " + repr(_gate_e)[:200])
        return await handler(request)


# إبطال الكاش فوراً بعد أي دفع جديد من اللوحة — التحكم يصل خلال الطلب التالي.
# إعادة الربط هنا تُغيّر الدالة التي تستدعيها بوابة v218 أعلاه (اسم على مستوى
# الوحدة يُبحث عنه عند كل استدعاء).
_integration_set_v218 = _integration_set


def _integration_set(doc, new_key=None):
    ok = _integration_set_v218(doc, new_key)
    if ok:
        _INTEGRATION_CACHE["doc"] = None
        _INTEGRATION_CACHE["ts"] = 0.0
    return ok


# ── v220: بوابة الاشتراك في بوت تلغرام — قفل الكراء على كل التحديثات ──
# تُسجَّل في group=-3 (قبل بوابة الطرد group=-2): إذا انتهى اشتراك الشركة
# من لوحة الشركات لا يمر أي تحديث لمعالجات البوت، ولا يرى المستخدم إلا
# رسالة انتهاء الاشتراك. بلا أي دفع سابق = بلا قفل (النسخة المستقلة تعمل).

_SUBSCRIPTION_GATE_NOTICE = ("⏳ انتهى اشتراك هذا التطبيق.\n"
                             "للتجديد أو إعادة التفعيل تواصل مع مزوّد الخدمة.")


def _integration_sub_expired_cached():
    """فحص انتهاء الاشتراك من الوثيقة المخزّنة — للبوابة التلغرامية."""
    doc = _integration_doc_cached()
    expired, _sub_label, _sub_days = _integration_sub_state(doc)
    return bool(expired)


async def subscription_gate(update, context):
    """⏳ بوابة الاشتراك (v220): أول معالج على كل تحديث تلغرام (group=-3) —
    انتهاء الاشتراك يوقف بقية المعالجات كلياً برسالة واضحة. فشل رشيق دائماً:
    أي خطأ في قراءة الإعدادات لا يوقف البوت أبداً."""
    try:
        expired = await asyncio.to_thread(_integration_sub_expired_cached)
    except Exception as _sub_e:
        logging.warning("[INTEGRATION][v220] فحص الاشتراك فشل رشيقاً: " + repr(_sub_e)[:160])
        return
    if not expired:
        return
    try:
        if update.callback_query is not None:
            await update.callback_query.answer(
                "⏳ انتهى اشتراك التطبيق — للتجديد تواصل مع مزوّد الخدمة.",
                show_alert=True)
        if update.effective_message is not None:
            await update.effective_message.reply_text(_SUBSCRIPTION_GATE_NOTICE)
    except Exception:
        pass
    raise ApplicationHandlerStop
