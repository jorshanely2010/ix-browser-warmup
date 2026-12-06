"""Windows bridge: drives the IX profile through UI Automation.

Chromium on Windows has no scripting interface like AppleScript, so the page is
read the way a screen reader reads it: UI Automation. The omnibox gives the URL,
the Document node's hyperlinks give each result link's text and its rectangle on
screen, and a click is still a real mouse click at that rectangle's centre.

That depends on Chromium exposing its web content to UI Automation, which it does
only while an accessibility client is attached and the "Native accessibility API
support" switch is on. IX's Chromium is known to hide web content from the macOS
accessibility tree (see browser_mac.py), so the same may be true here: rather
than click blind, check_link_reading() stops the run before the first search
with the chrome://accessibility advice.

Written against pywinauto's documented UIA backend. It has never run on a Windows
machine: see the README's "What has been tested".
"""

import ctypes
import time

import pyautogui
from pywinauto import Desktop

# Everything IX's Chromium windows answer to. On macOS the profile process is
# named "Chromium" (com.ixspy.chromium), and the manager is "ixBrowser".
WINDOW_CLASS = "Chrome_WidgetWin_1"
PROCESS_HINTS = ("chromium", "chrome", "ixbrowser")

# Chrome appends its own name to the window title; the page title is the rest.
TITLE_SUFFIXES = (" - Chromium", " - Google Chrome", " - Chrome", " - IX Browser")

NAME = "UI Automation"

# pyautogui's names for this platform: Ctrl where a Mac uses Command, and
# Alt+Left is Chromium's own back shortcut.
KEYS = {
    "address": ("ctrl", "l"),
    "select_all": ("ctrl", "a"),
    "paste": ("ctrl", "v"),
    "back": ("alt", "left"),
}

# Where a person turns accessibility on for this profile, when it is off.
BRIDGE_OFF_ADVICE = (
    "In the profile window open chrome://accessibility, tick 'Native "
    "accessibility API support' (and 'Global accessibility mode' if it is "
    "there), then run again."
)

_HWND = None
_PID = None
_PROCESS = ""


def _user32():
    """The Win32 entry points, with a readable error off Windows."""
    try:
        return ctypes.windll.user32
    except AttributeError:
        raise RuntimeError("UI Automation is only available on Windows.")


def _pid_of(hwnd):
    pid = ctypes.c_ulong()
    _user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _process_name(pid):
    """The executable name behind a process id, for messages and the app check."""
    if not pid:
        return "no window"
    try:
        import psutil
    except ImportError:
        return f"pid {pid}"
    try:
        return psutil.Process(pid).name()
    except Exception:
        return f"pid {pid}"


def _is_profile_process_name(name):
    lowered = (name or "").lower()
    return any(hint in lowered for hint in PROCESS_HINTS)


def _bare_title(title):
    """The page's title without the browser's own name on the end."""
    title = (title or "").strip()
    for suffix in TITLE_SUFFIXES:
        if title.endswith(suffix):
            return title[: -len(suffix)].strip()
    # A window with no page in it is titled with just the browser's name.
    if title.lower() in ("chromium", "google chrome", "chrome", "ix browser"):
        return ""
    return title


def _window(hwnd):
    return Desktop(backend="uia").window(handle=hwnd)


def adopt_frontmost():
    """Remember the window in front, refusing anything that isn't an IX profile."""
    global _HWND, _PID, _PROCESS
    hwnd = _user32().GetForegroundWindow()
    if not hwnd:
        raise RuntimeError(
            "No window is in front. Click into the profile window and run it again."
        )
    pid = _pid_of(hwnd)
    name = _process_name(pid)
    if not _is_profile_process_name(name):
        raise RuntimeError(
            f"The window in front is {name!r} (pid {pid}), not IX Browser or an IX "
            "profile window. Click into the profile window and run it again."
        )
    _HWND, _PID, _PROCESS = hwnd, pid, name
    return name


def describe():
    return f"{_PROCESS} (pid {_PID}, UI Automation)"


def _profile_window():
    if not _HWND:
        raise RuntimeError(
            "no profile window has been adopted yet, so there is nothing to read; "
            "adopt_frontmost() sets it after you press Enter in the profile window"
        )
    return _window(_HWND)


def _document(window):
    """The biggest Document node: the page, not a stray frame."""
    try:
        documents = window.descendants(control_type="Document")
    except Exception:
        return None
    best = None
    for document in documents:
        try:
            rect = document.rectangle()
        except Exception:
            continue
        area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
        if best is None or area > best[0]:
            best = (area, document)
    return best[1] if best else None


def _address(window):
    """The URL in the omnibox.

    Chromium's UI Automation names for the omnibox vary by version and language,
    so the first editable field whose text looks like an address is used: the
    omnibox always comes before anything in the page's own tree.
    """
    try:
        edits = window.descendants(control_type="Edit")
    except Exception:
        return ""
    for edit in edits:
        try:
            value = (edit.get_value() or "").strip()
        except Exception:
            continue
        if not value:
            continue
        if value.startswith(("http://", "https://", "chrome://", "about:", "file:")):
            return value
        if "." in value and " " not in value:
            return value
    return ""


def page_state():
    """(title, url) of the page in the window we're driving."""
    window = _profile_window()
    try:
        title = window.window_text()
    except Exception as error:
        raise RuntimeError(f"couldn't read the page: {error}")
    return _bare_title(title), _address(window)


def page_title():
    """Just the title, for the checks that don't care which URL it is."""
    return page_state()[0]


def check_focus():
    """Raise unless the window in front still belongs to this profile's browser.

    The whole process counts, not one window: Chromium opens a new window for
    some links, and that is still the same profile.
    """
    if not _PID:
        raise RuntimeError(
            "no profile window has been adopted yet, so there is nothing to watch"
        )
    hwnd = _user32().GetForegroundWindow()
    pid = _pid_of(hwnd) if hwnd else 0
    if pid == _PID:
        return
    who = _process_name(pid)
    if pid and not _is_profile_process_name(who):
        raise RuntimeError(f"Window focus changed (now {who!r}). Stopping.")
    raise RuntimeError(
        f"Window focus changed (now {who!r}, not this profile). Stopping."
    )


def _link_list(window):
    """The page's hyperlinks that carry text, in tree order."""
    document = _document(window)
    if document is None:
        return []
    try:
        found = document.descendants(control_type="Hyperlink")
    except Exception:
        return []
    links = []
    for link in found:
        try:
            title = (link.window_text() or "").strip()
        except Exception:
            continue
        if not title:
            continue
        links.append(" ".join(title.split())[:120])
    return links


def check_link_reading(timeout, poll):
    """Stop before any search unless this page's links can be read at all.

    A page with no Document node means Chromium is not exposing the web content,
    which is a setup problem, not a blocked profile: every query would fail the
    same way, so the run stops here with the one thing that fixes it.
    """
    if not _HWND:
        raise RuntimeError(
            "Can't read result links: no profile window has been adopted yet.\n"
            "  adopt_frontmost() sets it after you press Enter in the profile "
            "window, so run the script with main() rather than calling this directly."
        )
    deadline = time.time() + timeout
    while True:
        window = _profile_window()
        document = _document(window)
        if document is not None:
            print(
                f"Link reading works ({len(_link_list(window))} result link(s) on "
                "this page right now)."
            )
            return
        if time.time() >= deadline:
            raise RuntimeError(
                "Can't read result links from the page.\n"
                "  UI Automation sees no web content in this window.\n"
                f"  {BRIDGE_OFF_ADVICE}"
            )
        time.sleep(poll)


def result_links():
    """(index, title, url) for each result link the page reports, in page order.

    UI Automation gives the link's text and position but not always its address,
    so the url is empty when the browser doesn't expose one. An empty url costs
    nothing here: a wrapped google.com/goto link can only be judged after the
    click has followed it anyway.
    """
    window = _profile_window()
    document = _document(window)
    if document is None:
        return []
    try:
        found = document.descendants(control_type="Hyperlink")
    except Exception:
        return []
    links = []
    index = 0
    for link in found:
        try:
            title = (link.window_text() or "").strip()
        except Exception:
            continue
        if not title:
            continue
        links.append((index, " ".join(title.split())[:120], _link_url(link)))
        index += 1
    return links


def _link_url(link):
    """The link's own address, when UI Automation exposes it; else empty."""
    try:
        value = (link.get_value() or "").strip()
    except Exception:
        return ""
    return value if value.startswith(("http://", "https://")) else ""


def _scroll_page(area):
    """Scroll the page itself, for when a link ignores scroll_into_view()."""
    x = (area.left + area.right) // 2
    y = (area.top + area.bottom) // 2
    pyautogui.moveTo(x, y, duration=0.3)
    pyautogui.scroll(-5)


def link_centre(index):
    """That link's centre on screen, or None when it can't be shown in the window.

    Each result is scrolled to before its position is read, because a rectangle
    below the fold is off screen and clicking it would land on nothing.
    """
    window = _profile_window()
    document = _document(window)
    if document is None:
        return None
    try:
        found = [
            link
            for link in document.descendants(control_type="Hyperlink")
            if (link.window_text() or "").strip()
        ]
    except Exception:
        return None
    if index >= len(found):
        return None
    link = found[index]
    try:
        area = window.rectangle()
    except Exception:
        return None
    for attempt in range(6):
        try:
            link.scroll_into_view()
        except Exception:
            pass
        try:
            rect = link.rectangle()
        except Exception:
            return None
        x = (rect.left + rect.right) // 2
        y = (rect.top + rect.bottom) // 2
        # The top strip is the tab and address bar: a "link" up there is not one.
        if area.left < x < area.right and area.top + 40 < y < area.bottom:
            return x, y
        if attempt == 2:
            _scroll_page(area)
        time.sleep(0.3)
    return None


def _element_pid(window):
    info = getattr(window, "element_info", None)
    return getattr(info, "process_id", None)


def _profile_windows():
    """Every open window that belongs to an IX profile browser."""
    try:
        windows = Desktop(backend="uia").windows(class_name=WINDOW_CLASS)
    except Exception:
        return []
    mine = []
    for window in windows:
        pid = _element_pid(window)
        if pid == _PID or _is_profile_process_name(_process_name(pid)):
            mine.append(window)
    return mine


def close_profile_window(timeout, settle, poll):
    """Close this profile's windows through Chromium; True once none are left.

    Closing the window is what flushes the profile's cookies, so it is the point
    of the last step. IX relaunches a profile moments after its window goes, so
    the window has to stay gone for a settle period before it counts.
    """
    for window in _profile_windows():
        try:
            window.close()
        except Exception:
            pass
    deadline = time.time() + timeout
    while time.time() < deadline and _profile_windows():
        time.sleep(poll)
    if _profile_windows():
        return False
    quiet = time.time() + settle
    while time.time() < quiet:
        time.sleep(poll)
        if _profile_windows():
            return False
    return True
