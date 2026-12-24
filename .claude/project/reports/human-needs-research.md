# What people struggle with, and what Jarvis lacked (December 2026)

Method: studies, surveys and official pages first, then every candidate gap reproduced in the
code or on temporary data. Only reproduced gaps were built.

| Finding | Source | Consequence |
|---|---|---|
| Forgetting a planned action is the most frequent everyday memory error; appointments, medicine, errands lead | [PMC7518607](https://pmc.ncbi.nlm.nih.gov/articles/PMC7518607/) | reminders that stay until answered |
| What people set out to remember goes beyond time and place, and includes people | [Microsoft Research, 2017](https://www.microsoft.com/en-us/research/publication/remember-remember-exploring-possibilities-digital-reminder-systems/) | reminders tied to a person |
| 37% paid a late fee in 12 months | [NerdWallet](https://insurancenewsnet.com/?p=8280054) | bills announce themselves |
| 27% of late payers thought they had paid | [Consumer Reports](https://www.consumerreports.org/money/credit-cards/how-to-avoid-credit-card-late-fees-a8219928529) | "did I pay it?" from the record |
| 29% of 609 mobile-money users in Bangladesh got a scam attempt; more than half of those who responded complied | [IPA survey, 2022](https://poverty-action.org/sites/default/files/publications/IPA-Bangladesh-Consumer-Protection-in-Digital-Finance-Survey-Report-June-2022.pdf) | scam check |
| bKash never asks for PIN or codes; prize, blocked-account and "sent by mistake" tricks | [bKash](https://www.bkash.com/en/help/avoid-fraud), [FTC](https://consumer.ftc.gov/articles/how-recognize-and-report-spam-text-messages) | its rules |
| 20-33% never back up; many start only after a loss | [ExpressVPN](https://expressvpn.com/blog/?p=123911), [CHI 2025](https://strathprints.strath.ac.uk/92011/1/Wunder-etal-ACM-CHI-2025-Achieving-resilience-data-loss-and-recovery.pdf) | backup with proof |
| About 65 hours a year lost on file problems | [Smallpdf survey](https://itbrief.com.au/story/ai-has-not-ended-file-chaos-for-workers-survey-finds) | search by content that admits its limits |
| People want undo, limits and to know who answers for mistakes; 36% would hand over nothing | [PYMNTS](https://www.pymnts.com/news/artificial-intelligence/2026/who-really-wants-an-ai-personal-assistant/), [GitLab](https://about.gitlab.com/blog/building-trust-in-agentic-tools-what-we-learned-from-our-users/) | activity record, undo after a restart |
| Trust is given per task, and lost when an agent acts outward without a preview | [2607.18257](https://www.alphaxiv.org/abs/2607.18257), [2510.05307](https://arxiv.org/html/2510.05307v2) | the on-screen yes stays |
| Agents forget how a job was done last time | [HN thread](https://news.ycombinator.com/item?id=47721955) | routines |
| Load shedding in Bangladesh, up to 10-14 h a day in rural areas | [Dhaka Tribune](https://www.dhakatribune.com/bangladesh/power-energy/417411/load-shedding-reaches-dhaka-as-power-crisis) | catch-up after power loss, phone alarm |
| Two minutes on a tiny first step raises next-day action | [UC](https://www.universityofcalifornia.edu/index%2ephp/news/two-minute-fix-procrastination) | guidance in the prompt |

## Defects found on the way
- "Am I free at 3?" was always answered "Free": calendar times came back in the system's own
  wording, which the conflict check could not read.
- On the 31st, a calendar entry for a shorter month landed on the wrong day.
- A monthly bill disappeared after its first payment.
- "I'll call mom tomorrow at 5pm" was stored for 09:00.
- File search stopped after 500 folders and then said the file did not exist.
- Passwords given to the credential tool were written to the journal in plain text.
- The finance, travel and project tools never told the model which actions they have.

## Weak spots of this research
Mostly US and UK surveys, some paid for by companies that sell the remedy (ExpressVPN,
Smallpdf, NerdWallet). The Bangladeshi survey is from 2022 and not representative. The owner
was not interviewed.
