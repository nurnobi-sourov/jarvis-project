# Decisions (ADRs)

## 1. Two tools, not one
Reading is LVL1 (runs at once); changing is not. One tool would blur the gate.

## 2. macOS USB comes from ioreg, not system_profiler
`SPUSBDataType` returns an empty list on this macOS (27.2). ioreg also gives the
interface class, so MTP/ADB is proof of a phone rather than a guess by brand.

## 3. Windows Bluetooth uses WinRT connection status
Get-PnpDevice Status means "driver OK", not "connected". WinRT documents
connected/paired and gives the class of device (phone, keyboard...).

## 4. DDC first, software dimming second
Both BenQ monitors here answer DDC with a null message. Dimming then falls back
to the gamma table, and the result says so, since it lasts only while Jarvis runs.

## 5. A wireless receiver is reported as a receiver
It always exposes a keyboard and a mouse interface, even if one is not paired.

## 6. Phones are driven through named controls, on a hidden display
uiautomator2 runs from the phone's temp folder (nothing installed), reads the screen in
0.1-0.3 s against 3-5 s for `uiautomator dump`, types any language, and can create a
virtual display (Android 14+). The owner's screen stays theirs. Plain adb is the fallback.

## 7. The solver's code never has files and internet together
A web page can steer the model, so the operating system enforces the split: offline code
reads documents, online code sees only the work folder. Everything else needs the
on-screen yes.

## 8. Every conversation turn is archived, encrypted, searched locally
Facts alone lose what nobody thought to file. Search indexes words and their consonants,
so Bengali and Latin spellings of a name meet.

## 9. Tools that act are closed until known, not open until known
The solver runs without asking only what is on a short list of tools that look. A new tool,
plugin or MCP server asks. After private data was read, new outgoing addresses ask as well.

## 10. A yes belongs to one step on one screen
Approval by label let a second, different "Send" pass. Now app, control and written text are
compared again after the yes; any difference voids it.

## 11. Two independent reviews (same model family)
Security and correctness reviewers worked without seeing each other. All 12 and all 15
findings were fixed with regression tests. Same-model review is weaker than cross-provider.

## 12. Reminders live in one file that also runs alone
`core/reminders.py` uses the standard library only. The system starts a copy of it from
`~/.jarvis/reminders` every minute when Jarvis is closed (macOS keeps background jobs out of
the Desktop, where the project is). Both claim a reminder in the database, so it shows once.

## 13. Enter means Later
The window can appear while the owner is typing. A stray key may postpone, never confirm.

## 14. The background job is the owner's choice
It is added only when the owner sets a reminder, Jarvis says so, and `background_off` lasts.

## 15. Stores do not announce, `core/duties.py` does
Bills, promises and birthdays stay where they are and are mirrored as reminders by key.

## 16. Never "safe", never "not there", never "free" without having looked
Scam check, file search and calendar each name what they could not see.

## 17. What was not understood is said, not dropped
`when.parse` returns the time words it could not use (`left`) and every further clock time
(`more`). The reminder tool refuses such a request: one lost dose is worse than one question.

## 18. Done belongs to one occurrence
It moves the reminder to the time after the one answered, not to the next one after now. If an
earlier time was never answered, Jarvis asks which of the two is meant.

## 19. Round 2 had one independent reviewer (same model family)
20 findings, all fixed with regression tests. One stated cause was wrong ("at" is also Banglish
for eight); the finding was right. Weaker than a review by another provider.

## 20. The browser is never restarted to get in
Chrome ignores the switch since version 136. The owner shares it, or Jarvis uses its own window.

## 21. The model gets no script tool
Fixed code reads pages and tables. A model's script in a signed-in page would pass every gate.

## 22. The judge sees results, not plans
A veto before each action made agents worse in the research; a check of the result helps.

## 23. Tests cannot reach the owner's browser
A live test on 2026-12-24 went into the owner's Chrome by the Mac way in: it switched on "Allow
JavaScript from Apple Events" and led their front tab to a test page. Since then `link.sealed()`
closes every way in when a test profile is set, an open tab is never navigated, and that setting
is explained instead of switched on. The owner was told at once.

## 24. Labels decide when to ask, the network decides what leaves
The review showed that a page can hang anything on any control. Every action now goes through one
rule on the control's fresh state, and `core/web/brake.py` holds back what is unfamiliar after a press
nobody approved. A list of what looks bad was tried first and had holes; now only known kinds of
requests pass. What was held stays held for the life of the page: pages try again by themselves, also
after a no. Then Jarvis leaves its tab with a second layer that refuses everything, because Chrome
keeps requests made while leaving, unreported, and sends them once nobody intercepts.
Limits: the Mac script way has no brake, so there it asks beforehand. In the owner's own tab nothing
is navigated away; the brake stays on and the report says to reload. Fetches with GET to the same site
pass unless the address or its names look like sending. A killed Jarvis can no longer hold anything.

## 25. After a wrong result nothing is sent again
In a live run the agent "corrected" a wrong order by ordering twice more. What is out is out: the
owner decides. Before sending, a second model compares the contents with the command.

## 26. Search engines' robot checks are not worked around
A search counts only when results are there. Otherwise the next engine, then `web_search`.

## 27. Proof is compared without spaces
A page is read in pieces, joined with spaces the sentence does not have. A true quote about 1913 was
refused in a live run. Long quotes are now compared without spaces, quote marks and footnotes.

## 28. Round 3 had one independent reviewer, three passes (same model family)
20, then 9, then 6 new findings, each reproduced by the reviewer on local pages; all fixed with tests.
The fixes of the last six were checked with the reviewer's own scripts, not by a fourth pass. Weaker
than a review by another provider. The price of asking about everything unfamiliar is a question now
and then that a person would not have needed.
