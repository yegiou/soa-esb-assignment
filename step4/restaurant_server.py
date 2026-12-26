import json
import pathlib
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from restaurant import Restaurant, RestaurantError

DATA = json.loads(pathlib.Path(__file__).with_name("scenario.json").read_text(encoding="utf-8"))
restaurant = Restaurant(**DATA["restaurant"])
mcp = MCPServer("restaurant")


@mcp.tool(description="List today's surplus food with portions, fridge need and safe pickup hours.")
def list_surplus_food() -> list[dict[str, Any]]:
    return restaurant.surplus()


@mcp.tool(description="Reserve portions of one food for the charity. pickup_time looks like 19:30.")
def reserve_food(food_id: str, portions: int, pickup_time: str) -> dict[str, Any]:
    try:
        return restaurant.reserve(food_id, portions, pickup_time)
    except (RestaurantError, ValueError) as error:
        raise ToolError(str(error)) from None


@mcp.resource("restaurant://reservations", mime_type="application/json")
def reservations() -> str:
    return json.dumps(restaurant.reservations())


if __name__ == "__main__":
    mcp.run("stdio")
