"""Bot Telegram para análise automóvel. Python 3.10+, python-telegram-bot 20+.
Mantém a API existente de database, connectors e message_formatter.
"""
from __future__ import annotations

import asyncio
import admin_status
import hmac
import html
import json
import logging
import os
import re
import secrets
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    filters, ContextTypes,
)
from database import (
    init_db, upsert_vehicle, add_event, get_vehicle_data,
    is_user_allowed, grant_access,
)
from connectors import run_all_connectors, estimate_market, ConnectorError
from local_ai import (extract_vehicle_id_vision, ocr_image, enabled as local_ai_enabled,
    generate_local_vehicle_brief, transcribe_and_summarize_text, rank_mechanical_checks)
from analyzer import (
    AnalyzerError, parse_pdf_detailed, analyze_detailed,
)
from message_formatter import build_chat_report_messages
from automatic_report import PROFILE, parse_profile, build_auto_report
import plate_lookup
import history_sources as hs
import portugal_costs
import mechanical_pt
import mechanical_report
import portugal_history
import query_changes
import electric_profile
import sqlite3
import vehicle_photos
import listing_history
import investigation_pt
import purchase_tools
import purchase_intel
import assisted_history
import clean_dashboard
import evidence_report
import research_metrics
import eu_market
import finance_report
import document_specs
from foreign_history import DOCUMENT_SOURCES, inspection_label, inspection_rows, defect_counts, DEFECT_LABELS
import pdf_report
from visual_report import render_dashboard, format_sections, section_map, summary_text
import io
from investigation import rdw_lookup, rdw_report, ownership_cost

logger = logging.getLogger(__name__)
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
INVITE_CODE = os.getenv("INVITE_CODE", "").strip()
BOT_PASSWORD = os.getenv("BOT_PASSWORD", "")
SESSION_TIMEOUT = 30 * 60
LOGIN_WINDOW = 120
LOGIN_MAX_ATTEMPTS = 5
LOGIN_COOLDOWN = 15 * 60
VIN_REGEX = re.compile(r"[A-HJ-NPR-Z0-9]{17}", re.ASCII)
PT_PLATE_REGEX = re.compile(r"(?:[A-Z]{2}\d{2}[A-Z]{2}|\d{2}[A-Z]{2}\d{2}|\d{4}[A-Z]{2}|[A-Z]{2}\d{4})", re.ASCII)
MAX_PDF = 20 * 1024 * 1024
MAX_IMAGE = 10 * 1024 * 1024
PENDING_TTL = 600
MAX_CONTEXT = 3500
# Preserva metadados sem exigir já uma alteração ao esquema antigo da BD.
META_PREFIX = "AUTO_ANALYZER_V2:"
DB_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vehicle-db")


def normalize_identifier(text: str):
    cleaned = (text or "").strip().upper()
    if VIN_REGEX.fullmatch(cleaned):
        return "VIN", cleaned
    if re.fullmatch(r"[A-Z0-9]{2}(?:[ -]?[A-Z0-9]{2}){2}", cleaned, re.ASCII):
        compact = re.sub(r"[ -]", "", cleaned)
        if PT_PLATE_REGEX.fullmatch(compact):
            return "PLATE", "-".join(compact[i:i+2] for i in (0, 2, 4))
    return None, cleaned


def _record_key(user_id, kind, identifier):
    base = identifier if kind == "VIN" else (f"UK_{identifier}" if kind == "UK" else f"PLATE_{identifier}")
    # Mantém o histórico antigo do proprietário; novos convidados têm chaves próprias.
    return base if user_id == OWNER_ID else f"USER_{user_id}:{base}"


async def _db(func, *args, **kwargs):
    from functools import partial
    return await asyncio.get_running_loop().run_in_executor(DB_WORKER, partial(func, *args, **kwargs))


def _private(update):
    return bool(update.effective_chat and update.effective_chat.type == "private" and update.effective_user)


async def _authorized(update):
    return _private(update) and OWNER_ID > 0 and bool(
        await _db(is_user_allowed, update.effective_user.id, OWNER_ID)
    )



def _lock_session(context):
    # Mantém os históricos persistentes e o limite de tentativas de login.
    for key in ("auth_last_activity", "auth_wait_until", "active_vehicle",
                "extra_context", "pending", "ai_opt_in", "declared_specs", "plate_lookup_session", "pdf_snapshot", "report_view", "history_session", "photo_search_session", "public_query_baselines", "purchase_comparisons", "plate_research_cache", "vin_research_cache", "visual_research_cache", "user_visual_session"):
        context.user_data.pop(key, None)


def _session_active(context, now=None):
    now = time.monotonic() if now is None else now
    last = context.user_data.get("auth_last_activity")
    if last is not None and 0 <= now - last < SESSION_TIMEOUT:
        return True
    if last is not None:
        _lock_session(context)
    return False


async def _locked_reply(update, text="Sessão bloqueada. Usa /entrar para introduzir a palavra-passe."):
    if update.callback_query:
        await update.callback_query.answer(text, show_alert=True)
    elif update.effective_message:
        await _reply(update.effective_message, text)


async def _allowed(update, context):
    if not await _authorized(update):
        if update.callback_query:
            await update.callback_query.answer("Acesso não autorizado.", show_alert=True)
        return False
    now = time.monotonic()
    if not _session_active(context, now):
        await _locked_reply(update)
        return False
    context.user_data["auth_last_activity"] = now
    return True


async def login_cmd(update, context):
    if not await _authorized(update):
        return
    if context.args:
        # Evita aceitar a palavra-passe na própria linha do comando.
        try:
            await update.effective_message.delete()
        except Exception:
            pass
        await _reply(update.effective_message, "Usa /entrar sem argumentos. Não coloques a palavra-passe no comando.")
        return
    now = time.monotonic()
    if _session_active(context, now):
        await _reply(update.effective_message, "A sessão já está desbloqueada. Usa /bloquear para a fechar.")
        return
    if now < context.user_data.get("auth_block_until", 0):
        await _reply(update.effective_message, "Demasiadas tentativas. Aguarda até terminar o bloqueio de 15 minutos.")
        return
    context.user_data["auth_wait_until"] = now + LOGIN_WINDOW
    await _reply(update.effective_message, "Envia a palavra-passe numa mensagem de texto nos próximos 2 minutos. O bot tentará apagar essa mensagem.")


async def lock_cmd(update, context):
    if not await _authorized(update):
        return
    _lock_session(context)
    await _reply(update.effective_message, "Sessão bloqueada. Usa /entrar para voltar a aceder.")


async def _login_text(update, context):
    """Consome texto de login; nunca envia a palavra-passe a outros módulos."""
    now = time.monotonic()
    state = context.user_data
    if now >= state.get("auth_wait_until", 0):
        state.pop("auth_wait_until", None)
        return False
    msg = update.effective_message
    supplied = msg.text or ""
    try:
        await msg.delete()
    except Exception:
        pass  # O Telegram pode impedir a eliminação; não é garantida.
    if now < state.get("auth_block_until", 0):
        state.pop("auth_wait_until", None)
        await _reply(msg, "Demasiadas tentativas. Tenta novamente mais tarde.")
        return True
    if BOT_PASSWORD and hmac.compare_digest(supplied.encode("utf-8"), BOT_PASSWORD.encode("utf-8")):
        _lock_session(context)
        state.pop("auth_failures", None)
        state.pop("auth_block_until", None)
        state["auth_last_activity"] = time.monotonic()
        await _reply(msg, "Sessão desbloqueada. Envia um VIN, matrícula, documento ou fotografia.\nO acesso expira após 30 minutos de inatividade.\nIA local ativa por defeito; /ia off desativa-a nesta sessão.")
        return True
    failures = state.get("auth_failures", 0) + 1
    if failures >= LOGIN_MAX_ATTEMPTS:
        state.pop("auth_failures", None)
        state.pop("auth_wait_until", None)
        state["auth_block_until"] = now + LOGIN_COOLDOWN
        await _reply(msg, "Cinco tentativas incorretas. Acesso bloqueado durante 15 minutos.")
    else:
        state["auth_failures"] = failures
        await _reply(msg, "Palavra-passe incorreta. Tenta novamente ou usa /entrar se o pedido expirar.")
    return True


def _split(text, limit=3800):
    """Limite conservador em unidades UTF-16, sem partir caracteres Unicode."""
    text = str(text or "").strip()
    if not text:
        return []
    result, start, units, last_break = [], 0, 0, -1
    for i, char in enumerate(text):
        size = 2 if ord(char) > 0xFFFF else 1
        if units + size > limit:
            end = last_break + 1 if last_break >= start and last_break - start >= (i-start)//2 else i
            result.append(text[start:end].strip())
            start = end
            units = len(text[start:i].encode("utf-16-le")) // 2
            last_break = -1
        units += size
        if char == "\n":
            last_break = i
    if text[start:].strip():
        result.append(text[start:].strip())
    return [part for part in result if part]


async def _reply(msg, text):
    parts = _split(text)
    for part in parts[:15]:
        await msg.reply_text(part)
    if len(parts) > 15:
        await msg.reply_text("Resposta demasiado longa: parte do conteúdo foi omitida.")


async def send_chunks(target_msg, chunks):
    if isinstance(chunks, str):
        chunks = [chunks]
    for chunk in chunks:
        if not chunk:
            continue
        chunk = str(chunk)
        if len(chunk.encode("utf-16-le")) // 2 <= 3800:
            try:
                await target_msg.reply_text(chunk, parse_mode="HTML")
                continue
            except BadRequest as exc:
                # Só repetir em texto simples se o problema for a formatação.
                if not any(x in str(exc).lower() for x in ("parse", "entity", "too long", "tag")):
                    raise
        plain = html.unescape(re.sub(r"</?(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a|blockquote|span|tg-spoiler)(?:\s[^>]*)?>", "", chunk, flags=re.I))
        await _reply(target_msg, plain)


def _external_enabled():
    return local_ai_enabled()


def _ai_allowed(context):
    return _external_enabled() and context.user_data.get("ai_opt_in", True) is True


def _append_context(context, text):
    prev = context.user_data.get("extra_context", "")
    context.user_data["extra_context"] = (prev + "\n" + str(text).strip())[-MAX_CONTEXT:]


def _active(context):
    return context.user_data.get("active_vehicle")


def _select(context, user_id, kind, identifier):
    selected = (kind, identifier, _record_key(user_id, kind, identifier))
    if _active(context) != selected:
        # Notas anteriores não passam silenciosamente para outro veículo.
        context.user_data.pop("extra_context", None)
        context.user_data.pop("declared_specs", None)
        context.user_data.pop("report_view", None)
        context.user_data.pop("pdf_snapshot", None)
        context.user_data.pop("history_session", None)
        context.user_data.pop("photo_search_session", None)
        context.user_data.pop("pending", None)
    context.user_data["active_vehicle"] = selected
    return selected


def _pending(context, user_id, payload):
    token = secrets.token_urlsafe(16)
    context.user_data["pending"] = {
        **payload, "token": token, "owner": user_id,
        "expires": time.monotonic() + PENDING_TTL,
    }
    return token


def _take_pending(context, user_id, token, action):
    pending = context.user_data.get("pending")
    if not pending:
        return None
    if time.monotonic() > pending["expires"]:
        context.user_data.pop("pending", None)
        return None
    if pending["owner"] != user_id or not hmac.compare_digest(pending["token"], token):
        return None
    permitted = {"photo": {"ok", "doc", "cancel"}, "pdf": {"save", "cancel"}}
    if action not in permitted.get(pending["kind"], set()):
        return None
    return context.user_data.pop("pending")


def _safe_name(name, suffix=".pdf"):
    base = Path(str(name or "documento").replace("\\", "/")).name
    base = re.sub(r"[^\w. -]", "_", base)[:100].strip(". ")
    return (base or "documento") if base.lower().endswith(suffix) else (base or "documento") + suffix


def _valid_date(value):
    if not isinstance(value, str):
        return None
    try:
        d = date.fromisoformat(value)
    except ValueError:
        return None
    return d.isoformat() if d <= date.today() else None


def _event_date(event):
    a, b = event.get("event_date"), event.get("date")
    d = _valid_date(a or b)
    return d if not (a and b and _valid_date(a) != _valid_date(b)) else None


def _identity_ok(event, kind, identifier):
    if event.get("identity_conflict"):
        return False
    if kind == "VIN" and event.get("vin"):
        return str(event["vin"]).strip().upper() == identifier
    if kind == "PLATE" and event.get("plate"):
        return re.sub(r"[ -]", "", str(event["plate"]).upper()) == identifier.replace("-", "")
    return True  # identidade ausente continua não verificada


def _read_events(events):
    result = []
    for original in events or []:
        if not isinstance(original, dict):
            continue
        event = dict(original)
        details = event.get("details") or ""
        if isinstance(details, str) and details.startswith(META_PREFIX):
            try:
                meta = json.loads(details[len(META_PREFIX):])
                if not isinstance(meta, dict) or meta.get("mileage_kind") != "odometer":
                    raise ValueError
                for field in ("vin", "plate", "page", "source_hash", "method", "mileage_kind", "unit", "inspection_defects"):
                    if field in meta:
                        event[field] = meta[field]
                event["verified"] = False
                event["details"] = str(meta.get("details", ""))
            except (ValueError, TypeError):
                event["mileage_kind"] = "unknown"
                event["verified"] = False
                event["details"] = "Metadados incompletos; leitura excluída da análise."
        else:
            # A antiga etiqueta 'alta' não equivale a uma verificação de identidade.
            # Só o futuro esquema explícito poderá preservar uma verificação humana.
            event["verified"] = False
        result.append(event)
    return result


def _store_candidates(key, events, kind, identifier, source_default):
    """Só persiste leituras utilizáveis; nunca fabrica datas nem declara verificação."""
    _, existing = get_vehicle_data(key)
    seen = {(_event_date(e), e.get("mileage"), str(e.get("source") or ""), e.get("source_hash"))
            for e in _read_events(existing)}
    saved = skipped = 0
    for event in events or []:
        if not isinstance(event, dict):
            skipped += 1
            continue
        day = _event_date(event)
        km = event.get("mileage")
        unit = str(event.get("unit", "km")).lower()
        if not day or not _identity_ok(event, kind, identifier) or event.get("mileage_kind", "unknown") != "odometer" or isinstance(km, bool) or not isinstance(km, int) or not 0 <= km <= 5_000_000 or unit != "km":
            skipped += 1
            continue
        source = str(event.get("source") or source_default)[:200]
        digest = event.get("source_hash")
        fingerprint = (day, km, source, digest)
        if fingerprint in seen or (digest and any(x[0] == day and x[1] == km and x[3] == digest for x in seen)):
            skipped += 1
            continue
        meta = {k: event[k] for k in ("vin", "plate", "page", "source_hash", "method") if k in event}
        defects = defect_counts(event)
        if defects:
            meta['inspection_defects'] = defects
        meta.update(mileage_kind="odometer", unit="km", details=str(event.get("details") or "")[:1000])
        add_event(key, day, str(event.get("type") or "Registo")[:100], km, source,
                  META_PREFIX + json.dumps(meta, ensure_ascii=False), reliability="baixa")
        seen.add(fingerprint)
        saved += 1
    return saved, skipped


def _connector_save(key, specs, events, kind, identifier):
    existing, _ = get_vehicle_data(key)
    merged = dict(existing) if isinstance(existing, dict) else {}
    if isinstance(specs, dict):
        merged.update({k: v for k, v in specs.items() if v is not None and v != ""})
    upsert_vehicle(key, merged)
    # Conectores antigos não trazem necessariamente o tipo de quilometragem.
    # Não promovemos valores sem semântica explícita a leituras reais.
    candidates = []
    notes = []
    skipped = 0
    for event in events or []:
        if not isinstance(event, dict) or not _identity_ok(event, kind, identifier):
            skipped += 1
            continue
        if event.get("mileage_kind") == "odometer" and event.get("mileage") is not None:
            candidates.append(event)
        elif _event_date(event):
            notes.append(event)
        else:
            skipped += 1
    saved, omitted = _store_candidates(key, candidates, kind, identifier, "Fonte externa")
    _, stored = get_vehicle_data(key)
    seen = {(_event_date(e), e.get("type"), e.get("source"), e.get("details")) for e in _read_events(stored) if e.get("mileage") is None}
    for event in notes:
        day = _event_date(event)
        event_type = str(event.get("type") or "Registo informativo")[:100]
        source = str(event.get("source") or "Fonte externa")[:200]
        details = str(event.get("details") or "")[:1000]
        if event.get("mileage") is not None:
            details = "Valor de quilometragem não classificado, excluído da análise: " + str(event["mileage"])[:40] + ". " + details
        # Nunca permitir que texto externo se faça passar pelos metadados internos.
        if details.startswith(META_PREFIX):
            details = "Nota externa: " + details
        fingerprint = (day, event_type, source, details)
        if fingerprint in seen:
            continue
        add_event(key, day, event_type, None, source, details, reliability="baixa")
        seen.add(fingerprint)
    return saved, skipped + omitted


async def _send_report_details(msg, report):
    for section in format_sections(report):
        try:
            await msg.reply_text(section, parse_mode="HTML", disable_web_page_preview=True)
        except BadRequest:
            for part in _split(html.unescape(re.sub(r"</?b>", "", section))):
                await msg.reply_text(part, disable_web_page_preview=True)


async def _send_vehicle_photos(msg, context, selected, mode="both"):
    kind, identifier, key = selected
    if (kind != "PLATE" or OWNER_ID <= 0 or key != _record_key(OWNER_ID, kind, identifier)
            or _active(context) != selected or not _session_active(context) or not vehicle_photos.enabled()):
        await _reply(msg, "Pesquisa de fotografias indisponível nesta sessão.")
        return
    cache = context.user_data.get("photo_search_session")
    if cache and cache[0] == selected and time.monotonic() - cache[1] < 900:
        result = cache[2]
    else:
        try:
            result = await asyncio.to_thread(vehicle_photos.collect, identifier)
        except Exception as exc:
            logger.warning("Pesquisa fotográfica indisponível: %s", type(exc).__name__)
            result = {"status": "unavailable"}
        context.user_data["photo_search_session"] = (selected, time.monotonic(), result)
    if not _session_active(context) or _active(context) != selected:
        return
    if mode in ("both", "listings"):
        await _reply(msg, f"{identifier} — " + listing_history.summary(result))
    if mode == "listings":
        return
    await _reply(msg, f"{identifier} — " + vehicle_photos.summary(result))
    for number, item in enumerate(result.get("photos", []), 1):
        try:
            picture = io.BytesIO(item["data"]); picture.name = f"foto_{number}.jpg"
            await msg.reply_photo(photo=picture, caption=f"{identifier} · Foto {number} · Matrícula coincidente por OCR. Fonte: {item['source']}. Data e identidade não certificadas.", read_timeout=35, write_timeout=35)
        except Exception as exc:
            logger.warning("Envio de fotografia indisponível: %s", type(exc).__name__)
            await _reply(msg, "Não foi possível enviar uma fotografia encontrada.")


async def _plate_provider(context, identifier):
    # Private, short-lived RAM only. Never write provider results to SQLite.
    # Retain separate identities when moving between plates; clear on lock/new.
    now = time.monotonic()
    cache = context.user_data.get('plate_lookup_session')
    if not isinstance(cache, dict):
        cache = {}
    cache = {k:v for k,v in cache.items() if 0 <= now-v[0] < 600}
    context.user_data['plate_lookup_session'] = cache
    if identifier in cache:
        return cache[identifier][1]
    result = await asyncio.to_thread(plate_lookup.lookup, identifier)
    if result.get('status') == 'ok' and _session_active(context):
        # Avoid repopulating a cache cleared during an asynchronous lookup.
        if context.user_data.get('plate_lookup_session') is cache:
            cache[identifier] = (time.monotonic(), result)
            while len(cache) > 8:
                del cache[min(cache, key=lambda k:cache[k][0])]
    return result


async def _research_plate(context, selected, *, run_metrics=None):
    """Private bounded RAM cache, keyed by complete identity. No raw pages stored."""
    if not _session_active(context) or _active(context)!=selected: return {}
    now=time.monotonic()
    cache=context.user_data.get('plate_research_cache') or {}
    cache={k:v for k,v in cache.items() if 0<=now-v[0]<900}
    context.user_data['plate_research_cache']=cache
    if selected in cache:
        if run_metrics is not None:
            run_metrics['plate_cached'] = True
        return cache[selected][1]
    try:
        result=await asyncio.to_thread(vehicle_photos.collect,selected[1])
    except Exception as exc:
        logger.warning('Pesquisa pública indisponível: %s',type(exc).__name__)
        return {'status': 'unavailable'}
    if _session_active(context) and _active(context)==selected and context.user_data.get('plate_research_cache') is cache:
        # Complete and partial results can carry valuable independent evidence;
        # pure failures never replace a valid result or suppress the next retry.
        if result.get('status') in ('ok','partial'):
            cache[selected]=(time.monotonic(),result)
            while len(cache)>8: del cache[min(cache,key=lambda k:cache[k][0])]
        context.user_data['photo_search_session']=(selected,time.monotonic(),result)
    return result


async def _report(msg, context, kind, identifier, key):
    selected=(kind,identifier,key)
    photos={}
    started = time.monotonic()
    run_metrics = {}
    if kind == 'UK':
        if OWNER_ID <= 0 or key != _record_key(OWNER_ID, kind, identifier) or not _session_active(context):
            await _reply(msg, 'Consulta DVSA reservada ao proprietário autenticado.')
            return
        cache = context.user_data.get('history_session')
        cache_key = ('UK', identifier)
        if cache and cache[0] == cache_key and time.monotonic() - cache[1] < 600 and hs.flag('DVSA_ENABLED') and hs.flag('CONNECTORS_ALLOW_EXTERNAL', '1'):
            mot = cache[2]
            run_metrics['vin_cached'] = True
        else:
            mot = await asyncio.to_thread(hs.mot_registration_lookup, identifier)
            context.user_data['history_session'] = (cache_key, time.monotonic(), mot)
        report, fields, result, history, events = await asyncio.to_thread(hs.uk_mot_report, identifier, mot)
        provider = None
    else:
        vehicle, stored = await _db(get_vehicle_data, key)
        all_events = _read_events(stored)
        notes = [e for e in all_events if e.get("mileage") is None and (str(e.get("type", "")).casefold().startswith(("consulta", "limitacao", "limitação", "registo informativo")) or e.get("source") == "Bot Telegram")]
        events = [e for e in all_events if e not in notes]
        result = await asyncio.to_thread(analyze_detailed, events,
            expected_vin=identifier if kind == "VIN" else None,
            expected_plate=identifier if kind == "PLATE" else None)
        provider = None
        # Only the authenticated owner's private vehicle key may use the provider.
        if kind == "PLATE" and OWNER_ID > 0 and key == _record_key(OWNER_ID, kind, identifier) and _session_active(context) and plate_lookup.enabled():
            provider = await _plate_provider(context, identifier)
            logger.info('Consulta de identificação: estado=%s motivo=%s', provider.get('status'), provider.get('limit_reason', '-'))
        vin, conflict = hs.independent_vin(kind, identifier, vehicle, events, provider)
        remote = (provider or {}).get('fields') or {}
        profile = (vehicle or {}).get(PROFILE) or {}
        make = remote.get('make') or (vehicle or {}).get('make') or profile.get('make')
        model = remote.get('model') or (vehicle or {}).get('model') or profile.get('model')
        owner = OWNER_ID > 0 and key == _record_key(OWNER_ID, kind, identifier) and _session_active(context)
        # Public plate research precedes international VIN calls. Only a VIN
        # independently found in a listing and locally corroborated may join them.
        if kind=='PLATE' and owner and vehicle_photos.enabled():
            photos=await _research_plate(context,selected,run_metrics=run_metrics)
            if not _session_active(context) or _active(context)!=selected: return
            public_vin, public_conflict=investigation_pt.resolve_public_vin(photos,provider,vin)
            if public_conflict or (vin and public_vin and vin!=public_vin):
                vin,conflict=None,True
            elif not conflict and not vin:
                vin=public_vin
        if kind == 'PLATE' and owner and not photos:
            status = vehicle_photos.configuration_status()
            photos = {'status': 'unavailable' if status == 'ok' else status}
        cache_key = (kind, identifier, vin, make, model, conflict, owner)
        now=time.monotonic()
        memo=context.user_data.get('vin_research_cache') or {}
        memo={k:v for k,v in memo.items() if 0<=now-v[0]<600}
        context.user_data['vin_research_cache']=memo
        if cache_key in memo:
            run_metrics['vin_cached'] = True
            history=memo[cache_key][1]
        else:
            try:
                history=await asyncio.to_thread(hs.collect, vin, make, model, owner=owner, conflict=conflict)
            except Exception as exc:
                logger.warning('Histórico adicional indisponível: %s',type(exc).__name__)
                history={name:{'status':'unavailable'} for name in ('recalls','auction','mot','vin_web','vpic')}
            if not _session_active(context) or _active(context)!=selected or context.user_data.get('vin_research_cache') is not memo: return
            memo[cache_key]=(time.monotonic(),history)
            while len(memo)>8: del memo[min(memo,key=lambda k:memo[k][0])]
        context.user_data['history_session']=(cache_key,time.monotonic(),history)
        logger.info('Histórico: identidade=%s estados=%s', 'divergente' if conflict else ('independente' if vin else 'sem VIN independente'), {k:v.get('status') for k,v in history.items() if isinstance(v,dict)})
        history=dict(history, documents=hs.document_lines(events))
        if owner and not conflict:
            public_snapshot = query_changes.snapshot(photos, history)
            try:
                if purchase_intel.flag('CARBOT_ARCHIVE_PUBLIC_FACTS'):
                    history['query_changes'] = await _db(query_changes.checkpoint, key, public_snapshot)
                elif public_snapshot:
                    baselines = context.user_data.setdefault('public_query_baselines', {})
                    previous = baselines.pop(key, {})
                    history['query_changes'], baselines[key] = query_changes.advance(previous, public_snapshot)
                    while len(baselines) > 12:
                        baselines.pop(next(iter(baselines)))
            except (ValueError, sqlite3.Error) as exc:
                logger.warning('Comparação pública indisponível: %s', type(exc).__name__)
        if owner and vin and not conflict:
            try:
                history['archived_facts']=await _db(purchase_intel.archive_facts,key,vin,photos,history)
            except Exception as exc: logger.warning('Arquivo de factos indisponível: %s',type(exc).__name__)
        if conflict: history['identity_conflict']=True
        extra=hs.mot_events(history,vin,kind)
        if extra:
            result=await asyncio.to_thread(analyze_detailed, events+extra, expected_vin=vin, expected_plate=identifier if kind=='PLATE' else None)
        report, fields = await asyncio.to_thread(build_auto_report, identifier, kind, vehicle, result, notes, provider, history)
        if kind=='VIN' and str((vehicle or {}).get('specs_source','')).startswith('NHTSA vPIC'):
            fields=dict(fields)
            fields['specs_source']=vehicle['specs_source']
            for field in purchase_intel.LABELS:
                if field not in fields and (vehicle or {}).get(field) is not None:
                    fields[field]=vehicle[field]
        if kind == "PLATE" and owner:
            try:
                report = await asyncio.to_thread(portugal_costs.enrich, report, vehicle, provider)
            except Exception as exc:
                logger.warning("Custos PT indisponíveis: %s", type(exc).__name__)
    if not _session_active(context) or _active(context) != selected:
        return
    history=dict(history or {})
    measurements = []
    if kind != 'UK' and not history.get('identity_conflict'):
        history['document_specs'] = document_specs.display(stored)
        history['document_inspections'] = inspection_rows(all_events)
        history['pt_claims'] = sorted({day for e in stored if e.get('event_type') == portugal_history.CLAIM
                                      and (day := _event_date(e))}, reverse=True)
        declared_profile = (vehicle or {}).get(PROFILE) or {}
    if owner and not history.get('identity_conflict'):
        history['assisted_checks'] = assisted_history.checks(kind, history.get('document_specs', ()))
    if kind != 'UK' and not history.get('identity_conflict'):
        documentary = dict(history.get('document_specs', ()))
        lookup = {field: documentary.get(document_specs.FIELDS[field][0])
                  for field in ('make', 'model', 'generation', 'production_date', 'first_registration')}
        decoded_specs = (history.get('vpic') or {}).get('specs') or {}
        if not decoded_specs and str((vehicle or {}).get('specs_source', '')).startswith('NHTSA vPIC'):
            decoded_specs = vehicle
        # Contradictory makes or models prevent a new independent recall match.
        public_specs = photos.get('technical_evidence') or {}
        incompatible = any(
            len({investigation_pt.norm(value) for value in (
                lookup[field], decoded_specs.get(field), *(public_specs.get(field) or ())) if value}) > 1
            for field in ('make', 'model')
        )
        for field in ('make', 'model'):
            advertised = public_specs.get(field) or ()
            if not lookup[field]:
                lookup[field] = decoded_specs.get(field) or (advertised[0] if len(advertised) == 1 else None)
        if not incompatible and lookup['make'] and lookup['model'] and not any(
                value == document_specs.CONFLICT for value in lookup.values()):
            history['recalls'] = await asyncio.to_thread(hs.recall_candidates, **lookup)
            history['recalls_independent'] = True
        if not _session_active(context) or _active(context) != selected:
            return
    if not history.get('identity_conflict'):
        for event in stored if kind != 'UK' else []:
            if event.get('event_type') == 'SoH documental':
                match = re.fullmatch(r'(\d{1,3}(?:\.\d{1,2})?)%', event.get('details') or '')
                stamp = hs.day(event.get('event_date'))
                if match and stamp and 0 <= float(match.group(1)) <= 100:
                    measurements.append((stamp, match.group(1)))
    if measurements:
        stamp = max(day for day, _ in measurements)
        values = {value for day, value in measurements if day == stamp}
        history['battery_rows'] = [(stamp, f'{next(iter(values))}% · Medição indicada em documento associado pelo utilizador')
                                   if len(values) == 1 else (stamp, 'Medições divergentes na mesma data. Confirma o original.')]
    # Only user-entered observations are retained indefinitely. No protected provider records.
    try:
        history['personal_observations']=await _db(purchase_intel.observations,key)
    except Exception as exc:
        logger.warning('Arquivo pessoal indisponível: %s',type(exc).__name__)
    if kind in ('PLATE','VIN') and OWNER_ID>0 and key==_record_key(OWNER_ID,kind,identifier) and not history.get('identity_conflict'):
        visual=context.user_data.get('user_visual_session')
        if visual and visual[0]==selected and time.monotonic()-visual[1]<600:
            history['visual']=visual[2]
        elif purchase_intel.flag('CARBOT_VISION_ENABLED') and photos.get('status') in ('ok','partial') and photos.get('photos'):
            # At most one OCR-matched photograph, never a generic catalogue picture.
            import hashlib
            data=photos['photos'][0].get('data')
            if isinstance(data,bytes):
                digest=hashlib.sha256(data).hexdigest(); now=time.monotonic()
                cache={k:v for k,v in (context.user_data.get('visual_research_cache') or {}).items() if 0<=now-v[0]<600}
                vk=(selected,digest)
                if vk in cache: visual_result=cache[vk][1]
                else:
                    visual_result=await asyncio.to_thread(purchase_intel.visual_inspect,data)
                    if not _session_active(context) or _active(context)!=selected: return
                    if visual_result.get('status')=='ok': cache[vk]=(time.monotonic(),visual_result)
                    while len(cache)>8: del cache[min(cache,key=lambda k:cache[k][0])]
                    context.user_data['visual_research_cache']=cache
                history['visual']=dict(visual_result,association='Matrícula coincidente por OCR')
    # For a plate lacking base identity, the decoder may supply an indicative title.
    if (kind == 'VIN' and not history.get('identity_conflict')
            and str((vehicle or {}).get('specs_source', '')).startswith('NHTSA vPIC')
            and (history.get('vpic') or {}).get('status') != 'ok'):
        history['vpic'] = {'status': 'ok', 'specs': vehicle}
    decoded=history.get('vpic') or {}
    if decoded.get('status')=='ok' and not history.get('identity_conflict'):
        fields=dict(fields)
        for field in ('make','model'):
            if not clean_dashboard.value(fields.get(field)) and clean_dashboard.value((decoded.get('specs') or {}).get(field)):
                fields[field]=decoded['specs'][field]

    context.user_data.pop("report_view", None)
    context.user_data.pop("pdf_snapshot", None)
    if not _session_active(context) or _active(context) != selected:
        return
    if kind != 'UK':
        independent = dict(decoded.get('specs') or {}) if decoded.get('status') == 'ok' else {}
        if not independent and str((vehicle or {}).get('specs_source', '')).startswith('NHTSA vPIC'):
            independent = dict(vehicle)
        profile = (vehicle or {}).get(PROFILE) or {}
        published = (photos.get('technical_evidence') or {}) if not history.get('identity_conflict') else {}
        public_specs = {field: values[0] for field, values in published.items()
                        if field in ('make', 'model', 'fuel', 'engine_size', 'power_kw', 'version', 'battery_kwh', 'model_year')
                        and len(values) == 1}
        from eu_market import normalized
        coherent = all(not independent.get(field) or not public_specs.get(field)
                       or normalized(independent[field]) == normalized(public_specs[field])
                       for field in ('make', 'model'))
        additions = {key: value for key, value in public_specs.items() if not independent.get(key)}
        if coherent and additions:
            independent.update(additions)
            independent['specs_source'] = 'Anúncio público associado por matrícula'
        for field in ('make', 'model'):
            if not independent.get(field) and profile.get(field):
                independent[field] = profile[field]
        technical_document = dict(history.get('document_specs', ()))
        ev_inputs = {field: technical_document.get(document_specs.FIELDS[field][0])
                     for field in ('battery_usable', 'charge_ac', 'charge_dc')}

        current_km = evidence_report.mechanical_mileage(result, profile)
        blocked = history.get('identity_conflict') or any(
            item.get('code') == 'IDENTITY_CONFLICT' for item in result.get('alerts', ()))
        if not blocked:
            tariff_label = document_specs.FIELDS['electric_tariff'][0]
            tariff = (finance_report.quantity(technical_document[tariff_label])
                      if tariff_label in technical_document else portugal_costs.number(os.getenv('CARBOT_ELECTRIC_TARIFF_EUR_KWH'), 0, 20))
            history['charging_profile'] = electric_profile.charging_rows(ev_inputs, tariff)
            reference = electric_profile.manufacturer_reference(independent, {
                **ev_inputs, **{field: technical_document.get(document_specs.FIELDS[field][0])
                               for field in ('make', 'model', 'fuel')},
            })
            if reference:
                history['charging_reference'] = [reference]
                history['charging_links'] = [('Renault Portugal · Carregamento', electric_profile.RENAULT_CHARGING)]
        rank = rank_mechanical_checks if (local_ai_enabled()
                and context.user_data.get('ai_opt_in', True) is True
                and os.getenv('CARBOT_MECHANICAL_OLLAMA') == '1') else None
        try:
            history['mechanical'] = await asyncio.to_thread(
                mechanical_report.build, history.get('document_specs', []), independent, stored,
                mileage=current_km, measured=bool(history.get('battery_rows')), identity_conflict=blocked, rank=rank,
            )
        except (OSError, ValueError, sqlite3.Error) as exc:
            logger.warning('Catálogo mecânico indisponível: %s', type(exc).__name__)
        if not _session_active(context) or _active(context) != selected:
            return
        mechanics = (history.get('mechanical') or {}).get('sections', ())
        independent_findings = any(label in ('Correspondência suspensa', 'Família identificada',
                                              'Problema documentado na família', 'Cobertura a confirmar')
                                   for _, rows, _ in mechanics for label, _ in rows)
        if kind == 'PLATE' and not blocked and not independent_findings:
            report = mechanical_pt.enrich(report, fields, provider)
    history['purchase_review'] = evidence_report.assessment(result, history, photos, provider, report)
    if kind != 'UK' and os.getenv('CARBOT_MARKET_CATALOGUE') and not history.get('identity_conflict'):
        market_vehicle, market_basis = evidence_report.market_input(vehicle or {}, result, history, profile_key=PROFILE)
        european_market = await asyncio.to_thread(
            eu_market.compare, market_vehicle, asking_price=declared_profile.get('price')
        )
        if european_market.get('status') == 'ok':
            european_market['note'] = ' · '.join(filter(None, (market_basis, european_market.get('note'))))
        history['european_market'] = european_market
    if (kind != 'UK' and not history.get('identity_conflict')
            and not any(item.get('code') == 'IDENTITY_CONFLICT' for item in result.get('alerts', ()))):
        independent_docs = history.get('document_specs', [])
        try:
            history['finance'] = await asyncio.to_thread(
                finance_report.build, independent_docs, kind, declared_profile.get('price'),
                (history.get('vin_web') or {}).get('records', ()), history.get('european_market') or {},
                repair_quotes=(history.get('mechanical') or {}).get('quotes', ()),
            )
        except (ValueError, TypeError, OSError) as exc:
            logger.warning('Estimativa financeira indisponível: %s', type(exc).__name__)
        if not _session_active(context) or _active(context) != selected:
            return
    try:
        # Prefer real OCR-matched photos within the photo section. The header
        # uses a clearly labelled catalogue photo only when no such photo exists.
        model = None
        if not photos.get("photos"):
            model = await asyncio.to_thread(clean_dashboard.model_photo, fields, provider)
        pages = await asyncio.to_thread(clean_dashboard.render, identifier, fields, result, report, provider, history, photos, model)
        if not _session_active(context) or _active(context) != selected:
            return
        for i, png in enumerate(pages, 1):
            if not _session_active(context) or _active(context) != selected:
                return
            picture = io.BytesIO(png); picture.name = f"carbot_{i}.png"
            caption = f"CarBot · {identifier}"
            if i == 1:
                status_rows = history.get('purchase_review', {}).get('sources', ())
                wanted = {'Anúncios PT', 'Arquivo de leilões', 'DVSA MOT',
                          'Pesquisa internacional por VIN', 'NHTSA vPIC'}
                statuses = [f'{label} · {value}' for label, value in status_rows if label in wanted]
                if statuses:
                    caption += '\n' + '\n'.join(statuses)
            if len(pages) > 1:
                caption += f" · {i}/{len(pages)}"
            links = clean_dashboard.public_links(photos, history) if i == 1 else []
            links.extend(history.get('charging_links', ()))
            links.extend((label, url) for label, url, _ in history.get('assisted_checks', ()))
            links.extend((history.get('mechanical') or {}).get('links', ())[:5])
            if kind == 'PLATE' and not history.get('identity_conflict'):
                links.extend((('Identificar seguradora · ASF', portugal_history.ASF),
                              ('Documentos do veículo · DUA', portugal_history.DUA)))
            kwargs = {}
            if i == 1 and links:
                kwargs['reply_markup'] = InlineKeyboardMarkup([
                    [InlineKeyboardButton(label[:48], url=url)] for label, url in links
                ])
            await msg.reply_photo(photo=picture, caption=caption, read_timeout=35, write_timeout=35, **kwargs)
        if _session_active(context) and _active(context) == selected:
            protected = (provider or {}).get('status') == 'ok'
            if protected:
                pdf_blocks = clean_dashboard.independent_pdf_blocks(result, history, photos)
                export_photos = [picture for block in pdf_blocks
                                 if block['title'] == 'Fotografias de épocas diferentes' for picture in block['images']]
                export_photos.extend(picture for block in pdf_blocks
                                     if block['title'] != 'Fotografias de épocas diferentes' for picture in block['images'])
                export_pages = []
            else:
                pdf_blocks = clean_dashboard.blocks(fields, result, report, provider, history, photos)
                export_photos = []
                export_pages = pages[:12]
            pdf_blocks.append({
                'title': 'Medição da consulta',
                'rows': research_metrics.dossier_rows(time.monotonic() - started, result, history, photos, **run_metrics),
                'note': 'Tempo a partir da elaboração do dossiê até ao envio do painel. O consumo indica apenas créditos comunicados pela Tavily. A associação real das fotografias requer confirmação.',
            })
            export_text = "Conteúdo exportável das fontes independentes e dos teus documentos.\n\n" + pdf_report.blocks_text(pdf_blocks)
            safe_blocks = pdf_blocks if protected else clean_dashboard.independent_pdf_blocks(result, history, photos)
            created = time.monotonic()
            comparisons = context.user_data.setdefault('purchase_comparisons', {})
            comparisons.pop(selected[2], None)
            if not history.get('identity_conflict') and not any(
                    alert.get('code') == 'IDENTITY_CONFLICT' for alert in result.get('alerts', ())):
                comparisons[selected[2]] = (selected[1], created, purchase_tools.comparison_facts(safe_blocks))
                while len(comparisons) > 3:
                    comparisons.pop(next(iter(comparisons)))
            context.user_data['pdf_snapshot'] = {
                'selected': selected, 'created': created,
                'workshop': purchase_tools.workshop_blocks(safe_blocks),
                'report': export_text, 'pages': export_pages, 'photos': export_photos,
                'finance': history.get('finance', {}),
                'prices': pdf_report.chart_series(pdf_blocks, 'price'),
                'mileage': pdf_report.chart_series(pdf_blocks, 'km'),
            }
    except Exception as exc:
        logger.warning("Dossiê visual indisponível: %s", type(exc).__name__)
        await _reply(msg, "Não foi possível enviar o painel. Usa /relatorio para repetir.")
        return
    snapshot = context.user_data.get('pdf_snapshot')
    if snapshot and snapshot['selected'] == selected:
        await _send_pdf_snapshot(msg, context, selected, snapshot)


async def _save_profile(context, selected, profile):
    await _db(upsert_vehicle, selected[2], {PROFILE:profile})



async def process_and_send_report(target_msg, context: ContextTypes.DEFAULT_TYPE, user_id: int, kind: str, identifier: str, profile=None):
    _, _, key = _select(context, user_id, kind, identifier)
    try:
        specs, events = await asyncio.to_thread(run_all_connectors, kind, identifier)
    except Exception as exc:
        logger.warning("Falha nos conectores: %s", type(exc).__name__)
        await _db(_connector_save, key, {}, [], kind, identifier)
        # A falha de uma fonte não cria uma mensagem no dossiê.
    else:
        saved, skipped = await _db(_connector_save, key, specs, events, kind, identifier)
        # Os contadores de ingestão não são conteúdo do relatório.
    if profile is not None:
        await _save_profile(context, (kind, identifier, key), profile)
    await _report(target_msg, context, kind, identifier, key)


def _invite_valid():
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{16,64}", INVITE_CODE))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _private(update):
        return
    user = update.effective_user
    if OWNER_ID > 0 and context.args and _invite_valid() and hmac.compare_digest(context.args[0].encode(), INVITE_CODE.encode()):
        await _db(grant_access, user.id, label=user.username or user.first_name or "Convidado")
        await _reply(update.message, "Acesso de teste ativado.")
    if not await _authorized(update):
        await _reply(update.message, f"Bot privado. O teu ID Telegram é {user.id}. Contacta o administrador.")
        return
    if not await _allowed(update, context):
        return
    await _reply(update.message, "Envia uma matrícula portuguesa, britânica (formato moderno) ou VIN: o bot reúne automaticamente os dados disponíveis num painel visual.\n"
        "Podes enviar PDFs, fotografias e anúncios. Os documentos não são considerados verificados automaticamente.\n\n"
        "/novo — limpar seleção e notas da sessão\n/relatorio — relatório local do veículo selecionado\n"
        "/ia — ativar/desativar IA local nesta sessão\n/dados — indicar marca, modelo, ano e motor\n/valor — avaliar preço de mercado\n/fontes — consultas gratuitas\n"
        "/investigar — histórico disponível (NL automático)\n/pesquisa — atualizar dossiê\n/km — registar leitura declarada\n/custo — estimar despesas de utilização\n"
        "/convite — link de acesso (proprietário).\n/entrar — desbloquear\n/bloquear — fechar sessão.\n\nNão envies dados pessoais desnecessários.")


async def invite_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _private(update) or OWNER_ID <= 0 or update.effective_user.id != OWNER_ID:
        return
    if not await _allowed(update, context):
        return
    if not _invite_valid():
        await _reply(update.message, "Configura INVITE_CODE com 16 a 64 caracteres aleatórios (letras, números, _ ou -).")
        return
    bot_username = (await context.bot.get_me()).username
    await _reply(update.message, f"Link privado reutilizável; não publiques nem reencaminhes sem autorização:\nhttps://t.me/{bot_username}?start={INVITE_CODE}")


async def new_cmd(update, context):
    if await _allowed(update, context):
        for key in ("active_vehicle", "extra_context", "pending", "declared_specs", "plate_lookup_session", "pdf_snapshot", "report_view", "history_session", "photo_search_session", "public_query_baselines", "purchase_comparisons", "plate_research_cache", "vin_research_cache", "visual_research_cache", "user_visual_session"):
            context.user_data.pop(key, None)
        await _reply(update.message, "Seleção e notas limpas. O histórico persistente não foi eliminado. Envia outro VIN ou matrícula.")


async def report_cmd(update, context):
    if await _allowed(update, context):
        selected = _active(context)
        if selected:
            await _report(update.message, context, *selected)
        else:
            await _reply(update.message, "Envia primeiro um VIN ou matrícula.")


async def ai_cmd(update, context):
    if not await _allowed(update, context):
        return
    arg = context.args[0].lower() if context.args else ""
    if arg == "on" and local_ai_enabled():
        context.user_data["ai_opt_in"] = True
    elif arg == "off":
        context.user_data["ai_opt_in"] = False
    await _reply(update.message, "IA local (Ollama): " + ("ativa" if _ai_allowed(context) else "inativa") + ". Sem Gemini nem fallback pago. /ia on ou /ia off. O OCR local funciona independentemente da IA.")


async def sources_cmd(update, context):
    if not await _allowed(update, context):
        return
    await _reply(update.message, "Fontes integradas: MyCarPlate, TransparentCars, NHTSA, RappelConso, RDW, DVSA MOT e Apibara (as duas últimas requerem acesso gratuito configurado). O dossiê mostra resultados e cobertura, sem encaminhamentos.")


async def data_cmd(update, context):
    if not await _allowed(update, context):
        return
    selected = _active(context)
    if not selected:
        await _reply(update.message, "Seleciona primeiro uma matrícula ou VIN.")
        return
    parts = [p.strip() for p in " ".join(context.args).split("|")]
    if len(parts) != 4 or any(not p or len(p)>80 for p in parts) or not re.fullmatch(r"[0-9]{4}", parts[2]) or not 1950 <= int(parts[2]) <= date.today().year+1:
        await _reply(update.message, "Formato: /dados Marca | Modelo | Ano | Motor\nExemplo: /dados Renault | Clio | 2015 | 1.5 dCi")
        return
    kind, identifier, key = selected
    # Dados declarados ficam nas notas, não substituem especificações verificadas.
    declared = dict(zip(("make","model","year","engine"),parts))
    existing, _ = await _db(get_vehicle_data, key)
    profile = dict((existing or {}).get(PROFILE) or {})
    profile.update(declared)
    await _save_profile(context, selected, profile)
    context.user_data["declared_specs"] = declared
    _append_context(context, "Dados declarados pelo utilizador, não verificados: " + " | ".join(parts))
    await _reply(update.message, "Dados declarados guardados (não verificados). A atualizar o dossiê automaticamente.")
    await _report(update.message, context, kind, identifier, key)


async def market_cmd(update, context):
    if not await _allowed(update, context):
        return
    parts = [p.strip() for p in " ".join(context.args).split("|")]
    if len(parts) not in (4,5) or not all(re.fullmatch(r"[0-9]{1,7}", p) for p in parts[2:]):
        await _reply(update.message, "Formato: /valor Marca | Modelo | Ano | Km | Preço pedido (opcional)\nExemplo: /valor Renault | Clio | 2015 | 118000 | 8900\nEnvia apenas números inteiros, sem separadores.")
        return
    await _reply(update.message, "A consultar preços de anúncios comparáveis em Portugal (sem custo)...")
    try:
        value = await asyncio.to_thread(estimate_market, parts[0], parts[1], int(parts[2]), int(parts[3]))
    except ValueError as exc:
        await _reply(update.message, str(exc))
        return
    except ConnectorError:
        await _reply(update.message, "Fonte de mercado indisponível ou limite de consultas atingido. Tenta mais tarde; não foi calculado nenhum preço.")
        return
    source = "\nFonte: TransparentCars (CC BY 4.0). Preços pedidos, não valores de venda efetiva. Estimativa indicativa, sem ajuste ao estado, motor ou versão exata."
    if not value["found"]:
        await _reply(update.message, f"Sem comparáveis suficientes ({value['comps']}). Não é possível estimar um preço." + source)
        return
    euros = lambda x: f"{x:,}".replace(",", " ") + " €"
    lines = [f"Avaliação de mercado: {value['make']} {value['model']} ({parts[2]})", f"Quilometragem declarada: {parts[3]} km", f"Anúncios comparáveis: {value['comps']}", f"Limite inferior: {euros(value['low'])}", f"Mediana: {euros(value['median'])}", f"Limite superior: {euros(value['high'])}"]
    if value['rough'] or value.get('match_level') in (None,0):
        lines.append("Amostra reduzida ou correspondência ampla: confiança limitada.")
    if len(parts)==5 and int(parts[4])>0:
        price=int(parts[4]); comparison="abaixo" if price<value['low'] else "acima" if price>value['high'] else "dentro"
        lines.append(f"Preço pedido: {euros(price)} — {comparison} da faixa estimada. Não é uma recomendação de compra.")
    await _reply(update.message, "\n".join(lines)+source)


async def investigate_cmd(update, context):
    if not await _allowed(update, context): return
    if context.args and context.args[0].upper()=='NL' and len(context.args)>1:
        try:
            data=await asyncio.to_thread(rdw_lookup, ' '.join(context.args[1:]))
            await _reply(update.message, re.sub(r'https?://\S+', '', rdw_report(data)))
            if data.get('found'):
                more=await asyncio.to_thread(hs.rdw_additional,data['plate'])
                await _reply(update.message,hs.rdw_additional_lines(more))
        except (ValueError, ConnectorError) as exc:
            await _reply(update.message, 'RDW indisponível ou matrícula inválida.')
        return
    selected=_active(context)
    if selected: await _report(update.message,context,*selected)
    else: await _reply(update.message,'Envia uma matrícula ou VIN. Para uma matrícula neerlandesa usa NL seguido da matrícula.')


async def search_cmd(update, context):
    await report_cmd(update,context)


async def cost_cmd(update, context):
    if not await _allowed(update, context):
        return
    try:
        await _reply(update.message, ownership_cost([p.strip() for p in " ".join(context.args).split("|")]))
    except ValueError as exc:
        await _reply(update.message, str(exc) + "\nExemplo: /custo 15000 | 6 | 1,70 | 150 | 500")


async def mileage_cmd(update, context):
    if not await _allowed(update, context):
        return
    selected = _active(context)
    if not selected:
        await _reply(update.message, "Seleciona primeiro um VIN ou matrícula.")
        return
    parts = [p.strip() for p in " ".join(context.args).split("|")]
    if len(parts) != 3 or not _valid_date(parts[0]) or not re.fullmatch(r"[0-9]{1,7}", parts[1]) or int(parts[1]) > 5000000 or not 1 <= len(parts[2]) <= 200:
        await _reply(update.message, "Formato: /km AAAA-MM-DD | km | origem da leitura\nExemplo: /km 2024-05-12 | 145000 | Fatura revisão. Só registes leituras reais, nunca previsões de revisão.")
        return
    kind, identifier, key = selected
    event = {"date": parts[0], "event_date": parts[0], "mileage": int(parts[1]), "unit": "km", "mileage_kind": "odometer", "type": "Leitura declarada", "source": "Utilizador (não verificado)", "method": "manual", "details": "Origem declarada: " + parts[2]}
    # Reutiliza o mecanismo de confirmação dos PDFs. Não marca identidade como verificada.
    token = _pending(context, update.effective_user.id, {"kind":"pdf", "selected":selected, "events":[event], "source":"Utilizador (não verificado)"})
    await update.message.reply_text(f"Associar {parts[0]} — {parts[1]} km a {identifier}? Leitura declarada, não verificada.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Associar", callback_data=f"save:{token}"), InlineKeyboardButton("Cancelar", callback_data=f"cancel:{token}")]]))


async def observation_cmd(update, context):
    if not await _allowed(update,context): return
    selected=_active(context)
    if not selected or len(context.args)!=3:
        await _reply(update.effective_message,'Seleciona a matrícula. /registar AAAA-MM-DD KM PREÇO (usa - num campo que não tens).'); return
    try:
        day,km,price=context.args
        if any(x!='-' and not re.fullmatch(r'[0-9]{1,8}',x) for x in (km,price)): raise ValueError
        km=None if km=='-' else int(km); price=None if price=='-' else int(price)
        await _db(purchase_intel.record_observation,selected[2],day,km,price)
    except (ValueError,TypeError):
        await _reply(update.effective_message,'Data, quilometragem ou preço inválidos. Nada guardado.'); return
    await _report(update.effective_message,context,*selected)


async def delete_observations_cmd(update,context):
    if not await _allowed(update,context): return
    selected=_active(context)
    if not selected or context.args!=['CONFIRMAR']:
        await _reply(update.effective_message,'Para apagar as observações pessoais e o arquivo adicional do veículo selecionado: /apagarregistos CONFIRMAR'); return
    count=await _db(purchase_intel.delete_observations,selected[2])
    context.user_data.get('public_query_baselines', {}).pop(selected[2], None)
    context.user_data.pop('pdf_snapshot', None)
    context.user_data.get('purchase_comparisons', {}).pop(selected[2], None)
    await _reply(update.effective_message,f'{count} registos pessoais, dados técnicos documentais e elementos do arquivo adicional apagados.')


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _authorized(update):
        return
    if not _session_active(context) and await _login_text(update, context):
        return
    if not await _allowed(update, context):
        return
    raw = (update.message.text or "").strip()
    uk = hs.uk_registration(raw[3:] if raw.upper().startswith('UK ') else raw)
    if uk:
        if OWNER_ID <= 0 or update.effective_user.id != OWNER_ID:
            await _reply(update.message, 'Consulta DVSA reservada ao proprietário autenticado.')
            return
        selected = _select(context, update.effective_user.id, 'UK', uk)
        await _report(update.message, context, *selected)
        return
    if re.fullmatch(r'NL [A-Za-z0-9 -]{6,10}',raw,re.I):
        try:
            data=await asyncio.to_thread(rdw_lookup,raw[3:])
            await _reply(update.message,re.sub(r'https?://\S+','',rdw_report(data)))
            if data.get('found'):
                more=await asyncio.to_thread(hs.rdw_additional,data['plate'])
                await _reply(update.message,hs.rdw_additional_lines(more))
        except (ValueError,ConnectorError): await _reply(update.message,'RDW indisponível ou matrícula inválida.')
        return
    kind, identifier = normalize_identifier(raw)
    if "|" in raw:
        parts = [p.strip() for p in raw.split("|")]
        inline_kind, inline_id = normalize_identifier(parts[0])
        selected = _active(context)
        if inline_kind=='PLATE' and len(parts)==2 and normalize_identifier(parts[1])[0]=='VIN':
            linked=normalize_identifier(parts[1])[1]
            key=_record_key(update.effective_user.id,inline_kind,inline_id)
            old,_=await _db(get_vehicle_data,key)
            if (old or {}).get('independent_vin_v5') not in (None,linked):
                await _reply(update.message,'VIN diferente do já associado. Associação não alterada.'); return
            await _db(upsert_vehicle,key,{'independent_vin_v5':linked})
            await _reply(update.message,'VIN declarado associado à matrícula. A investigar…')
            await process_and_send_report(update.message,context,update.effective_user.id,inline_kind,inline_id)
            return
        if inline_kind or (selected and len(parts) in (4, 5, 6)):
            try:
                profile = parse_profile(parts[1:] if inline_kind else parts)
            except ValueError as exc:
                await _reply(update.message, str(exc))
                return
            if inline_kind:
                await _reply(update.message, f"A investigar {inline_id} e a reunir o dossiê…")
                await process_and_send_report(update.message, context, update.effective_user.id, inline_kind, inline_id, profile=profile)
            else:
                await _save_profile(context, selected, profile)
                await _reply(update.message, "Dados declarados guardados. A reunir o dossiê…")
                await _report(update.message, context, *selected)
            return
    if kind:
        await process_and_send_report(update.message, context, update.effective_user.id, kind, identifier)
    elif len(raw) >= 12:
        if _active(context):
            _append_context(context, raw)
        if not _ai_allowed(context):
            await _reply(update.message, "Nota recebida" + (" e associada à sessão do veículo." if _active(context) else "; não foi associada a um veículo.") + " Para resumir com IA, consulta /ia.")
            return
        try:
            summary = await asyncio.to_thread(transcribe_and_summarize_text, raw, mode="anúncio/nota de veículo")
            await _reply(update.message, summary or "Não foi possível resumir o texto.")
        except AnalyzerError as exc:
            await _reply(update.message, f"Análise de texto indisponível: {exc}")
    else:
        await _reply(update.message, "Envia VIN (17 caracteres), matrícula portuguesa, anúncio, fotografia ou PDF.")


async def _download(bot, file_id, path, max_bytes, declared_size=None):
    if declared_size is None or not 0 < declared_size <= max_bytes:
        raise AnalyzerError("Ficheiro sem tamanho confirmado ou acima do limite permitido.")
    tg_file = await bot.get_file(file_id)
    if tg_file.file_size is not None and not 0 < tg_file.file_size <= max_bytes:
        raise AnalyzerError("Ficheiro acima do limite permitido.")
    await tg_file.download_to_drive(custom_path=path)
    if not 0 < path.stat().st_size <= max_bytes:
        raise AnalyzerError("Ficheiro vazio ou acima do limite permitido.")


async def _photo_summary(msg, context, data, caption):
    try:
        text = await asyncio.to_thread(ocr_image, data)
        if not text:
            await _reply(msg, "Nenhum texto legível. Envia uma fotografia mais nítida.")
            return
        await _reply(msg, "Transcrição OCR local (não verificada):\n" + text[:12000])
        if _active(context):
            _append_context(context, text)
        if _ai_allowed(context):
            try:
                summary = await asyncio.to_thread(transcribe_and_summarize_text, text[:12000], mode="OCR de fotografia")
                await _reply(msg, "Resumo IA local (não verificado):\n" + summary)
            except AnalyzerError as exc:
                await _reply(msg, str(exc))
    except AnalyzerError as exc:
        await _reply(msg, str(exc))


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _allowed(update, context) or not update.message.photo:
        return
    msg = update.message
    photo = msg.photo[-1]
    caption = (msg.caption or "").strip()
    await _reply(msg, "A analisar a imagem...")
    try:
        with tempfile.TemporaryDirectory(prefix="auto-photo-") as tmp:
            path = Path(tmp) / "photo.jpg"
            await _download(context.bot, photo.file_id, path, MAX_IMAGE, photo.file_size)
            data = path.read_bytes()
            selected=_active(context)
            if caption.casefold() in ('documento','dua','inspeção','inspecao') and selected:
                kind,identifier,key=selected
                text=await asyncio.to_thread(ocr_image,data)
                candidate=await asyncio.to_thread(purchase_intel.document_photo,data,text,kind,identifier)
                if not _session_active(context) or _active(context)!=selected: return
                if not candidate:
                    await _reply(msg,'Fotografia sem identidade coincidente ou sem registos utilizáveis. Nada foi guardado.'); return
                old,_=await _db(get_vehicle_data,key)
                linked=(old or {}).get('independent_vin_v5'); proposed=candidate['doc_evidence'].get('vin')
                if linked and ((proposed and proposed!=linked) or any(e.get('vin') not in (None,linked) for e in candidate['events'])):
                    await _reply(msg,'VIN divergente. Fotografia não associada.'); return
                token=_pending(context,update.effective_user.id,dict(kind='pdf',selected=selected,source='Fotografia fornecida',**candidate))
                preview=[]
                if proposed: preview.append('VIN: '+proposed)
                preview.extend(f"{e['date']} · {e['mileage']} km" for e in candidate['events'])
                preview.extend(e['label'] for e in candidate['doc_evidence']['mentions'])
                await msg.reply_text('Confirma no original antes de associar a '+identifier+':\n'+'\n'.join(preview),reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Associar',callback_data=f'save:{token}'),InlineKeyboardButton('Cancelar',callback_data=f'cancel:{token}')]]))
                return
            if caption.casefold()=='danos' and selected:
                if OWNER_ID<=0 or update.effective_user.id!=OWNER_ID: return
                result=await asyncio.to_thread(purchase_intel.visual_inspect,data)
                if not _session_active(context) or _active(context)!=selected: return
                if result.get('status')!='ok':
                    await _reply(msg,'Análise visual local indisponível.'); return
                if not result.get('rows'):
                    await _reply(msg,'A imagem não produziu observações visuais utilizáveis. Não certifica ausência de danos.'); return
                context.user_data['user_visual_session']=(selected,time.monotonic(),dict(result,association='Fotografia associada pelo utilizador'))
                await _report(msg,context,*selected); return
            try:
                raw_kind, raw_id, confidence, _ = await asyncio.to_thread(extract_vehicle_id_vision, str(path))
                kind, identifier = normalize_identifier(raw_id or "")
                if raw_kind != kind:
                    kind = None
            except Exception as exc:
                logger.warning("Falha de leitura visual: %s", type(exc).__name__)
                kind = None
            if not kind:
                await _photo_summary(msg, context, data, caption)
                return
        token = _pending(context, update.effective_user.id, {"kind": "photo", "identifier_kind": kind,
            "identifier": identifier, "file_id": photo.file_id, "file_size": photo.file_size, "caption": caption})
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"Confirmar {identifier}", callback_data=f"ok:{token}")],
            [InlineKeyboardButton("Transcrever documento/foto", callback_data=f"doc:{token}")],
            [InlineKeyboardButton("Cancelar", callback_data=f"cancel:{token}")],
        ])
        await msg.reply_text(f"Possível leitura: {identifier}. Confirma os caracteres antes de consultar.", reply_markup=keyboard)
    except AnalyzerError as exc:
        await _reply(msg, str(exc))


async def handle_pdf(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _allowed(update, context):
        return
    msg = update.message
    doc = msg.document
    if not doc:
        return
    selected = _active(context)
    name = _safe_name(doc.file_name)
    await _reply(msg, "A ler o PDF localmente...")
    try:
        with tempfile.TemporaryDirectory(prefix="auto-pdf-") as tmp:
            path = Path(tmp) / name
            await _download(context.bot, doc.file_id, path, MAX_PDF, doc.file_size)
            result = await asyncio.to_thread(parse_pdf_detailed, str(path))
    except AnalyzerError as exc:
        await _reply(msg, f"PDF não processado: {exc}")
        return
    events = result["events"]
    pt_history = result.get('pt_history_kind')
    warnings = result["warnings"]
    if warnings:
        await _reply(msg, "Avisos de extração:\n" + "\n".join(warnings))
    if not pt_history and _ai_allowed(context) and result["full_text"].strip():
        try:
            summary = await asyncio.to_thread(transcribe_and_summarize_text, result["full_text"], mode="PDF automóvel")
            if summary:
                await _reply(msg, summary)
        except AnalyzerError as exc:
            await _reply(msg, f"Resumo IA indisponível: {exc}. A extração local continua válida como candidata.")
    if not selected:
        await _reply(msg, f"{len(events)} leituras candidatas. Nenhum registo guardado: seleciona VIN ou matrícula e reenvia o PDF.")
        return
    kind, identifier, key = selected
    if pt_history:
        identity = portugal_history.identity(result['full_text'])
        field = {'VIN': 'vin', 'PLATE': 'plate'}.get(kind)
        expected = identifier.replace('-', '') if field == 'plate' else identifier
        if not identity or not field or identity[field] != expected:
            await _reply(msg, 'Este comprovativo exige VIN ou matrícula explícitos e coincidentes. Seleciona o identificador indicado no PDF e reenvia-o.')
            return
    foreign = any(e.get('source') in DOCUMENT_SOURCES for e in events)
    if kind != 'VIN' and foreign:
        await _reply(msg, 'Seleciona o VIN do próprio veículo e reenvia o relatório estrangeiro.')
        return
    if any(not _identity_ok(e, kind, identifier) for e in events):
        await _reply(msg, "Identidade incompatível ou ambígua no PDF. Não foi associado ao veículo.")
        return
    usable = [e for e in events if _event_date(e) and e.get("mileage_kind") == "odometer" and isinstance(e.get("mileage"), int) and not isinstance(e.get("mileage"), bool)]
    doc_evidence=hs.document_candidates(result['full_text'],kind,identifier)
    if pt_history == 'registry':
        doc_evidence['mentions'] = []
        name = 'Certidão automóvel associada'
    if pt_history == 'insurance':
        doc_evidence['mentions'] = []
        dates = portugal_history.claim_dates(result['full_text'])
        if len(dates) > 25:
            await _reply(msg, 'Divide o documento em excertos com identificação e até 25 datas de sinistro.')
            return
        doc_evidence['claim_dates'] = dates
        if dates:
            await _reply(msg, 'Datas indicadas no comprovativo: ' + ', '.join(dates) + '. Confirma no original.')
    if kind=='PLATE':
        old,_=await _db(get_vehicle_data,key)
        linked=(old or {}).get('independent_vin_v5')
        if linked and (doc_evidence.get('vin') not in (None,linked) or any(e.get('vin') not in (None,linked) for e in events)):
            await _reply(msg,'VIN do documento divergente do VIN já associado; documento não guardado.'); return
    specs = document_specs.extract(result['full_text'], kind, identifier, include_conflicts=True)
    if specs:
        doc_evidence['specs'] = specs
        label = 'Indicações da certidão' if pt_history == 'registry' else 'Campos técnicos encontrados no documento'
        await _reply(msg, label + ':\n' + '\n'.join(
            f'{document_specs.FIELDS[key][0]} · {value}' for key, value in specs.items()
        ))
    mechanical_events = mechanical_report.evidence_from_document(
        result['full_text'], pt_history != 'registry' and document_specs.matches_identity(result['full_text'], kind, identifier),
    )
    if mechanical_events:
        doc_evidence['mechanical_events'] = mechanical_events
        await _reply(msg, f'{len(mechanical_events)} registos de oficina candidatos. Confirma datas, operações e valores no PDF.')
    measurement = (evidence_report.battery_measurement(result['full_text'], kind, identifier, doc_evidence)
                   if pt_history != 'registry' else None)
    if measurement:
        doc_evidence['battery_measurement'] = measurement
        await _reply(msg, f"SoH medido indicado no PDF: {measurement['percent']:g}% em {measurement['date']}. Confirma a medição no original antes de associar.")
    if not specs and not mechanical_events and not measurement and not usable and not doc_evidence['mentions'] and not doc_evidence['vin'] and not doc_evidence.get('claim_dates'):
        await _reply(msg, "Nenhuma leitura real com data utilizável ou menção documental com identidade coincidente foi encontrada. Não foram acrescentados registos.")
        return
    limit = 60 if foreign or pt_history else 15
    preview_rows = []
    for event in usable[:limit]:
        reading = f"{_event_date(event)} — {event['mileage']:,} km".replace(',', ' ')
        status = inspection_label(event)
        if status:
            reading += f" · {event['source']}: {status} (indicado no documento)"
        counts = defect_counts(event)
        if counts:
            reading += ' · ' + ', '.join(f'{DEFECT_LABELS[code]}: {count}' for code, count in counts.items())
        preview_rows.append(f"{reading} (pág. {event.get('page', '?')})")
    preview = '\n'.join(preview_rows)
    if usable:
        await _reply(msg, f"Leituras candidatas para {identifier}:\n{preview}" + (f"\nMais {len(usable)-limit} leituras." if len(usable)>limit else "") + "\nConfirma no original; não são leituras verificadas.")
    if doc_evidence['mentions']:
        await _reply(msg,"Menções encontradas (não comprovam ocorrências):\n"+"\n".join(f"• {e['label']} — {e['date'] or 'sem data'}" for e in doc_evidence['mentions']))
    if doc_evidence['vin']:
        await _reply(msg,"VIN encontrado no mesmo documento: "+doc_evidence['vin']+". Confirma que corresponde ao veículo antes de associar.")
    # Evita guardar texto integral ou bytes na memória de confirmações.
    if len(usable) > limit:
        await _reply(msg, f"Para associar este PDF, cada excerto precisa da identificação e de até {limit} leituras para confirmação.")
        return
    token = _pending(context, update.effective_user.id, {"kind": "pdf", "selected": selected, "events": usable, "source": name, "doc_evidence": doc_evidence})
    await msg.reply_text(f"Associar os dados candidatos do documento a {identifier}?",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Associar", callback_data=f"save:{token}"), InlineKeyboardButton("Cancelar", callback_data=f"cancel:{token}")]]))


async def finance_cmd(update, context):
    if not await _allowed(update, context):
        return
    selected = _active(context)
    snapshot = context.user_data.get('pdf_snapshot')
    command = update.message.text.split()[0].split('@')[0].lstrip('/').lower()
    if (not snapshot or not selected or snapshot['selected'] != selected
            or selected[2] != _record_key(update.effective_user.id, *selected[:2])
            or time.monotonic() - snapshot['created'] >= PENDING_TTL):
        await _reply(update.message, 'Gera primeiro um dossiê com /relatorio.')
        return
    section = snapshot.get('finance', {}).get(command)
    if not section:
        await _reply(update.message, 'Estimativa indisponível para este dossiê.')
        return
    title, rows, note = section
    await _reply(update.message, '\n'.join([title, *(f'{label} · {text}' for label, text in rows), note]))


async def pdf_cmd(update, context):
    if not await _allowed(update, context):
        return
    snapshot = context.user_data.get('pdf_snapshot')
    selected = _active(context)
    if (not snapshot or not selected or snapshot['selected'] != selected
            or selected[2] != _record_key(update.effective_user.id, *selected[:2])
            or time.monotonic() - snapshot.get('created', 0) >= PENDING_TTL):
        await _reply(update.message, 'Usa /relatorio para gerar um dossiê antes de exportar o PDF.')
        return
    await _send_pdf_snapshot(update.message, context, selected, snapshot)


async def _send_pdf_snapshot(message, context, selected, snapshot):
    if not _session_active(context) or _active(context) != selected:
        return
    try:
        data = await asyncio.to_thread(pdf_report.render_pdf, selected[1], snapshot['report'], snapshot['pages'],
                                       photos=snapshot.get('photos', ()), prices=snapshot.get('prices', ()),
                                       mileage=snapshot.get('mileage', ()))
        if _session_active(context) and _active(context) == selected:
            await message.reply_document(document=io.BytesIO(data), filename=pdf_report.filename(selected[1]),
                                         read_timeout=35, write_timeout=60)
    except (ValueError, OSError, ImportError, TelegramError) as exc:
        logger.warning('Envio do PDF indisponível: %s', type(exc).__name__)
        if _session_active(context) and _active(context) == selected:
            await _reply(message, 'Não foi possível enviar o PDF. Usa /pdf para repetir o envio.')


async def status_cmd(update, context):
    if not await _allowed(update, context):
        return
    if OWNER_ID <= 0 or update.effective_user.id != OWNER_ID:
        return
    status = await asyncio.to_thread(admin_status.report)
    if _session_active(context):
        await _reply(update.message, status)


async def compare_cmd(update, context):
    if not await _allowed(update, context):
        return
    now = time.monotonic()
    reports = [(identifier, facts) for identifier, created, facts
               in context.user_data.get('purchase_comparisons', {}).values()
               if now - created < PENDING_TTL]
    if len(reports) < 2:
        await _reply(update.message, 'Consulta pelo menos dois veículos nesta sessão antes de usar /comparar.')
        return
    await _reply(update.message, purchase_tools.comparison_text(reports))


async def workshop_cmd(update, context):
    if not await _allowed(update, context):
        return
    selected = _active(context)
    snapshot = context.user_data.get('pdf_snapshot') or {}
    blocks = snapshot.get('workshop', ())
    if (not selected or snapshot.get('selected') != selected
            or selected[2] != _record_key(update.effective_user.id, *selected[:2])
            or time.monotonic() - snapshot.get('created', 0) >= PENDING_TTL or not blocks):
        await _reply(update.message, 'Gera um dossiê com verificações independentes antes de usar /oficina.')
        return
    try:
        data = await asyncio.to_thread(pdf_report.render_pdf, selected[1],
                                       pdf_report.blocks_text(blocks))
    except (ValueError, OSError, ImportError):
        await _reply(update.message, 'Ficha de oficina indisponível. Tenta novamente após gerar o dossiê.')
        return
    if _session_active(context) and _active(context) == selected:
        await update.message.reply_document(document=io.BytesIO(data), filename='carbot-oficina.pdf')


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    if not await _allowed(update, context):
        return
    view = re.fullmatch(r"view:([A-Za-z0-9_-]{22}):([1-7]|all|photos|listings)", query.data or "")
    if view:
        snapshot = context.user_data.get("report_view")
        if (not query.message or not snapshot or snapshot["selected"] != _active(context)
                or snapshot["selected"][2] != _record_key(query.from_user.id, *snapshot["selected"][:2])
                or not hmac.compare_digest(snapshot.get("token", ""), view.group(1))):
            await query.answer("Dossiê expirado. Usa /relatorio.", show_alert=True)
            return
        await query.answer()
        chosen = view.group(2)
        if chosen in ("photos", "listings"):
            if query.from_user.id != OWNER_ID:
                await _reply(query.message, "Pesquisa reservada ao proprietário.")
                return
            await _send_vehicle_photos(query.message, context, snapshot["selected"], mode=chosen)
            return
        details = snapshot["report"] if chosen == "all" else section_map(snapshot["report"]).get(chosen, "Secção indisponível.")
        if chosen != "all":
            details = f"DOSSIÊ AUTOMÓVEL — {snapshot['selected'][1]}\n\n" + details
        await _send_report_details(query.message, details)
        return
    await query.answer()
    match = re.fullmatch(r"(ok|doc|save|cancel):([A-Za-z0-9_-]{22})", query.data or "")
    if not match or not query.message:
        return
    action, token = match.groups()
    pending = _take_pending(context, query.from_user.id, token, action)
    if pending is None:
        await query.edit_message_text("Pedido expirado ou inválido. Repete o pedido.")
        return
    if action == "cancel":
        await query.edit_message_text("Pedido cancelado.")
    elif action == "ok":
        await query.edit_message_text(f"Confirmado {pending['identifier']}. A consultar...")
        await process_and_send_report(query.message, context, query.from_user.id, pending["identifier_kind"], pending["identifier"])
    elif action == "doc":
        await query.edit_message_text("A transcrever a fotografia original...")
        try:
            with tempfile.TemporaryDirectory(prefix="auto-photo-") as tmp:
                path = Path(tmp) / "photo.jpg"
                await _download(context.bot, pending["file_id"], path, MAX_IMAGE, pending["file_size"])
                data = path.read_bytes()
            await _photo_summary(query.message, context, data, pending["caption"])
        except AnalyzerError as exc:
            await _reply(query.message, str(exc))
    elif action == "save":
        if _active(context) != pending["selected"]:
            await query.edit_message_text("O veículo selecionado mudou. Repete o pedido de associação.")
            return
        kind, identifier, key = pending["selected"]
        await query.edit_message_text("A associar leituras candidatas...")
        evidence = pending.get('doc_evidence') or {}
        linked = evidence.get('vin')
        if linked and kind == 'PLATE':
            old, _ = await _db(get_vehicle_data, key)
            if (old or {}).get('independent_vin_v5') not in (None, linked):
                await _reply(query.message, 'VIN divergente do já associado. Documento não guardado.')
                return
        saved, skipped = await _db(_store_candidates, key, pending["events"], kind, identifier, pending["source"])
        if linked and kind=='PLATE':
            old,_=await _db(get_vehicle_data,key)
            if (old or {}).get('independent_vin_v5') in (None,linked):
                await _db(upsert_vehicle,key,{'independent_vin_v5':linked})
            else: await _reply(query.message,'VIN diferente do já associado; associação anterior mantida.')
        for field, value in evidence.get('specs', {}).items():
            await _db(add_event, key, None, 'Ficha documental: ' + field, None,
                      pending['source'], value, reliability='baixa')
        for when in evidence.get('claim_dates', ()):
            await _db(add_event, key, when, portugal_history.CLAIM, None, 'Documento de seguro/peritagem',
                      'Data de sinistro indicada em documento associado pelo utilizador.', reliability='baixa')
        for event_type, when, details in evidence.get('mechanical_events', ()):
            await _db(add_event, key, when, event_type, None, pending['source'], details, reliability='baixa')
        measurement = evidence.get('battery_measurement')
        if measurement:
            old, _ = await _db(get_vehicle_data, key)
            current_vin = identifier if kind == 'VIN' else (old or {}).get('independent_vin_v5')
            if current_vin == measurement['linked_vin']:
                await _db(add_event, key, measurement['date'], 'SoH documental', None,
                          pending['source'], f"{measurement['percent']:g}%", reliability='baixa')
        for item in evidence.get('mentions',[]):
            if item.get('label') in hs.DOC_TYPES:
                await _db(add_event,key,item.get('date'),'Menção documental: '+item['label'],None,pending['source'],'Menção extraída localmente e confirmada para associação pelo utilizador; ocorrência não verificada.',reliability='baixa')
        await _reply(query.message, f"{saved} leituras guardadas como não verificadas; {skipped} omitidas (duplicadas ou inválidas). Menções documentais associadas quando disponíveis.")
        await _report(query.message, context, kind, identifier, key)


async def _error_handler(update, context):
    # Não registar URL de pedidos, token, documentos ou conteúdo de mensagens.
    logger.error("Erro durante processamento: %s", type(context.error).__name__)
    import traceback
    error = context.error
    if error is not None:
        logger.error("Diagnostico: causa=%s; percurso=%s", type(error.__cause__).__name__, " > ".join(f"{Path(f.filename).name}:{f.lineno}:{f.name}" for f in traceback.extract_tb(error.__traceback__)))
    if isinstance(update, Update) and _private(update) and update.effective_message:
        try:
            await _reply(update.effective_message, "Não foi possível concluir o pedido. Algumas operações podem ter sido guardadas; usa /relatorio antes de repetir.")
        except Exception:
            pass


async def _post_init(app):
    await _db(init_db)


def main():
    if not TELEGRAM_TOKEN or TELEGRAM_TOKEN == "COLOCA_AQUI_O_TEU_TOKEN":
        raise SystemExit("Configura TELEGRAM_TOKEN nas variáveis de ambiente.")
    if OWNER_ID < 0:
        raise SystemExit("OWNER_ID inválido.")
    if len(BOT_PASSWORD) < 12 or len(BOT_PASSWORD) > 128 or not BOT_PASSWORD.strip() or BOT_PASSWORD.startswith("/") or "\n" in BOT_PASSWORD or "\r" in BOT_PASSWORD or BOT_PASSWORD == INVITE_CODE:
        raise SystemExit("Configura BOT_PASSWORD com 12 a 128 caracteres, numa só linha, diferente do código de convite e sem começar por /.")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    for name in ("plate_lookup", "vehicle_photos"):
        logging.getLogger(name).setLevel(logging.INFO)
    for name in ("httpx", "httpcore", "telegram", "telegram.ext"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    if OWNER_ID == 0:
        print("Modo configuração: envia /start para obter o ID e define OWNER_ID. Nenhum acesso ativo.")
    app = Application.builder().token(TELEGRAM_TOKEN).concurrent_updates(False).post_init(_post_init).build()
    for command, handler in (("start", start), ("convite", invite_cmd), ("novo", new_cmd), ("relatorio", report_cmd), ("pdf", pdf_cmd), ("comparar", compare_cmd), ("estado", status_cmd), ("oficina", workshop_cmd), ("ia", ai_cmd), ("entrar", login_cmd), ("bloquear", lock_cmd), ("valor", market_cmd), ("dados", data_cmd), ("fontes", sources_cmd), ("investigar", investigate_cmd), ("pesquisa", search_cmd), ("custo", cost_cmd), ("iuc", finance_cmd), ("isv", finance_cmd), ("importacao", finance_cmd), ("km", mileage_cmd), ("registar", observation_cmd), ("apagarregistos", delete_observations_cmd)):
        app.add_handler(CommandHandler(command, handler))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.Document.PDF, handle_pdf))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_error_handler(_error_handler)
    print("Bot Telegram a correr em modo privado.")
    try:
        app.run_polling(allowed_updates=["message", "callback_query"])
    finally:
        DB_WORKER.shutdown(wait=True)


if __name__ == "__main__":
    main()
