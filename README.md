# availability-watchers

Small Python pollers I wrote to get a phone notification when something I was
waiting for became available: a cancelled campsite, a refurbished computer, a
product back in stock, a game on sale. Each watcher is a single file that uses
only the standard library, keeps a small state file, and pushes alerts through
[ntfy.sh](https://ntfy.sh).

They ran unattended at home: the first BC Parks scanner on a NAS, the rest under launchd on a Mac.

## Watchers

| Folder | Script | What it watches | How it runs |
| --- | --- | --- | --- |
| `watchers/bcparks` | `bcparks_scanner.py` | BC Parks campgrounds through the availability API behind camping.bcparks.ca (Camis / GoingToCamp). Park level: alerts when a site or map area in a park opens for one of the date windows. | Long running, stops at a deadline |
| `watchers/bcparks` | `bcparks_scanner_v2.py` | Same API, site level. Uses a metadata file describing each park's loops and sites, skips walk-in sites, and labels each opening LAKESIDE, PRIVATE INTERIOR or STANDARD. Alert priority depends on the label and on a list of favourite parks. | Long running, stops at a deadline |
| `watchers/checkfront` | `private_camp_scanner.py` | Private campgrounds that take bookings through Checkfront. Reads the inventory HTML for a category and date range and lists sites that look bookable. | Long running, stops at a deadline |
| `watchers/recgov` | `recgov_scanner.py` | One recreation.gov campground. Alerts on any site where every night of a date window is `Available`. Skips management and group sites. | Long running, stops at a deadline |
| `watchers/mac_studio` | `mac_studio_refurb_check.py` | Mac Studio listings on the Apple refurbished stores (Canada and US), Best Buy Canada search, and OWC used Macs. Models with an Ultra chip alert as urgent, other Mac Studios as low priority. | Long running, no deadline |
| `watchers/skyyoke` | `skyyoke_check.py` | Whether the Thrustmaster TCA Sky Yoke shows up at Best Buy Canada, Newegg Canada or Amazon Canada. | One pass per run, scheduled daily |
| `watchers/psstore` | `psvr2_price_check.py` | PlayStation Store (Canada) prices for a list of games. Alerts when a game goes on sale, when the sale price changes, and when a sale ends. | One pass per run, scheduled daily |

## Shared design

```mermaid
flowchart LR
    A[launchd] --> B[watcher]
    B -->|spaced requests with jitter| C[site or API]
    C --> D[parse what is available now]
    D --> E{new compared with state file?}
    E -->|yes| F[ntfy.sh push]
    E -->|no| G[stay silent]
    F --> H[write state file]
    G --> H
```

- **Spacing and jitter.** Requests inside a cycle are separated by a fixed
  pause plus a random part, and each cycle ends with a longer pause plus a
  random part. The values are constants at the top of each script. The
  Checkfront poller is the slowest on purpose (about ten minutes per cycle)
  because those sites belong to small businesses.
- **Alerts on transitions only.** Each watcher remembers what it saw on the
  previous poll and alerts only on items that were not there before. The
  campsite scanners and the Mac Studio watcher store the currently available
  set, so something that disappears and comes back alerts again. The yoke
  checker keeps a list of every URL it has already reported and reports each
  one once. The price tracker stores the last seen price per game.
- **State files.** Plain JSON written next to the script. Delete the file to
  start fresh. Most watchers send one "live" notification on the first run.
- **Error handling.** A failed request is logged and skipped. The campsite
  scanners back off for 30 or 60 minutes after a run of consecutive failures,
  and the recreation.gov and Mac Studio watchers send one notification when
  failures keep repeating.
- **Deadline self-stop.** The campsite scanners take a `stop_after` time,
  usually the start of the trip. Past it there is nothing left to book, so
  the loop ends and the process exits.
- **Clean exit under launchd.** The long running jobs use `KeepAlive` with
  `SuccessfulExit` set to false. launchd restarts them after a crash, but an
  exit with status 0 at the deadline is final. The v2 BC Parks scanner and
  the Checkfront poller also exit with status 0 right away if they are
  started after the deadline.

## Configure and run

Requirements: Python 3.8 or newer. Nothing to install.

1. Pick a private ntfy topic name, subscribe to it in the ntfy app, and
   export it. Anyone who knows the topic can read and send to it, so treat it
   like a password.

   ```sh
   export NTFY_TOPIC=your-private-topic
   ```

   If `NTFY_TOPIC` is not set the watchers still run and log what they would
   have sent.

2. Copy the example config next to the script and edit it. `config.json` is
   ignored by git.

   ```sh
   cd watchers/recgov
   cp config.example.json config.json
   ```

   | Watcher | Config |
   | --- | --- |
   | `bcparks` | `config.json` with `stop_after`, `party_size`, `windows`, and for the park level scanner `parks` (name, `resource_location_id`, `map_id`). The site level scanner also reads `favourite_parks`, `far_note`, `ferry_notes`, and a `sites_metadata.json` in the format of `sites_metadata.example.json`. |
   | `checkfront` | `config.json` with `stop_after`, `windows` and `targets` (label, Checkfront host, `category_id`, `view`, optional note). `view` is `""` for the list layout and `"H"` for the grid layout. |
   | `recgov` | `config.json` with `campground_id`, `campground_name`, `stop_after` and `windows` (check-in and check-out dates). |
   | `psstore` | `config.json` with `games` (label, category, PlayStation Store product id). |
   | `mac_studio`, `skyyoke` | No config file. The product and sources are constants in the script. |

   Dates are ISO format and `stop_after` is local time. The values in the
   example files are placeholders. The ids for BC Parks and the Checkfront
   category ids come from the requests the booking pages make in a browser.
   `WATCHER_CONFIG` can point at a config file somewhere else.

3. Run it.

   ```sh
   python3 recgov_scanner.py
   ```

4. Optional: run it under launchd. The files in `launchd/` are templates.
   Replace the label, the paths, the user name and the topic, then load the
   job, for example:

   ```sh
   sudo cp launchd/com.example.recgov-scanner.plist /Library/LaunchDaemons/
   sudo launchctl bootstrap system /Library/LaunchDaemons/com.example.recgov-scanner.plist
   ```

Tests run offline against synthetic data:

```sh
python3 -m unittest discover -s tests
```

## Responsible use

- These are for personal use: one person waiting for one campsite or one
  product. Please keep them that way.
- Keep the request rate low. The defaults are what I ran. Do not shorten the
  pauses or run many copies in parallel.
- Read and respect each site's terms of use before pointing a watcher at it.
  If a site does not allow automated access, do not use the watcher for it.
- The watchers only notify. They do not log in, hold, or book anything.
- Several sources are unofficial: the BC Parks availability API, the
  Checkfront inventory endpoint, the recreation.gov availability endpoint,
  the Best Buy search API, the OWC search endpoint, and the JSON embedded in
  Apple and PlayStation Store pages. None of them is documented for this use
  and any of them can change or be blocked without notice.
- Requests are sent with a desktop browser User-Agent string.

## Limitations

- Parsers are tied to the page and API formats as they were in July 2026.
  When a format changes a watcher fails quietly: it logs errors or simply
  finds nothing.
- The Newegg and Amazon checks only look for the product name in a search
  results page. That is a hint to go look, not proof of stock, and the Amazon
  check is skipped whenever the response is a captcha page.
- The Checkfront parser guesses availability from HTML class names and can
  report a category as available without being able to name the site.
- The site level BC Parks scanner needs a metadata file (loops, site names,
  waterfront and walk-in flags, a privacy score). This repo documents the
  format with a synthetic example but does not include a tool to build one.
- Polling has a delay. A site can be gone again by the time the alert is
  read.
- State files are rewritten in place without locking. Run one copy of each
  watcher.
- Only the offline tests cover the code. There are no tests against the live
  sites.

## History

I wrote these scripts in July 2026 for my own use and published them in
December 2026. They were never in version control before that.

- Author dates in the git history are the real modification times of the
  files as they sat on disk. Commit dates are the publication date.
- Each script that survived in more than one saved copy has one commit per
  copy. For most scripts only the last saved copy exists, so they have a
  single commit even where they were edited more than once.
- Before publishing I replaced personal values in every version: notification
  topics, trip dates, party size, my lists of parks, campgrounds and games,
  file paths and job labels. Example values stand in for them. The program
  logic of each historical version is unchanged.
- The commits dated December 2026 are the publication work: license, config
  files in place of inline constants, offline tests and this README.

## License

MIT, see [LICENSE](LICENSE).
