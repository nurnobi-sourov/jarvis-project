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
