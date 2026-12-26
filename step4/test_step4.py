import asyncio
import json
import os
import pathlib
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

import main
from agent import Agent, AgentError
from charity import Charity, CharityError
from llm import ChatModel, LlmError, load_env
from mcp_tools import McpTools, connect
from restaurant import Restaurant, RestaurantError

DATA = json.loads(pathlib.Path(__file__).with_name("scenario.json").read_text(encoding="utf-8"))


def call(name, **arguments):
    function = {"name": name, "arguments": json.dumps(arguments)}
    return {"id": f"call-{name}", "type": "function", "function": function}


def say(text):
    return {"content": text}


def use(*calls):
    return {"content": None, "tool_calls": list(calls)}


class ScriptedModel:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.seen = []

    def complete(self, messages, tools):
        self.seen.append(json.loads(json.dumps({"messages": messages, "tools": tools})))
        return self.answers.pop(0)


class FakeTools:
    async def definitions(self):
        return []

    async def call(self, name, arguments):
        return f"{name} ok"


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.restaurant = Restaurant(**DATA["restaurant"])
        self.charity = Charity(**DATA["charity"])

    def test_restaurant_rejects_unsafe_or_missing_food(self):
        cases = [
            ("pizza", 1, "19:30"),
            ("chicken-rice", 36, "19:30"),
            ("chicken-rice", 0, "19:30"),
            ("chicken-rice", 5, "20:01"),
            ("chicken-rice", 5, "17:59"),
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(RestaurantError):
                self.restaurant.reserve(*case)
        with self.assertRaises(ValueError):
            self.restaurant.reserve("chicken-rice", 5, "7pm")
        self.assertEqual(self.restaurant.surplus(), DATA["restaurant"]["foods"])

    def test_food_cannot_be_reserved_twice(self):
        self.restaurant.reserve("chicken-rice", 35, "20:00")
        with self.assertRaises(RestaurantError):
            self.restaurant.reserve("chicken-rice", 1, "20:00")

    def test_charity_checks_fridge_need_and_driver(self):
        self.assertEqual(self.charity.check(15, True, "19:30"), [])
        for offer in ((16, True, "19:30"), (51, False, "19:30"), (5, False, "19:29"), (0, False, "20:00")):
            with self.subTest(offer=offer):
                self.assertEqual(len(self.charity.check(*offer)), 1)

    def test_fridge_space_is_shared_between_pickups(self):
        self.charity.record("R1", "chicken-salad", 10, True, "19:30")
        with self.assertRaises(CharityError):
            self.charity.record("R2", "chicken-salad", 6, True, "19:30")
        with self.assertRaises(CharityError):
            self.charity.record("R1", "chicken-rice", 1, False, "19:30")


class AgentTest(unittest.TestCase):
    def test_bad_arguments_go_back_to_the_model(self):
        broken = {"id": "1", "type": "function", "function": {"name": "x", "arguments": "{oops"}}
        model = ScriptedModel(use(broken), say("sorry"))
        agent = Agent("A", "rules", FakeTools(), model, lambda text: None)
        self.assertEqual(asyncio.run(agent.reply("hi")), "sorry")
        self.assertIn("not a JSON object", model.seen[1]["messages"][-1]["content"])

    def test_reasoning_is_sent_back_with_tool_calls(self):
        model = ScriptedModel({**use(call("x")), "reasoning_content": "thinking"}, say("ok"))
        agent = Agent("A", "rules", FakeTools(), model, lambda text: None)
        asyncio.run(agent.reply("hi"))
        self.assertEqual(model.seen[1]["messages"][2]["reasoning_content"], "thinking")

    def test_endless_tool_calls_are_stopped(self):
        model = ScriptedModel(*[use(call("x")) for _ in range(3)])
        agent = Agent("A", "rules", FakeTools(), model, lambda text: None, max_steps=3)
        with self.assertRaises(AgentError):
            asyncio.run(agent.reply("hi"))

    def test_done_must_be_the_last_line(self):
        for text, expected in (("ok\nDONE", True), ("ok\n**DONE**", True), ("DONE soon", False), ("", False)):
            with self.subTest(text=text):
                self.assertEqual(main.finished(text), expected)


class McpTest(unittest.TestCase):
    def test_each_server_offers_only_its_own_tools(self):
        async def names(script):
            async with connect(script) as client:
                return [t["function"]["name"] for t in await McpTools(client).definitions()]

        async def both():
            return await asyncio.gather(names("restaurant_server.py"), names("charity_server.py"))

        restaurant, charity = asyncio.run(both())
        self.assertEqual(restaurant, ["list_surplus_food", "reserve_food"])
        self.assertEqual(charity, ["get_situation", "check_offer", "record_pickup"])

    def test_tool_errors_are_readable(self):
        async def scenario():
            async with connect("restaurant_server.py") as client:
                tools = McpTools(client)
                late = {"food_id": "chicken-rice", "portions": 5, "pickup_time": "21:00"}
                return (
                    await tools.call("reserve_food", late),
                    await tools.call("reserve_food", {"food_id": "chicken-rice"}),
                    await tools.call("record_pickup", {}),
                )

        late, missing, unknown = asyncio.run(scenario())
        self.assertIn("only safe until 20:00", late)
        self.assertTrue(missing.startswith("error:"))
        self.assertIn("unknown tool", unknown)


class NegotiationTest(unittest.TestCase):
    rice = {"food_id": "chicken-rice", "portions": 35, "pickup_time": "19:30"}
    salad = {"food_id": "chicken-salad", "portions": 15, "pickup_time": "19:30"}

    def restaurant_model(self):
        return ScriptedModel(
            use(call("list_surplus_food")),
            say("We have rice and salad."),
            use(call("reserve_food", **self.rice), call("reserve_food", **self.salad)),
            say("Reserved R1 and R2."),
        )

    def charity_model(self, *last):
        return ScriptedModel(
            use(call("get_situation")),
            say("We need 50 meals."),
            use(call("check_offer", portions=15, needs_fridge=True, pickup_time="19:30")),
            say("We accept both."),
            *last,
        )

    def test_two_agents_reach_a_verified_agreement(self):
        lines = []
        charity = self.charity_model(
            use(
                call("record_pickup", reservation_id="R1", needs_fridge=False, **self.rice),
                call("record_pickup", reservation_id="R2", needs_fridge=True, **self.salad),
            ),
            say("All recorded.\nDONE"),
        )
        restaurant = self.restaurant_model()
        result = asyncio.run(main.run(charity, restaurant, lines.append))
        self.assertTrue(result["agreed"])
        self.assertEqual(result["meals_still_needed"], 0)
        self.assertEqual(len(result["recorded"]), 2)
        self.assertEqual(restaurant.seen[0]["messages"][-1]["content"], "We need 50 meals.")
        self.assertNotIn("fridge_portions", json.dumps(restaurant.seen))

    def test_false_done_is_not_accepted(self):
        charity = self.charity_model(say("Everything is fine.\nDONE"))
        result = asyncio.run(main.run(charity, self.restaurant_model(), lambda text: None))
        self.assertTrue(result["ended"])
        self.assertFalse(result["agreed"])


class FakeApi(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls += 1
        status, body = self.server.answers.pop(0)
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


class LlmTest(unittest.TestCase):
    good = (200, {"choices": [{"message": {"content": "hello"}}]})

    def ask(self, *answers):
        server = HTTPServer(("127.0.0.1", 0), FakeApi)
        server.answers, server.calls = list(answers), 0
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.server, self.waits = server, []
        url = f"http://127.0.0.1:{server.server_address[1]}"
        with mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1"}):
            return ChatModel("secret-key", "m", url, sleep=self.waits.append).complete([], [])

    def test_busy_and_strange_answers_are_retried(self):
        answer = self.ask((429, {}), (200, {"error": "overloaded"}), self.good)
        self.assertEqual(answer["content"], "hello")
        self.assertEqual(self.waits, [5, 10])

    def test_requests_keep_their_distance(self):
        now, waits = [100.0], []

        def sleep(seconds):
            waits.append(seconds)
            now[0] += seconds

        model = ChatModel("k", "m", min_interval=21, sleep=sleep, clock=lambda: now[0])
        model._wait_for_turn()
        now[0] += 6
        model._wait_for_turn()
        now[0] += 30
        model._wait_for_turn()
        self.assertEqual(waits, [15.0])

    def test_wrong_key_is_not_retried_or_printed(self):
        with self.assertRaises(LlmError) as caught:
            self.ask((401, {"error": "no auth"}))
        self.assertEqual(self.server.calls, 1)
        self.assertNotIn("secret-key", str(caught.exception))

    def test_settings_come_from_the_env_file(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {}, clear=True):
            path = pathlib.Path(folder, ".env")
            path.write_text("LLM_API_KEY = abc \nLLM_MODEL=\"m:free\"\n#X=1\n", encoding="utf-8-sig")
            load_env(path)
            self.assertEqual(ChatModel.from_env().model, "m:free")
            self.assertNotIn("#X", os.environ)
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(LlmError):
            ChatModel.from_env()


if __name__ == "__main__":
    unittest.main()
