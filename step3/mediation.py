"""نسخه‌ی ساده از Mediation Engine در Apache Synapse.

هر Mediator یک کار کوچک روی Message انجام می‌دهد.
Sequence آن‌ها را به ترتیب اجرا می‌کند.
Endpoint فعلاً فقط یک تابع پایتون را صدا می‌زند.
"""


class MediationError(Exception):
    """یکی از mediatorها وسط اجرا خطا داده است."""

    def __init__(self, mediator_name, reason):
        self.mediator_name = mediator_name
        self.reason = reason
        super().__init__(f"Mediator «{mediator_name}» خطا داد: {reason}")


class Mediator:
    def __init__(self, name):
        self.name = name

    def mediate(self, message):
        raise NotImplementedError


class LogMediator(Mediator):
    """payload را به sink می‌فرستد. sink پیش‌فرض همان print است."""

    def __init__(self, name="log", sink=print):
        super().__init__(name)
        self.sink = sink

    def mediate(self, message):
        self.sink(f"{self.name}: {message.payload}")


class PayloadMediator(Mediator):
    """یک فیلد payload را عوض می‌کند. اگر نباشد، اضافه می‌کند.

    field می‌تواند مسیر باشد، مثل order.status. مقدار داخل همان دیکشنری
    تو در تو نوشته می‌شود تا ریشه‌ی XML سر جایش بماند.
    """

    def __init__(self, name, field, value):
        super().__init__(name)
        self.field = field
        self.value = value

    def mediate(self, message):
        if not isinstance(message.payload, dict):
            raise ValueError("payload باید دیکشنری باشد.")
        parts = str(self.field).split(".")
        if not parts or any(not part for part in parts):
            raise ValueError(f"مسیر فیلد نامعتبر است: {self.field}")
        node = message.payload
        for part in parts[:-1]:
            child = node.get(part) if isinstance(node, dict) else None
            if not isinstance(child, dict):
                raise ValueError(f"مسیر «{self.field}» در payload پیدا نشد.")
            node = child
        node[parts[-1]] = self.value


class FilterMediator(Mediator):
    """بر اساس شرط، پیام را به then_path یا else_path می‌فرستد.

    هر دو مسیر Sequence هستند. else_path می‌تواند خالی باشد.
    condition تابعی است که Message می‌گیرد و True یا False برمی‌گرداند.
    """

    def __init__(self, name, condition, then_path, else_path=None):
        super().__init__(name)
        self.condition = condition
        self.then_path = then_path
        self.else_path = else_path

    def mediate(self, message):
        path = self.then_path if self.condition(message) else self.else_path
        if path is not None:
            path.run(message)


class Sequence:
    """mediatorها را به همان ترتیبی که داده شده‌اند اجرا می‌کند."""

    def __init__(self, mediators):
        self.mediators = list(mediators)

    def run(self, message):
        for mediator in self.mediators:
            try:
                mediator.mediate(message)
            except MediationError:
                raise
            except Exception as error:
                name = getattr(mediator, "name", mediator.__class__.__name__)
                raise MediationError(name, error) from error
        return message


class SendMediator(Mediator):
    """پیام را به یک Endpoint می‌فرستد و جواب را در properties نگه می‌دارد.

    به‌جای خود Endpoint می‌شود اسمش را داد. اسم هنگام ارسال از Registry
    خوانده می‌شود تا با عوض شدن آدرس سرویس، Sequence عوض نشود.
    """

    def __init__(self, name, endpoint, property_name="response", *, registry=None):
        super().__init__(name)
        if isinstance(endpoint, str) and registry is None:
            raise ValueError("برای فرستادن با اسم Endpoint، Registry لازم است.")
        self.endpoint = endpoint
        self.property_name = property_name
        self.registry = registry

    def mediate(self, message):
        endpoint = self.endpoint
        if isinstance(endpoint, str):
            endpoint = self.registry.get(endpoint)
        message.properties[self.property_name] = endpoint.send(message)


class Endpoint:
    """مقصد پیام. فعلاً target یک تابع پایتون است که Message می‌گیرد."""

    def __init__(self, name, target):
        self.name = name
        self.target = target

    def send(self, message):
        return self.target(message)
