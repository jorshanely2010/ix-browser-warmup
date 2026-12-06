# ix-browser-warmup

Warms up an [IX Browser](https://www.ixbrowser.com/) profile the way a person
would use it: it searches Google for a query, clicks a result link **the page
itself named**, reads the page for a while, scrolls, and closes the profile's
window at the end so the profile's cookies are flushed.

It drives a real browser with real mouse and keyboard input. Only one profile is
touched per run, and the script never types into or clicks IX Browser's own
manager window.

## How it works

1. `get_ready()` waits for you to bring the profile window to the front, then
   adopts whatever app is in front — refusing anything that isn't an IX profile.
2. A preflight reads the result links on the current page. If it can't, the run
   stops **before the first search** with the one setting that fixes it.
3. For each query: navigate to Google, read the result links, click the centre of
   a link whose text names the query, and judge the landing by its real title and
   URL. A wrong landing (Google itself, a deny wall, an unrelated site) goes back
   immediately and the links are re-read with fresh indexes.
4. It dwells and scrolls for a while, then moves on. Two queries in a row coming
   back empty is treated as a blocked profile and stops the run.
5. At the end it closes the profile's windows through the browser, and only
   reports "closed" if the window stays gone.

## Requirements

- Python 3.9+
- An IX Browser profile you are allowed to drive
- `pip install -r requirements.txt`

### macOS

Reading the page needs **View > Developer > Allow JavaScript from Apple Events**
turned on in the profile window (it persists per profile). The preflight tells you
if it is off.

The first run also needs macOS to allow your terminal to control the browser
(System Settings > Privacy & Security > Automation).

### Windows

Windows has no AppleScript, so `browser_win.py` reads the page through **UI
Automation**, the interface screen readers use: the omnibox for the URL, the
Document node's hyperlinks for each result link and its position on screen.

Chromium only exposes that tree while "Native accessibility API support" is on.
If the preflight reports no web content, open `chrome://accessibility` in the
profile window, tick that box, and run again.

## Configure

Edit the top of `ix_warmup.py`:

```python
PROFILE_LABEL = "tom murphy"     # must be a key in SEARCHES_BY_PROFILE
SEARCHES_PER_RUN = (2, 5)        # how many queries a run does
```

`SEARCHES_BY_PROFILE` maps a profile name to `(query, title words)` pairs. The
title words are what a correct landing's title must contain, so an ad or an
unrelated result is not mistaken for the site. These lists in the repo are
examples: replace them with your own profile names and queries.

## Run

```sh
python ix_warmup.py
```

Then press Enter once the profile window is in front, and keep your hands off the
mouse and keyboard — the script is moving them.

**To stop at any time: slam the mouse into the top-left corner of the screen.**
That is pyautogui's fail-safe; it stops the script within a second and leaves the
profile window open.

Progress and outcomes go to `warmup_log.txt` (ignored by git), and to stdout.

## Files

| File | What it is |
| --- | --- |
| `ix_warmup.py` | the run itself: search lists, pacing, the sweep, the log. Same on every OS. |
| `browser_mac.py` | macOS bridge: AppleScript for the page, real clicks for the mouse. |
| `browser_win.py` | Windows bridge: UI Automation for the page, real clicks for the mouse. |

Everything OS-specific is behind six functions — `adopt_frontmost`, `page_state`,
`check_focus`, `check_link_reading`, `result_links`, `link_centre`,
`close_profile_window` — so a third platform only needs one more bridge.

## What has been tested

- **macOS:** the full run, live, against a real IX profile: hundreds of searches
  across many runs, including wrong landings, consent walls, load errors and a
  profile that starts refusing results.
- **Windows:** the bridge's logic only, against a fake UI Automation tree (title
  stripping, omnibox reading, link enumeration, scroll-into-view, the
  accessibility preflight, focus checks and the close-with-settle). **It has never
  run on Windows against a real IX profile.** Treat it as a starting point: the
  first thing to check is that the preflight can see the page at all.

## Caveats

- This automates a browser to make a profile look used. Whether that is allowed
  is between you and the sites you visit, your proxy provider, and IX's terms —
  nothing here is a promise that any of them are fine with it.
- Google serves captchas to automation; the script waits for you to solve one
  (up to two minutes) rather than trying to get around it.
- The profile names and queries in the source are examples. They are not
  credentials, and nothing here needs any.

## Licence

[MIT](LICENSE) © jorshanely2010.

Use it, change it, ship it, sell it — just keep the copyright notice and the
warranty disclaimer with it. The licence covers this code, not the sites it
visits: nothing here grants you any right to automate a particular service.
