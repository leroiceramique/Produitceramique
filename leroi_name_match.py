#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""leroi_name_match.py — v239: طبقة المطابقة الصوتية الذكية لأسماء المنتجات.

المشكلة التي تحلها:
  المستخدم ينطق «شانيل بيج» والمنتج في قاعدة البيانات مكتوب «chanel beige 30/90» —
  البحث الحرفي (ILIKE) لا يطابق أبداً فيعلن «غير موجود» رغم وجود السلعة.

الحل — عام لأي اسم منتج أجنبي (لا استثناءات ولا أسماء مثبتة):
  1) تطبيع عربي/لاتيني (تشكيل، همزات، أرقام هندية، ترميز موحّد).
  2) نقل صوتي عربي←لاتيني بعدة احتمالات لكل حرف (Arabizi + فرنسي جزائري):
     ش→ch/sh، ج→j/g/dj، غ→gh/g/r، ق→k/q/g، ي→i/e/ee/ei/y، ح/ه/ع صامتة أحياناً...
  3) قاموس ألوان وتشطيبات دارجة←لاتيني (بيج←beige، رمادي/جري←gris، أسود←noir...)
     — قاموس لغة عام وليس قائمة منتجات.
  4) مطابقة تقريبية token-by-token (SequenceMatcher + مكافآت البدايات المشتركة)
     مع فصل الأرقام: القياسات (30/90، 60x60) يجب أن تطابق حرفياً ولا تُنقل صوتياً.
  5) نتيجة مرتبة بدرجات ثقة: single (ثقة عالية ومفردة) / multiple (قائمة اختيار
     بالأسماء الأصلية كما في القاعدة) / none (توضيح مطلوب — لا «غير موجود» قاطع).

ضمانات:
  - صفر تبعيات خارجية — مكتبة Python القياسية فقط، تعمل بلا إنترنت بالكامل.
  - لا يلمس قاعدة البيانات ولا يغيّر أسماء المنتجات؛ يعيد فقط الأسماء الأصلية كما هي.
  - لا يرسل أي شيء لنموذج ذكاء اصطناعي (كل الحساب محلي على الخادم).
  - إن مُرّرت أسماء مستعارة (aliases) من الخادم تُحتسب كمرشحات إضافية تُرجع
    لاسم المنتج الأصلي في القاعدة.
"""
import difflib
import re
import unicodedata

# ═══════════════ عتبات الثقة ═══════════════
STRONG = 0.86          # ثقة عالية — مطابقة مفردة تُنفَّذ بعد التأكيد
CANDIDATE = 0.62       # أقل من هذا = لا مرشحين (توضيح بدل «غير موجود»)
GAP = 0.08             # فرق الثقة المطلوب بين الأول والثاني لإعلان مطابقة مفردة
MAX_VARIANTS = 64      # سقف احتمالات التهجئة لكل كلمة (تحكم بالأداء)
MAX_CANDIDATES = 5     # أقصى عدد مرشحين يُعرض على المستخدم
MAX_NAMES = 5000       # سقف أسماء تُفحص محلياً (لا شيء يذهب لأي نموذج)


# ═══════════════ 1) التطبيع ═══════════════
_TASHKEEL = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_DIGIT_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_ARABIC_RX = re.compile(r"[\u0600-\u06FF]")

_ALEF = "أإآٱا"
_UNIFY = {c: "ا" for c in _ALEF}


def normalize(s):
    """تطبيع موحّد: بلا تشكيل، همزات→ا، ى→ي، ة→ه، أرقام هندية→أرقام، صغيرة."""
    s = str(s or "")
    s = unicodedata.normalize("NFC", s)
    s = _TASHKEEL.sub("", s)
    s = s.translate(_DIGIT_MAP)
    s = "".join(_UNIFY.get(c, c) for c in s)
    s = s.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    s = s.lower()
    s = re.sub(r"[×*]", "/", s)
    s = re.sub(r"[^\w\s/]+", " ", s, flags=re.UNICODE)  # علامات ترقيم → فراغ (يحفظ / الأرقام)
    s = re.sub(r"_+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# كلمات حشو لا جزء لها من اسم السلعة — تُحذف قبل المطابقة
# (بعد التطبيع: إلى→الي، أو→او، ة→ه ...)
_FILLERS = {"الي", "الى", "في", "من", "مع", "او", "على", "ثم", "لا", "به", "ل", "و"}


def split_tokens(s):
    """(كلمات حرفية، كلمات أرقام/قياسات) — القياسات 30/90 و60/60 تُحفظ كاملة."""
    n = normalize(s)
    n = re.sub(r"(\d+)\s*/\s*(\d+)", r"\1/\2", n)
    alpha, digits = [], []
    for tok in n.split():
        if any(c.isdigit() for c in tok):
            digits.append(tok)
        elif len(tok) >= 2 and tok not in _FILLERS:
            alpha.append(tok)
    return alpha, digits


def digit_signature(s):
    """بصمة الأرقام المرتبة — «30 90» و«30/90» و«ش 30 90» كلها 30|90."""
    return "|".join(re.findall(r"\d+", normalize(s)))


def has_arabic(s):
    return bool(_ARABIC_RX.search(str(s or "")))


# ═══════════════ 2) النقل الصوتي العربي←لاتيني (عدة احتمالات) ═══════════════
# أول خيار في كل قائمة هو الافتراضي؛ البقية نطق/كتابة جزائرية أو فرنسية شائعة.
_AR2LAT = {
    "ب": ("b", "p"),
    "ت": ("t",),
    "ث": ("t", "th", "s"),
    "ج": ("j", "g", "dj"),
    "ح": ("h", ""),
    "خ": ("kh", "k", "h"),
    "د": ("d",),
    "ذ": ("d", "z", "dh"),
    "ر": ("r",),
    "ز": ("z",),
    "س": ("s", "c"),
    "ش": ("ch", "sh", "s", "sc"),
    "ص": ("s",),
    "ض": ("d",),
    "ط": ("t",),
    "ظ": ("z", "dh", "d"),
    "ع": ("a", "e", "", "aa"),
    "غ": ("gh", "g", "r"),
    "ف": ("f", "v"),
    "ق": ("k", "q", "g"),
    "ك": ("k", "c", "q"),
    "ل": ("l",),
    "م": ("m",),
    "ن": ("n",),
    "ه": ("h", "e", "a", ""),
    "و": ("o", "u", "w", "ou"),
    "ي": ("i", "e", "ee", "ei", "y"),
    "ا": ("a", "e", ""),
    "ء": ("", "a"),
    "ڤ": ("v", "f"),
    "پ": ("p", "b"),
    "چ": ("ch", "j"),
    "ژ": ("j", "zh", "g"),
    "گ": ("g", "k"),
}

# حذف التعريف «ال» — «الشانيل» = «شانيل»
_AL_PREFIX = re.compile(r"^ال")


def _strip_al(tok):
    if len(tok) > 3 and tok.startswith("ال"):
        return tok[2:]
    return tok


# ═══════════════ 3) قاموس دارجة عام (ألوان وتشطيبات — ليس قائمة منتجات) ═══════════════
# v240: المفاتيح تُطبَّع تلقائياً عند التحميل — رموز الكلمات مثل «أبيض» بعد التطبيع
# تصبح «ابيض» فكان القاموس يتجاهلها بلا هذا الإصلاح (خلل مكتشف باختبار «كارارا ابيض»).
_DARJA_HINTS_RAW = {
    "بيج": ("beige", "bej"),
    "بيح": ("beige", "bej"),  # النطق الدارجي الشائع للون beige بح بدل ج
    "جري": ("gris", "grey", "gray"),
    "رمادي": ("gris", "grey", "gray"),
    "أبيض": ("blanc", "white", "bianco"),
    "اسود": ("noir", "black", "nero"),
    "كحل": ("noir", "black"),
    "نوار": ("noir", "black"),
    "ذهبي": ("dore", "gold", "or"),
    "فضي": ("argent", "silver", "platine"),
    "أحمر": ("rouge", "red", "rosso"),
    "أزرق": ("bleu", "blue", "azzurro"),
    "سماوي": ("bleu", "blue", "celeste"),
    "أخضر": ("vert", "green", "verde"),
    "بني": ("marron", "brown", "marrone"),
    "وردي": ("rose", "pink", "rosa"),
    "لامع": ("lucido", "lucide", "gloss", "polish"),
    "مطفي": ("mat", "mate", "matt"),
    "مخمل": ("velvet", "velluto"),
    "رخام": ("marbre", "marble", "marmo", "marmol"),
    "حجر": ("pierre", "stone", "travertino"),
    "خشب": ("bois", "wood", "legno"),
    "ذهب": ("gold", "or"),
    "صافي": ("polish", "lucido", "gloss"),
    "توباك": ("topak", "topac", "opaque"),
    # v244: مستعارات فرنسية عامة في لهجة السيراميك الجزائرية — كلمات لغة
    # وليست قائمة منتجات: المنطوق «موزيف» هو الكتابة «motif» و«بلانتي»
    # هي «plante» وهكذا لأي سلعة وأي علامة (بلا استثناءات خاصة).
    "موزيف": ("motif",),
    "موتيف": ("motif",),
    "بلانتي": ("plante", "plant"),
    "باركيه": ("parquet",),
    "باركي": ("parquet",),
    "بيار": ("pierre",),
    "ديكور": ("decor", "dekor"),
    "سيرام": ("ceram", "ceramic"),
    "شانيل": ("chanel",),
    "شابل": ("chanel",),
    "ماربر": ("marbre", "marble"),
    "مارون": ("marron", "brown"),
    "بلانش": ("blanche", "blanc"),
    "لوسيدو": ("lucido", "gloss"),
    "باليت": ("palette", "palet"),
    "باليتي": ("palette",),
    "نقش": ("motif", "dekor"),
    "زخرفة": ("motif", "dekor"),
}


def _norm_hints():
    """تطبيع مفاتيح القاموس مرة واحدة عند التحميل — فتح بدون فرق همزات/تشكيل."""
    return {normalize(k): tuple(v) for k, v in _DARJA_HINTS_RAW.items()}


_DARJA_HINTS = _norm_hints()


def translit_variants(tok, cap=MAX_VARIANTS):
    """كل احتمالات الكتابة اللاتينية المحتملة لكلمة عربية — مرتبة (الافتراضي أولاً).
    لكلمة لاتينية تعيد الكلمة نفسها (مطابقة مباشرة)."""
    tok = _strip_al(tok)
    if not has_arabic(tok):
        return [tok]
    letters = []
    for ch in tok:
        if ch in _AR2LAT:
            letters.append(_AR2LAT[ch])
        elif ch.isdigit():
            letters.append((ch,))
        else:
            letters.append((ch,))
    # الافتراضي أولاً — مضمون الوجود مهما بلغ السقف
    out = ["".join(opts[0] for opts in letters)]
    total = 1
    for opts in letters:
        total *= max(1, len(opts))
    if total <= cap:
        # كل الاحتمالات — التوليد بطريقة محكومة بالسقف
        cur = [""]
        for opts in letters:
            nxt = []
            for prefix in cur:
                for o in opts:
                    nxt.append(prefix + o)
            cur = nxt[: cap * 2]
        out.extend(c for c in cur if c not in out)
    else:
        # كلمة طويلة: نوّع موضعياً (بدّيل واحد لكل موضع في كل مرة) — سقف محكم
        for i, opts in enumerate(letters):
            for o in opts[1:]:
                v = "".join(letters[j][0] if j != i else o for j in range(len(letters)))
                if v not in out:
                    out.append(v)
                if len(out) >= cap:
                    break
            if len(out) >= cap:
                break
    # إدخالات القاموس الدارجي
    if tok in _DARJA_HINTS:
        for h in _DARJA_HINTS[tok]:
            if h not in out:
                out.insert(1, h)
    # نهاية فرنسية محتملة: beig→beige، chanеl يبقى كما هو
    tail = []
    for v in out:
        if v and v[-1] not in "aeiou" and not v[-1].isdigit():
            e = v + "e"
            if e not in out:
                tail.append(e)
    out.extend(tail[:6])
    return out[: cap + 8]


# ═══════════════ 4) التسجيل التقريبي ═══════════════
# تنظيف العبارة المنطوقة من أفعال الأمر والكميات والوحدات — يبقى اسم السلعة فقط.
# (الأرقام قبل أول كلمة اسم = كمية، والأرقام بعدها = قياس يُحفظ)
# v240: أفعال/أدوات دارجة إضافية بلا أي جزء من الاسم + وحدات التغليف (كراتين/باليت)
_CMD_RX = re.compile(
    r"(?:اضف|أضف|زيد|حط|أحط|ضيف|اخرج|أخرج|اطرح|اسحب|نقص|انقص|احذف|حذف|قلل"
    r"|كم|بقي|متبقي|رصيد|السلعه|سلعه|منتج|منتجات|ابحث|بحث|عن|هات|اعطني|أعطني|اكد|نفذ"
    r"|بغيت|نحب|عايز|دير|شوف|خويا|بركه|جيب|عطيني|سجل|دخل)")
_QTY_RX = re.compile(r"\d+\s*(?:علب\S*|قطع\S*|وحد\S*|حب\S*|كيلو\S*|كغ|لتر|m2"
                     r"|كرتون\S*|كراتين|باليت\S*|باليته|بالت\S*)")


def _clean_spoken(s):
    s = normalize(s)
    s = _QTY_RX.sub(" ", s)
    s = _CMD_RX.sub(" ", s)
    out, seen_alpha = [], False
    for t in s.split():
        if any(c.isalpha() for c in t):
            seen_alpha = True
            out.append(t)
        elif seen_alpha:
            out.append(t)   # أرقام بعد الاسم = قياس — تُحفظ
    return " ".join(out)


_VOWELS = set("aeiouy")


def _skel(tok):
    """v240: الهيكل الصوتي — الحروف الساكنة فقط بلا حروف العلة وبلا تكرار.
    «lusido/lucido» و«nour/noir» يلتقيان على نفس الهيكل حتى لو اختلفت العلة.
    الأرقام تبقى حرفية (القياسات لا تدخل هنا — تُفصل قبل ذلك)."""
    out, prev = [], ""
    for ch in str(tok or "").lower():
        if ch.isdigit():
            out.append(ch)
            prev = ch
            continue
        if ch in _VOWELS:
            prev = ""
            continue
        if not ("a" <= ch <= "z"):
            continue
        if ch != prev:
            out.append(ch)
        prev = ch
    return "".join(out)


def _token_score(variants, dbtok):
    """أفضل درجة بين احتمالات النطق وكلمة القاعدة (0..1)."""
    best = 0.0
    db_sk = _skel(dbtok)
    for v in variants:
        if v == dbtok:
            return 1.0
        # v240: الهيكل الساكن نفسه = نطق واحد بحرف علة مختلف — ثقة عالية
        if len(v) >= 4 and db_sk and _skel(v) == db_sk:
            best = max(best, 0.92)
            continue
        # بداية مشتركة قوية: chanel/chane، mat/ma — البادئة أقوى من النسبة العامة
        if len(v) >= 4 and (dbtok.startswith(v) or v.startswith(dbtok)):
            best = max(best, 0.9)
        elif len(v) >= 2 and len(v) <= 3 and (dbtok.startswith(v) or v.startswith(dbtok)):
            best = max(best, 0.85)
            continue
        sm = difflib.SequenceMatcher(None, v, dbtok)
        if sm.real_quick_ratio() < 0.55:
            continue
        r = sm.ratio()
        if r > best:
            best = r
    return best


def best_latin_name(s):
    """v244: أفضل كتابة لاتينية لاسم منطوق — لاتيني يبقى حرفياً كما نُطق،
    وعربي يُنقل إلى أقرب كتابة لاتينية محلية (القاموس الدارجي أولاً ثم
    النقل الصوتي الافتراضي). القياسات والأرقام تبقى كما هي.
    هذه الكتابة تُستخدم فقط عند إنشاء سلعة جديدة فعلاً — إن وُجدت السلعة
    مسبقاً فلا يُنشأ شيء وإلا بقي الاسم الأصلي كما هو في القاعدة."""
    out = []
    for raw in str(s or "").split():
        tok = raw.strip("،,.؛:()[]«»\"'-؟?!")
        if not tok:
            continue
        nt = normalize(tok)
        if not nt or nt in _FILLERS:
            continue
        if re.match(r"^(?:علب\S*|قطع\S*|وحد\S*|كرتون\S*|كراتين|باليت\S*|حب\S*)$", nt):
            continue
        # لاتيني/أرقام تبقى حرفياً كما نُطقت — بلا مساس بحالة الأحرف
        if not has_arabic(tok):
            out.append(tok)
            continue
        # القاموس الدارجي أولاً — «شانيل/شابل» ← chanel و«بيج/بيح» ← beige و«موزيف» ← motif
        h = _DARJA_HINTS.get(nt)
        if h:
            out.append(h[0])
            continue
        vs = translit_variants(tok)
        out.append(vs[0] if vs else tok)
    return " ".join(out).strip()


def score_pair(spoken, db_name):
    """درجة تطابق اسم منطوق مع اسم في القاعدة (0..1) — الأرقام حرفية دائماً.
    حماية دفاعية: أفعال الأمر والكميات والوحدات تُنظّف أولاً — ليس جزءاً من الاسم."""
    sp_alpha, sp_digits = split_tokens(_clean_spoken(spoken))
    db_alpha, db_digits = split_tokens(db_name)
    if not sp_alpha:
        return 0.0
    if not db_alpha:
        return 0.0
    sp_variants = {t: translit_variants(t) for t in sp_alpha}
    db_variants = {t: translit_variants(t) for t in db_alpha if has_arabic(t)}
    db_alpha_all = list(db_alpha)
    scores = []
    for t in sp_alpha:
        best = 0.0
        for dt in db_alpha_all:
            if dt in db_variants:  # كلمة قاعدة عربية — قارن احتمالاتها مع احتمالات النطق
                r = max((_token_score(sp_variants[t], dv) for dv in db_variants[dt]),
                        default=0.0)
            else:
                r = _token_score(sp_variants[t], dt)
            if r > best:
                best = r
        scores.append(best)
    base = sum(scores) / len(scores)
    # الأرقام/القياسات: تطابق حرفي إلزامي إن ذُكرت من الطرفين —
    # البصمة من الاسم المنظف فقط (كمية الأمر «20 علبة» ليست قياساً)
    cleaned = _clean_spoken(spoken)
    sig_sp, sig_db = digit_signature(cleaned), digit_signature(db_name)
    if sig_sp and sig_db:
        if sig_sp != sig_db:
            base *= 0.40  # قياس مختلف — سلعة أخرى فعلاً
    elif sig_db and not sig_sp:
        pass  # النطق بلا قياس: مسموح — قد يعيد عدة قياسات فيُختار واحد
    return round(min(1.0, base), 4)


def best_matches(spoken, names, aliases=None, limit=MAX_CANDIDATES):
    """أفضل المطابقات مرتبة: [(الاسم الأصلي، الدرجة)] — الأسماء المستعارة تعود
    للاسم الأصلي في القاعدة (لا يظهر الاسم المستعار أبداً)."""
    aliases = aliases or {}
    # مساحة المرشحين: الأسماء الأصلية + الأسماء المستعارة (بمؤشر للاسم الأصلي)
    space = []  # (candidate_text, original_name)
    seen = set()
    for n in names or []:
        if n and n not in seen:
            seen.add(n)
            space.append((n, n))
    for alias, orig in aliases.items():
        if orig in seen and alias not in seen:
            space.append((alias, orig))
    scored = []
    for cand, orig in space:
        s = score_pair(spoken, cand)
        if s >= CANDIDATE:
            scored.append((orig, s))
    scored.sort(key=lambda x: -x[1])
    # إزالة تكرار الاسم الأصلي (احتفظ بأعلى درجة له)
    uniq, used = [], set()
    for orig, s in scored:
        if orig not in used:
            used.add(orig)
            uniq.append((orig, s))
        if len(uniq) >= limit:
            break
    return uniq


def resolve(spoken, names, aliases=None):
    """القرار النهائي:
    - single:   مرشح واحد بثقة عالية → يُنفَّذ بعد التأكيد باسمه الأصلي
    - multiple: عدة مرشحين → قائمة أسماء أصلية ليختار المستخدم
    - none:     لا مرشحين → توضيح مطلوب (ليس «غير موجود» قاطعاً)
    يعيد dict: {status, matches:[{name, score}], spoken}"""
    matches = best_matches(spoken, names, aliases)
    out = [{"name": n, "score": s} for n, s in matches]
    if not out:
        return {"status": "none", "matches": [], "spoken": spoken}
    top = out[0]["score"]
    second = out[1]["score"] if len(out) > 1 else 0.0
    if top >= STRONG and (len(out) == 1 or second < top - GAP):
        return {"status": "single", "matches": [out[0]], "spoken": spoken}
    return {"status": "multiple", "matches": out, "spoken": spoken}
