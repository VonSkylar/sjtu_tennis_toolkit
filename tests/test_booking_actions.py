import datetime as dt
import json
import queue
import subprocess
import unittest
from unittest.mock import Mock

from sjtu_tennis_toolkit.browser.monitor import VenueMonitor
from sjtu_tennis_toolkit.models import Slot
from tests.test_js_snippets import find_node


class FakeNoticePage:
    """Minimal page stub: every probe returns the same body text."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.scripts: list[str] = []

    def evaluate(self, script: str, arg=None):
        self.scripts.append(script)
        return self.text


class NoticeReadingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.monitor = VenueMonitor(lambda: None, queue.Queue())

    def test_success_toast_is_recognised(self) -> None:
        self.assertEqual(
            self.monitor._success_notice_text(FakeNoticePage("订单提交成功")),
            "订单提交成功",
        )

    def test_failure_toast_is_recognised(self) -> None:
        self.assertEqual(
            self.monitor._failure_notice_text(FakeNoticePage("该场地已被预约，请重新选择时段")),
            "该场地已被预约，请重新选择时段",
        )

    def test_neutral_toast_matches_neither(self) -> None:
        page = FakeNoticePage("正在提交，请稍候")
        self.assertEqual(self.monitor._success_notice_text(page), "")
        self.assertEqual(self.monitor._failure_notice_text(page), "")

    def test_empty_toast_is_not_mistaken_for_failure(self) -> None:
        page = FakeNoticePage("")
        self.assertEqual(self.monitor._failure_notice_text(page), "")
        self.assertEqual(self.monitor._success_notice_text(page), "")

    def test_slot_cell_state_checks_unavailable_before_available(self) -> None:
        page = FakeNoticePage({"state": "unavailable", "reason": "格子标记为不可选"})
        slot = Slot("east", "东区网球场", dt.date(2026, 10, 12), "场地1", "20:00")
        self.monitor._slot_cell_state(page, slot)
        self.assertEqual(len(page.scripts), 1)
        script = page.scripts[0]
        unavail_idx = script.find("unavailable|booked|sold|reserved")
        avail_idx = script.find("available|selectable|free")
        blue_idx = script.find("isSelectableBlue(")
        self.assertGreater(unavail_idx, -1)
        self.assertGreater(avail_idx, unavail_idx)
        self.assertGreater(blue_idx, unavail_idx)


class SelectedOrderMatchingTest(unittest.TestCase):
    def _eval_selected_entries(self, nodes_spec: list[dict]) -> list[str]:
        node = find_node()
        if not node:
            self.skipTest("node is not available")
        captured: list[tuple[str, object]] = []

        class CapturePage:
            def evaluate(self, script: str, arg=None):
                captured.append((script, arg))
                return []

        monitor = VenueMonitor(lambda: None, queue.Queue())
        monitor._selected_order_entries(CapturePage())
        self.assertEqual(len(captured), 1)
        script, arg = captured[0]

        runner = """
        const [probeSrc, argJson, nodesSpecJson] = process.argv.slice(1);
        const nodesSpec = JSON.parse(nodesSpecJson);
        const body = { tagName: 'BODY', children: [], parentElement: null, innerText: '', textContent: '' };
        const allNodes = [];
        function buildNode(spec, parent) {
          const el = {
            tagName: spec.tagName || 'DIV',
            innerText: spec.text || '',
            textContent: spec.text || '',
            children: [],
            parentElement: parent,
            getBoundingClientRect: () => ({ width: 100, height: 24 }),
          };
          parent.children.push(el);
          allNodes.push(el);
          for (const child of spec.children || []) {
            buildNode(child, el);
          }
          return el;
        }
        for (const root of nodesSpec) buildNode(root, body);
        function subtreeText(el) {
          if (!el.children.length) return el.innerText;
          return el.children.map(subtreeText).join(' ');
        }
        for (const el of allNodes) {
          if (el.children.length) {
            el.innerText = subtreeText(el);
            el.textContent = el.innerText;
          }
        }
        body.innerText = subtreeText(body);
        body.textContent = body.innerText;
        globalThis.document = {
          body,
          querySelectorAll: (sel) => (sel === 'body *' ? allNodes : []),
        };
        globalThis.window = {
          getComputedStyle: () => ({ visibility: 'visible', display: 'block' }),
        };
        const fn = new Function('return (' + probeSrc + ');')();
        const result = fn(JSON.parse(argJson));
        console.log(JSON.stringify(result));
        """
        completed = subprocess.run(
            [node, "-e", runner, script, json.dumps(arg), json.dumps(nodes_spec)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return json.loads(completed.stdout)

    def _matches(self, nodes_spec: list[dict], slot: Slot) -> bool:
        entries = self._eval_selected_entries(nodes_spec)
        monitor = VenueMonitor(lambda: None, queue.Queue())
        monitor._selected_order_entries = lambda _page: entries
        return monitor._selected_order_matches_slot(Mock(), slot)

    def test_grid_headers_plus_other_court_time_is_not_matched(self) -> None:
        slot = Slot("east", "东区网球场", dt.date(2026, 10, 12), "场地1", "19:00")
        nodes = [
            {
                "tagName": "TABLE",
                "children": [
                    {"tagName": "TH", "text": "场地1"},
                    {"tagName": "TH", "text": "场地3"},
                ],
            },
            {"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "场地3 19:00-20:00"}]},
        ]
        self.assertFalse(self._matches(nodes, slot))

    def test_single_matching_order_bar_item_matches(self) -> None:
        slot = Slot("east", "东区网球场", dt.date(2026, 10, 12), "场地1", "19:00")
        nodes = [
            {
                "tagName": "DIV",
                "children": [
                    {"tagName": "SPAN", "text": "场地1"},
                    {"tagName": "SPAN", "text": "19:00-20:00"},
                ],
            },
        ]
        self.assertTrue(self._matches(nodes, slot))

    def test_multiple_selected_courts_in_order_bar_do_not_match(self) -> None:
        slot = Slot("east", "东区网球场", dt.date(2026, 10, 12), "场地1", "19:00")
        nodes = [
            {
                "tagName": "ASIDE",
                "children": [
                    {"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "场地1 19:00-20:00"}]},
                    {"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "场地2 20:00-21:00"}]},
                ],
            },
        ]
        self.assertFalse(self._matches(nodes, slot))

    def test_matching_iso_and_cn_dates_match(self) -> None:
        slot = Slot("east", "东区网球场", dt.date(2026, 10, 12), "场地1", "19:00")
        iso_nodes = [{"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "2026-10-12 场地1 19:00-20:00"}]}]
        cn_nodes = [{"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "10月12日 场地1 19:00-20:00"}]}]
        self.assertTrue(self._matches(iso_nodes, slot))
        self.assertTrue(self._matches(cn_nodes, slot))

    def test_different_date_does_not_match(self) -> None:
        slot = Slot("east", "东区网球场", dt.date(2026, 10, 12), "场地1", "19:00")
        diff_iso = [{"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "2026-10-11 场地1 19:00-20:00"}]}]
        diff_cn = [{"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "10月11日 场地1 19:00-20:00"}]}]
        parent_diff = [
            {
                "tagName": "DIV",
                "children": [
                    {"tagName": "DIV", "text": "2026-10-11"},
                    {"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "场地1 19:00-20:00"}]},
                ],
            }
        ]
        two_dates = [
            {
                "tagName": "ASIDE",
                "children": [
                    {"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "2026-10-11 场地1 19:00-20:00"}]},
                    {"tagName": "DIV", "children": [{"tagName": "SPAN", "text": "2026-10-12 场地1 19:00-20:00"}]},
                ],
            }
        ]
        for nodes in (diff_iso, diff_cn, parent_diff, two_dates):
            with self.subTest(nodes=nodes):
                self.assertFalse(self._matches(nodes, slot))

    def test_clear_selected_slot_toggles_off_matching_selection(self) -> None:
        slot = Slot("east", "东区网球场", dt.date(2026, 10, 12), "场地1", "19:00")
        monitor = VenueMonitor(lambda: None, queue.Queue())
        entries_seq = [
            [{"key": "场地1|19:00-20:00", "dates": ["2026-10-12"]}],
            [],
        ]
        monitor._selected_order_entries = Mock(side_effect=entries_seq)
        monitor._slot_cell_state = Mock(return_value={"state": "selected", "reason": "ok", "x": 10.0, "y": 20.0})
        monitor._try_select_slot_cell = Mock()

        page = Mock()
        self.assertTrue(monitor._clear_selected_slot(page, slot))
        monitor._try_select_slot_cell.assert_called_once()

        monitor._selected_order_entries = Mock(return_value=[{"key": "场地2|19:00-20:00", "dates": ["2026-10-12"]}])
        monitor._try_select_slot_cell.reset_mock()
        self.assertFalse(monitor._clear_selected_slot(page, slot))
        monitor._try_select_slot_cell.assert_not_called()


if __name__ == "__main__":
    unittest.main()
