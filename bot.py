"""Bot Telegram para análise automóvel. Python 3.10+, python-telegram-bot 20+.
Mantém a API existente de database, connectors e message_formatter.
"""
from __future__ import annotations

import asyncio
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
from telegram.error import BadRequest
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    filters, ContextTypes,
)
from database import (
    init_db, upsert_vehicle, add_event, get_vehicle_data,
    is_user_allowed, grant_access,
)
from connectors import run_all_connectors
from vision_ocr import extract_vehicle_id_vision
from analyzer import (
    AnalyzerError, parse_pdf_detailed, analyze_detailed,
    generate_gemini_vehicle_brief, transcribe_and_summarize_image,
    transcribe_and_summarize_text,
)
from message_formatter import build_chat_report_messages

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
    base = identifier if kind == "VIN" else f"PLATE_{identifier}"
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
                "extra_context", "pending", "ai_opt_in"):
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
        await _reply(msg, "Sessão desbloqueada. Envia um VIN, matrícula, documento ou fotografia.\nO acesso expira após 30 minutos de inatividade.\nUsa /ia on se pretenderes ativar novamente a IA externa.")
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
    return os.getenv("GEMINI_ALLOW_EXTERNAL", "").strip().lower() in {"1", "true", "yes"}


def _ai_allowed(context):
    return _external_enabled() and context.user_data.get("ai_opt_in") is True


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
                for field in ("vin", "plate", "page", "source_hash", "method", "mileage_kind", "unit"):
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


async def _report(msg, context, kind, identifier, key):
    vehicle, stored = await _db(get_vehicle_data, key)
    events = _read_events(stored)
    result = await asyncio.to_thread(analyze_detailed, events,
        expected_vin=identifier if kind == "VIN" else None,
        expected_plate=identifier if kind == "PLATE" else None)
    alerts = [a["message"] for a in result["alerts"]] or ["Sem anomalias nas leituras analisadas; não garante ausência de risco."]
    # O formatador antigo ainda não conhece a confiança separada do risco.
    try:
        chunks = build_chat_report_messages(identifier=identifier, vehicle=vehicle or {}, events=events,
            alerts=alerts, questions=result["questions"][:5], risk_level=result["risk_level"])
    except Exception as exc:
        logger.warning("Falha do formatador: %s", type(exc).__name__)
        chunks = None
    if chunks:
        await send_chunks(msg, chunks)
    else:
        await _reply(msg, "Relatório: " + identifier + "\n" + "\n".join(alerts))
    await _reply(msg, f"Risco documental: {result['risk_level']}\nConfiança: {result['confidence']}\n"
        f"Datas utilizáveis: {result['coverage']['usable_dates']}\nRisco mecânico: {result['technical_risk']}\n"
        "Leituras extraídas não certificam autenticidade, fraude ou estado mecânico.")
    if _ai_allowed(context):
        try:
            brief = await asyncio.to_thread(generate_gemini_vehicle_brief, identifier, vehicle or {}, events, alerts,
                extra_context=context.user_data.get("extra_context", ""))
            if brief:
                await _reply(msg, "Análise complementar da IA (não verificada):\n\n" + brief)
        except AnalyzerError as exc:
            await _reply(msg, f"Relatório local disponível. Análise IA indisponível: {exc}")


async def process_and_send_report(target_msg, context: ContextTypes.DEFAULT_TYPE, user_id: int, kind: str, identifier: str):
    _, _, key = _select(context, user_id, kind, identifier)
    try:
        specs, events = await asyncio.to_thread(run_all_connectors, kind, identifier)
    except Exception as exc:
        logger.warning("Falha nos conectores: %s", type(exc).__name__)
        await _db(_connector_save, key, {}, [], kind, identifier)
        await _reply(target_msg, "Fontes externas indisponíveis. O relatório usa apenas os dados locais disponíveis.")
    else:
        saved, skipped = await _db(_connector_save, key, specs, events, kind, identifier)
        if skipped:
            await _reply(target_msg, f"Fontes externas: {saved} leituras novas; {skipped} omitidas por duplicação ou dados insuficientes.")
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
    await _reply(update.message, "Envia um VIN ou uma matrícula portuguesa para consultar fontes externas e criar um relatório.\n"
        "Podes enviar PDFs, fotografias e anúncios. Os documentos não são considerados verificados automaticamente.\n\n"
        "/novo — limpar seleção e notas da sessão\n/relatorio — relatório local do veículo selecionado\n"
        "/ia — ativar ou desativar o envio para análise externa nesta sessão\n"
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
        for key in ("active_vehicle", "extra_context", "pending"):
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
    if not _external_enabled():
        context.user_data.pop("ai_opt_in", None)
        await _reply(update.message, "Análise externa desativada pelo administrador.")
        return
    arg = context.args[0].lower() if context.args else ""
    if arg == "on":
        context.user_data["ai_opt_in"] = True
        await _reply(update.message, "IA externa ativada nesta sessão. Texto, imagens e dados do veículo necessários à análise poderão ser enviados a fornecedores externos. Usa /ia off para desativar.")
    elif arg == "off":
        context.user_data.pop("ai_opt_in", None)
        context.user_data.pop("pending", None)
        context.user_data.pop("extra_context", None)
        await _reply(update.message, "IA externa desativada. Notas temporárias e pedidos pendentes limpos.")
    else:
        await _reply(update.message, "A IA externa pode enviar dados a fornecedores externos (incluindo Gemini). Remove dados pessoais de terceiros.\n"
            "Usa /ia on para autorizar nesta sessão ou /ia off para desativar. Estado: " + ("ativa" if _ai_allowed(context) else "inativa"))


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _authorized(update):
        return
    if not _session_active(context) and await _login_text(update, context):
        return
    if not await _allowed(update, context):
        return
    raw = (update.message.text or "").strip()
    kind, identifier = normalize_identifier(raw)
    if kind:
        await _reply(update.message, f"A verificar {identifier}...")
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
    if not _ai_allowed(context):
        await _reply(msg, "Para transcrever fotografias com IA externa, consulta /ia e volta a enviar a fotografia.")
        return
    try:
        summary = await asyncio.to_thread(transcribe_and_summarize_image, data, mime_type="image/jpeg", caption=caption)
        if summary and _active(context):
            _append_context(context, summary)
        await _reply(msg, summary or "Não foi possível transcrever a fotografia.")
    except AnalyzerError as exc:
        await _reply(msg, f"Análise da fotografia indisponível: {exc}")


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _allowed(update, context) or not update.message.photo:
        return
    msg = update.message
    if not _ai_allowed(context):
        await _reply(msg, "A leitura de imagens está desativada nesta sessão. Consulta /ia ou envia o identificador por texto.")
        return
    photo = msg.photo[-1]
    caption = (msg.caption or "").strip()
    await _reply(msg, "A analisar a imagem...")
    try:
        with tempfile.TemporaryDirectory(prefix="auto-photo-") as tmp:
            path = Path(tmp) / "photo.jpg"
            await _download(context.bot, photo.file_id, path, MAX_IMAGE, photo.file_size)
            data = path.read_bytes()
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
    warnings = result["warnings"]
    if warnings:
        await _reply(msg, "Avisos de extração:\n" + "\n".join(warnings))
    if _ai_allowed(context) and result["full_text"].strip():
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
    if any(not _identity_ok(e, kind, identifier) for e in events):
        await _reply(msg, "Identidade incompatível ou ambígua no PDF. Não foi associado ao veículo.")
        return
    usable = [e for e in events if _event_date(e) and e.get("mileage_kind") == "odometer" and isinstance(e.get("mileage"), int) and not isinstance(e.get("mileage"), bool)]
    if not usable:
        await _reply(msg, "Nenhuma leitura real com data utilizável foi encontrada. Não foram acrescentados registos.")
        return
    preview = "\n".join(f"{_event_date(e)} — {e['mileage']:,} km (pág. {e.get('page', '?')})".replace(",", " ") for e in usable[:15])
    await _reply(msg, f"Leituras candidatas para {identifier}:\n{preview}" + (f"\nMais {len(usable)-15} leituras." if len(usable)>15 else "") + "\nConfirma no original; não são leituras verificadas.")
    # Evita guardar texto integral ou bytes na memória de confirmações.
    if len(usable) > 15:
        await _reply(msg, "Divide o PDF em documentos com até 15 leituras para poderes confirmar todas.")
        return
    token = _pending(context, update.effective_user.id, {"kind": "pdf", "selected": selected, "events": usable, "source": name})
    await msg.reply_text(f"Associar estas {len(usable)} leituras não verificadas a {identifier}?",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Associar", callback_data=f"save:{token}"), InlineKeyboardButton("Cancelar", callback_data=f"cancel:{token}")]]))


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    if not await _allowed(update, context):
        return
    await query.answer()
    match = re.fullmatch(r"(ok|doc|save|cancel):([A-Za-z0-9_-]{22})", query.data or "")
    if not match or not query.message:
        return
    action, token = match.groups()
    pending = _take_pending(context, query.from_user.id, token, action)
    if pending is None:
        await query.edit_message_text("Pedido expirado ou inválido. Envia novamente o documento ou fotografia.")
        return
    if action == "cancel":
        await query.edit_message_text("Pedido cancelado.")
    elif action == "ok":
        await query.edit_message_text(f"Confirmado {pending['identifier']}. A consultar...")
        await process_and_send_report(query.message, context, query.from_user.id, pending["identifier_kind"], pending["identifier"])
    elif action == "doc":
        await query.edit_message_text("A transcrever a fotografia original...")
        if not _ai_allowed(context):
            await _reply(query.message, "IA externa desativada. Consulta /ia.")
            return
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
            await query.edit_message_text("O veículo selecionado mudou. Reenvia o PDF.")
            return
        kind, identifier, key = pending["selected"]
        await query.edit_message_text("A associar leituras candidatas...")
        saved, skipped = await _db(_store_candidates, key, pending["events"], kind, identifier, pending["source"])
        await _reply(query.message, f"{saved} leituras guardadas como não verificadas; {skipped} omitidas (duplicadas ou inválidas).")
        await _report(query.message, context, kind, identifier, key)


async def _error_handler(update, context):
    # Não registar URL de pedidos, token, documentos ou conteúdo de mensagens.
    logger.error("Erro durante processamento: %s", type(context.error).__name__)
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
    for name in ("httpx", "httpcore", "telegram", "telegram.ext"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    if OWNER_ID == 0:
        print("Modo configuração: envia /start para obter o ID e define OWNER_ID. Nenhum acesso ativo.")
    app = Application.builder().token(TELEGRAM_TOKEN).concurrent_updates(False).post_init(_post_init).build()
    for command, handler in (("start", start), ("convite", invite_cmd), ("novo", new_cmd), ("relatorio", report_cmd), ("ia", ai_cmd), ("entrar", login_cmd), ("bloquear", lock_cmd)):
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