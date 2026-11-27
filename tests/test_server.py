import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "codex-context-viewer"))
from server import META, MIME, RESOURCE, MeterServer

THREAD = "00000000-0000-7000-a000-000000000001"


class ServerTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = MeterServer(Path(directory.name))

    def request(self, method, params):
        return self.server.respond({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def test_entrypoints_share_the_self_contained_app(self):
        result = self.request("tools/list", {})["result"]
        points = {}
        for tool in result["tools"]:
            ui = tool["_meta"]["ui"]
            self.assertEqual(ui["visibility"], ["app"])
            if "resourceUri" in ui:
                self.assertEqual(ui["resourceUri"], RESOURCE)
                points[tool["name"]] = tool["_meta"]["openai/ui"]["entrypoints"][0]["type"]
        self.assertEqual(points, {"open_overview": "global", "open_session_panel": "thread"})
        widget, = self.request("resources/read", {"uri": RESOURCE})["result"]["contents"]
        self.assertEqual(widget["mimeType"], MIME)
        self.assertIn('request("ui/initialize"', widget["text"])
        self.assertIn("read_usage_snapshot", widget["text"])
        self.assertNotIn("dashboard-style -->", widget["text"])

    def test_usage_is_sent_to_app_metadata_and_properly_scoped(self):
        def call(name):
            return self.request("tools/call", {"name": name, "arguments": {},
                                                "_meta": {"threadId": THREAD}})["result"]

        result = call("open_session_panel")
        self.assertNotIn(THREAD, json.dumps(result["content"]))
        self.assertNotIn("structuredContent", result)
        self.assertEqual(result["_meta"][META]["threadId"], THREAD)
        self.assertEqual(result["_meta"][META]["initialTab"], "context")
        overview = call("open_overview")["_meta"][META]
        self.assertNotIn("threadId", overview)
        self.assertEqual(overview["initialTab"], "history")

    def test_rejects_malformed_tool_arguments(self):
        result = self.request("tools/call", {"name": "read_usage_snapshot",
                                             "arguments": {"refreshQuota": "true"}})
        self.assertEqual(result["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
