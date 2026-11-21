import html
import json
import urllib.request
from typing import Tuple

from TrifleSklad.notifications.base import NotificationChannel, NotificationMessage
from TrifleSklad.services.setting import SettingsService


class TelegramChannel(NotificationChannel):
    channel_id = "telegram"
    _TIMEOUT_SECONDS = 10

    @staticmethod
    def _credentials() -> Tuple[str, str]:
        token = SettingsService.get_str("telegram_bot_token").strip()
        chat_id = SettingsService.get_str("telegram_chat_id").strip()
        return token, chat_id

    def is_configured(self) -> bool:
        token, chat_id = self._credentials()
        return bool(token and chat_id)

    @staticmethod
    def format_html(message: NotificationMessage) -> str:
        lines = [f"<b>{html.escape(message.title)}</b>"]
        meta_lines = [
            f"<b>{html.escape(label)}:</b> {html.escape(value)}"
            for label, value in message.metadata.items()
            if value is not None and str(value).strip() != ""
        ]
        if meta_lines:
            lines.append("")
            lines.extend(meta_lines)
        lines.append("")
        lines.append(html.escape(message.body))
        return "\n".join(lines)

    def send(self, message: NotificationMessage) -> None:
        token, chat_id = self._credentials()
        if not token or not chat_id:
            raise RuntimeError("Не вказано токен бота або Chat ID для Telegram.")

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = json.dumps(
            {
                "chat_id": chat_id,
                "text": self.format_html(message),
                "parse_mode": "HTML",
            }
        ).encode("utf-8")

        request = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self._TIMEOUT_SECONDS) as response:
            raw_body = response.read().decode("utf-8", errors="replace")

        data = json.loads(raw_body)
        if not data.get("ok"):
            raise RuntimeError(data.get("description") or "Помилка Telegram API.")
