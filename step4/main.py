import asyncio
import pathlib
import sys

from agent import Agent, AgentError
from llm import ChatModel, LlmError, load_env
from mcp_tools import McpTools, connect

MAX_TURNS = 14
DONE = "DONE"

SHARED_RULES = """
You talk to the other agent in short plain English messages, at most four sentences.
You only know what your own tools return and what the other agent tells you.
Never invent numbers, times or reservation ids. If a tool returns an error, fix the plan.
"""

RESTAURANT_RULES = """You are the agent of a restaurant that wants to give away surplus food today.
Use list_surplus_food before you make an offer, and tell the charity the food_id, portions,
fridge need and safe hours of every food. Ask what the charity can take and when.
Call reserve_food only after the charity has accepted a food, an amount and a time.
After reserving, send the exact reservation_id, food_id, portions, needs_fridge and pickup_time
of every reservation.""" + SHARED_RULES

CHARITY_RULES = """You are the agent of a charity that needs meals for people today.
Use get_situation before you ask for food. Try to cover all needed meals, combining foods if needed.
Use check_offer for every food before you accept it. All food must be collected in one trip,
so use one pickup_time. Accept by naming the food_id, portions and pickup_time.
When the restaurant sends reservation ids, call record_pickup once for each reservation.
Only when every reservation is recorded, answer with a short summary whose last line is DONE.""" + SHARED_RULES


def finished(text):
    lines = text.strip().splitlines()
    return bool(lines) and lines[-1].strip(" .*`\"'") == DONE


def by_id(records):
    return sorted(records, key=lambda record: record["reservation_id"])


async def negotiate(charity, restaurant, trace=print, max_turns=MAX_TURNS):
    speakers = [charity, restaurant]
    text = "Start the conversation with the restaurant agent. Say what you need today."
    for turn in range(max_turns):
        speaker = speakers[turn % 2]
        text = await speaker.reply(text)
        trace(f"\n{speaker.name}: {text}\n")
        if speaker is charity and finished(text):
            return True
    return False


async def run(charity_model, restaurant_model, trace=print):
    async with connect("restaurant_server.py") as first, connect("charity_server.py") as second:
        restaurant_tools, charity_tools = McpTools(first), McpTools(second)
        restaurant = Agent("Restaurant", RESTAURANT_RULES, restaurant_tools, restaurant_model, trace)
        charity = Agent("Charity", CHARITY_RULES, charity_tools, charity_model, trace)
        ended = await negotiate(charity, restaurant, trace)
        reserved = by_id(await restaurant_tools.read_json("restaurant://reservations"))
        recorded = by_id(await charity_tools.read_json("charity://pickups"))
        needed = (await charity_tools.read_json("charity://situation"))["meals_still_needed"]
    return {
        "ended": ended,
        "reserved": reserved,
        "recorded": recorded,
        "meals_still_needed": needed,
        "agreed": ended and bool(reserved) and reserved == recorded,
    }


def report(result, trace=print):
    trace("--- result checked by code ---")
    for record in result["reserved"]:
        trace(
            f"{record['reservation_id']}: {record['portions']} x {record['food_id']}"
            f" at {record['pickup_time']}"
        )
    trace(f"both services have the same records: {result['reserved'] == result['recorded']}")
    trace(f"meals still needed: {result['meals_still_needed']}")
    trace("AGREEMENT CONFIRMED" if result["agreed"] else "NO VALID AGREEMENT")


def main():
    load_env(pathlib.Path(__file__).with_name(".env"))
    try:
        model = ChatModel.from_env()
        print(f"model: {model.model}", flush=True)
        result = asyncio.run(run(model, model, lambda text: print(text, flush=True)))
    except (AgentError, LlmError) as error:
        sys.exit(f"stopped: {error}")
    report(result)
    sys.exit(0 if result["agreed"] else 1)


if __name__ == "__main__":
    main()
