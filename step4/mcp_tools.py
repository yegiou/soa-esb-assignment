import json
import pathlib
import sys

from mcp import Client, StdioServerParameters

FOLDER = pathlib.Path(__file__).parent


def server(script):
    return StdioServerParameters(command=sys.executable, args=[str(FOLDER / script)], cwd=FOLDER)


class McpTools:
    def __init__(self, client):
        self._client = client
        self._definitions = None

    async def definitions(self):
        if self._definitions is None:
            listed = await self._client.list_tools()
            self._definitions = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description or "",
                        "parameters": tool.input_schema,
                    },
                }
                for tool in listed.tools
            ]
        return self._definitions

    async def call(self, name, arguments):
        known = [tool["function"]["name"] for tool in await self.definitions()]
        if name not in known:
            return f"error: unknown tool '{name}', use one of {known}"
        result = await self._client.call_tool(name, arguments)
        text = "\n".join(part.text for part in result.content if part.type == "text")
        return f"error: {text}" if result.is_error else text

    async def read_json(self, uri):
        result = await self._client.read_resource(uri)
        return json.loads(result.contents[0].text)


def connect(script):
    return Client(server(script), read_timeout_seconds=30)
