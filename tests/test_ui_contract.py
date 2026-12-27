"""Static workspace contracts; actual SIP/media is tested by ci_browser_echo.mjs."""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.pages = []
        self.navigation = []
        self.keys = []
        self.panes = []
        self.views = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "section" and "page" in attrs.get("class", "").split():
            self.pages.append(attrs["id"])
        if tag == "button" and "data-page" in attrs:
            self.navigation.append(attrs["data-page"])
        if "data-portal-pane" in attrs:
            self.panes.append((attrs["data-portal-pane"],"hidden" in attrs))
        if "data-portal-view" in attrs:
            self.views.append((attrs["data-portal-view"],attrs.get("aria-pressed")))
        if "data-dial-digit" in attrs:
            self.keys.append((tag, attrs["data-dial-digit"], attrs.get("type"), "disabled" in attrs))


class WorkspaceContracts(unittest.TestCase):
    def setUp(self):
        self.markup = Markup()
        self.markup.feed((ROOT / "backend/static/index.html").read_text())

    def test_unique_ids_and_one_page_per_navigation_target(self):
        self.assertEqual(len(set(self.markup.ids)), len(self.markup.ids))
        self.assertEqual(Counter(self.markup.pages), Counter(self.markup.navigation))
        for name in ("portal", "switchboard", "operations_board", "webphone", "chat", "personal_sms", "security"):
            self.assertIn(name, self.markup.navigation)

    def test_controller_dom_ids_exist(self):
        for path in ("backend/static/app.js", "backend/webphone/src/client.js"):
            refs = set(re.findall(r'\$\("([^"]+)"\)', (ROOT / path).read_text()))
            self.assertEqual(refs - set(self.markup.ids), set(), path)

    def test_employee_workspace_has_one_pane_per_view_and_dock_controls(self):
        names = ["people","contacts","voicemail","meetings","queues","settings"]
        self.assertEqual(self.markup.panes, [(name, name!="people") for name in names])
        self.assertEqual(self.markup.views, [(name, str(name=="people").lower()) for name in names])
        for name in ("phone-dock","phone-dock-status","phone-dock-answer","phone-dock-decline","phone-dock-hangup","phone-dock-hold","phone-dock-mute","phone-dock-lines","phone-dock-line-1","phone-dock-line-2","dashboard-calls","dashboard-channels","dashboard-processed"):
            self.assertIn(name, self.markup.ids)

    def test_new_workspace_controls_exist(self):
        for name in ("switchboard-people","switchboard-search","switchboard-pickup",
                     "switchboard-slots","switchboard-parking-status","operations-queue","operations-waiting",
                     "supervisor-operation","queue-wallboard-table","supervisor-table",
                     "extension-device-transport","webphone-intent-status","webphone-two-lines","webphone-lines","webphone-line-1","webphone-line-2"):
            self.assertIn(name,self.markup.ids)
        html=(ROOT/"backend/static/index.html").read_text()
        self.assertLess(html.index("/static/workspace-board.js"),html.index("/static/app.js"))
        self.assertIn("static/workspace-board.js",(ROOT/"backend/Dockerfile").read_text())

    def test_prepare_keypad_is_disabled_and_never_submits_by_default(self):
        self.assertEqual("".join(key[1] for key in self.markup.keys), "123456789*0#")
        self.assertTrue(all(tag == "button" and kind == "button" and disabled
                            for tag, _, kind, disabled in self.markup.keys))
        for name in ("webphone-dial-pad", "webphone-incall", "webphone-keypad",
                     "webphone-dial-backspace", "webphone-dial-clear",
                     "workspace-name", "workspace-label"):
            self.assertIn(name, self.markup.ids)


if __name__ == "__main__":
    unittest.main()
