# Browser control: what makes agents fail, and what was built for it (2026-12-24)

## What the research says
| Finding | Source | Answer in the code |
|---|---|---|
| 542 failed runs: 26% stopped unfinished, 21.6% ran out of time, 17.2% CAPTCHA or bot wall, 6.5% sign-in, 6.3% false success; culprits: date pickers, suggestions, frames, drag and drop, rich text. One run loaded 696 pages in a loop | https://huggingface.co/datasets/ubowang/claw-analysis-data/blob/main/analysis_report.md | checklist, same-place counter, hand-over, `hands.py` |
| About 27% of failures are reasoning: one condition forgotten, the neighbour clicked, a filter that did not apply | https://arxiv.org/pdf/2606.02031 | checklist from the command, number and name must agree, feedback after each step |
| Loops come from missing feedback | https://arxiv.org/pdf/2608.24848 | `page.difference` after every action |
| Checking one's own result helps: 49.7 to 61.0 | https://arxiv.org/pdf/2610.06829 | judge at the end |
| A checker that vetoes actions beforehand hurts: 34.8 to 23.7 | https://scholarbro.com/p/5083-when-verification-hurts-the-cost-of-overriding-abstention-in-two-stag | the judge sees results only |
| Cookie banners missed in half of the sites | https://dev.to/osaka2077/we-tested-browser-agents-on-20-real-websites-heres-where-they-break-4pen | refused in code before the model looks |
| Accessibility snapshot with references: act, then look again | https://playwright.dev/mcp/snapshots | `page.flatten` |
| Chrome 136 ignores the debugging port on the normal profile | https://developer.chrome.com/blog/remote-debugging-port | own profile; the old restart is gone |
| Chrome 144 lets its user share the running browser, and asks on each connection | https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session | `link.py`: one lasting connection, no automatic retry |
| Page text is untrusted; confirm purchases and messages; the model never sees passwords | https://blog.google/security/architecting-security-for-agentic/ | `guard.py` |

## Left out on purpose
- Script written by the model and run in the owner's signed-in pages. It gives the biggest gain in
  one benchmark (https://browser-use.com/posts/online-mind2web-benchmark) but goes around every
  gate. Reading and tables are done by fixed code instead.
- Getting past CAPTCHAs or bot walls.

## Measured here
- Playwright 1.66.1 with Chrome 159: a full look at a page takes about 0.1 s, waiting for it to
  settle about 0.3 s. One model step: `gemini-3.1-flash-lite` 1.7 s, `2.5-flash` 4.8 s,
  `3.5-flash` 16 s, so ordinary steps use the quick models and plan and judge the strong one.
- The snapshot contains password values in clear text. They are removed in `page.py`.
