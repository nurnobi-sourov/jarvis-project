# Rust in Jarvis — কোথায় কাজে লাগবে, কোথায় না

## সত্যি কথা আগে
Jarvis-এর ধীরগতির বড় অংশ Rust দিয়ে ঠিক হবে না, কারণ সেটা কোডের
গতি না — অপেক্ষা:
- Gemini Live / planner মডেলের উত্তর আসতে সময় (network + model)
- Web search, browser পেজ লোড, YouTube/Meta পেজের নিজের সময়
- Tool-এর পর tool sequential চালানো, অপ্রয়োজনীয় retry/wait

এগুলো Python-এও যা, Rust-এও তাই। এজন্য পুরো Jarvis Rust-এ rewrite
করা হয়নি — সেটা মাসের কাজ, চলমান agent ভেঙে যেত, আর speed-এর আসল
সমস্যা থেকেই যেত। তার বদলে architecture ঠিক করা হয়েছে: fast-path
brain (সাধারণ কমান্ডে planner ছাড়াই instant), ছোট timeout, recovery
loop, সরাসরি API fast path (stock/weather/currency)।

## যেখানে Rust সত্যিই জেতে
- বড় folder/project/log scan করে file বা লেখা খোঁজা
- Screen capture-এর image processing (ভবিষ্যতে)
- Audio preprocessing, cursor/UI loop-এর hot path (ভবিষ্যতে)

## এখন যা আছে
`rust/jarvis_fast/` — ছোট std-only Rust binary:
`jarvis_fast scan <dir> <query>` ফাইলের নাম/ভেতরের লেখা খোঁজে।
Python দিক: `core/rust_helper.py` — binary থাকলে Rust, না থাকলে
pure-Python fallback। Jarvis কোনোভাবেই এর ওপর নির্ভরশীল না।

Build (ঐচ্ছিক, একবার):
```bash
bash scripts/build_rust_helper.sh
```
Rust না থাকলে script বলে দেবে কীভাবে install করতে হয়; না করলেও
Jarvis আগের মতোই চলবে।

## পরে যা করা যাবে (ধাপে ধাপে, প্রমাণ সাপেক্ষে)
1. Screenshot annotate/resize Rust-এ (autopilot-এর প্রতি step-এ হয়)
2. Audio level/VAD preprocessing Rust-এ
3. তারপরও যদি profile-এ দেখা যায় Python hot path-ই bottleneck,
   তখনই শুধু সেই অংশ Rust — পুরো rewrite নয়।
