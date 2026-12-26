import asyncio
import json


class AgentError(Exception):
    pass


class Agent:
    def __init__(self, name, instructions, tools, model, trace=print, max_steps=10):
        self.name = name
        self._tools = tools
        self._model = model
        self._trace = trace
        self._max_steps = max_steps
        self._messages = [{"role": "system", "content": instructions}]

    async def reply(self, text):
        self._messages.append({"role": "user", "content": text})
        definitions = await self._tools.definitions()
        for _ in range(self._max_steps):
            answer = await asyncio.to_thread(self._model.complete, self._messages, definitions)
            calls = answer.get("tool_calls") or []
            content = (answer.get("content") or "").strip()
            if not calls:
                if not content:
                    self._messages.append(
                        {"role": "user", "content": "Your last answer was empty. Please answer."}
                    )
                    continue
                self._messages.append({"role": "assistant", "content": content})
                return content
            message = {"role": "assistant", "content": content, "tool_calls": calls}
            if answer.get("reasoning_content"):
                message["reasoning_content"] = answer["reasoning_content"]
            self._messages.append(message)
            for call in calls:
                self._messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": await self._run(call["function"]),
                    }
                )
        raise AgentError(f"{self.name} did not finish after {self._max_steps} steps")

    async def _run(self, function):
        name = function.get("name")
        try:
            arguments = json.loads(function.get("arguments") or "{}")
        except ValueError:
            arguments = None
        if not isinstance(arguments, dict):
            result = "error: the arguments are not a JSON object"
        else:
            result = await self._tools.call(name, arguments)
        self._trace(f"    [{self.name} -> MCP] {name} {function.get('arguments') or '{}'}")
        self._trace(f"    [MCP -> {self.name}] {result}")
        return result
