import json
import os
import re
import time
import telebot
from google import genai

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN") or os.environ.get("BOT_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

if not TELEGRAM_TOKEN or not GEMINI_API_KEY:
    raise ValueError("Missing TELEGRAM_TOKEN (or BOT_TOKEN) or GEMINI_API_KEY environment variables.")

bot = telebot.TeleBot(TELEGRAM_TOKEN)
client = genai.Client(api_key=GEMINI_API_KEY)

ARCHIVE_FILE = "study_archive.json"


def load_archive() -> list:
    if not os.path.exists(ARCHIVE_FILE):
        return []
    try:
        with open(ARCHIVE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def save_archive(data: list) -> None:
    tmp_file = f"{ARCHIVE_FILE}.tmp"
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_file, ARCHIVE_FILE)


def extract_json_object(text: str) -> dict:
    cleaned = re.sub(r"```(?:json)?|```", "", text).strip()
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        return json.loads(match.group(0))
    return json.loads(cleaned)


def sanitize_tag(tag: str) -> str:
    cleaned = re.sub(r"[^\w\u0600-\u06FF]+", "_", str(tag).strip().lower())
    return cleaned.strip("_")


def analyze_study_item(content_text: str, item_type: str, file_name: str = "") -> dict:
    prompt = f"""
You are a study archive assistant. Analyze the following study item and return ONLY a valid JSON object with these exact keys:
- "title": short clear title in Arabic or English matching the content (max 8 words)
- "subject": main subject or topic tag (e.g., Anatomy, Histology, Physiology, Biochemistry, English, Research, General)
- "tags": list of 2 to 5 short keyword tags (lowercase strings without spaces)
- "summary": concise 1-2 sentence summary of what this item is about

Item Type: {item_type}
File Name: {file_name or "None"}
Content:
{content_text[:3000]}
"""
    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
        )
        raw_text = (response.text or "").strip()
        parsed = extract_json_object(raw_text)
        title = str(parsed.get("title") or file_name or "مادة دراسية").strip()
        subject = str(parsed.get("subject") or "General").strip()
        tags = parsed.get("tags")
        if not isinstance(tags, list) or not tags:
            tags = [subject.lower()]
        clean_tags = [sanitize_tag(t) for t in tags if sanitize_tag(t)][:5]
        if not clean_tags:
            clean_tags = ["study", item_type.lower().replace(" ", "_")]
        summary = str(parsed.get("summary") or "تم حفظ العنصر في الأرشيف الدراسي.").strip()
        return {
            "title": title,
            "subject": subject,
            "tags": clean_tags,
            "summary": summary,
        }
    except Exception:
        fallback_title = file_name or content_text[:40].strip() or "مادة محفوظة"
        return {
            "title": fallback_title,
            "subject": "General",
            "tags": ["study", item_type.lower().replace(" ", "_")],
            "summary": "تم حفظ العنصر في الأرشيف الدراسي.",
        }


def add_item_to_archive(chat_id: int, entry: dict) -> int:
    archive = load_archive()
    new_id = (max([item.get("id", 0) for item in archive]) + 1) if archive else 1
    record = {
        "id": new_id,
        "chat_id": chat_id,
        **entry,
    }
    archive.append(record)
    save_archive(archive)
    return new_id


def search_archive(chat_id: int, query: str) -> list:
    archive = load_archive()
    q = query.strip().lower()
    user_items = [item for item in archive if item.get("chat_id") == chat_id]
    if not q:
        return user_items[-10:]

    matches = []
    for item in user_items:
        haystack = " ".join([
            str(item.get("title", "")),
            str(item.get("subject", "")),
            " ".join(item.get("tags", [])),
            str(item.get("summary", "")),
            str(item.get("raw_text", "")),
            str(item.get("file_name", "")),
        ]).lower()
        if q in haystack or any(word in haystack for word in q.split() if len(word) > 1):
            matches.append(item)
    return matches


def safe_reply(message, text: str) -> None:
    try:
        bot.reply_to(message, text, parse_mode="Markdown")
    except Exception:
        bot.reply_to(message, text)


@bot.message_handler(commands=["start", "help"])
def handle_start(message):
    help_text = (
        "أهلاً بك في بوت الأرشيف الدراسي الذكي 📚\n\n"
        "• ابعت أو اعمل Forward لأي نص أو رابط أو ملف أو صورة، وهصنفه وأحفظه تلقائياً.\n"
        "• اكتب `/find كلمة أو مادة` للبحث واسترجاع المواد المحفوظة.\n"
        "• اكتب `/recent` لعرض أحدث المواد المحفوظة.\n"
        "• اكتب `/tags` لعرض المواد والتصنيفات المتاحة."
    )
    safe_reply(message, help_text)


@bot.message_handler(commands=["recent"])
def handle_recent(message):
    items = [i for i in load_archive() if i.get("chat_id") == message.chat.id][-5:]
    if not items:
        bot.reply_to(message, "الأرشيف فاضي حالياً. ابعت أي ملف أو رابط أو نص عشان أبدأ أحفظه.")
        return

    lines = ["🕒 *أحدث المواد المحفوظة:*\n"]
    for item in reversed(items):
        tags_str = " ".join(f"#{t}" for t in item.get("tags", []))
        lines.append(
            f"• *[{item['id']}]* {item.get('title')} — {item.get('subject')}\n"
            f"  {tags_str}\n"
            f"  {item.get('summary', '')}"
        )
    safe_reply(message, "\n\n".join(lines))


@bot.message_handler(commands=["tags"])
def handle_tags(message):
    items = [i for i in load_archive() if i.get("chat_id") == message.chat.id]
    if not items:
        bot.reply_to(message, "مفيش مواد محفوظة لسه.")
        return

    subjects = sorted({str(i.get("subject", "General")) for i in items})
    tags = sorted({str(t) for i in items for t in i.get("tags", [])})
    msg = (
        f"📂 *المواد:* {', '.join(subjects)}\n\n"
