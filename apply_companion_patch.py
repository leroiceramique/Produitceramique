#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_companion_patch.py — تركيب Le Roi Companion (M2) بترقيع جراحي آمن.
════════════════════════════════════════════════════════════════════
يشترط أن تكون حزمة المرحلة الأولى (LEROI-AI-P1، الختم 112) مطبقة أولاً.
يعدّل ملفين فقط: bot.py (4 خطاطيف صغيرة) وrender.yaml (متغيرات البيئة).
- لا يحذف ولا يعيد كتابة أي شيء — إضافات واستبدال سطر واحد حرفي.
- يعمل نسخاً احتياطية bot.py.bak_companion وrender.yaml.bak_companion
  قبل أي تعديل (لا يستبدل نسخة احتياطية موجودة أبداً حتى لا تُفقد الأصلية).
- idempotent: التشغيل مرتين يكتشف العلامات ويعيد «مطبّق مسبقاً» بلا فعل.
- بعد الترقيع يشغّل py_compile؛ أي فشل يسترجع النسخ الاحتياطية تلقائياً.
- --check: فحص المراسي فقط بلا تعديل. --rollback: استرجاع من النسخ الاحتياطية.
التشغيل من جذر المستودع: python apply_companion_patch.py
════════════════════════════════════════════════════════════════════"""
import argparse
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.join(ROOT, "bot.py")
RY = os.path.join(ROOT, "render.yaml")
MOD = os.path.join(ROOT, "leroi_companion.py")
BAK_BOT = BOT + ".bak_companion"
BAK_RY = RY + ".bak_companion"

# ── الخطاف A: تحميل الوحدة بأمان بعد كتلة المرحلة الأولى مباشرة ──
A_OLD = """    _leroi_ai_mod = None
    def _leroi_agent_inject(out):
        return out


"""
A_NEW = A_OLD + """# ═══ Le Roi Companion (M2) — طبقة الأجهزة والجلسات: فشلها لا يوقف الإقلاع أبداً ═══
try:
    import leroi_companion as _leroi_companion_mod
    _leroi_companion_mod.init()
    def _leroi_companion_inject(out):
        return _leroi_companion_mod.pwa_inject(out)
    logging.info("[LEROI-COMPANION-P1] companion module loaded (M2)")
except Exception as _leroi_cmp_init_e:
    logging.warning("[LEROI-COMPANION-P1] companion module disabled (app unaffected): %r", _leroi_cmp_init_e)
    _leroi_companion_mod = None
    def _leroi_companion_inject(out):
        return out


"""

# ── الخطاف B: تذييل سلسلة حقن الواجهة (بعد حقن المرحلة الأولى) ──
B_OLD = "    return _pwa_inject_floating_layers(_pwa_ensure_head_layers(_leroi_agent_inject(out)))"
B_NEW = "    return _pwa_inject_floating_layers(_pwa_ensure_head_layers(_leroi_companion_inject(_leroi_agent_inject(out))))"

# ── الخطاف C: تسجيل مسارات Companion بعد مسارات الوكيل داخل register_pwa_routes ──
C_OLD = """    if _leroi_ai_mod is not None:
        _leroi_ai_mod.register_routes(app)"""
C_NEW = C_OLD + """
    # Le Roi Companion (M2): نقاط الأجهزة والجلسة والمحادثة والتنفيذ المُقيد
    if _leroi_companion_mod is not None:
        _leroi_companion_mod.register_routes(app)"""

# ── الخطاف D: رفع ختم الواجهة 112 → 113 (يفرض تحديث الواجهة الذاتي) ──
D_OLD = 'PWA_VERSION = "112"'
D_NEW = 'PWA_VERSION = "113"'

# ── الخطاف E: متغيرات البيئة في render.yaml (تُلحق بنهاية قائمة envVars) ──
RY_ENV = """
      # ═══ Le Roi Companion (M2) — المجاني فقط: بلا أي خدمة جديدة ═══
      - key: COMPANION_ENABLED
        value: "1"
      - key: COMPANION_EXEC_ENABLED
        value: "0"
      - key: COMPANION_KEEPALIVE
        value: "1"
      - key: COMPANION_KEEPALIVE_SEC
        value: "600"
      - key: COMPANION_MONITOR_ENABLED
        value: "0"
      - key: COMPANION_ACCESS_TTL
        value: "900"
      - key: COMPANION_REFRESH_TTL
        value: "2592000"
      - key: COMPANION_MAX_DEVICES_PER_USER
        value: "5"
      - key: COMPANION_MSG_PER_MIN
        value: "20"
"""


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def py_compile_ok():
    r = subprocess.run([sys.executable, "-m", "py_compile", BOT],
                       capture_output=True, text=True)
    return r.returncode == 0, (r.stderr or r.stdout)[-400:]


def restore():
    if os.path.exists(BAK_BOT):
        shutil.copyfile(BAK_BOT, BOT)
    if os.path.exists(BAK_RY):
        shutil.copyfile(BAK_RY, RY)


def precheck(bot_src, verbose=True):
    errs = []
    if not os.path.exists(MOD):
        errs.append("ملف الوحدة leroi_companion.py غير موجود بجذر المستودع")
    if 'PWA_VERSION = "111"' in bot_src:
        errs.append("الختم 111: حزمة المرحلة الأولى (P1) غير مطبقة — طبّقها أولاً")
    if 'PWA_VERSION = "113"' in bot_src or "[LEROI-COMPANION-P1]" in bot_src:
        errs.append("Companion مطبق مسبقاً على هذا الملف (idempotent — لا فعل)")
    for name, frag in (("A", "def _leroi_agent_inject(out):\n        return out"),
                       ("B", B_OLD), ("C", C_OLD), ("D", D_OLD)):
        if frag not in bot_src:
            errs.append("مرساة %s غير موجودة في bot.py — الملف ليس نسخة الختم 112 المتوقعة" % name)
    if verbose:
        for e in errs:
            print("  ✗", e)
    return errs


def apply():
    bot_src = read(BOT)
    errs = precheck(bot_src)
    if errs:
        print("❌ فشل الفحص المسبق — لم يُعدَّل أي ملف")
        return 1
    # نسخ احتياطية لا تُستبدل أبداً
    if not os.path.exists(BAK_BOT):
        shutil.copyfile(BOT, BAK_BOT)
        print("  ✓ نسخة احتياطية:", os.path.basename(BAK_BOT))
    if os.path.exists(RY) and not os.path.exists(BAK_RY):
        shutil.copyfile(RY, BAK_RY)
        print("  ✓ نسخة احتياطية:", os.path.basename(BAK_RY))
    # الخطاطيف
    bot_src = read(BOT)
    bot_src = bot_src.replace(A_OLD, A_NEW, 1)
    bot_src = bot_src.replace(B_OLD, B_NEW, 1)
    bot_src = bot_src.replace(C_OLD, C_NEW, 1)
    bot_src = bot_src.replace(D_OLD, D_NEW, 1)
    write(BOT, bot_src)
    ok, out = py_compile_ok()
    if not ok:
        print("  ✗ py_compile فشل — استرجاع تلقائي:", out)
        restore()
        return 1
    print("  ✓ bot.py: 4 خطاطيف + الختم 113 (py_compile سليم)")
    if os.path.exists(RY):
        ry = read(RY)
        if "COMPANION_ENABLED" not in ry:
            write(RY, ry.rstrip("\n") + "\n" + RY_ENV)
            print("  ✓ render.yaml: متغيرات البيئة أُلحقت")
        else:
            print("  · render.yaml يحوي المتغيرات مسبقاً")
    print("✅ Companion (M2) مُركّب — راجع دليل الرفع قبل النشر")
    return 0


def check():
    bot_src = read(BOT)
    errs = precheck(bot_src, verbose=False)
    if errs:
        print("فحص المراسي:")
        for e in errs:
            print("  ✗", e)
        return 1
    print("✅ المراسي جاهزة: P1 مطبق (ختم 112)، Companion غير مطبق، الوحدة موجودة")
    return 0


def rollback():
    if not (os.path.exists(BAK_BOT) or os.path.exists(BAK_RY)):
        print("لا توجد نسخ احتياطية companion — لا شيء للتراجع")
        return 1
    restore()
    print("↩️ استُرجعت الملفات من النسخ الاحتياطية (.bak_companion)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="فحص المراسي فقط")
    ap.add_argument("--rollback", action="store_true", help="استرجاع النسخ الاحتياطية")
    args = ap.parse_args()
    if args.check:
        sys.exit(check())
    if args.rollback:
        sys.exit(rollback())
    sys.exit(apply())
