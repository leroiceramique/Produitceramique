#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""═══════════════════════════════════════════════════════════════════
apply_v220_patch.py — يطبّق رقعة v220 على هذا المستودع (idempotent):
  • bot.py   : كتلة الفرض الفعلي (patches/v220_bot_block.py) + تسجيل
               وسيط الفرض على تطبيقي aiohttp + بوابة اشتراك تلغرام (group=-3).
  • pwa.html : طبقة الواجهة (patches/v220_pwa_ui.html) — قفل الاشتراك
               المنتهي + إخفاء الميزات المطفأة + شريط التنبيه.
  • README.md: توثيق v220 وسير عمل البيع/الكراء.
الأمان: قبل استبدال bot.py يُنسخ احتياطاً، وبعد الكتابة يُفحص بـ py_compile —
أي فشل يعيد الملف الأصلي ويرفع الخطأ. الرقعة المطبقة أصلاً تُتخطى.
═══════════════════════════════════════════════════════════════════"""
import os
import py_compile
import shutil

BOT, PWA, README = "bot.py", "pwa.html", "README.md"
BLOCK_FILE = os.path.join("patches", "v220_bot_block.py")
UI_FILE = os.path.join("patches", "v220_pwa_ui.html")


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write(p, s):
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


def patch_bot():
    src = read(BOT)
    if "v220 (ختم 96)" in src:
        print("bot.py: الرقعة مطبقة أصلاً — تخطٍ")
        return
    block = read(BLOCK_FILE).rstrip() + "\n"

    a1 = ('    return _pwa_jr({"ok": True, "features": doc.get("features") or {},\n'
          '                    "subscription": doc.get("subscription") or {}})\n'
          '\n'
          '\n'
          'async def pwa_manifest_handler(request):')
    assert src.count(a1) == 1, "bot.py: مرساة بوابة الميزات غير فريدة"
    src = src.replace(a1,
          '    return _pwa_jr({"ok": True, "features": doc.get("features") or {},\n'
          '                    "subscription": doc.get("subscription") or {}})\n'
          '\n'
          '\n' + block + '\n\nasync def pwa_manifest_handler(request):')

    a2 = "web.Application(middlewares=[_pwa_sec_middleware],"
    assert src.count(a2) == 2, "bot.py: مرساة تطبيقات aiohttp = " + str(src.count(a2))
    src = src.replace(a2,
          "web.Application(middlewares=[_pwa_sec_middleware,\n"
          "                                        _integration_gate_middleware],"
          "  # v220: الفرض الفعلي للوحة")

    a3 = "    app.add_handler(TypeHandler(Update, kicked_gate), group=-2)"
    assert src.count(a3) == 1, "bot.py: مرساة بوابة الطرد غير فريدة"
    src = src.replace(a3,
          "    app.add_handler(TypeHandler(Update, subscription_gate),"
          " group=-3)  # v220: بوابة انتهاء الاشتراك\n" + a3)

    shutil.copy(BOT, BOT + ".v220bak")
    write(BOT, src)
    try:
        py_compile.compile(BOT, doraise=True)
        print("bot.py: رُقّعت وفحص py_compile ناجح")
    except Exception:
        shutil.copy(BOT + ".v220bak", BOT)
        print("bot.py: فشل py_compile — أُعيد الملف الأصلي")
        raise
    finally:
        if os.path.exists(BOT + ".v220bak"):
            os.remove(BOT + ".v220bak")


def patch_pwa():
    src = read(PWA)
    if "subLockOverlay" in src:
        print("pwa.html: الرقعة مطبقة أصلاً — تخطٍ")
        return
    ui = read(UI_FILE)
    anchor = "</script>\n</body>\n</html>"
    assert src.count(anchor) == 1, "pwa.html: مرساة النهاية = " + str(src.count(anchor))
    write(PWA, src.replace(anchor, "</script>\n" + ui + "</body>\n</html>"))
    print("pwa.html: رُقّعت")


def patch_readme():
    src = read(README)
    if "الفرض الفعلي (v220)" in src:
        print("README.md: الرقعة مطبقة أصلاً — تخطٍ")
        return

    pairs = [
        ("| بوابة لوحة التحكم | استقبال الصلاحيات والاشتراك من اللوحة المركزية وتخزينها محلياً (انظر أدناه) |",
         "| بوابة لوحة التحكم | استقبال الصلاحيات والاشتراك من اللوحة المركزية + **الفرض الفعلي عليها داخل التطبيق (v220)** — ميزة مطفأة تُرفض من الخادم، واشتراك منتهٍ يقفل التطبيق |"),

        ('على الخادم دوال جاهزة لفرض الميزات في معالجات الشركة:\n'
         '\n'
         '```python\n'
         'if not await _pwa_run(_integration_feature_on, "excel_export"):\n'
         '    return _pwa_err(403, "ميزة تصدير Excel غير مفعلة في اشتراكك.")\n'
         '```',
         '**الفرض الفعلي (v220)**: كل طلب PWA يمر عبر وسيط `_integration_gate_middleware`\n'
         'مسجَّل على تطبيقي الخادم (وضع الويبهوك ووضع الفحص الصحي معاً)، وبوت تلغرام\n'
         'يمر عبر بوابة `subscription_gate` (group=-3):\n'
         '\n'
         '| الحالة | ما يحدث فعلاً |\n'
         '|---|---|\n'
         '| ميزة مطفأة من اللوحة | الطلب يُرفض **من الخادم نفسه** (403) — التلاعب بالواجهة لا يجدي |\n'
         '| اشتراك منتهٍ | التطبيق مقفول كاملاً: المتصفح يرى صفحة «انتهى اشتراك هذا التطبيق»، والـAPI يعيد 403 — يبقى يعمل فقط: الدخول، الجلسة، `/health`، بوابة اللوحة، وتحديث APK — وبوت تلغرام يجيب برسالة الانتهاء فقط |\n'
         '| الحدود الرقمية | `max_workers` و`max_products` تُفحص عند كل إضافة عامل/سلعة |\n'
         '| بلا أي دفع سابق | كل شيء مفعّل — النسخة المستقلة القابلة للبيع تعمل كما هي |\n'
         '\n'
         'خريطة الفرض تغطي ميزات الكتالوج كاملة: عرض المخزون، تسجيل الدخول/الخروج،\n'
         'الطلبات، الزيت والقراءات، الحركة، التقارير، تصدير Excel، رفع الصور، نبض\n'
         'المخزون، الدخول بجوجل، إدارة العمال والسلف. الواجهة (pwa.html) تخفي الأقسام\n'
         'المطفأة وتعرض شريطاً عند اقتراب الانتهاء — لكن القرار دائماً على الخادم.\n'
         '\n'
         'الكاش قصير (15 ثانية) ويُبطل فوراً بعد أي دفع من اللوحة — أي أن مفتاحاً\n'
         'تُطفئه في اللوحة يتوقف خلال الطلب التالي مباشرة.'),

        ("## توزيع تطبيق الأندرويد (اختياري)",
         '## كيف تبيع أو تكتري نسخة (سير العمل الكامل)\n'
         '\n'
         '1. **انشر نسخة الزبون**: Blueprint على Render (خدمة + قاعدة PostgreSQL جديدة)\n'
         '   بتوكن بوت و`ADMIN_IDS` للزبون — النسخة تعمل مستقلة كاملة بلا لوحة.\n'
         '2. **أضف الشركة في اللوحة** (`leroi-control-panel`): الاسم + رابط الخدمة\n'
         '   + مفتاح التكامل (يُولَّد تلقائياً) — رابط القاعدة اختياري كاحتياط.\n'
         '3. **حدد الاشتراك**: تجريبي 14 يوماً للتجربة، أو شهري/سنوي/دائم + السعر.\n'
         '4. **اضغط «دفع الإعدادات»**: الصلاحيات والاشتراك يصلان التطبيق ويُطبَّقان فوراً.\n'
         '5. **التحكم بعد البيع/الكراء**: تشغيل/إطفاء أي ميزة لحظياً، رفع أو خفض الحدود،\n'
         '   وتمديد أو إيقاف الاشتراك — كل ذلك من اللوحة دون لمس كود الزبون.\n'
         '   انتهاء الاشتراك = قفل تلقائي للتطبيق مع صفحة تجديد للزبون.\n'
         '\n'
         '## توزيع تطبيق الأندرويد (اختياري)'),

        ("**بوابة التكامل v218 باقية** — هي آلية\nالربط الآمنة الوحيدة المقصودة.",
         "**بوابة التكامل v218 ووسيط الفرض v220 باقيان** — هما آلية\nالربط الآمنة الوحيدة المقصودة."),
    ]
    for i, (old, new) in enumerate(pairs, 1):
        assert src.count(old) == 1, "README: المرساة " + str(i) + " = " + str(src.count(old))
        src = src.replace(old, new)
    write(README, src)
    print("README.md: رُقّعت")


def main():
    patch_bot()
    patch_pwa()
    patch_readme()
    print("═══ رقعة v220 مكتملة ═══")


if __name__ == "__main__":
    main()
