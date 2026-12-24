# Architecture: core/pc

    actions/pc_info.py      tool, read-only    -> core/pc/inventory.py
    actions/pc_control.py   tool, changes state -> core/pc/{displays,windows,ui,
                                                   audio,devices,system,android}.py
    core/pc/host.py         subprocess helpers (argv only, never raises)
    core/pc/classify.py     pure: is this USB/Bluetooth device a phone?
    core/pc/parsers.py      pure: OS output -> plain dicts (fixture-tested)
    core/pc/intent.py       pure: Banglish/Bengali/English -> tool call
    core/pc/selftest.py     python3 -m core.pc.selftest [--live]

Rules
- Readers return Section(items, error, note). error set => count is unknown.
- Changers return Outcome(ok, verified, message).
- Scripts are constant text. Values travel as osascript argv or as environment
  variables for PowerShell.
- Private macOS APIs that may abort the process (IOBluetooth) run in a child.

| Area | macOS | Windows | Linux |
|---|---|---|---|
| Displays | Quartz | user32 (ctypes) | xrandr, gdctl, kscreen-doctor, wlr-randr |
| Brightness | DisplayServices, DDC, gamma | WMI, dxva2 DDC | brightnessctl, ddcutil, xrandr |
| USB | ioreg plist | Get-PnpDevice | /sys/bus/usb |
| Bluetooth | system_profiler, IOBluetooth | WinRT | bluetoothctl |
| Keyboard, mouse | hidutil | Get-PnpDevice | /proc/bus/input/devices |
| Audio | CoreAudio (ctypes) | pycaw | pactl |
| Any app's UI | AX API | pywinauto UIA | AT-SPI |
| Phones | adb | adb | adb |

## Round 2: daily life
- `core/when.py` words to time (English, Bengali, Banglish); used by reminders, bills,
  promises, routines and the calendar.
- `core/reminders.py` store, repeats, window, stand-in; `core/reminders_job.py` launchd,
  Task Scheduler, systemd or cron; `core/duties.py` bills, promises, birthdays.
- `core/scam.py`, `core/find.py`, `core/backup.py`: no model, no network.
- `core/undo.py` keeps file reversals as data in `~/.jarvis/undo.json` for a week.
- `main.py::_run_reminders` runs for the whole life of the program, session or not.

## Round 3: the browser (`core/web/`)
- `link.py` one connection, one thread with one event loop. Owner's browser (shared by them),
  else Jarvis's own profile in `~/.jarvis_profiles`. `sealed()` keeps tests out of the first.
- `page.py` snapshot tree to nodes and text, secrets masked, difference, proof.
- `guard.py` pure rules: what is refused, what is asked. `Trust` holds the owner's words only.
- `brake.py` pure rules: what may leave the browser after a press nobody approved.
- `hands.py` `Surface` interface and `Tabs` (Playwright). `mactab.py` the same by AppleScript.
- `agent.py` plan, loop, owner's yes, hand-over, judge. Tool: `actions/browser_autopilot.py`.
- `core/pending.py` waits for it, so planned steps end when the job ends.
