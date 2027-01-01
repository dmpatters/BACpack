# Changelog

## 1.1.2

- Schedules: when the clocks go back, a schedule holds its value through the repeated hour.  Before, it undid each entry in that hour and applied it again, turning equipment off and on.
- Schedules: a schedule follows a corrected host clock within a minute, and an entry between 02:00 and 02:59 no longer uses a full CPU core when the clocks go forward on Windows.
- Alarming: when one fault replaces another, the new one asks for its own acknowledgment.  Before, it showed as already acknowledged.
- COV: Active_COV_Subscriptions lists the subscriptions.  Before, it always read empty.
- COV: a confirmed subscriber that has gone away is logged as one line a minute.  Before, each notification logged a traceback.
- Trend Logs: a log stays readable after its schedule's value type changes.  A value the new type can't hold is sent as a real.
- Trends: an infinite sample no longer stops a trend from loading.
- Devices: a write still queued when a device stops is dropped at its next start.  Before, it was applied then.
- Devices: a device whose Stop was cut off by a power cut shows as stopped.  Before, it could stay at "stopping" with its buttons disabled.
- Connectors: a failing connector is never polled more often than its own interval.
- Connectors: a header value that can't be sent, such as a token with a trailing newline, is no longer shown in the connector's error.
- Connectors: deleting an HTTP mapping always releases its point.  Before, the last value could stay in place.
- Connectors: the path picker opens when the source contains NaN or Infinity, and lists those fields as null.
- Connectors: one mapping's save error no longer shows on the next mapping's form.
- Login: a password change already under way can't undo `bacpack-admin reset-login`.
- Login: the session-ended dialog closes when the login was turned off elsewhere.
- Fault Injection: the panel for selected objects starts again when the selected types change.  Before, it could send a leftover exact value while showing Normal.
- Fault Injection: a write the controller didn't answer is shown as not answered.  Before, it was shown as refused.
- Client tab: a slow read or write answer no longer shows under the next object picked.
- Object page: "Writable by clients" shows only on types where it has an effect.
- Going back after a delete shows the not-found page.  Before, it showed the deleted item.
- About: the update check shows its saved setting right after a restart.
- Releases: the GitHub release page lists what changed.  Before, it had only a link comparing the code.

## 1.1.1

- Alarming: a point goes into and out of fault at once, whatever its Time_Delay, and its alarm limits aren't evaluated while it is faulted.  Before, a value change inside the delay could leave a cleared fault raised again or drop a new one.
- Import and restore: a config import, CSV import or BACnet restore accepts a fault sequence that no longer fits its point.  Those steps run as normal steps, and the preview lists them (a restore logs them).  Before, the whole file was refused.
- Fault Injection: Stop, the end of a sequence and a restart complete when the point refuses the value its simulator or connector last asked for.
- Fault Injection: a sequence set to send to a controller whose connector is disabled or has no device instance now waits.  Before, it played on BACpack's copy alone.
- Fault Injection: the tab keeps refreshing while a controller cleanup is pending.
- Trend Logs: a value that isn't a number is left out of its own log.  Before, it could stop every log sampled with it, and a change-of-value log stayed stopped.
- BACnet backup and restore: the end of a large restore, or the start of a large backup, now gets its reply when it takes longer than 3 s.
- Connectors: deleting a BACnet mapping and adding another at once releases the first point.
- Connectors: a value a binary or multi-state point can't hold is refused and shown as that mapping's error.  Before, it could be assigned to an input, or fail later.
- Guide: a new Troubleshooting page for a device that doesn't answer Who-Is.

## 1.1.0

- Fault Injection: a point's new Fault Injection tab plays a list of steps (normal, high or low alarm, alarm, fault, or an exact value), each for a set time, with Start, Stop, Loop, a start offset and Remove sequence. A playing sequence pauses the point's simulator and feeds. The tab warns when the point doesn't fit the steps and when a higher priority holds a value, and says a stopped device plays once it runs.
- Fault Injection on a proxy point either stays local or sends each step to the real controller, with a warning naming the controller and point. A refused write and a cleanup still owed are shown.
- Fault Injection on selected objects applies one sequence to many points, with a start stagger (even or random).
- Deleting a device, or a sync or config import that deletes objects, warns when a sequence on one of them still owes a controller cleanup.
- Objects list: each flag has its own column under a W, T, A, O, S or F header, and the new F flag marks a point with a fault sequence.
- The JSON config export can record the sequences playing now, and the import asks before starting them. A CSV import, a BACnet restore and an import with that box unticked leave sequences stopped.
- Update check: BACpack asks GitHub once a day for the latest release. When a newer one is out, the nav shows "update available" beside the version, linked to the release notes, the About page shows it on its Latest row, and the log gets one line. A Check for new releases box on the About page turns it off. GitHub sees the server's IP address and version.
- Layout: every page uses a main column plus a 300px right column for its status or summary card, in place of the narrow 680px form column. On a point's page the right column holds the tab's own card or a This object card, then the priority array. Card titles sit in the card border.
- Binary and Multi-state Outputs can alarm on command failure, using a new Feedback_Value property, and have an Alarming tab.
- Security: the certificate bundle moves to certifi 2026.11.20. The earlier one still trusted emSign root certificates whose intermediate keys were compromised, so an HTTP connector with Verify TLS certificate on could accept a forged server certificate.
- Third-party notices: the notices script refuses to run under a Python other than the one the Windows bundle ships, whose licence it records, and keeps a fixed version for a Swagger UI package its lockfile lacks instead of npm's latest. A test checks the notices name the bundle's Python.
- Dependencies: fastapi 0.168.3, starlette 1.11.2, uvicorn 0.58.0, httpx 0.29.0, sqlalchemy 2.1.10, cryptography 51.0.1, pydantic 2.14.4 and patch releases of the rest. The Windows bundle moves to Python 3.14.11.
- Tests: the check that keeps every UDP test on one worker no longer reads pytest-xdist's node ids, so the test extras no longer hold pytest and pytest-xdist below their latest releases.
- Tests: the event-loop stall check allows 1 s instead of 0.6 s, so a CI runner's brief VM pause no longer fails it. A config save on the loop, which stalls it about 2 s, still fails.

## 1.0.3

- Logs: while log or traffic rows keep failing to save with the same error, the error is reported once. Before, a flush landing between two failed batches reported it again, adding repeat lines to the console and `history-writer-errors.log`.
- Tests: two history writer tests no longer fail when the writer takes a row before the flush that follows it.
- Messages: a listen or bind address that isn't on the computer is reported as "this computer", as elsewhere in the UI, not "this machine".
- PICS: Time_Delay_Normal's note now reads "absent until set" on its own, instead of sitting after "writable" as if it were a write condition.
- Tests: the test extras stay below pytest-xdist 3.9, whose node ids lack the test group the UDP test check reads, so every UDP test failed at setup.
- Tests: the client-request test waits for the answer instead of a fixed delay, and the DeviceCommunicationControl enable test checks that the notification reaches the network, not only that it was numbered.

## 1.0.2

- BBMD: changing the server's default bind address now reaches a running BBMD device that has no bind address of its own, or that links one, so the device shows that it needs a restart to pick up the new address in its broadcast distribution table. Before, it showed nothing until something else on the device changed.
- Config import: a settings key the file leaves out keeps its saved value. Before, a hand-trimmed file reset it to the default (log retention to 14 days, for one).
- Exports: the config file, the device backup and the CSV give each trended point's Trend Log instance, the number it uses when none is set, so an import elsewhere keeps it. Before, they wrote it blank and the import gave the point a new number. A CSV merged into a device on another server can now be refused when a Trend Log number it carries is already used there; rename or renumber one, as the message says. The Trending tab shows that number beside the blank field.
- Devices: a new or changed device name that another device already has is refused, from the device form, a clone, a config import or restore, EDE, the sample and a BACnet write of the device's Object_Name (duplicate-name). Devices that already share a name keep saving other changes until one is renamed. A restore whose backup carries another device's name applies everything else and keeps the device's own name, noting it in the device's log.
- Imports: a file saved again on disk after it was picked (a CSV, an EDE file, its state texts or a config file) now says "the file changed after it was picked. Pick it again." and clears that file, so the same file can be picked again. Before, Preview and Import failed with "Failed to fetch" until another file was picked.
- Import EDE: when a second file is chosen while the first is still being read, the first file's read no longer replaces the device list. Before, a slow first read could show the second file's devices with the first file's rows, or with none.
- Trend chart: after View as table and back, the chart follows its card's width again. Before, it kept its old width, clipped or with a blank strip, until the tab was opened again.
- Setup and Login: when setup was finished in another browser, or the login was turned off elsewhere, the page now switches to the screen that applies. Before, it stayed on a form whose every retry failed until the page was reloaded.
- Network role: a registration lifetime left blank or 0 under Foreign device, then a switch to another role, no longer makes the save fail. The saved lifetime is kept. Before, the save was refused over a field no longer on screen.
- Imports: a file preview or import after the session ended (or before setup) brings up the sign-in dialog or the setup page, as other pages do. Before, it only showed "login required" in red.
- BACnet connectors: editing a mapping that reads or writes an array element (an index set through the API or an import) to point at another object or property drops the index. Before, the mapping kept reading or writing that element of the new point.
- Objects: once the last object of the filtered type is deleted, the type filter goes back to all types. Before, the list showed nothing, and picking "All types" didn't clear it.
- Security: renaming the user with a space at either end saves the trimmed name and shows "Saved.". Before, the form stayed unsaved. The login form trims the username too, so a pasted name with a trailing space signs in.
- Calendars and schedule exceptions: a date in a year more than eight years ahead, or a range starting then, shows its dates. Before, it said it matched no date.
- Process tab: the "Applies on start." note goes away once the device is running.
- Restart all: the failure message names each device that didn't come back.
- Alarms: an object in FAULT whose Reliability changes to another fault (a proxy going from communication failure to configuration error) sends a to-fault notification with the new reason. Before, the change raised an error in the device's log, and no notification went out. Editing an object while it's in FAULT no longer logs that error either.
- Binary and Multi-state Inputs: a BACnet write of an out-of-range Present_Value while the input is in service is refused with write-access-denied, as any Present_Value write to an in-service input is. Before, it was refused with value-out-of-range.
- EDE import: a description or state text holding a form feed, a vertical tab or a Unicode line or paragraph separator (text pasted from a document) stays whole. Before, it was cut there, and the rest was read as a row of its own and skipped with a note.
- Simulators: a Follow simulator whose source holds NaN (a BACnet client can write one) writes nothing until the source is a number again, and its target keeps its last value. Before, it copied NaN to its target and rewrote it every interval.
- Devices: stopping the service while a device was still starting stops that device cleanly, releasing its connectors' remote writes. Before, the device marked itself running over the stop and was killed after 10 seconds.
- Devices: a BACnet write's config save interrupted at shutdown no longer lets the next save run beside it.
- Trends API: a download of a whole trend log (`GET .../trend?limit=32767`) no longer pauses every other web request while it's encoded, about 0.3 s on a small machine.
- Multi-state objects: one whose state names are blank or repeated (from a clone, an import, the API or a BACnet write, as real controllers have them) can be saved from its General or Schedule tab, with the problem shown as a warning. Before, every save was refused until the names were changed. Names edited there still have to be filled in and different.
- Logs: when log or traffic rows can't be saved to the database, the report goes to `history-writer-errors.log` in the data folder (about 64 KiB, one older file kept) as well as the console, and the diagnostics download includes it. Before, a device run as a service lost the report.
- Tests: the engine's crash-mark checks wait for the health check's result instead of a fixed 0.1 s, so a slow CI runner no longer fails them.
- DeviceCommunicationControl and ReinitializeDevice: the once-a-minute log line for requests refused while too many wait for the password check names their source address, or how many addresses sent them and the last one.

## 1.0.1

- EDE import: matching the file's Trend Logs to their points no longer walks every point once per log, so a large file with many logs plans (and dry-runs) in a fraction of the time. The matches are the same.
- Proxies: an alarming object proxied from another device goes back to normal (with its to-normal notification) when the remote device answers again. Before, it stayed in FAULT if the first good poll brought a new value, so its alarms could no longer fire.
- Security: a sign-in whose password was checked just before the password was changed (or the login reset) no longer starts a session. Before, it could, after the change had ended every other session.
- Network settings: a bind address, foreign BBMD or BBMD peer with a port outside 1-65535 is refused with a plain message. Before, it was saved; port 0 then bound a random port no client could find, and a port over 65535 failed only when the device started.
- Write API: a feed or manual write with an integer too large for a number answers 400 like other bad values. Before, it answered 500.
- Connectors: an HTTP connector's own Cookie header is kept when the server redirects within the same site (or from http to https on the same host). Before, it was dropped on every redirect, so a server that logs you in by cookie answered the poll with an error. It is still left off after a redirect to another site.
- Connectors: after adding a connector, the add form clears its header rows too. Before, they stayed filled (their values are hidden), so the next connector added was saved with the previous one's header values, even for a URL on another host.
- Alarming tab: clearing a High or Low limit and typing a new one (or typing a negative limit) no longer unticks that side's "limit enabled". Before, the save then turned that side off and its alarm never fired. A side left with no limit is still turned off when you save.
- Alarms: turning event detection off in the Alarming tab or the API while an object is in alarm now resets its acknowledgements and time stamps, as a BACnet write of Event_Detection_Enable already did. Before, the object stayed in every alarm summary (GetEventInformation) with an acknowledgement that couldn't be given, until the device restarted.
- Objects: on the General, Trending and Schedule tabs, a change saved back to its earlier value before the page reloaded the object is now saved. Before, nothing was sent, the tab showed "Saved." and the server kept the other value.
- Startup: restarting the web server while a device keeps the history file busy no longer fails the start (it used to exit and be restarted until the file was free); plain-text connector credentials found then are encrypted on the next start.
- Sample building: after loading, the Devices page says how many devices loaded and started, and names each one that failed to start with its error. Before, the panel just closed.
- DeviceCommunicationControl and ReinitializeDevice: with 10 requests already waiting for the password check, the next is answered at once with an Abort (out of resources) instead of joining a queue without end; refusals are logged once a minute with their count. During a flood of wrong passwords a genuine request may be refused too and should be retried.
- Device settings: after Clear password, a Keep password button goes back to keeping the current BACnet password. Before, only discarding the whole form did.
- COV: a SubscribeCOV with a Lifetime but no Issue Confirmed Notifications is refused (missing required parameter). Before, it was accepted and made an unconfirmed subscription.
- COV: renewing a subscription with the other choice of confirmed or unconfirmed notifications now switches to it. Before, the first choice stayed.
- Docs: a page comparing BACpack with other BACnet device simulators, linked from the README.
- Docs: BACnet/SC added to the roadmap.
- The new-issue page has an "Ask a question" link to Discussions.
- Notification Class: each recipient has a Process ID field. It was always 1, and a front end that expects another process ID refused its alarm notifications.
- About: the PICS link opens a readable page instead of raw Markdown. The text itself is at `/api/pics.md`.
- Alarms: a confirmed event notification that a recipient refuses (Error, Reject or Abort) or never answers is logged as a warning with the reply, at most once a minute per recipient. Before, it looked the same as a delivered one. Each event notification sent is also on the Traffic page.
- Logs: errors that asyncio or bacpypes3 log (an exception in a timer callback or in a background task) are on the Logs page and in the diagnostics file, warnings and up. Before, a device run as a service lost them entirely.
- Web: a request body over 8 MiB is refused with 413 before it's read (uploads still take files up to 64 MiB). Before, there was no limit, and a few large posts to the login page, which needs no login, could use up a small machine's memory.
- Schedule: a BACnet write to Weekly_Schedule or Exception_Schedule with a time finer than a minute is refused with value-out-of-range. Before, it was acknowledged and then saved without its seconds, so a read-back differed from what was written.
- First start no longer fails when the data folder's filesystem refuses hard links (FAT/exFAT, some network shares and container mounts): the encryption key file is created directly there.
- Security: creating an API key asks for the current password when the login is on, so a stolen session or key can't add a key of its own (API: send `current_password` with `POST /api/settings/api-keys`). Changing the password can revoke every API key at the same time (a new box on the form); keys stayed valid after a password change before, and still do unless it's ticked.
- Connectors: changing an HTTP connector's URL to another host, port or scheme clears its saved password, token and header values (unless new ones are entered in the same save), and so does a config import that changes it; before, the next poll sent them to the new host. A move from http to https on the same host and default ports keeps them.
- Security: with the login off, BACpack answers only to its own names (its IP addresses, this computer's name and name.local, localhost and the names on its certificate) and refuses any other with 421, so a web page can't reach it through DNS rebinding. To open it by another name, use a certificate that carries the name or turn the login on.
- Security: a wrong current password (when changing the password, turning the login off or creating an API key) counts toward the same lockout as the login page and is logged; before, it could be guessed without limit.
- Security: turning the login on offers to revoke the API keys made while it was off (ticked by default; API: `revoke_api_keys` on `POST /api/settings/login/enable`); before, they all started working.
- Tests: `pytest -n auto` without `--dist loadgroup` stops the tests that serve BACnet with a message naming the flag, instead of failing them at random with "UDP port already in use".
- Tests: the checks that a save waits on a locked database off the event loop allow a 0.6 s stall instead of 0.3 s, so a slow shared CI runner no longer fails them, and their waits read the database off the loop. A save made on the loop still stalls it for about a second.
- Tests: many tests that could pass on broken code now fail on it (each was checked by breaking the code it covers), several that could fail at random (after midnight, on the first of a month, on a busy machine) no longer do, and the local-time trend checks also run in zones east and west of UTC on Linux.

## 1.0.0

First public release. Simulated BACnet/IP devices, managed from a web UI.

- Devices: several at once, each in its own process with its own IP address and UDP port. Each meets the B-BC profile, and [PICS.md](PICS.md) is the conformance statement.
- Objects: Analog, Binary and Multi-state Input/Output/Value, Schedule, Calendar, Notification Class, Trend Log, Network Port and File. Outputs and Values are commandable.
- Services: Who-Is/I-Am, Who-Has, ReadProperty(Multiple), WriteProperty(Multiple), COV, ReadRange, intrinsic alarming with acknowledgement and GetEventInformation, Add/RemoveListElement, time synchronization, DeviceCommunicationControl, ReinitializeDevice, backup and restore, BBMD and foreign-device registration.
- Values: simulators, schedules that write other objects, and optional connectors for values over HTTP or from other BACnet devices (read, write or proxy).
- Getting points in: a sample building, EDE import, cloning a live controller, a JSON export and import of the whole server, and a CSV point list per device.
- Watching: live values, trend charts, traffic and log views, and a BACnet client tab.
- Install: a systemd service on Linux (`install.sh`) and a Windows service (a setup wizard, or an offline zip). The web UI is HTTPS with a self-signed or your own certificate.
- Upgrades: from 1.0.0 on, every 1.x release opens the databases, exports, backups and CSV point lists an earlier one saved. The write API (`/api/feed`, `/api/manual`, API keys) changes only by adding. See [Upgrading](docs/guide/upgrading.md).
