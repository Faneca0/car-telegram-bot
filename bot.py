import os
import re
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
)

from database import (
    init_db,
    upsert_vehicle,
    add_event,
    get_vehicle_data,
    is_user_allowed,
    grant_access,
)
from connectors import run_all_connectors
from vision_ocr import extract_vehicle_id_vision
from analyzer import (
    parse_pdf_document,
    analyze_full,
    generate_gemini_vehicle_brief,
    transcribe_and_summarize_image,
    transcribe_and_summarize_text,
)
from message_formatter import build_chat_report_messages

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "COLOCA_AQUI_O_TEU_TOKEN")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
INVITE_CODE = os.getenv("INVITE_CODE", "AMIGO123")

VIN_REGEX = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$", re.IGNORECASE)
PT_PLATE_REGEX = re.compile(
    r"^(?:[A-Z]{2}-\d{2}-[A-Z]{2}|\d{2}-[A-Z]{2}-\d{2}|\d{2}-\d{2}-[A-Z]{2}|[A-Z]{2}-\d{2}-\d{2})$",
    re.IGNORECASE,
)

USER_ACTIVE_KEY = {}
USER_EXTRA_CONTEXT = {}
PENDING_CONFIRMATIONS = {}


def normalize_identifier(text: str):
    cleaned = (text or "").strip().upper()
    if VIN_REGEX.match(cleaned):
        return "VIN", cleaned

    compact = re.sub(r"[\s]+", "-", cleaned)
    if PT_PLATE_REGEX.match(compact):
        return "PLATE", compact

    alnum = re.sub(r"[^A-Z0-9]", "", cleaned)
    if 5 <= len(alnum) <= 10 and re.search(r"[A-Z]", alnum) and re.search(r"\d", alnum):
        formatted = f"{alnum[0:2]}-{alnum[2:4]}-{alnum[4:6]}" if len(alnum) == 6 else alnum
        return "PLATE", formatted

    return None, cleaned


async def send_chunks(target_msg, chunks: list):
    for chunk in chunks:
        await target_msg.reply_text(chunk, parse_mode="HTML")


def _append_context(user_id: int, record_key: str, text: str):
    if not text:
        return
    key = f"{user_id}:{record_key or 'GENERAL'}"
    prev = USER_EXTRA_CONTEXT.get(key, "")
    USER_EXTRA_CONTEXT[key] = (prev + "\n" + text.strip())[-3500:]


def _get_context(user_id: int, record_key: str) -> str:
    key = f"{user_id}:{record_key or 'GENERAL'}"
    return USER_EXTRA_CONTEXT.get(key, "")


async def process_and_send_report(
    target_msg, context: ContextTypes.DEFAULT_TYPE, user_id: int, kind: str, identifier: str
):
    record_key = identifier if kind == "VIN" else f"PLATE_{identifier}"
    USER_ACTIVE_KEY[user_id] = record_key

    specs, connector_events = run_all_connectors(kind, identifier)
    upsert_vehicle(record_key, specs)

    add_event(
        record_key,
        datetime.now().strftime("%Y-%m-%d"),
        f"Consulta ({kind})",
        None,
        "Bot Telegram",
        f"Identificador consultado: {identifier}",
        reliability="alta",
    )
    for ev in connector_events:
        add_event(
            record_key,
            ev.get("date") or ev.get("event_date") or datetime.now().strftime("%Y-%m-%d"),
            ev.get("type", "Registo"),
            ev.get("mileage"),
            ev.get("source", "Fonte Gratuita"),
            ev.get("details", ""),
            reliability=ev.get("reliability", "media"),
        )

    vehicle, events = get_vehicle_data(record_key)
    alerts, questions, risk_level = analyze_full(events)

    chunks = build_chat_report_messages(
        identifier=identifier,
        vehicle=vehicle,
        events=events,
        alerts=alerts,
        questions=questions,
        risk_level=risk_level,
    )
    await send_chunks(target_msg, chunks)

    extra_ctx = _get_context(user_id, record_key)
    brief = generate_gemini_vehicle_brief(
        identifier=identifier,
        specs=vehicle or specs,
        events=events,
        alerts=alerts,
        extra_context=extra_ctx,
    )
    if brief:
        await target_msg.reply_text(f"Análise & Pontos Cruciais:\n\n{brief[:3800]}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    args = context.args

    if args and args[0] == INVITE_CODE:
        grant_access(user.id, label=user.username or user.first_name or "Convidado")
        await update.message.reply_text(
            "Acesso de teste ativado.\n\n"
            "Envia um VIN ou matrícula (texto ou foto), PDFs/fotos de documentos ou o texto de um anúncio."
        )
        return

    if not is_user_allowed(user.id, OWNER_ID):
        await update.message.reply_text(
            f"Bot privado. Se fores o dono, configura OWNER_ID={user.id} nas variáveis de ambiente."
        )
        return

    await update.message.reply_text(
        f"Pronto. O teu ID é {user.id}.\n\n"
        "• Envia VIN ou matrícula (texto ou foto) para relatório + pontos cruciais.\n"
        "• Cola texto de anúncios/notas ou envia PDFs/fotos de documentos para transcrever e resumir.\n"
        "• Usa /convite para gerar o link privado de teste."
    )


async def invite_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        return
    bot_username = (await context.bot.get_me()).username
    link = f"https://t.me/{bot_username}?start={INVITE_CODE}"
    await update.message.reply_text(f"Link privado para o teu amigo:\n{link}")


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not is_user_allowed(user.id, OWNER_ID):
        return

    raw_text = (update.message.text or "").strip()
    kind, identifier = normalize_identifier(raw_text)

    if kind:
        await update.message.reply_text(f"A verificar {identifier}...")
        await process_and_send_report(update.message, context, user.id, kind, identifier)
        return

    # Se não for VIN nem matrícula, mas tiver contexto suficiente (ex.: anúncio, motor, km, notas)
    if len(raw_text) >= 12:
        active_key = USER_ACTIVE_KEY.get(user.id)
        _append_context(user.id, active_key, raw_text)
        summary = transcribe_and_summarize_text(raw_text, mode="anúncio/nota de veículo")
        if summary:
            await update.message.reply_text(summary[:3800])
        else:
            await update.message.reply_text("Nota guardada em contexto. Envia um VIN ou matrícula para cruzar.")
        return

    await update.message.reply_text("Envia um VIN (17 caracteres), matrícula, texto de anúncio/nota, foto ou PDF.")


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not is_user_allowed(user.id, OWNER_ID) or not update.message.photo:
        return

    await update.message.reply_text("A analisar a imagem...")
    os.makedirs("downloads", exist_ok=True)
    photo_file = await update.message.photo[-1].get_file()
    img_path = os.path.join("downloads", f"photo_{user.id}_{photo_file.file_unique_id}.jpg")
    await photo_file.download_to_drive(img_path)

    kind, identifier, confidence, note = extract_vehicle_id_vision(img_path)

    if kind and identifier and confidence == "alta":
        try:
            os.remove(img_path)
        except Exception:
            pass
        await update.message.reply_text(f"Detetado {identifier} ({kind}). A gerar relatório...")
        await process_and_send_report(update.message, context, user.id, kind, identifier)
        return

    if kind and identifier:
        token = f"{user.id}_{photo_file.file_unique_id[:8]}"
        PENDING_CONFIRMATIONS[token] = (kind, identifier)
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(f"Confirmar {identifier}", callback_data=f"ok:{token}"),
                    InlineKeyboardButton("Transcrever documento/foto", callback_data=f"doc:{token}"),
                ]
            ]
        )
        await update.message.reply_text(
            f"Possível leitura ({confidence}): {identifier} ({kind}). O que queres fazer?",
            reply_markup=keyboard,
        )
        return

    # Caso não seja matrícula/VIN claro: transcreve e resume o documento/foto com Gemini
    try:
        with open(img_path, "rb") as f:
            img_bytes = f.read()
    finally:
        try:
            os.remove(img_path)
        except Exception:
            pass

    caption = (update.message.caption or "").strip()
    doc_summary = transcribe_and_summarize_image(img_bytes, mime_type="image/jpeg", caption=caption)
    active_key = USER_ACTIVE_KEY.get(user.id)
    if doc_summary:
        _append_context(user.id, active_key, doc_summary)
        await update.message.reply_text(doc_summary[:3800])
    else:
        await update.message.reply_text(
            f"Não consegui ler VIN/matrícula ({note}) nem resumir a imagem. Tenta uma foto mais nítida."
        )


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    if not is_user_allowed(user_id, OWNER_ID):
        return

    action, token = query.data.split(":", 1)
    pending = PENDING_CONFIRMATIONS.pop(token, None)
    if not pending:
        await query.edit_message_text("Pedido expirado. Envia a foto ou texto novamente.")
        return

    if action == "doc":
        await query.edit_message_text("Sem problema. Envia o VIN ou matrícula por texto, ou outra foto nítida.")
        return

    kind, identifier = pending
    await query.edit_message_text(f"Confirmado {identifier}. A gerar relatório...")
    await process_and_send_report(query.message, context, user_id, kind, identifier)


async def handle_pdf(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not is_user_allowed(user.id, OWNER_ID):
        return

    record_key = USER_ACTIVE_KEY.get(user.id)
    if not record_key:
        await update.message.reply_text("Envia primeiro um VIN ou matrícula para associar este PDF.")
        return

    doc = update.message.document
    safe_name = os.path.basename(doc.file_name or "documento.pdf")
    os.makedirs("downloads", exist_ok=True)
    local_path = os.path.join("downloads", f"{user.id}_{safe_name}")
    tg_file = await context.bot.get_file(doc.file_id)
    await tg_file.download_to_drive(local_path)

    try:
        parsed = parse_pdf_document(local_path)
        if isinstance(parsed, tuple):
            extracted, full_text = parsed
        else:
            extracted, full_text = parsed, ""
    finally:
        try:
            os.remove(local_path)
        except Exception:
            pass

    for ev in extracted:
        add_event(
            record_key,
            ev.get("date") or ev.get("event_date") or datetime.now().strftime("%Y-%m-%d"),
            ev.get("type", "Registo PDF"),
            ev.get("mileage"),
            safe_name,
            ev.get("details", ""),
            reliability="alta",
        )

    if full_text:
        pdf_summary = transcribe_and_summarize_text(full_text, mode=f"PDF ({safe_name})")
        if pdf_summary:
            _append_context(user.id, record_key, pdf_summary)
            await update.message.reply_text(pdf_summary[:3800])

    await update.message.reply_text(f"Adicionados {len(extracted)} registos a {record_key}. A atualizar relatório...")
    kind = "VIN" if not record_key.startswith("PLATE_") else "PLATE"
    identifier = record_key if kind == "VIN" else record_key.replace("PLATE_", "", 1)
    await process_and_send_report(update.message, context, user.id, kind, identifier)


def main():
    if OWNER_ID == 0:
        print("AVISO: OWNER_ID esta em 0. Envia /start ao bot para veres o teu ID e configura OWNER_ID.")
    init_db()
    app = Application.builder().token(TELEGRAM_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("convite", invite_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.Document.PDF, handle_pdf))
    app.add_handler(CallbackQueryHandler(handle_callback))

    print("Bot (modo chat, fontes gratuitas + Gemini) a correr...")
    app.run_polling()


if __name__ == "__main__":
    main()
