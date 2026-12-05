import os
import asyncio
import logging
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

TOKEN = os.getenv("BOT_TOKEN")
PAGE_SIZE = 10
MAX_SELECTED = 10
MAX_FILE_SIZE = 45 * 1024 * 1024

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


def is_supported_url(text: str) -> bool:
    try:
        parsed = urlparse(text.strip())
        host = (parsed.hostname or "").lower()
        return (
            host == "instagram.com"
            or host.endswith(".instagram.com")
            or host == "tiktok.com"
            or host.endswith(".tiktok.com")
        )
    except Exception:
        return False


def search_songs(query: str) -> list:
    options = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
        "socket_timeout": 25,
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info("scsearch20:" + query, download=False)

    results = []
    seen = set()

    for item in (info or {}).get("entries") or []:
        if not item:
            continue

        title = (item.get("title") or "Nomsiz qo'shiq").strip()
        url = item.get("webpage_url") or item.get("url")

        # SoundCloud qidiruv natijasida odatda to'liq URL keladi.
        if not url or not str(url).startswith(("http://", "https://")):
            continue
        if url in seen:
            continue

        seen.add(url)
        results.append({"title": title, "url": url})

        if len(results) >= 20:
            break

    return results


def download_music(url: str, folder: str) -> Path:
    options = {
        "format": "bestaudio/best",
        "outtmpl": str(Path(folder) / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 40,
        "retries": 2,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }],
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])

    files = list(Path(folder).glob("*.mp3"))
    if not files:
        raise RuntimeError("MP3 tayyor bo'lmadi")

    return files[0]


def page_count(results: list) -> int:
    return max(1, (len(results) + PAGE_SIZE - 1) // PAGE_SIZE)


def results_text(results: list, selected: set, downloaded: set, page: int) -> str:
    start = page * PAGE_SIZE
    end = min(start + PAGE_SIZE, len(results))

    lines = ["🎵 Topilgan qo'shiqlar:"]
    for i in range(start, end):
        song = results[i]
        if i in downloaded:
            mark = "📥"
        elif i in selected:
            mark = "✅"
        else:
            mark = "▫️"
        lines.append(f"{i + 1}. {mark} {song['title'][:75]}")

    lines.extend([
        "",
        f"Tanlangan: {len(selected)} / {MAX_SELECTED}",
        "Qo'shiq tanlash uchun pastdagi raqamni bosing.",
    ])
    return "\n".join(lines)


def make_keyboard(results: list, selected: set, downloaded: set, page: int):
    total_pages = page_count(results)
    page = max(0, min(page, total_pages - 1))
    start = page * PAGE_SIZE
    end = min(start + PAGE_SIZE, len(results))

    rows = []
    numbers = []
    for i in range(start, end):
        if i in downloaded:
            mark = "📥"
        elif i in selected:
            mark = "✅"
        else:
            mark = str(i + 1)
        numbers.append(
            InlineKeyboardButton(mark, callback_data=f"s:{i}")
        )

    for i in range(0, len(numbers), 5):
        rows.append(numbers[i:i + 5])

    navigation = []
    if page > 0:
        navigation.append(
            InlineKeyboardButton("⬅️", callback_data=f"p:{page - 1}")
        )
    navigation.append(
        InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="noop")
    )
    if page < total_pages - 1:
        navigation.append(
            InlineKeyboardButton("➡️", callback_data=f"p:{page + 1}")
        )
    rows.append(navigation)

    pending = selected - downloaded
    if pending:
        rows.append([
            InlineKeyboardButton(
                f"📥 Yuklab olish ({len(pending)})",
                callback_data="download",
            )
        ])

    rows.append([
        InlineKeyboardButton("🗑 Tozalash", callback_data="clear")
    ])
    return InlineKeyboardMarkup(rows)


async def show_results(message, context, page=None):
    results = context.user_data.get("songs", [])
    selected = context.user_data.setdefault("selected", set())
    downloaded = context.user_data.setdefault("downloaded", set())

    if page is None:
        page = context.user_data.get("page", 0)
    page = max(0, min(page, page_count(results) - 1))
    context.user_data["page"] = page

    await message.edit_text(
        results_text(results, selected, downloaded, page),
        reply_markup=make_keyboard(results, selected, downloaded, page),
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎵 Xush kelibsiz!\n"
        "Qo'shiq nomini yoki ijrochini yozing."
    )


async def get_music(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    query = update.message.text.strip()
    if not query:
        return
    if len(query) > 300:
        await update.message.reply_text("Matn juda uzun.")
        return

    status = await update.message.reply_text("🔎 Qidirilmoqda...")

    try:
        if is_supported_url(query):
            with tempfile.TemporaryDirectory() as folder:
                audio = await asyncio.to_thread(download_music, query, folder)

                if audio.stat().st_size > MAX_FILE_SIZE:
                    await status.edit_text("Fayl juda katta.")
                    return

                with audio.open("rb") as file:
                    await update.message.reply_audio(
                        audio=file,
                        title=audio.stem[:64],
                        caption="🎵 Musiqa Izla Bot",
                    )
            await status.delete()
            return

        if "://" in query:
            await status.edit_text(
                "Instagram yoki TikTok havolasini yuboring."
            )
            return

        results = await asyncio.to_thread(search_songs, query)
        if not results:
            await status.edit_text("Qo'shiqlar topilmadi. Boshqa nom bilan urinib ko'ring.")
            return

        context.user_data["songs"] = results
        context.user_data["selected"] = set()
        context.user_data["downloaded"] = set()
        context.user_data["page"] = 0

        await status.edit_text(
            results_text(results, set(), set(), 0),
            reply_markup=make_keyboard(results, set(), set(), 0),
        )

    except Exception as error:
        logger.exception("Qidiruv/yuklash xatosi: %s", error)
        await status.edit_text(
            "Xatolik yuz berdi. Boshqa nom bilan qayta urinib ko'ring."
        )


async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    results = context.user_data.get("songs", [])
    if not results:
        await query.answer("Avval qo'shiq nomini yuboring.", show_alert=True)
        return

    selected = context.user_data.setdefault("selected", set())
    downloaded = context.user_data.setdefault("downloaded", set())
    page = context.user_data.get("page", 0)

    if query.data == "noop":
        await query.answer()
        return

    if query.data.startswith("p:"):
        await query.answer()
        new_page = int(query.data.split(":", 1)[1])
        await show_results(query.message, context, new_page)
        return

    if query.data.startswith("s:"):
        index = int(query.data.split(":", 1)[1])
        if not 0 <= index < len(results):
            return

        if index in downloaded:
            await query.answer("Bu qo'shiq avval yuklangan.", show_alert=True)
            return

        if index in selected:
            selected.remove(index)
        elif len(selected) >= MAX_SELECTED:
            await query.answer(
                f"Bir martada ko'pi bilan {MAX_SELECTED} ta qo'shiq tanlanadi.",
                show_alert=True,
            )
            return
        else:
            selected.add(index)

        await query.answer()
        context.user_data["selected"] = selected
        await show_results(query.message, context, page)
        return

    if query.data == "clear":
        await query.answer()
        selected.clear()
        context.user_data["selected"] = selected
        await show_results(query.message, context, page)
        return

    if query.data == "download":
        pending = sorted(selected - downloaded)
        if not pending:
            await query.answer("Yuklab olinadigan qo'shiq yo'q.", show_alert=True)
            return

        await query.answer()
        await query.edit_message_text(
            f"⏳ {len(pending)} ta qo'shiq yuklanmoqda..."
        )

        success = 0
        failed = 0

        for index in pending:
            song = results[index]
            try:
                with tempfile.TemporaryDirectory() as folder:
                    audio = await asyncio.to_thread(
                        download_music, song["url"], folder
                    )

                    if audio.stat().st_size > MAX_FILE_SIZE:
                        failed += 1
                        continue

                    with audio.open("rb") as file:
                        await context.bot.send_audio(
                            chat_id=query.message.chat_id,
                            audio=file,
                            title=song["title"][:64],
                            caption="🎵 Musiqa Izla Bot",
                        )

                downloaded.add(index)
                success += 1

            except Exception as error:
                logger.warning("Yuklash xatosi: %s | %s", song["title"], error)
                failed += 1

        context.user_data["downloaded"] = downloaded
        # Yuklanganlari tanlovdan chiqariladi, ammo ro'yxatda 📥 belgisi qoladi.
        selected.difference_update(downloaded)
        context.user_data["selected"] = selected

        await query.edit_message_text(
            f"✅ Tayyor!\n"
            f"📥 Yuklandi: {success} ta\n"
            f"❌ Xato: {failed} ta",
            reply_markup=make_keyboard(results, selected, downloaded, page),
        )


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN topilmadi. GitHub Secrets ichida BOT_TOKEN bo'lishi kerak.")

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, get_music))
    app.add_handler(CallbackQueryHandler(buttons))

    logger.info("Musiqa Izla Bot ishga tushdi")
    app.run_polling()
