"""کنترل‌های QoS.

Security و Throttling قبل از Sequence اجرا می‌شوند و خطای جدا می‌دهند.
Caching و Reliable Messaging دور Endpoint می‌پیچند و خودشان send دارند.
"""

import json
import threading


def header_value(headers, name):
    wanted = name.lower()
    for key, value in headers.items():
        if str(key).lower() == wanted:
            return value
    return None


class SecurityError(Exception):
    """API key نادرست است. بعداً به 401 تبدیل می‌شود."""

    status_code = 401


class ThrottleError(Exception):
    """کلاینت از سقف درخواست در این بازه گذشته است. بعداً به 429 تبدیل می‌شود."""

    status_code = 429


class ApiKeySecurity:
    """هر کلاینت کلید خودش را دارد. کلیدها از بیرون داده می‌شوند.

    clients نگاشت کلید به اسم کلاینت است. اسم شناخته‌شده روی properties
    می‌نشیند تا Throttling به header اعتماد نکند.
    """

    def __init__(self, clients, header="X-Api-Key"):
        if not isinstance(clients, dict) or not clients:
            raise ValueError("برای هر کلاینت باید یک API key از بیرون داده شود.")
        for api_key, client in clients.items():
            if not isinstance(api_key, str) or not api_key:
                raise ValueError("API key باید یک رشته‌ی غیرخالی باشد.")
            if not isinstance(client, str) or not client.strip():
                raise ValueError("اسم کلاینت خالی است.")
        self.clients = dict(clients)
        self.header = header

    def check(self, message):
        provided = header_value(message.headers, self.header)
        client = self.clients.get(provided)
        if client is None:
            raise SecurityError("API key نادرست است.")
        message.properties["client"] = client
        return client


class Throttler:
    """هر کلاینت در یک بازه‌ی زمانی سقف مشخصی از درخواست دارد.

    اسم کلاینت را Security از روی کلید گذاشته است. header کلاینت خوانده نمی‌شود.
    clock زمان فعلی را به ثانیه برمی‌گرداند تا تست مجبور به صبر کردن نباشد.
    """

    def __init__(self, limit, window_seconds, clock):
        if limit < 1:
            raise ValueError("تعداد مجاز باید حداقل ۱ باشد.")
        if window_seconds <= 0:
            raise ValueError("بازه‌ی زمانی باید بزرگ‌تر از صفر باشد.")
        self.limit = limit
        self.window_seconds = window_seconds
        self.clock = clock
        self._hits = {}
        self._lock = threading.Lock()

    def check(self, message):
        client = message.properties.get("client")
        if not client:
            raise ThrottleError("کلاینت از روی API key شناخته نشده است.")
        with self._lock:
            now = self.clock()
            hits = [
                stamp
                for stamp in self._hits.get(client, [])
                if now - stamp < self.window_seconds
            ]
            if len(hits) >= self.limit:
                self._hits[client] = hits
                raise ThrottleError(
                    f"کلاینت «{client}» بیش از {self.limit} درخواست "
                    f"در {self.window_seconds} ثانیه فرستاده است."
                )
            hits.append(now)
            self._hits[client] = hits


class QosGate:
    """اول Security، بعد Throttling. اگر هر کدام خطا بدهد Sequence اجرا نمی‌شود."""

    def __init__(self, security, throttling):
        self.security = security
        self.throttling = throttling

    def check(self, message):
        self.security.check(message)
        self.throttling.check(message)

    def forward(self, message, sequence):
        self.check(message)
        return sequence.run(message)


class CachingEndpoint:
    """جواب موفق یک payload را تا ttl_seconds نگه می‌دارد.

    فقط Endpointی که با این کلاس پوشیده شود cache می‌شود.
    اگر send خطا بدهد، آن جواب ذخیره نمی‌شود.
    """

    def __init__(self, endpoint, ttl_seconds, clock):
        if ttl_seconds <= 0:
            raise ValueError("مدت cache باید بزرگ‌تر از صفر باشد.")
        self.endpoint = endpoint
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self._cache = {}

    def send(self, message):
        key = json.dumps(message.payload, sort_keys=True, ensure_ascii=False)
        now = self.clock()
        cached = self._cache.get(key)
        if cached is not None and now - cached[0] < self.ttl_seconds:
            return cached[1]
        result = self.endpoint.send(message)
        self._cache[key] = (now, result)
        return result


class DeliveryError(Exception):
    """اتصال بعد از چند بار تلاش برقرار نشد."""


class ReliableEndpoint:
    """خطای اتصال را دوباره می‌فرستد. خطاهای دیگر همان بار اول برمی‌گردند."""

    def __init__(self, endpoint, attempts):
        if attempts < 1:
            raise ValueError("تعداد تلاش باید حداقل ۱ باشد.")
        self.endpoint = endpoint
        self.attempts = attempts

    def send(self, message):
        last_error = None
        for _ in range(self.attempts):
            try:
                return self.endpoint.send(message)
            except ConnectionError as error:
                last_error = error
        raise DeliveryError(
            f"اتصال بعد از {self.attempts} بار برقرار نشد: {last_error}"
        ) from last_error
