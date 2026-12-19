#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""leroi_ai_v248_patch.py — ترقيع الوكيل v248: القواعد أولاً + إعدادات المحادثة وسجلها.
══════════════════════════════════════════════════════════════════
يُحمَّل من نهاية leroi_companion.py ويُطبَّق على وحدة leroi_ai المحمَّلة فعلياً
على الخادم (v247) — يعيد القواعد أولاً في أوامر المخزون (القضاء على مهلة
الوكيل timeout)، وإصلاح تلوث اسم السلعة بكلمة palette، وشفافية التأكيد،
وتطبيع الأرقام العربية، ومسارات إعدادات المحادثة وسجلها القابل للتنزيل،
وحقن بطاقة «محادثة Le Roi AI» في صفحة الإعدادات (تظهر في الويب وتطبيق
الأندرويد معاً — نفس الصفحة يخدمها الخادم لكل منهما).

يتوقف تلقائياً إذا كان ملف leroi_ai.py على الخادم v248+ (الملف النظيف) —
بلا تكرار ولا تعارض. فشل الترقيع لا يوقف الوكيل ولا التطبيق أبداً:
كل خطوة محمية بـ try/except وفق فلسفة المشروع نفسها.
══════════════════════════════════════════════════════════════════"""
import asyncio
import json
import logging
import os
import re
import sys
import time

_LOG = logging.getLogger("leroi_v248_patch")
MARK = "[LEROI-V248]"
V248_HTML_MARKER = "<!-- LEROI-V248-CHAT -->"

_ROUTES_DONE = False


def _la():
    return sys.modules.get("leroi_ai")


# ═══════════════ 1) إعدادات المحادثة ═══════════════
def _make_settings(la):
    def _settings_flag(key, default="1"):
        return str(la._get_setting(key, default)).strip().lower() not in ("0", "false", "no")

    def _rules_first_on():
        return _settings_flag("leroi_ai.rules_first", "1")

    def _learn_on():
        return _settings_flag("leroi_ai.learn_from_chat", "1")

    def _save_log_on():
        return _settings_flag("leroi_ai.save_chat_log", "1")

    def _msg_budget():
        try:
            env_v = os.getenv("LEROI_AI_MSG_BUDGET", "").strip()
            base = float(env_v) if env_v else 25.0
            cfg_v = float(la.CFG.get("msg_budget") or 0)
            if 0 < cfg_v < base:
                base = cfg_v
            v = float(la._get_setting("leroi_ai.msg_budget", base))
        except (TypeError, ValueError):
            v = float(la.CFG.get("msg_budget") or 25)
        if v > 120.0:
            v = 120.0
        if v <= 0:
            v = 25.0
        return v

    def _chat_settings_public():
        has_llm = bool(la.CFG.get("key") or la.CFG.get("gemini_key") or la.CFG.get("groq_key"))
        return {"rules_first": _rules_first_on(), "msg_budget": int(_msg_budget()),
                "learn_from_chat": _learn_on(), "save_chat_log": _save_log_on(),
                "write_enabled": bool(la.CFG.get("write_enabled")),
                "engine": "llm" if has_llm else "local",
                "version": str(getattr(la, "AGENT_VERSION", "?")) + "+p248"}

    return {"rules_first": _rules_first_on, "learn": _learn_on,
            "save_log": _save_log_on, "budget": _msg_budget, "public": _chat_settings_public}


# ═══════════════ 2) بوابة «القواعد أولاً» — أوامر المخزون المعروفة فقط ═══════════════
_RX_RQTY = re.compile(r"كم\s+بقي|كم\s+متبقي|كم\s+عندنا|كم\s+الكمية|الرصيد|رصيد\s+السلع", re.I)
_RX_RLOW = re.compile(r"نواقص|الناقص|منخفض|نفاد|قاربت|السلع\s+الضعيف", re.I)
_RX_RMOVE = re.compile(r"سجل\s+الحرك[ةه]|حركات\s+السلع|حركة\s+المخزون|ملخص\s+(?:الحرك[ةه]|المخزون)|الإخراجات|الاخراجات|الإضافات", re.I)
_RX_RPEND = re.compile(r"الطلبات?\s+المعلق[ةه]?|طلبات?\s+معلق[ةه]?")
_RX_RAUDIT = re.compile(r"تدقيق|من\s+نفذ|من\s+قام|أحداث|احداث", re.I)
_RX_RSTAT = re.compile(r"حالة\s+النظام|صحة\s+النظام", re.I)
_RX_RINVOICE = re.compile(r"فاتورة|فواتير", re.I)
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _rules_owns(t):
    """كاشف محافظ: أمر مخزون معروف = تنفيذ محلي فوري بلا انتظار النموذج."""
    la = _la()
    if la is None:
        return False
    s = str(t or "").strip()
    if not s or la._RX_STOPW.search(s):
        return False
    if la._RX_PALU.search(s):
        return True
    if re.search(la._ADD_VB, s) or re.search(la._OUT_VB, s):
        return True
    if re.search(r"سلع[ةه]\s*جديد[ةه]?", s):
        return True
    if (la._RX_HELP.search(s) or la._RX_UNDO.search(s) or la._RX_UNDO_ID.search(s)
            or la._RX_ARCH.search(s) or la._RX_RESTORE.search(s) or la._RX_EDPRICE.search(s)
            or la._RX_EDNAME.search(s) or la._RX_EDOTHER.search(s) or la._RX_RECON.search(s)
            or la._RX_DISMISS.search(s) or la._RX_DECIDE.search(s) or la._RX_SUPPLY.search(s)
            or la._RX_CONFLICTS.search(s) or la._RX_WORKERS.search(s) or la._RX_INVOICE.search(s)
            or la._RX_LASTMOVE.search(s)):
        return True
    if "تقرير" in s:
        return True
    return bool(_RX_RQTY.search(s) or _RX_RLOW.search(s) or _RX_RMOVE.search(s)
                or _RX_RPEND.search(s) or _RX_RAUDIT.search(s)
                or _RX_RSTAT.search(s) or _RX_RINVOICE.search(s))


# ═══════════════ 3) تحليل السلعة الجديدة v248 — كلمة palette لا تدخل الاسم ═══════════════
def _parse_add_product_v248(la, t):
    m = re.search(la._ADD_VB + r"\s*(?:سلع[ةه]|منتج)\s*(?:جديد[ةه]?)?\s*(?:اسمها|اسمه|باسم)?\s*(.*)$", t)
    if not m:
        return None
    raw = m.group(1)
    rest = la._clean_name(raw)
    mpal = (re.search(r"كمية\s*(\d+)\s*(?:palette|pallets?|باليت|بلات)", raw, re.I)
            or la._RX_PALU.search(raw))
    pal_qty = int(mpal.group(1)) if mpal else 0
    mq = re.search(r"كمية\s*(\d+)", raw) or re.search(r"(\d+)\s*(?:" + la._UNITS + r")", raw)
    qty = int(mq.group(1)) if mq else 0
    if pal_qty:
        qty = 0
        # v248: انزع عبارة الـ palette بأمان — رقم الكمية المنطوق فقط ثم الكلمة
        # الرمولة، بدون أكل أرقام القياس داخل الاسم (60/120 مثلاً).
        rest = re.sub(r"(?:كمية\s*)?%d\s*(?:palette|pallets?|باليت|بلات)" % int(pal_qty),
                      " ", rest or "", flags=re.I)
        rest = re.sub(r"(?:^|\s)(?:palette|pallets?|باليت|بلات)(?=\s|$)",
                      " ", rest or "", flags=re.I)
        rest = re.sub(r"\s+", " ", rest or "").strip(" ؟؟.،!«»\"'-:")
    mc = re.search(r"ف[ئى]ة\s+(\S+)", t)
    cat = mc.group(1) if mc else ""
    if rest and cat:
        rest = " ".join(x for x in rest.split() if x.lower() != cat.lower()).strip()
    elif rest:
        cat, rest = la._split_category(rest)
    return {"name": rest, "qty": qty, "cat": cat, "pal_qty": pal_qty}


# ═══════════════ 4) بوابات التعلم وحفظ السجل + شفافية التأكيد + مهلة النموذج ═══════════════
def _wrap_gates(la, S):
    orig_add_msg = la._db_add_msg

    def _db_add_msg_v248(conv_id, role, content, tool_name=None, tin=0, tout=0):
        if not S["save_log"]():
            return
        return orig_add_msg(conv_id, role, content, tool_name=tool_name, tin=tin, tout=tout)

    la._db_add_msg = _db_add_msg_v248

    orig_remember = la._remember_correction

    def _remember_correction_v248(uid, spoken, actual, scope="product", source="pick"):
        if not S["learn"]():
            return
        return orig_remember(uid, spoken, actual, scope=scope, source=source)

    la._remember_correction = _remember_correction_v248

    orig_llm = la._llm

    async def _llm_v248(messages, tools):
        saved = la.CFG.get("msg_budget")
        la.CFG["msg_budget"] = S["budget"]()
        try:
            return await orig_llm(messages, tools)
        finally:
            if saved is None:
                la.CFG.pop("msg_budget", None)
            else:
                la.CFG["msg_budget"] = saved

    la._llm = _llm_v248

    # v248: شفافية التأكيد — كمية palette في السلعة الجديدة تُعرض صراحة
    async def _local_write_confirm_v248(tool, args, user, label="", extra=None):
        res = await la._safe_tool(tool, args, user)
        if not res.get("need_confirm"):
            return la._fmt_write_result(res), [tool]
        la._PENDING[user.get("id") or 0] = {"kind": "confirm", "tool": tool,
                                            "args": args, "ts": time.time(), "label": label,
                                            "extra": dict(extra or {})}
        ask = "قل: نعم للتنفيذ — أو قل: إلغاء (ويمكن كتابتها)."
        if tool == "agent_stock_move":
            _pu_txt = int((args or {}).get("palette_units") or 0)
            _qty_line = ("%s palette — تُسجّل علباً بمعامل السلعة المحفوظ (العلب = palette × المعامل)" % _pu_txt) \
                if _pu_txt else str(args.get("quantity"))
            return ("تأكيد قبل التنفيذ:\n• السلعة: %s\n• الاتجاه: %s\n• الكمية: %s\n"
                    "%s"
                    % (label or args.get("product_id"),
                       "إضافة" if str(args.get("direction")) == "in" else "إخراج",
                       _qty_line, ask), [tool])
        if tool == "agent_add_product":
            cat = str(args.get("category") or "").strip()
            _pqx = int((extra or {}).get("pal_qty") or 0)
            _qty_line = ("%s palette — تُسأل عن معامل الـ palette بعد الإنشاء "
                         "(لا تسجيل علباً أبداً)" % _pqx) if _pqx else str(args.get("quantity") or 0)
            return ("تأكيد قبل التنفيذ:\n• سلعة جديدة: %s%s\n• الكمية الابتدائية: %s\n"
                    "%s"
                    % (args.get("name"),
                       (" — الفئة: %s" % cat) if cat else "",
                       _qty_line, ask), [tool])
        return ("تأكيد قبل التنفيذ:\n• %s\n%s" % (label or tool, ask), [tool])

    la._local_write_confirm = _local_write_confirm_v248


# ═══════════════ 5) دورة الرسالة v248 — القواعد أولاً ═══════════════
def _make_handle_message_core(la, S):
    async def _handle_message_core_v248(user, text, conv_id=None):
        """نسخة v248 من دورة v247 — كل المراجع ديناميكية عبر الوحدة الأصلية.
        الجديد: تطبيع الأرقام العربية + القواعد أولاً للأوامر المعروفة +
        تنظيف كلمة palette من اسم السلعة في مسار النموذج."""
        bot = la._bot()
        if not la._throttle_ok(user.get("id") or 0):
            raise la.AgentError("طلبات كثيرة جداً — انتظر دقيقة ثم أعد المحاولة.")
        gate = await la._run_soft(bot, la._budget_ok, user.get("id") or 0, default=(True, ""))
        ok, why = gate if isinstance(gate, tuple) and len(gate) == 2 else (True, "")
        if not ok:
            raise la.AgentError(why)
        text = str(text or "").translate(_AR_DIGITS)
        text = la.clean_text(text, 2000)
        if not text:
            raise la.AgentError("الرسالة فارغة")
        uid = user.get("id") or 0
        conv_id = await la._run_soft(bot, la._db_get_or_create_conv, uid, conv_id, default=None, reseed=True)
        if conv_id:
            await la._run_soft(bot, la._db_add_msg, conv_id, "user", text)
        used_tools, engine, tin_all, tout_all = [], "llm", 0, 0
        used_model, used_prov = la.CFG["model"], ""
        if engine == "llm":
            try:
                quick = await la._pending_intercept(text, user)
            except Exception as _pe:
                _LOG.warning("%s pending intercept failed (continue normal): %r", MARK, _pe)
                quick = None
            if quick:
                reply = quick["reply"]
                used_tools.extend([t for t in quick.get("tools", []) if t])
                if conv_id:
                    await la._run_soft(bot, la._db_add_msg, conv_id, "agent", reply)
                    await la._run_soft(bot, la._db_usage_log, uid, conv_id, used_model,
                                       "local", 0, 0)
                    await la._run_soft(bot, la._db_touch_conv, conv_id)
                return {"reply": reply, "conversation_id": conv_id or 0, "tools": used_tools,
                        "engine": "local", "provider": used_prov, "model": used_model,
                        "tokens": {"in": 0, "out": 0}}
            try:
                quick2 = await la._agent_mgmt_intercept(text, user)
            except Exception as _me:
                _LOG.warning("%s mgmt intercept failed (continue normal): %r", MARK, _me)
                quick2 = None
            if quick2:
                reply = quick2["reply"]
                used_tools.extend([t for t in quick2.get("tools", []) if t])
                if conv_id:
                    await la._run_soft(bot, la._db_add_msg, conv_id, "agent", reply)
                    await la._run_soft(bot, la._db_touch_conv, conv_id)
                return {"reply": reply, "conversation_id": conv_id or 0, "tools": used_tools,
                        "engine": "local", "provider": used_prov, "model": used_model,
                        "tokens": {"in": 0, "out": 0}}
            # ═══ v248: القواعد أولاً — أمر مخزون معروف يُنفَّذ محلياً فوراً ═══
            if S["rules_first"]() and _rules_owns(text):
                loc_reply, loc_tools = None, []
                try:
                    loc_reply, loc_tools = await la._local_engine(text, user)
                    loc_tools = [x for x in (loc_tools or []) if x]
                except Exception as _re:
                    _LOG.warning("%s rules-first crashed → model path: %r", MARK, _re)
                if loc_reply:
                    _declined = False
                    try:
                        if not loc_tools:
                            _help_txt = await la._rule_help()
                            if loc_reply == _help_txt or "أي سلعة تقصد؟" in loc_reply:
                                _declined = True
                    except Exception:
                        _declined = False
                    if not _declined:
                        if conv_id:
                            await la._run_soft(bot, la._db_add_msg, conv_id, "agent", loc_reply)
                            await la._run_soft(bot, la._db_usage_log, uid, conv_id, used_model,
                                               "local", 0, 0)
                            await la._run_soft(bot, la._db_touch_conv, conv_id)
                        return {"reply": loc_reply, "conversation_id": conv_id or 0,
                                "tools": used_tools + loc_tools, "engine": "local",
                                "provider": "rules-first", "model": used_model,
                                "tokens": {"in": 0, "out": 0}}
        msgs = [{"role": "system", "content": la._system_prompt(user)}]
        hist = await la._run_soft(bot, la._db_history, conv_id, la.CFG["hist_msgs"], default=[]) if conv_id else []
        for h in hist or []:
            role = h["role"] if h["role"] in ("user", "assistant", "tool") else "assistant"
            msgs.append({"role": "assistant" if role == "agent" else role,
                         "content": la.mask_secrets(str(h["content"])[:800])})
        if not la.CFG["key"]:
            engine = "local"
        for _round in range(max(1, int(la.CFG["max_rounds"]))):
            if engine == "local":
                reply, tools_used = await la._local_engine(text, user)
                used_tools.extend(tools_used)
                break
            try:
                msg, usage = await la._llm(msgs, la.tool_specs_for_llm())
                used_model = la._LAST_PROVIDER.get("model") or la.CFG["model"]
                used_prov = la._LAST_PROVIDER.get("name") or la.CFG["provider"]
            except Exception as e:
                _LOG.warning("%s llm fallback to rules: %s %r", MARK, type(e).__name__, e)
                engine = "local"
                reply, tools_used = await la._local_engine(text, user)
                used_tools.extend(tools_used)
                break
            tin_all += int(usage.get("prompt_tokens") or len(json.dumps(msgs, ensure_ascii=False)) // 4)
            tout_all += int(usage.get("completion_tokens") or len(str(msg.get("content") or "")) // 4)
            calls = msg.get("tool_calls") or []
            if not calls:
                alt = la._parse_content_tool(msg)
                calls = [alt] if alt else []
            if not calls:
                reply = la.mask_secrets(str(msg.get("content") or "…")).strip()
                break
            msgs.append({"role": "assistant", "content": msg.get("content") or "",
                         "tool_calls": calls})
            _pal_ask = None
            for call in calls[:3]:
                fname = str((call.get("function") or {}).get("name") or "")
                try:
                    fargs = json.loads((call.get("function") or {}).get("arguments") or "{}")
                except ValueError:
                    fargs = {}
                _pq_txt = 0
                if isinstance(fargs, dict):
                    if fname == "agent_stock_move" and str(fargs.get("direction") or "").strip().lower() \
                            in ("in", "add", "إضافة", "اضافة"):
                        _mpu3 = la._RX_PALU.search(text or "")
                        if _mpu3:
                            try:
                                _pu_txt = int(_mpu3.group(1))
                            except ValueError:
                                _pu_txt = 0
                            if _pu_txt > 0:
                                fargs["palette_units"] = _pu_txt
                                fargs["quantity"] = _pu_txt
                                fargs["reason"] = "توريد %s palette عبر Le Roi AI" % _pu_txt
                    if fname == "agent_add_product":
                        _mpq3 = (re.search(r"كمية\s*(\d+)\s*(?:palette|pallets?|باليت|بلات)",
                                           text or "", re.I) or la._RX_PALU.search(text or ""))
                        if _mpq3:
                            try:
                                _pq_txt = int(_mpq3.group(1))
                            except ValueError:
                                _pq_txt = 0
                        if _pq_txt > 0:
                            fargs["quantity"] = 0
                            # v248: كلمة palette لا تدخل اسم السلعة إطلاقاً
                            fargs["name"] = re.sub(r"\s+", " ",
                                                   re.sub(r"(?:^|\s)(?:palette|pallets?|باليت|بلات)(?=\s|$)", " ",
                                                          str(fargs.get("name") or ""), flags=re.I)).strip()
                try:
                    res = await la._safe_tool(fname, fargs, user)
                except Exception as e:
                    _LOG.warning("%s tool %s crashed: %r", MARK, fname, e)
                    res = {"ok": False, "error": "تعذر تنفيذ العملية على قاعدة البيانات"}
                res_s = la.mask_secrets(json.dumps(res, ensure_ascii=False, default=str))[:1200]
                used_tools.append(fname)
                msgs.append({"role": "tool", "tool_call_id": call.get("id") or "t",
                             "content": res_s})
                if conv_id:
                    await la._run_soft(bot, la._db_add_msg, conv_id, "tool", res_s, tool_name=fname)
                if res.get("need_palette_factor") and _pal_ask is None:
                    _pal_ask = dict(res)
                if _pq_txt > 0 and fname == "agent_add_product" and res.get("ok"):
                    _prow = res.get("product") if isinstance(res.get("product"), dict) else {}
                    _pid = int(_prow.get("id") or 0)
                    if _pid:
                        la._pal_factor_store(uid, _pid, str(fargs.get("name") or ""), _pq_txt)
                        _pal_ask = {"reply": la._pal_factor_reply(str(fargs.get("name") or ""), _pq_txt)}
            if _pal_ask is not None:
                if _pal_ask.get("reply"):
                    reply = _pal_ask["reply"]
                else:
                    la._pal_factor_store(uid, _pal_ask.get("product_id") or 0,
                                         _pal_ask.get("product_name") or "",
                                         _pal_ask.get("palette_units") or 1)
                    reply = la._pal_factor_reply(_pal_ask.get("product_name"),
                                                 _pal_ask.get("palette_units") or 1)
                break
        else:
            reply = "توقفت دورة المعالجة بعد عدة خطوات دون رد نهائي — جرّب تبسيط الطلب."
        if not reply:
            reply = "لم أستطع إعداد رد — جرّب إعادة الصياغة."
        if conv_id:
            await la._run_soft(bot, la._db_add_msg, conv_id, "agent", reply)
            await la._run_soft(bot, la._db_usage_log, uid, conv_id, used_model,
                               "chat" if engine == "llm" else "local", tin_all, tout_all)
            await la._run_soft(bot, la._db_touch_conv, conv_id)
        return {"reply": reply, "conversation_id": conv_id or 0, "tools": used_tools,
                "engine": engine, "provider": used_prov, "model": used_model,
                "tokens": {"in": tin_all, "out": tout_all}}

    return _handle_message_core_v248


# ═══════════════ 6) مسارات إعدادات المحادثة وسجلها ═══════════════
def _make_endpoints(la, S):
    from aiohttp import web

    async def _h_chat_settings(request):
        e = la._guard_enabled()
        if e:
            return e
        user, err = await la._auth(request)
        if err:
            return err
        return la._json({"ok": True, "settings": S["public"]()})

    async def _h_chat_settings_save(request):
        e = la._guard_enabled()
        if e:
            return e
        user, err = await la._auth(request, owner=True)
        if err:
            return err
        try:
            body = await request.json()
        except Exception:
            return la._json({"error": "جسم الطلب ليس JSON صالحاً"}, 400)
        if not isinstance(body, dict):
            return la._json({"error": "جسم الطلب يجب أن يكون كائن JSON"}, 400)

        def _flag(name, val):
            la._x("INSERT INTO app_settings (key, value) VALUES (%s, %s) "
                  "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                  (name, "1" if val else "0"))

        changed = []
        try:
            if "rules_first" in body:
                _flag("leroi_ai.rules_first", bool(body["rules_first"]))
                changed.append("rules_first")
            if "learn_from_chat" in body:
                _flag("leroi_ai.learn_from_chat", bool(body["learn_from_chat"]))
                changed.append("learn_from_chat")
            if "save_chat_log" in body:
                _flag("leroi_ai.save_chat_log", bool(body["save_chat_log"]))
                changed.append("save_chat_log")
            if "msg_budget" in body:
                v = max(10, min(120, int(body["msg_budget"])))
                la._x("INSERT INTO app_settings (key, value) VALUES (%s, %s) "
                      "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                      ("leroi_ai.msg_budget", str(v)))
                changed.append("msg_budget")
        except (TypeError, ValueError) as ex:
            return la._json({"error": "قيمة غير صالحة: %s" % ex}, 400)
        la._SET_CACHE["v"] = 0.0
        return la._json({"ok": True, "settings": S["public"](), "changed": changed})

    async def _h_chat_export(request):
        e = la._guard_enabled()
        if e:
            return e
        user, err = await la._auth(request)
        if err:
            return err
        uid = user.get("id") or 0
        cid = (request.query.get("cid") or "").strip()
        if cid:
            row = la._q("SELECT id, user_id, title, status, "
                        "to_char(created_at AT TIME ZONE 'Africa/Algiers', "
                        "'YYYY-MM-DD HH24:MI') AS ts FROM agent_conversations WHERE id = %s",
                        (cid,), fetch="one")
            if not row or (row["user_id"] != uid and not la._is_owner_level(user)):
                return la._json({"error": "المحادثة غير موجودة أو ليست لك"}, 403)
            convs = [row]
        else:
            convs = la._q("SELECT id, user_id, title, status, "
                          "to_char(created_at AT TIME ZONE 'Africa/Algiers', "
                          "'YYYY-MM-DD HH24:MI') AS ts FROM agent_conversations "
                          "WHERE user_id = %s ORDER BY last_at DESC LIMIT 50",
                          (uid,), fetch="all") or []
        groups = []
        for c in convs:
            msgs = la._q("SELECT role, content, tool_name, "
                         "to_char(created_at AT TIME ZONE 'Africa/Algiers', "
                         "'YYYY-MM-DD HH24:MI') AS ts FROM agent_messages "
                         "WHERE conversation_id = %s ORDER BY id ASC",
                         (c["id"],), fetch="all") or []
            groups.append({"conv": dict(c), "messages": msgs})
        fmt = (request.query.get("format") or "txt").lower()
        stamp = time.strftime("%Y%m%d-%H%M")
        fname = "leroi-chat-%s-%s" % (cid if cid else "all", stamp)
        if fmt == "json":
            body = json.dumps({"ok": True, "version": str(getattr(la, "AGENT_VERSION", "?")) + "+p248",
                               "exported_at": time.strftime("%Y-%m-%d %H:%M"),
                               "conversations": groups},
                              ensure_ascii=False, default=str, indent=1)
            return web.Response(body=body.encode("utf-8"), content_type="application/json",
                                headers={"Content-Disposition":
                                         "attachment; filename=%s.json" % fname})
        text = _chat_export_text(groups, str(getattr(la, "AGENT_VERSION", "?")) + "+p248")
        return web.Response(body=text.encode("utf-8"), content_type="text/plain",
                            charset="utf-8",
                            headers={"Content-Disposition":
                                     "attachment; filename=%s.txt" % fname})

    return {"get": _h_chat_settings, "save": _h_chat_settings_save, "export": _h_chat_export}


def _chat_export_text(groups, version):
    """تنسيق سجل المحادثات نصاً عربياً مقروءاً — ملف قابل للحفظ على الجهاز."""
    stamp = time.strftime("%Y-%m-%d %H:%M")
    total = sum(len(g["messages"]) for g in groups)
    out = ["سجل محادثات Le Roi AI — وكيل %s — صدر بتاريخ %s (بتوقيت الجزائر)"
           % (version, stamp),
           "عدد المحادثات: %s — عدد الرسائل: %s" % (len(groups), total),
           "=" * 62]
    role_lbl = {"user": "أنت", "agent": "Le Roi AI", "tool": "أداة", "assistant": "Le Roi AI"}
    for g in groups:
        c = g["conv"]
        out.append("")
        out.append("محادثة #%s «%s» — بدأت %s — الحالة: %s — %s رسالة"
                   % (c.get("id"), c.get("title") or "بلا عنوان", c.get("ts") or "—",
                      c.get("status") or "—", len(g["messages"])))
        out.append("-" * 62)
        for m in g["messages"]:
            who = role_lbl.get(str(m.get("role")), str(m.get("role")))
            tool = (" [%s]" % m["tool_name"]) if m.get("tool_name") else ""
            out.append("[%s] %s%s:" % (m.get("ts") or "—", who, tool))
            for ln in str(m.get("content") or "").splitlines() or [""]:
                out.append("    " + ln)
    out.append("")
    out.append("=" * 62)
    out.append("نهاية السجل — Le Roi Ceramique — سجل المحادثات قابل للحفظ على جهازك.")
    return "\n".join(out)


def add_v248_routes(app):
    """تسجيل مسارات v248 — تُستدعى من نهاية register_routes في Companion.
    تُتخطى إذا كان ملف leroi_ai.py نظيفاً v248+ (يسجل مساراته بنفسه)."""
    global _ROUTES_DONE
    la = _la()
    if la is None or _ROUTES_DONE:
        return False
    ver = str(getattr(la, "AGENT_VERSION", ""))
    if ver and tuple(int(x) for x in re.findall(r"\d+", ver)[:1]) >= (248,):
        _LOG.info("%s routes skipped — clean v248 file registers its own", MARK)
        return False
    eps = getattr(la, "_V248_ENDPOINTS", None)
    if not eps:
        return False
    app.router.add_get("/api/agent/chat/settings", eps["get"])
    app.router.add_post("/api/agent/chat/settings", eps["save"])
    app.router.add_get("/api/agent/chat/export", eps["export"])
    _ROUTES_DONE = True
    _LOG.info("%s chat settings/export routes registered", MARK)
    return True


def apply_v248_patch():
    """v248: نقطة التطبيق التي يستدعيها leroi_companion عند الإقلاع.
    الإصلاح الحاسم (v249): هذه الدالة كانت مفقودة من الملف — استيرادها في
    Companion كان يفشل ImportError فيسقط الترقيع كله بصمت (لا قواعد أولاً،
    لا إعدادات محادثة، لا سجل) رغم وجود كل الكود. الآن:
    • ملف وكيل نظيف v248+ → ترقيع معطّل تلقائياً (الملف يفعل كل شيء بنفسه).
    • ملف وكيل قديم v247 → الترقيع يطبق مكوّناته كما كان مصمماً."""
    la = _la()
    if la is None:
        _LOG.info("%s apply skipped — leroi_ai not loaded yet", MARK)
        return False
    ver = str(getattr(la, "AGENT_VERSION", ""))
    nums = [int(x) for x in re.findall(r"\d+", ver)[:1]]
    if nums and nums[0] >= 248:
        _LOG.info("%s apply skipped — clean agent file %s (patch built-in)", MARK, ver)
        return False
    S = _make_settings(la)
    try:
        _wrap_gates(la, S)
        la._parse_add_product = lambda t, _la=la: _parse_add_product_v248(_la, t)
        la._V248_ENDPOINTS = _make_endpoints(la, S)
        la._handle_message_core = _make_handle_message_core(la, S)
        _LOG.info("%s patch applied on agent %s (rules-first + chat settings)", MARK, ver)
        return True
    except Exception as e:
        _LOG.warning("%s patch apply failed (agent unaffected): %r", MARK, e)
        return False