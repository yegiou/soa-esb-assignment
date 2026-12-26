import json
import pathlib
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from charity import Charity, CharityError

DATA = json.loads(pathlib.Path(__file__).with_name("scenario.json").read_text(encoding="utf-8"))
charity = Charity(**DATA["charity"])
mcp = MCPServer("charity")


@mcp.tool(description="Show meals still needed, free fridge space and the driver's hours.")
def get_situation() -> dict[str, Any]:
    return charity.situation()


@mcp.tool(description="Check one food offer before accepting it. pickup_time looks like 19:30.")
def check_offer(portions: int, needs_fridge: bool, pickup_time: str) -> dict[str, Any]:
    try:
        problems = charity.check(portions, needs_fridge, pickup_time)
    except ValueError as error:
        raise ToolError(str(error)) from None
    return {"acceptable": not problems, "problems": problems}


@mcp.tool(description="Record a pickup after the restaurant has given a reservation_id.")
def record_pickup(
    reservation_id: str, food_id: str, portions: int, needs_fridge: bool, pickup_time: str
) -> dict[str, Any]:
    try:
        return charity.record(reservation_id, food_id, portions, needs_fridge, pickup_time)
    except (CharityError, ValueError) as error:
        raise ToolError(str(error)) from None


@mcp.resource("charity://pickups", mime_type="application/json")
def pickups() -> str:
    return json.dumps(charity.pickups())


@mcp.resource("charity://situation", mime_type="application/json")
def situation() -> str:
    return json.dumps(charity.situation())


if __name__ == "__main__":
    mcp.run("stdio")
