#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scan_action_bars.py — 全站动作栏防回潮巡检（每屏唯一黑底主按钮）

口径（与 static/css/components.css 的降级规则对齐）：
  1. 主按钮 = 带 sc-btn--primary 的 <button>/<a>/<label>；
     label 包裹 file input 的上传按钮同样计入渲染面。
  2. 排除弹窗/抽屉/浮层（class 含 modal / overlay / drawer / popover，
     或 role=dialog）内的按钮——它们属于另一块屏。
  3. 排除初始隐藏子树（hidden 属性 / style display:none / class d-none /
     .tab-pane 非 active / .cv-panel 非 is-active）。
  4. 排除切换态按钮（role=tab 或 data-*-tab）：它们是选中态，不是动作。
  5. 排除已被全局降级规则接管的工具栏（.sc-toolbar / .sc-filter-bar /
     .notice-toolbar / .es-autofill-bar / #searchForm / #rpSearchForm）。
  6. 按屏分区：.tab-pane / .cv-panel 各算一屏，页头等主区与当前分区同屏，
     每屏最多 1 个黑底主按钮。

用法：
  python scripts/checks/scan_action_bars.py           # 只输出违规
  python scripts/checks/scan_action_bars.py --list    # 输出全部主按钮归属

退出码：0 = 合规；1 = 存在同屏多主按钮。
"""
import sys
from html.parser import HTMLParser
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]  # 项目根
TEMPLATES = BASE / "templates"

CONTROL_TAGS = {"button", "a", "label"}
VOID_TAGS = {
    "input", "br", "img", "meta", "link", "hr", "source", "area", "base",
    "col", "embed", "param", "track", "wbr",
}
OVERLAY_MARKERS = ("modal", "overlay", "drawer", "popover", "offcanvas")
DEMOTE_CLASSES = ("sc-toolbar", "sc-filter-bar", "notice-toolbar", "es-autofill-bar")
DEMOTE_IDS = {"searchForm", "rpSearchForm"}


class Frame:
    __slots__ = ("tag", "hidden", "overlay", "demote", "partition")

    def __init__(self, tag, hidden, overlay, demote, partition):
        self.tag = tag
        self.hidden = hidden
        self.overlay = overlay
        self.demote = demote
        self.partition = partition


class ActionBarScanner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.partition_seq = 0
        self.hits = []

    def _new_partition(self, attrs, tokens, fallback):
        self.partition_seq += 1
        ident = attrs.get("id") or attrs.get("data-cv-panel") or fallback
        return "%s#%d" % (ident, self.partition_seq)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        cls = attrs.get("class") or ""
        tokens = set(cls.split())
        style = (attrs.get("style") or "").replace(" ", "").lower()

        parent = self.stack[-1] if self.stack else None
        hidden = bool(parent and parent.hidden)
        overlay = bool(parent and parent.overlay)
        demote = bool(parent and parent.demote)
        partition = parent.partition if parent else "base"

        if "hidden" in attrs or "display:none" in style or "d-none" in tokens:
            hidden = True
        # tab-pane / cv-panel 是「分屏」而非隐藏：即使当前非 active，
        # 其内部按钮在切到该屏时仍会显示，因此按 partition 单独计数。
        if any(marker in cls for marker in OVERLAY_MARKERS) or attrs.get("role") == "dialog":
            overlay = True
        if any(marker in tokens for marker in DEMOTE_CLASSES) or (attrs.get("id") in DEMOTE_IDS):
            demote = True
        if "tab-pane" in tokens or "cv-panel" in tokens:
            partition = self._new_partition(attrs, tokens, tag)

        if tag in CONTROL_TAGS and "sc-btn--primary" in tokens:
            is_toggle = attrs.get("role") == "tab" or any(
                key.startswith("data-") and key.endswith("-tab") for key in attrs
            )
            if not (hidden or overlay or demote or is_toggle):
                line = self.getpos()[0]
                self.hits.append({
                    "line": line,
                    "tag": tag,
                    "id": attrs.get("id") or "",
                    "partition": partition,
                    "snippet": cls[:80],
                })

        if tag not in VOID_TAGS:
            self.stack.append(Frame(tag, hidden, overlay, demote, partition))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx].tag == tag:
                del self.stack[idx:]
                break


def scan_file(path):
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    if "sc-btn--primary" not in text:
        return []
    scanner = ActionBarScanner()
    try:
        scanner.feed(text)
    except Exception:
        pass
    return scanner.hits


def scan_site(verbose=False):
    violations = []
    for path in sorted(TEMPLATES.rglob("*.html")):
        rel = path.relative_to(BASE).as_posix()
        hits = scan_file(path)
        if not hits:
            continue
        by_partition = {}
        base_hits = [h for h in hits if h["partition"] == "base"]
        for hit in hits:
            by_partition.setdefault(hit["partition"], []).append(hit)

        if verbose:
            for hit in hits:
                print("[hit] %s:%d %s id=%s partition=%s"
                      % (rel, hit["line"], hit["tag"], hit["id"] or "-", hit["partition"]))

        if len(base_hits) > 1:
            violations.append((rel, "base", base_hits))
        for partition, items in by_partition.items():
            if partition == "base":
                continue
            same_screen = base_hits + items
            if len(same_screen) > 1:
                violations.append((rel, partition, same_screen))
    return violations


def main():
    verbose = "--list" in sys.argv
    violations = scan_site(verbose=verbose)
    for rel, partition, items in violations:
        detail = ", ".join(
            "%s@%d" % (item["id"] or item["tag"], item["line"]) for item in items
        )
        print("[FAIL] %s | screen=%s | %d primary: %s" % (rel, partition, len(items), detail))
    if violations:
        print("同屏多主按钮页面：%d 处，未通过" % len(violations))
        return 1
    print("OK: 全站每屏最多 1 个黑底主按钮")
    return 0


if __name__ == "__main__":
    sys.exit(main())
