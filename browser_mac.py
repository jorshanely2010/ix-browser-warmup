"""macOS bridge: drives the IX profile with AppleScript and real mouse events.

Every page fact comes from the browser's own scripting interface, which needs
View > Developer > Allow JavaScript from Apple Events for the JavaScript parts.
The accessibility tree is no help here: IX's Chromium exposes no web content to
it, only its toolbar, which is why the links are read through JavaScript.

The module keeps only what is macOS-specific: adopting the profile window, the
page's title and URL, the result links and their screen positions, checking the
window still has focus, and closing it. Everything else (pacing, sweeping,
clicking) lives in ix_warmup.py and is the same on every platform.
"""

import subprocess
import time

# Ask the page itself where its result links are, rather than guessing. Without
# this the run stops at the preflight, because there is no way left to pick a
# result.
RESULT_LINKS_JS = r"""
(function () {
  var out = '';
  var links = document.querySelectorAll('#search a[href]');
  for (var i = 0; i < links.length && i < 60; i++) {
    var a = links[i];
    var r = a.getBoundingClientRect();
    if (r.width < 40 || r.height < 8) continue;
    var t = (a.innerText || '').replace(/[\t\n]+/g, ' ').slice(0, 120);
    out += i + '\t' + t + '\t' + a.href + '\n';
  }
  return out;
})()
"""

# Asked once before the first search: the same bridge, on whatever page is open.
LINK_PROBE_JS = "String(document.querySelectorAll('#search a[href]').length)"

# Most results sit below the fold, so the link is scrolled to the middle of the
# window before its position is read: the numbers are only true once it is there.
LINK_CENTRE_JS = r"""
(function (i) {
  var a = document.querySelectorAll('#search a[href]')[i];
  if (!a) return '';
  a.scrollIntoView({block: 'center'});
  var r = a.getBoundingClientRect();
  var chrome = window.outerHeight - window.innerHeight;
  return Math.round(window.screenX + r.left + r.width / 2) + '\t' +
         Math.round(window.screenY + chrome + r.top + r.height / 2);
})(%d)
"""

NAME = "AppleScript"

# The key names pyautogui uses on this platform, so the shared code can press
# the shortcut its own way: Command on a Mac, Ctrl on Windows.
KEYS = {
    "address": ("command", "l"),
    "select_all": ("command", "a"),
    "paste": ("command", "v"),
    "back": ("command", "["),
}

# The app we are allowed to drive. Set by adopt_frontmost() once confirmed.
BROWSER = ""

# Why run_js() refuses to call osascript at all: an empty app name is a setup
# mistake, not something the browser can answer, and the AppleScript it would
# build (tell application "") comes back as a bare syntax error.
NO_BROWSER_ERROR = (
    "the browser app name isn't set yet, so there is nothing to send JavaScript to"
)

# Present in osascript's error when the browser is refusing JavaScript from
# Apple Events, rather than failing for some other reason. That, and not every
# failure, is what the View > Developer advice is for.
BRIDGE_OFF_MARKER = "apple events"


def _osascript(script, *arguments):
    return subprocess.run(
        ["osascript", "-e", script, *arguments], capture_output=True, text=True
    )


def frontmost_app():
    result = _osascript(
        'tell application "System Events" to get name of '
        "first application process whose frontmost is true"
    )
    return result.stdout.strip()


def adopt_frontmost():
    """Remember the app in front, refusing anything that isn't an IX profile."""
    global BROWSER
    BROWSER = frontmost_app()
    lowered = BROWSER.lower()
    # IX hosts each profile in its own Chromium process ("ixBrowser" is only the
    # manager), so the profile window answers to either name.
    if not any(hint in lowered for hint in ("ixbrowser", "chromium")):
        raise RuntimeError(
            f"The window in front is {BROWSER!r}, not IX Browser or an IX profile "
            "window. Click into the profile window and run it again."
        )
    return BROWSER


def describe():
    return f"{BROWSER} (AppleScript)"


def page_state():
    """(title, url) of the tab we're driving, asked of the browser itself.

    Two sources were tried and rejected on a live profile: `front window` in
    System Events resolves to an invisible helper window (empty title), and the
    AXDocument of the real window goes stale, still naming the IX local page
    after a navigation. The browser's own scripting reports both correctly.
    """
    script = (
        f'tell application "{BROWSER}" to get (title of active tab of front window) '
        "& linefeed & (URL of active tab of front window)"
    )
    result = _osascript(script)
    if result.returncode != 0:
        raise RuntimeError(f"couldn't read the page: {result.stderr.strip()}")
    title, _, url = result.stdout.strip().partition("\n")
    return title, url


def page_title():
    """Just the title, for the checks that don't care which URL it is."""
    return page_state()[0]


def browser_gone(stderr):
    """True when an AppleScript error means the browser itself is gone.

    -600 "Application isn't running" and -609 "Connection is invalid" both show
    up once the process has exited; no other failure may read as a close.
    """
    markers = ("-600", "-609", "isn't running", "Connection is invalid")
    return any(marker in stderr for marker in markers)


def window_count():
    """How many windows the browser reports, or 0 once the browser has quit."""
    result = _osascript(f'tell application "{BROWSER}" to count of windows')
    if result.returncode != 0:
        if browser_gone(result.stderr):
            return 0
        raise RuntimeError(f"couldn't check the profile window: {result.stderr.strip()}")
    try:
        return int(result.stdout.strip())
    except ValueError:
        raise RuntimeError(f"couldn't read the window count: {result.stdout.strip()!r}")


def run_js(js):
    """(result, None) from the active tab, or (None, osascript's error text)."""
    if not BROWSER:
        return None, NO_BROWSER_ERROR
    script = (
        "on run argv\n"
        f'tell application "{BROWSER}" to execute front window\'s active tab '
        "javascript (item 1 of argv)\n"
        "end run"
    )
    result = _osascript(script, js)
    if result.returncode != 0:
        return None, result.stderr.strip() or f"osascript exited {result.returncode}"
    return result.stdout.strip(), None


def browser_js(js):
    """Run JavaScript in the active tab; None if the browser refused to."""
    return run_js(js)[0]


def check_focus():
    current = frontmost_app()
    if current != BROWSER:
        raise RuntimeError(f"Window focus changed (now {current!r}). Stopping.")


def check_link_reading(timeout, poll):
    """Stop before any search unless this page's links can be read at all.

    Without the bridge there is no way to pick a result, so every query would
    fail and the run would look like a blocked profile rather than a setup
    problem.
    """
    # Checked before any retry: retrying cannot set the app name, and the caller
    # waiting ten seconds for a syntax error to clear is the confusing part.
    if not BROWSER:
        raise RuntimeError(
            f"Can't read result links: {NO_BROWSER_ERROR}.\n"
            "  adopt_frontmost() sets it after you press Enter in the profile "
            "window, so run the script with main() rather than calling this directly."
        )
    deadline = time.time() + timeout
    while True:
        count, problem = run_js(LINK_PROBE_JS)
        if problem is None:
            print(f"Link reading works ({count} result link(s) on this page right now).")
            return
        if time.time() >= deadline:
            advice = (
                "In the profile window turn on View > Developer > Allow JavaScript "
                "from Apple Events, then run again."
                if BRIDGE_OFF_MARKER in problem.lower()
                else "That is not the Apple Events toggle, so turning it on won't help."
            )
            raise RuntimeError(
                "Can't read result links from the page.\n"
                f"  osascript: {problem}\n"
                f"  {advice}"
            )
        time.sleep(poll)


def result_links():
    """(index, title, url) for each result link the page reports, in page order.

    Empty means the page gave nothing back; the caller then reports that it
    found nothing to click instead of clicking blind.
    """
    links = []
    for line in (browser_js(RESULT_LINKS_JS) or "").splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        try:
            links.append((int(parts[0]), parts[1], parts[2]))
        except ValueError:
            continue
    return links


def link_centre(index):
    """Scroll that link into view and give its centre on screen, or None."""
    out = browser_js(LINK_CENTRE_JS % index)
    if not out:
        return None
    try:
        x, y = out.split("\t")
    except ValueError:
        return None
    return int(x), int(y)


def close_profile_window(timeout, settle, poll):
    """Close the profile's windows through the browser; True once none are left.

    Its own `close` command acts on the window itself, where Command-W was a
    keystroke that sometimes closed only a tab and left the window up. Every
    window is closed because they all belong to this one profile's browser.
    """
    result = _osascript(f'tell application "{BROWSER}" to close every window')
    if result.returncode != 0 and not browser_gone(result.stderr):
        raise RuntimeError(f"couldn't close the profile window: {result.stderr.strip()}")
    deadline = time.time() + timeout
    while time.time() < deadline and window_count():
        time.sleep(poll)
    if window_count():
        return False
    # A window seen gone for an instant is not closed: IX relaunches the profile
    # straight after its window goes, so only a quiet settle counts.
    quiet = time.time() + settle
    while time.time() < quiet:
        time.sleep(poll)
        if window_count():
            return False
    return True
