import json
import os
import re
import telebot
from google import genai

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

if not TELEGRAM_TOKEN or not GEMINI_API_KEY:
    raise ValueError("Missing TELEGRAM_TOKEN or GEMINI_API_KEY environment variables.")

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
    with open(ARCHIVE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def extract_json_object(text: str) -> dict:
    cleaned = re.sub(r"```(?:json)?|```", "", text).strip()
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        return json.loads(match.group(0))
    return json.loads(cleaned)


def analyze_study_item(content_text: str, item_type: str, file_name: str = "") -> dict:
    prompt = f"""
You are a study archive assistant. Analyze the following study item and return ONLY a valid JSON object with these exact keys:
- "title": short clear title in Arabic or English matching the content (max 8 words)
- "subject": main subject or topic tag (e.g., Anatomy, Histology, English, Research, General)
- "tags": list of 2 to 5 short keyword tags (lowercase strings)
- "summary": concise 1-2 sentence summary of what this item is about

Item Type: {item_type}
File Name: {file_name or "None"}
Content:
{content_text[:3000]}
"""
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    raw_text = (response.text or "").strip()
    try:
        parsed = extract_json_object(raw_text)
        title = str(parsed.get("title") or file_name or "مادة دراسية").strip()
        subject = str(parsed.get("subject") or "General").strip()
        tags = parsed.get("tags")
        if not isinstance(tags, list) or not tags:
            tags = [subject.lower()]
        tags = [str(t).strip().lower() for t in tags if str(t).strip()][:5]
        summary = str(parsed.get("summary") or "").strip()
        return {
            "title": title,
            "subject": subject,
            "tags": tags,
            "summary": summary,
        }
    except Exception:
        fallback_title = file_name or content_text[:40].strip() or "مادة محفوظة"
        return {
            "title": fallback_title,
            "subject": "General",
            "tags": ["study", item_type.lower()],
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


@bot.message_handler(commands=["start", "help"])
def handle_start(message):
    help_text = (
        "أهلاً بك في بوت الأرشيف الدراسي الذكي 📚\n\n"
        "• ابعت أو اعمل Forward لأي نص أو رابط أو ملف أو صورة، وهصنفه وأحفظه تلقائياً.\n"
        "• اكتب `/find كلمة أو مادة` للبحث واسترجاع المواد المحفوظة.\n"
        "• اكتب `/recent` لعرض أحدث المواد المحفوظة.\n"
        "• اكتب `/tags` لعرض المواد والتصنيفات المتاحة."
    )
    bot.reply_to(message, help_text)


@bot.message_handler(commands=["recent"])
def handle_recent(message):
    items = [i for i in load_archive() if i.get("chat_id") == message.chat.id][-5:]
    if not items:
        bot.reply_to(message, "الأرشيف فاضي حالياً. ابعت أي ملف أو رابط أو نص عشان أبدأ أحفظه.")
        return

    lines = ["🕒 **أحدث المواد المحفوظة:**\n"]
    for item in reversed(items):
        tags_str = ", ".join(f"#{t}" for t in item.get("tags", []))
        lines.append(
            f"• *[{item['id']}]* {item.get('title')} — _{item.get('subject')}_\n"
            f"  {tags_str}\n"
            f"  {item.get('summary', '')}"
        )
    bot.reply_to(message, "\n\n".join(lines), parse_mode="Markdown")


@bot.message_handler(commands=["tags"])
def handle_tags(message):
    items = [i for i in load_archive() if i.get("chat_id") == message.chat.id]
    if not items:
        bot.reply_to(message, "مفيش مواد محفوظة لسه.")
        return

    subjects = sorted({str(i.get("subject", "General")) for i in items})
    tags = sorted({str(t) for i in items for t in i.get("tags", [])})
    msg = (
        f"📂 **المواد:** {', '.join(subjects)}\n\n"
        f"🏷️ **الوسوم:** {', '.join('#' + t for t in tags)}"
    )
    bot.reply_to(message, msg, parse_mode="Markdown")


@bot.message_handler(commands=["find"])
def handle_find(message):
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.reply_to(message, "اكتب كلمة البحث بعد الأمر، مثلاً: `/find anatomy` أو `/find pdf`", parse_mode="Markdown")
        return

    query = parts[1].strip()
    results = search_archive(message.chat.id, query)
    if not results:
        bot.reply_to(message, f"لم أجد نتائج مطابقة لـ: `{query}`", parse_mode="Markdown")
        return

    for item in results[-5:]:
        tags_str = ", ".join(f"#{t}" for t in item.get("tags", []))
        info = (
            f"📌 *[{item['id']}]* {item.get('title')}\n"
            f"📚 المادة: {item.get('subject')} | {tags_str}\n"
            f"📝 {item.get('summary', '')}"
        )
        if item.get("file_id") and item.get("kind") == "document":
            bot.send_document(message.chat.id, item["file_id"], caption=info, parse_mode="Markdown")
        elif item.get("file_id") and item.get("kind") == "photo":
            bot.send_photo(message.chat.id, item["file_id"], caption=info, parse_mode="Markdown")
        else:
            extra = f"\n🔗 {item['raw_text']}" if item.get("kind") == "link" else ""
            bot.send_message(message.chat.id, info + extra, parse_mode="Markdown")


@bot.message_handler(content_types=["document"])
def handle_document(message):
    doc = message.document
    file_name = doc.file_name or "document"
    caption = message.caption or ""
    analysis = analyze_study_item(
        content_text=f"File: {file_name}\nCaption: {caption}",
        item_type="Document",
        file_name=file_name,
    )
    item_id = add_item_to_archive(
        message.chat.id,
        {
            "kind": "document",
            "file_id": doc.file_id,
            "file_name": file_name,
            "raw_text": caption,
            **analysis,
        },
    )
    tags_str = ", ".join(f"#{t}" for t in analysis["tags"])
    bot.reply_to(
        message,
        f"✅ تم حفظ الملف برقم *[{item_id}]*\n"
        f"📌 العنوان: {analysis['title']}\n"
        f"📚 المادة: {analysis['subject']}\n"
        f"🏷️ الوسوم: {tags_str}",
        parse_mode="Markdown",
    )


@bot.message_handler(content_types=["photo"])
def handle_photo(message):
    photo = message.photo[-1]
    caption = message.caption or ""
    analysis = analyze_study_item(
        content_text=f"Image study note\nCaption: {caption}",
        item_type="Photo",
        file_name="image.jpg",
    )
    item_id = add_item_to_archive(
        message.chat.id,
        {
            "kind": "photo",
            "file_id": photo.file_id,
            "file_name": "image.jpg",
            "raw_text": caption,
            **analysis,
        },
    )
    tags_str = ", ".join(f"#{t}" for t in analysis["tags"])
    bot.reply_to(
        message,
        f"✅ تم حفظ الصورة برقم *[{item_id}]*\n"
        f"📌 العنوان: {analysis['title']}\n"
        f"📚 المادة: {analysis['subject']}\n"
        f"🏷️ الوسوم: {tags_str}",
        parse_mode="Markdown",
    )


@bot.message_handler(content_types=["text"])
def handle_text(message):
    text = (message.text or "").strip()
    if not text:
        return

    if text.startswith("/"):
        return

    is_link = bool(re.search(r"https?://\S+", text))
    item_type = "Link" if is_link and len(text.split()) <= 3 else "Text Note"

    analysis = analyze_study_item(content_text=text, item_type=item_type)
    item_id = add_item_to_archive(
        message.chat.id,
        {
            "kind": "link" if is_link else "text",
            "raw_text": text,
            **analysis,
        },
    )
    tags_str = ", ".join(f"#{t}" for t in analysis["tags"])
    bot.reply_to(
        message,
        f"✅ تم الحفظ برقم *[{item_id}]*\n"
        f"📌 العنوان: {analysis['title']}\n"
        f"📚 المادة: {analysis['subject']}\n"
        f"🏷️ الوسوم: {tags_str}",
        parse_mode="Markdown",
    )


if __name__ == "__main__":
    print("Study Archive Bot is running...")
    bot.infinity_polling(skip_pending=True)
