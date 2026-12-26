import http.client
import json
import os
import pathlib
import time
import urllib.error
import urllib.request

DEFAULT_URL = "https://openrouter.ai/api/v1"
RETRY_STATUS = {408, 429, 500, 502, 503, 504}


class LlmError(Exception):
    pass


def load_env(path):
    path = pathlib.Path(path)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        if separator and not name.strip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


class ChatModel:
    def __init__(
        self,
        api_key,
        model,
        base_url=DEFAULT_URL,
        timeout=90,
        attempts=5,
        min_interval=0,
        sleep=time.sleep,
        clock=time.monotonic,
    ):
        if not api_key:
            raise LlmError("LLM_API_KEY is not set")
        if not model:
            raise LlmError("LLM_MODEL is not set")
        self._api_key = api_key
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._timeout = timeout
        self._attempts = attempts
        self._min_interval = min_interval
        self._sleep = sleep
        self._clock = clock
        self._last_request = None
        self.model = model

    @classmethod
    def from_env(cls):
        try:
            min_interval = float(os.environ.get("LLM_MIN_INTERVAL") or 0)
        except ValueError:
            raise LlmError("LLM_MIN_INTERVAL must be a number of seconds") from None
        return cls(
            os.environ.get("LLM_API_KEY"),
            os.environ.get("LLM_MODEL"),
            os.environ.get("LLM_BASE_URL") or DEFAULT_URL,
            min_interval=min_interval,
        )

    def _wait_for_turn(self):
        if self._last_request is not None:
            wait = self._last_request + self._min_interval - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def complete(self, messages, tools):
        body = {"model": self.model, "messages": messages, "tools": tools, "temperature": 0}
        request = urllib.request.Request(
            self._url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        problem = "no attempt was made"
        for attempt in range(self._attempts):
            if attempt:
                self._sleep(5 * 2 ** (attempt - 1))
            self._wait_for_turn()
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as response:
                    data = json.load(response)
            except urllib.error.HTTPError as error:
                detail = error.read(300).decode("utf-8", "replace")
                problem = f"HTTP {error.code}: {detail}"
                if error.code not in RETRY_STATUS:
                    raise LlmError(problem) from None
                continue
            except (OSError, http.client.HTTPException, ValueError) as error:
                problem = f"{type(error).__name__}: {error}"
                continue
            choices = data.get("choices") if isinstance(data, dict) else None
            if choices and isinstance(choices[0].get("message"), dict):
                return choices[0]["message"]
            problem = f"unexpected response: {str(data)[:300]}"
        raise LlmError(f"the model did not answer after {self._attempts} attempts, {problem}")
