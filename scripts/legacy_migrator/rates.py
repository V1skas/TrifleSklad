"""Довідник історичних курсів USD -> UAH НБУ з локальним кешем та API fallback."""

from __future__ import annotations

import json
import urllib.request
from bisect import bisect_right
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_RATES_FILE = Path(__file__).resolve().with_name("nbu_usd_rates.json")


def normalize_iso_date(value: Optional[str], default: str = "1970-01-01") -> str:
    """Нормалізує рядок дати/timestamp виду '2018-05-10 00:00:00' до 'YYYY-MM-DD'."""
    if not value:
        return default
    raw = str(value).strip()
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return raw[:10]
    return default


class NbuRatesProvider:
    """Постачальник офіційного курсу НБУ USD -> UAH на дату (YYYY-MM-DD).

    1. Шукає точну дату в предзавантаженому словнику `nbu_usd_rates.json`.
    2. Якщо дати немає та дозволено мережу (`allow_network=True`), запитує
       публічне API НБУ на цю дату й кешує результат у пам'яті.
    3. Для вихідних/святкових або відсутності мережі бере найближчий
       попередній наявний курс (`<= target_date`), або найперший доступний.
    """

    NBU_API_URL = (
        "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange"
        "?valcode=USD&date={yyyymmdd}&json"
    )

    def __init__(
        self,
        rates_path: Path = DEFAULT_RATES_FILE,
        *,
        allow_network: bool = True,
        timeout_seconds: float = 4.0,
        manual_rates: Optional[Dict[str, float]] = None,
    ) -> None:
        self.rates_path = rates_path
        self.allow_network = allow_network
        self.timeout_seconds = timeout_seconds
        self._manual_rates: Dict[str, float] = {
            normalize_iso_date(k): float(v) for k, v in (manual_rates or {}).items()
        }
        self._rates: Dict[str, float] = {}
        self._sorted_dates: list[str] = []
        self._runtime_cache: Dict[str, Tuple[float, str]] = {}
        self.fallback_warnings: List[Dict[str, Any]] = []
        self._warned_dates: set[str] = set()
        self._load()

    def _load(self) -> None:
        if self.rates_path.exists():
            data = json.loads(self.rates_path.read_text(encoding="utf-8"))
            self._rates = {str(k): float(v) for k, v in data.items()}
            self._sorted_dates = sorted(self._rates.keys())

    def _fetch_from_api(self, iso_date: str) -> Optional[float]:
        if not self.allow_network:
            return None
        yyyymmdd = iso_date.replace("-", "")
        if len(yyyymmdd) != 8 or not yyyymmdd.isdigit():
            return None
        url = self.NBU_API_URL.format(yyyymmdd=yyyymmdd)
        try:
            with urllib.request.urlopen(url, timeout=self.timeout_seconds) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if isinstance(payload, list) and payload and "rate" in payload[0]:
                rate = round(float(payload[0]["rate"]), 6)
                self._rates[iso_date] = rate
                self._sorted_dates = sorted(self._rates.keys())
                return rate
        except Exception:
            return None
        return None

    def get_rate(self, date_str: Optional[str]) -> Tuple[float, str]:
        """Повертає `(курс_uah, фактична_дата_курсу)`."""
        iso_date = normalize_iso_date(date_str)
        if iso_date in self._runtime_cache:
            return self._runtime_cache[iso_date]

        if iso_date in self._manual_rates:
            res = (self._manual_rates[iso_date], iso_date)
            self._runtime_cache[iso_date] = res
            return res

        if iso_date in self._rates:
            res = (self._rates[iso_date], iso_date)
            self._runtime_cache[iso_date] = res
            return res

        api_rate = self._fetch_from_api(iso_date)
        if api_rate is not None:
            res = (api_rate, iso_date)
            self._runtime_cache[iso_date] = res
            return res

        if not self._sorted_dates:
            raise RuntimeError(
                f"Не знайдено жодного курсу USD у {self.rates_path} для дати {iso_date}"
            )

        idx = bisect_right(self._sorted_dates, iso_date) - 1
        fallback_date = self._sorted_dates[max(0, idx)]
        rate = self._rates[fallback_date]
        try:
            gap_days = abs((date.fromisoformat(iso_date) - date.fromisoformat(fallback_date)).days)
        except ValueError:
            gap_days = 999
        if gap_days > 4 and iso_date not in self._warned_dates:
            self._warned_dates.add(iso_date)
            self.fallback_warnings.append(
                {
                    "requested_date": iso_date,
                    "fallback_date": fallback_date,
                    "rate": rate,
                    "gap_days": gap_days,
                }
            )
        res = (rate, fallback_date)
        self._runtime_cache[iso_date] = res
        return res
