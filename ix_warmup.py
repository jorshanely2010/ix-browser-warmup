"""Warm up an IX Browser profile by searching and visiting a result, like a person.

The run drives one profile's window: it asks Google a query from that profile's
list, clicks a result link the page itself named, dwells and scrolls, then moves
on. After the last query it closes the profile's window, because closing it is
what flushes the profile's cookies.

macOS and Windows differ only in how the browser is asked things:

  * macOS  - AppleScript, with "Allow JavaScript from Apple Events" on  (browser_mac.py)
  * Windows - UI Automation, with "Native accessibility API support" on (browser_win.py)

Everything in this file - the search lists, the pacing, the sweep, the logging -
is the same on both, and takes real mouse and keyboard input: run it on a machine
you are not using, and keep your hands off the mouse and keyboard.

To stop at any time: slam the mouse into the top-left corner of the screen.
"""

import random
import sys
import time

import pyautogui
import pyperclip

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.3

if sys.platform == "win32":
    import browser_win as browser
elif sys.platform == "darwin":
    import browser_mac as browser
else:
    raise RuntimeError(
        f"This script drives a browser through AppleScript or UI Automation, and "
        f"has a bridge for neither on {sys.platform!r}."
    )

# The profile this run warms up. It is also the key for its search list below.
PROFILE_LABEL = "tom murphy"

LOG_FILE = "warmup_log.txt"
COUNTDOWN_SECONDS = 10
SCROLL_STEP = 30
SCROLL_DIRECTION = -1
# How many searches a run does: a range, so runs differ in length.
SEARCHES_PER_RUN = (2, 5)
# Queries this many in a row coming back empty, and the profile is treated as
# blocked: the run stops instead of spending the budget on every query left.
MISSES_BEFORE_STOP = 2

# Multiplier on every dwell pause, drawn per run: some runs scan, others linger.
PACE_RANGE = (0.6, 1.8)

# Chance that a run decides not to happen at all today.
SKIP_CHANCE = 0.15

# How often to re-check the window while waiting on something.
POLL_SECONDS = 0.5
LOAD_TIMEOUT = 30
# How long a close gets to take effect, and how long "no windows" has to hold
# before it counts: IX can relaunch a profile moments after its window closes.
CLOSE_TIMEOUT = 10
CLOSE_SETTLE = 2
# How long the link-reading preflight keeps trying: the profile window may still
# be opening when the countdown ends, and that looks like a refused bridge.
LINK_CHECK_TIMEOUT = 10

# Sites are reached the way a person reaches them: search, then click a result.
SEARCH_URL = "https://www.google.com/search?q={}"

# How long a clicked result gets to start loading before we try the next spot.
CLICK_TIMEOUT = 10
# How long one query's whole sweep may take, every result link and every step
# back included, before it gives up on that query and moves on.
SWEEP_BUDGET = 90
# How long the results get to be readable again after a wrong page is dismissed.
# Going back re-renders Google, so its links are read again rather than reusing
# indexes taken before the click, which name different elements afterwards.
READ_AGAIN_TIMEOUT = 10

# Titles a browser puts on a page that never loaded.
LOAD_ERROR_MARKERS = (
    "this site can't be reached",
    "this site can’t be reached",
    "problem loading page",
    "server not found",
    "dns_probe",
    "err_",
    "about:blank",
    "new tab",
    "untitled",
)

# Consent walls and bot checks: a page, but not the site. These are waited out
# rather than failed, because you can click them yourself while the run waits.
CHALLENGE_MARKERS = (
    "before you continue",
    "unusual traffic",
    "captcha",
    "not a robot",
    "are you a robot",
    "verify you are human",
    "checking your browser",
    "just a moment",
    "attention required",
)
# How long the run waits for you to solve one before it gives up on the query.
CHALLENGE_WAIT = 120
# How often it looks while waiting. Much slower than POLL_SECONDS on purpose: a
# person clicking a check takes seconds, and half-second polling would spawn
# hundreds of browser queries for no benefit.
CHALLENGE_POLL = 2.0

# One query list per profile, chosen to fit that profile's proxy location and the
# person it is meant to look like. Replace these names with your real profiles.
# Each entry is (query, title words). A click only counts once the page that
# opened has one of those words in its title, so an ad or an unrelated link is
# not mistaken for the site. Add a word when a site's title differs from its name.
SEARCHES_BY_PROFILE = {
    # US proxy: US weather, sports and shopping, nothing UK-specific.
    "tom murphy": [
        ("us weather forecast", ("weather",)),
        ("nfl scores", ("nfl",)),
        ("costco hours", ("costco",)),
        ("zillow homes for sale", ("zillow",)),
        ("local news near me", ("news",)),
        ("allrecipes dinner ideas", ("allrecipes", "recipes")),
        ("imdb", ("imdb",)),
        ("wikipedia", ("wikipedia",)),
    ],
    # UK proxy: UK news, football and retailers.
    "ix-profile-2": [
        ("bbc news", ("bbc",)),
        ("the guardian", ("guardian",)),
        ("premier league table", ("premier league",)),
        ("bbc weather", ("bbc", "weather")),
        ("tesco groceries", ("tesco",)),
        ("argos", ("argos",)),
        ("imdb", ("imdb",)),
        ("wikipedia", ("wikipedia",)),
    ],
}

# The key that closes a tab, for the message left when the window stays up.
CLOSE_HINT = "Shift-Ctrl-W" if sys.platform == "win32" else "Command-W"

# How much this run stretches its dwell pauses. Set by main() for each run.
PACE = 1.0


def log(message):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_FILE, "a") as file:
        file.write(f"{stamp}  {message}\n")


def searches_for(profile):
    try:
        return SEARCHES_BY_PROFILE[profile]
    except KeyError:
        raise RuntimeError(
            f"No search list for {profile!r}. Add one to SEARCHES_BY_PROFILE."
        )


class SiteFailed(Exception):
    """This query couldn't reach a site. The run skips it and carries on."""


# --- picking a result -----------------------------------------------------


def ready_links(tokens):
    """(index, title, url) for every result link that names this query, in order."""
    links = []
    for index, title, url in browser.result_links():
        if not title or not matches_query(title, tokens):
            continue
        if still_on_google(title, url) and not google_redirect(url):
            continue
        links.append((index, title, url))
    return links


def read_links_again(tokens, tried, deadline):
    """The links the results page can name now, minus the ones already clicked.

    Waits for the page to come back after a wrong landing: going back re-renders
    the results, and an index read before the click no longer points at the same
    link. Empty means it never became readable again in time.
    """
    end = min(time.time() + READ_AGAIN_TIMEOUT, deadline)
    while True:
        fresh = [link for link in ready_links(tokens) if link[1] not in tried]
        if fresh:
            return fresh
        if time.time() >= end:
            return []
        time.sleep(POLL_SECONDS)


def matches_query(title, tokens):
    """True when the opened page's title carries a word we expect for this query."""
    lowered = title.lower()
    return any(token in lowered for token in tokens)


def still_on_google(title, url):
    """A Google page (search, shopping, images) carries the query in its title.

    The title alone can look right, so the URL gets the final say: any
    google.<tld> address is a page that stayed on Google.
    """
    return "google" in title.lower() or "google." in url.lower()


def google_redirect(url):
    """A Google /goto?url= or /url?q= wrapper: a real result, destination hidden.

    Most result hrefs on a live SERP are wrapped like this, so their target can
    only be judged after the click has followed it.
    """
    return "/goto?" in url or "/url?" in url


def is_load_error(title):
    lowered = title.lower()
    if not title.strip() or any(marker in lowered for marker in LOAD_ERROR_MARKERS):
        return True
    # Chromium titles a failed navigation with just the host, e.g. "www.bbc.com".
    # A full URL is the opposite case: a page that loaded but has no <title>.
    return "/" not in title and " " not in title and "." in title


def is_challenge(title):
    """A bot check or consent wall: solvable by hand, not a silent failure."""
    lowered = title.lower()
    return any(marker in lowered for marker in CHALLENGE_MARKERS)


# --- waiting and browsing -------------------------------------------------


def pause(low, high):
    """Wait in short slices, so a lost focus stops the run within a second."""
    end = time.time() + random.uniform(low, high) * PACE
    while True:
        remaining = end - time.time()
        if remaining <= 0:
            return
        time.sleep(min(POLL_SECONDS, remaining))
        browser.check_focus()


def wait_out_challenge(page):
    """Hold still while a check is on screen; the page once it is gone, else None."""
    print(
        f"  a check is up ({page[0]!r}) - click it in the profile window; "
        f"waiting up to {CHALLENGE_WAIT}s"
    )
    deadline = time.time() + CHALLENGE_WAIT
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            return None
        # The last sleep is cut to the time left, so the wait ends on its
        # deadline rather than up to one slow poll past it.
        time.sleep(min(CHALLENGE_POLL, remaining))
        current = browser.page_state()
        browser.check_focus()
        if not current[0] or is_challenge(current[0]):
            continue
        return current


def wait_for_new_page(before, timeout=None):
    """Wait for the window to show a page other than `before`.

    `before` and the result are (title, url) pairs. Returns None if nothing
    changed in time; raises if the page looks like a load error, or on a lost
    focus.
    """
    deadline = time.time() + (LOAD_TIMEOUT if timeout is None else timeout)
    while time.time() < deadline:
        time.sleep(POLL_SECONDS)
        page = browser.page_state()
        browser.check_focus()
        if page[0] and page != before:
            if is_challenge(page[0]):
                page = wait_out_challenge(page)
                if page is None:
                    raise SiteFailed(
                        "a check was left unsolved (window title is "
                        f"{browser.page_title()!r})"
                    )
            if is_load_error(page[0]):
                raise SiteFailed(f"that page didn't load (window title is {page[0]!r})")
            return page
    return None


def glide_mouse_to_content_area():
    width, height = pyautogui.size()
    x = random.randint(int(width * 0.30), int(width * 0.70))
    y = random.randint(int(height * 0.40), int(height * 0.70))
    pyautogui.moveTo(x, y, duration=random.uniform(0.6, 1.4), tween=pyautogui.easeInOutQuad)


def press_shortcut(*keys):
    for key in keys:
        pyautogui.keyDown(key)
        time.sleep(0.15)
    for key in reversed(keys):
        pyautogui.keyUp(key)
        time.sleep(0.15)


def go_to(url):
    pyperclip.copy(url)
    time.sleep(0.5)
    if pyperclip.paste() != url:
        raise RuntimeError("The clipboard didn't take the URL. Stopping.")
    press_shortcut(*browser.KEYS["address"])
    pause(0.8, 1.4)
    press_shortcut(*browser.KEYS["select_all"])
    press_shortcut(*browser.KEYS["paste"])
    pause(0.8, 1.4)
    pyautogui.press("enter")


def scroll_like_a_person():
    glide_mouse_to_content_area()
    for _ in range(random.randint(3, 6)):
        amount = int(SCROLL_STEP * random.uniform(0.6, 1.6))
        pyautogui.scroll(SCROLL_DIRECTION * amount)
        pause(0.8, 2.5)
    if random.random() < 0.3:
        amount = int(SCROLL_STEP * random.uniform(0.5, 1.2))
        pyautogui.scroll(-SCROLL_DIRECTION * amount)
        pause(0.5, 1.5)


def click_somewhere():
    glide_mouse_to_content_area()
    pause(0.3, 0.9)
    pyautogui.click()


def back_to(wrong_title, deadline):
    """Leave the wrong page; True once the window shows some other page again."""
    press_shortcut(*browser.KEYS["back"])
    end = min(time.time() + LOAD_TIMEOUT, deadline)
    while time.time() < end:
        time.sleep(POLL_SECONDS)
        browser.check_focus()
        title = browser.page_title()
        # Any page that isn't the wrong one will do: going back often re-renders
        # Google's results under a slightly different title than before.
        if not title or title == wrong_title:
            continue
        if is_load_error(title) or is_challenge(title):
            continue
        return True
    return False


def open_first_result(query, tokens):
    """Open a result link that names this query, trying the next one on a miss.

    Only links the page itself names are clicked, so a click always lands on a
    result rather than on whatever happens to sit at a guessed position. Each
    wrong landing is dismissed straight away and the links are read again with
    fresh indexes, skipping the titles already tried.
    Returns the landed page as a (title, url) pair.
    """
    deadline = time.time() + SWEEP_BUDGET
    tried = []

    candidates = ready_links(tokens)
    if not candidates:
        raise SiteFailed(
            f"the page named no result link for {query!r} - nothing was clicked"
        )

    while candidates and time.time() < deadline:
        index, title, url = candidates.pop(0)
        tried.append(title)

        centre = browser.link_centre(index)
        if not centre:
            print(f"  couldn't put {title!r} on screen - trying the next result")
            continue
        x, y = centre
        print(f"  result link: {title} ({url or 'address not reported'})")

        before = browser.page_state()
        pyautogui.moveTo(
            x,
            y,
            duration=random.uniform(0.5, 1.2),
            tween=pyautogui.easeInOutQuad,
        )
        pause(0.6, 1.4)
        pyautogui.click()

        left = max(0.5, deadline - time.time())
        landed = wait_for_new_page(before, min(CLICK_TIMEOUT, left))
        if landed is None:
            print("  nothing opened from that link - trying the next result")
            continue
        title, url = landed
        if still_on_google(title, url):
            wrong = "still on Google"
        elif not matches_query(title, tokens):
            wrong = f"not {query!r}"
        else:
            print(f"  landed on: {title} ({url})")
            return title, url
        print(f"  {title!r} ({url}) is {wrong} - going back and trying the next result")
        if not back_to(title, deadline):
            raise SiteFailed("couldn't get back to the results page after a wrong click")
        candidates = read_links_again(tokens, tried, deadline)

    raise SiteFailed(
        f"none of the {len(tried)} result link(s) naming {query!r} opened the "
        f"site within {SWEEP_BUDGET}s; Google may be showing a captcha or consent "
        "page, or the sites are refusing this profile"
    )


def visit_site(query, tokens):
    print(f"\nSearching for {query!r}")
    browser.check_focus()
    before = browser.page_state()
    go_to(SEARCH_URL.format(query.replace(" ", "+")))

    results = wait_for_new_page(before)
    if results is None:
        raise SiteFailed(
            f"the search page didn't load (window title is {browser.page_title()!r})"
        )
    print(f"  results page: {results[1] or '(no URL reported)'}")
    pause(2, 4)

    title, url = open_first_result(query, tokens)
    pause(8, 12)
    scroll_like_a_person()

    for _ in range(random.randint(0, 2)):
        click_somewhere()
        pause(6, 12)
        scroll_like_a_person()

    return title, url


def get_ready():
    """Wait for you to put the profile window in front, then remember it."""
    print(f"1. In IX Browser, start the profile you warm up ({PROFILE_LABEL}).")
    print("2. Click inside the profile window so it is the window in front.")
    print("3. Press Enter here, then keep your hands off the mouse and keyboard.")
    input("\nPress Enter when the profile window is in front... ")

    for remaining in range(COUNTDOWN_SECONDS, 0, -1):
        print(f"  {remaining}...")
        time.sleep(1)

    browser.adopt_frontmost()
    print(f"Driving {browser.describe()}.")
    print("To stop at any time: slam the mouse into the top-left corner of the screen.")


def main():
    global PACE
    try:
        searches = searches_for(PROFILE_LABEL)

        if random.random() < SKIP_CHANCE:
            print(f"Not warming {PROFILE_LABEL} today. Run it again another day.")
            log(f"{PROFILE_LABEL}: skipped today")
            return

        PACE = random.uniform(*PACE_RANGE)
        count = min(random.randint(*SEARCHES_PER_RUN), len(searches))
        queries = random.sample(searches, k=count)

        get_ready()
        browser.check_link_reading(LINK_CHECK_TIMEOUT, POLL_SECONDS)
        print(f"Plan: {count} searches, pace {PACE:.2f}.")
        log(f"{PROFILE_LABEL}: run started ({count} searches, pace {PACE:.2f})")

        worked = 0
        attempted = 0
        misses = 0
        for query, tokens in queries:
            attempted += 1
            try:
                title, url = visit_site(query, tokens)
            except SiteFailed as problem:
                misses += 1
                print(f"Skipping {query!r}: {problem}")
                log(f"{PROFILE_LABEL}: skipped {query!r} - {problem}")
                if misses >= MISSES_BEFORE_STOP:
                    break
                pause(2, 5)
                continue
            misses = 0
            worked += 1
            log(f"{PROFILE_LABEL}: searched {query!r} -> {title} ({url})")
            pause(5, 15)

        # The streak itself is the verdict: it is only still this long if the
        # loop broke out on it.
        blocked = misses >= MISSES_BEFORE_STOP
        if blocked:
            print(
                f"\n{misses} queries in a row came back empty. This profile looks "
                "blocked - open it and check for a consent or captcha page."
            )
            log(
                f"{PROFILE_LABEL}: looks blocked, not unlucky - {misses} queries in a "
                "row found no matching result, so the run stopped early"
            )

        # Count what was tried, not what was planned: an early stop would
        # otherwise look like a full run that happened to fail often.
        summary = f"{worked} of {attempted} searches worked"
        if blocked:
            summary += f" ({count} planned, stopped early)"
        log(f"{PROFILE_LABEL}: finished, {summary}")

        # Close this profile's windows through the browser itself, never IX (which
        # hosts the other profiles) and never a keystroke that may only shut a tab.
        # Closing the window flushes cookies.
        browser.check_focus()
        print("\nAll sites done. Closing the profile window...")
        if browser.close_profile_window(CLOSE_TIMEOUT, CLOSE_SETTLE, POLL_SECONDS):
            log(f"{PROFILE_LABEL}: closed")
        else:
            print(f"The profile window is still open - close it with {CLOSE_HINT}.")
            log(f"{PROFILE_LABEL}: still open - the close command left the window up")
    except (pyautogui.FailSafeException, RuntimeError) as error:
        print("\nStopped:", error)
        print(
            f"The profile window was left open - close it with {CLOSE_HINT} when "
            "you're ready."
        )
        # A stop that leaves no trace in the log reads as a day the run never happened.
        log(f"{PROFILE_LABEL}: stopped - {error}")
        return

    log(f"{PROFILE_LABEL}: run finished")
    print(f"Done. {summary}.")


if __name__ == "__main__":
    main()
