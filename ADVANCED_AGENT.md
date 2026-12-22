# Jarvis Advanced Agent — কী বদলালো (22-bag round)

## সমস্যা যেটা ছিল
আগের build-এ deterministic brain (fast plan / planner / worker) শুধু তখনই
চলত যখন Live model নিজে `agent` tool ডাকত। Model একটা একটা tool
improvise করলে context হারাত, কাজ আটকাত, repeat করতে হতো — বাচ্চার মতো
আচরণ। আর business/report/outreach জাতীয় বড় কাজের কোনো কাঠামোই ছিল না।

## এখন যা আছে
1. **Code router** (`core/router.py` + `main.py` intercept): compound বা
   long-horizon goal হলে code নিজে সিদ্ধান্ত নেয় — Live model যেই tool-ই
   বাছুক, কাজটা `agent` worker-এ যাবে user-এর exact goal নিয়ে।
2. **Orchestrator / sub-agents** (`core/orchestrator.py`): বড় goal ভাঙে
   researcher → analyst → writer → outreach → verifier graph-এ।
   Independent research parallel চলে, প্রতিটা subgoal verified, failure-এ
   retry/alternative, dependents কখনো fake-done হয় না।
3. **Work products** (`actions/work_product.py`): report/file সত্যিই তৈরি
   হয় `~/JarvisWork`-এ — md/txt/csv/html/json/docx/pdf, read-back verified,
   পুরনো file overwrite না করে version হয়।
4. **Business ops** (`actions/business_ops.py`): business plan, 30-day
   content calendar, lead list, Bangla+English outreach drafts — সব
   `~/JarvisWork/<topic>/`-এ verified file।
5. **Approval gates**: publish/post, spend/payment, মানুষকে
   email/message পাঠানো, password/OTP, delete — এগুলো কখনো নিজে নিজে
   হবে না। সব প্রস্তুত করে থামবে, explicit approval লাগবে।
6. **Fast path guard**: campaign/business/report goal fast-path অর্ধেক
   খেয়ে ফেলতে পারবে না (আগে "campaign banaw" শুধু page খুলে থামত)।

## প্রমাণ (evidence)
- `TEST_EVIDENCE.md` — massive harness-এর exact count (হাজার হাজার case:
  router phrasing, graph invariant, approval gate, failure injection,
  DOM matching, fuzz)। নিজে চালাতে: `python3 tests/massive_harness.py`
- `tests/test_orchestrator.py`, `tests/headless_chrome_check.py`
  (আসল headless Chrome-এ DOM type+send যাচাই)

## তুমি যা করবে
```bash
git checkout development
git pull
```
Jarvis বন্ধ করে আবার চালাও। তারপর বলো:
1. "Amar ekta agency business dar koraw, client outreach koro"
2. "Bangladesh e-commerce niye ekta report banaw"
3. "Incognito khule ChatGPT te hello likhe send koro"
4. "Trial ai profile e YouTube khule MrBeast er latest video chalao"

File গুলো পাবে `~/JarvisWork` folder-এ।

## সৎ সীমা
Mic echo-cancellation নেই (শোনা গরবড়ে হতে পারে), Live model এখনো
কথা শোনে/বলে (কাজের routing এখন code-এ), canvas-heavy page-এ DOM দুর্বল
হলে vision fallback লাগে। আসল প্রমাণ তোমার Mac retest।
