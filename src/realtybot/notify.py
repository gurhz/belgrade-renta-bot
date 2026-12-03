"""Публикация карточки в Telegram-канал: альбом до 10 фото + подпись."""
from __future__ import annotations

import io
import json
import logging
import time

import httpx
from PIL import Image

from .config import PROXY_URL, settings
from .fetch import fetch_image
from .report import format_caption

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"
MAX_PHOTOS = 10
MAX_UPLOAD = 5


class PosterError(RuntimeError):
    pass


def _to_jpeg(data: bytes, max_side: int = 1280) -> bytes:
    """Telegram не принимает webp в альбомах — конвертируем в jpeg."""
    image = Image.open(io.BytesIO(data)).convert("RGB")
    image.thumbnail((max_side, max_side))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


def photo_urls(fields: dict, limit: int = MAX_PHOTOS) -> list[str]:
    """Берём все http-ссылки: расширение врёт (cityexpert отдаёт .avif с JPEG внутри)."""
    return [
        url for url in (fields.get("photos") or [])
        if isinstance(url, str) and url.lower().startswith("http")
    ][:limit]


class ChannelPoster:
    def __init__(self, token: str | None = None, channel_id: str | None = None):
        self.token = token if token is not None else settings.telegram_token
        self.channel_id = str(channel_id if channel_id is not None else settings.telegram_channel)
        self._resolved: str | None = None

    # --- транспорт ----------------------------------------------------

    def _url(self, method: str) -> str:
        return API.format(token=self.token, method=method)

    def _call(self, method: str, retry: bool = True, **params):
        with httpx.Client(timeout=90, proxy=PROXY_URL or None) as client:
            resp = client.post(self._url(method), json=params)
            data = resp.json()

        if data.get("ok"):
            return data.get("result")

        code = data.get("error_code")
        if code == 429 and retry:
            wait = int((data.get("parameters") or {}).get("retry_after", 30))
            log.warning("Telegram 429: ждём %s с", wait)
            time.sleep(min(wait, 90))
            return self._call(method, retry=False, **params)

        raise PosterError(f"{method}: {code} {data.get('description')}")

    def _call_multipart(self, method: str, data: dict, files: dict):
        with httpx.Client(timeout=180, proxy=PROXY_URL or None) as client:
            resp = client.post(self._url(method), data=data, files=files)
            payload = resp.json()
        if not payload.get("ok"):
            raise PosterError(f"{method}: {payload.get('error_code')} {payload.get('description')}")
        return payload.get("result")

    # --- канал --------------------------------------------------------

    def resolve(self) -> str:
        """Принимает и 5749626883, и -1005749626883: Bot API обычно хочет второй вид."""
        if self._resolved:
            return self._resolved
        if not self.channel_id:
            raise PosterError("TELEGRAM_CHANNEL_ID не задан")

        candidates = [self.channel_id]
        if self.channel_id.isdigit():
            candidates.append("-100" + self.channel_id)

        errors = []
        for candidate in candidates:
            try:
                chat = self._call("getChat", chat_id=candidate)
                self._resolved = str(chat["id"])
                log.info("канал: %s (%s)", chat.get("title"), self._resolved)
                return self._resolved
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))
        raise PosterError("канал не найден: " + " | ".join(errors))

    # --- публикация ---------------------------------------------------

    def post(self, fields: dict, sources: list[dict]) -> bool:
        if not self.token:
            log.warning("нет TELEGRAM_BOT_TOKEN — пост не отправлен")
            return False

        try:
            chat_id = self.resolve()
        except PosterError as exc:
            log.error("%s", exc)
            return False

        caption = format_caption(fields, sources)
        # не фильтруем по расширению: cityexpert отдаёт .avif с JPEG внутри,
        # 4zida — .webp; Telegram разберётся по содержимому, а при отказе сработает загрузка
        photos = photo_urls(fields)

        if photos:
            try:
                self._album_by_url(chat_id, photos, caption)
                log.info("опубликован альбом по ссылкам (%s фото)", len(photos))
                return True
            except Exception as exc:  # noqa: BLE001
                log.warning("альбом по ссылкам не прошёл (%s), пробуем загрузку", exc)
            try:
                self._album_upload(chat_id, photos, caption)
                log.info("опубликован альбом загрузкой")
                return True
            except Exception as exc:  # noqa: BLE001
                log.warning("альбом загрузкой не прошёл: %s", exc)

        try:
            self._call("sendMessage", chat_id=chat_id, text=caption,
                       parse_mode="HTML", disable_web_page_preview=True)
            log.info("опубликован текст без фото")
            return True
        except Exception as exc:  # noqa: BLE001
            log.error("пост не отправлен: %s", exc)
            return False

    def send_text(self, text: str) -> bool:
        """Служебное сообщение в канал: отчёт о цикле."""
        if not self.token:
            return False
        try:
            chat_id = self.resolve()
            self._call("sendMessage", chat_id=chat_id, text=text,
                       parse_mode="HTML", disable_web_page_preview=True)
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("сообщение в канал не ушло: %s", exc)
            return False

    def _album_by_url(self, chat_id: str, photos: list[str], caption: str) -> None:
        if len(photos) == 1:
            self._call("sendPhoto", chat_id=chat_id, photo=photos[0],
                       caption=caption, parse_mode="HTML")
            return
        media = [{"type": "photo", "media": url} for url in photos]
        media[0]["caption"] = caption
        media[0]["parse_mode"] = "HTML"
        self._call("sendMediaGroup", chat_id=chat_id, media=media)

    def _album_upload(self, chat_id: str, photos: list[str], caption: str) -> None:
        blobs: list[bytes] = []
        for url in photos[:MAX_UPLOAD]:
            try:
                blobs.append(_to_jpeg(fetch_image(url)))
            except Exception as exc:  # noqa: BLE001
                log.debug("фото не скачалось %s: %s", url, exc)
        if not blobs:
            raise PosterError("ни одно фото не скачалось")

        files = {f"photo{i}": (f"photo{i}.jpg", blob, "image/jpeg") for i, blob in enumerate(blobs)}
        if len(blobs) == 1:
            self._call_multipart("sendPhoto", {"chat_id": chat_id, "caption": caption,
                                               "parse_mode": "HTML"}, files)
            return

        media = [{"type": "photo", "media": f"attach://photo{i}"} for i in range(len(blobs))]
        media[0]["caption"] = caption
        media[0]["parse_mode"] = "HTML"
        self._call_multipart("sendMediaGroup",
                             {"chat_id": chat_id, "media": json.dumps(media)}, files)

    def check_rights(self) -> str:
        """Проверка на старте: бот в канале и может публиковать."""
        chat_id = self.resolve()
        me = self._call("getMe")
        member = self._call("getChatMember", chat_id=chat_id, user_id=me["id"])
        status = member.get("status")
        can_post = member.get("can_post_messages", status in ("administrator", "creator"))
        if status not in ("administrator", "creator") or not can_post:
            raise PosterError(f"бот не админ канала (status={status}, can_post={can_post})")
        return chat_id
