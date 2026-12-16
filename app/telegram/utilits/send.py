import os
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, FSInputFile, InputMediaPhoto, InputMediaVideo

def _text_chunks(text: str, limit: int = 4096) -> list[str]:
    """Split on Unicode boundaries, counting Telegram's UTF-16 code units."""
    chunks, current, size = [], [], 0
    for char in text:
        width = 2 if ord(char) > 0xFFFF else 1
        if size + width > limit:
            chunks.append("".join(current))
            current, size = [], 0
        current.append(char)
        size += width
    if current:
        chunks.append("".join(current))
    return chunks


async def _send_with_files(
    bot: Bot,
    user_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup = None,
    file_paths: list[str] = None,
    media_group: bool = False,
    protect_content: bool = True,
):
    paths = [_normalize_file_path(path) for path in (file_paths or []) if path]
    paths = [path for path in paths if os.path.isfile(path)]
    caption_ok = bool(text and len(text.encode("utf-16-le")) // 2 <= 1024)
    caption_used = False
    if len(paths) == 1:
        kind = _get_file_type(paths[0])
        caption_used = caption_ok and kind not in {"sticker", "video_note"}
        await _send_single_file(
            bot, user_id, paths[0], kind,
            caption=text if caption_used else None,
            reply_markup=reply_markup if caption_used else None,
            protect_content=protect_content,
        )
    elif paths:
        visual = []
        for path in paths:
            kind = _get_file_type(path)
            if kind in {"photo", "video"}:
                visual.append((path, kind))
            else:
                await _send_single_file(bot, user_id, path, kind, protect_content=protect_content)
        for start in range(0, len(visual), 10):
            batch = visual[start:start + 10]
            use_caption = caption_ok and reply_markup is None and not caption_used
            if len(batch) == 1:
                path, kind = batch[0]
                await _send_single_file(
                    bot, user_id, path, kind, caption=text if use_caption else None,
                    protect_content=protect_content,
                )
            else:
                media = [
                    (InputMediaPhoto if kind == "photo" else InputMediaVideo)(
                        media=FSInputFile(path),
                        caption=text if use_caption and index == 0 else None,
                        parse_mode=None,
                    )
                    for index, (path, kind) in enumerate(batch)
                ]
                await bot.send_media_group(chat_id=user_id, media=media, protect_content=protect_content)
            caption_used = caption_used or use_caption
    if not caption_used:
        chunks = _text_chunks(text or ("Выберите действие." if reply_markup else ""))
        for index, chunk in enumerate(chunks):
            await bot.send_message(
                chat_id=user_id, text=chunk, parse_mode=None,
                reply_markup=reply_markup if index == len(chunks) - 1 else None,
                protect_content=protect_content,
            )


async def _send_single_file(
    bot: Bot,
    user_id: int,
    file_path: str,
    file_type: str,
    *,
    caption: str | None = None,
    reply_markup=None,
    protect_content: bool = True,
):
    params = {
        "chat_id": user_id,
        file_type: FSInputFile(_normalize_file_path(file_path)),
        "protect_content": protect_content,
    }
    if file_type != "video_note" and reply_markup is not None:
        params["reply_markup"] = reply_markup
    if caption and file_type not in {"sticker", "video_note"}:
        params.update(caption=caption, parse_mode=None)
    return await getattr(bot, f"send_{file_type}")(**params)
            
def _get_file_type(file_path: str) -> str:
    """Определяет тип файла по расширению"""
    ext = os.path.splitext(file_path)[1].lower()
    
    # Видеосообщения и голосовые проверяем раньше общих типов
    if ext == '.mp4' and ('video_note' in file_path.lower() or 'round' in file_path.lower()):
        return 'video_note'
    if ext == '.ogg' and 'voice' in file_path.lower():
        return 'voice'

    # Фото
    if ext in ['.jpg', '.jpeg', '.png', '.bmp', '.webp']:
        # WEBP может быть стикером или фото
        if ext == '.webp' and 'sticker' in file_path.lower():
            return 'sticker'
        return 'photo'
    # Видео
    elif ext in ['.mp4', '.mov', '.avi', '.mkv', '.webm']:
        return 'video'
    # Аудио
    elif ext in ['.mp3', '.ogg', '.wav', '.m4a', '.flac']:
        return 'audio'
    # Стикеры
    elif ext == '.tgs':
        return 'sticker'
    # GIF анимации
    elif ext == '.gif':
        return 'animation'
    # Остальное как документ
    else:
        return 'document'


def _normalize_file_path(file_path: str) -> str:
    if not file_path:
        return file_path
    normalized = os.path.normpath(file_path)
    if os.path.exists(normalized):
        return normalized
    if not os.path.isabs(normalized):
        base_path = os.environ.get("BASE_PATH")
        if base_path:
            base_path = os.path.normpath(base_path)
            abs_path = os.path.normpath(os.path.join(base_path, normalized))
            if os.path.exists(abs_path):
                return abs_path
    if "\\" in file_path:
        normalized = file_path.replace("\\", "/")
    return normalized
