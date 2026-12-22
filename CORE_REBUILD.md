# Jarvis Agent Core Rebuild (2026-12-22)

## কেন
Prompt দিয়ে "train" করালে Jarvis real-time agent হয় না। ওর চোখ ছিল
screenshot (~0.5 fps), হাত ছিল আন্দাজে click/selector, আর loop ছিল
model-এর মর্জিতে। তাই কখনো পারত, কখনো পারত না — ছোট বাচ্চার মতো।

## এখন যা বদলেছে
- **চোখ (Eyes):** `actions/dom_core.py` — browser-এর DOM structure সরাসরি
  পড়ে: প্রতিটা button/link/input-এর role, label, placeholder, value,
  অবস্থা। Screenshot এখন শুধু fallback।
- **হাত (Hands):** click/type/select element identity দিয়ে, প্রতিটা
  action-এর পর fresh snapshot দিয়ে যাচাই। না মিললে নিজে recovery
  (re-snapshot, focus+Enter, আবার খোঁজা) — false-done নেই।
- **Brain loop:** worker এখন LLM repair-এর আগে code-bound deterministic
  recovery চালায় (guessy click/type ব্যর্থ হলে DOM core দিয়ে আবার)।
- **Autopilot:** DOM-first observation; screenshot শুধু DOM দুর্বল হলে
  বা decision অস্পষ্ট হলে — প্রতি step দ্রুত।
- **Fast plan:** compound কাজের type step এখন `dom_type` (verified)।

## তোমার Mac-এ একবারের setup
কিছুই না। আগের মতোই pull করে চালাও:
```bash
git checkout development
git pull
```
(Chrome-এর "Allow JavaScript from Apple Events" আগেই চালু আছে; না থাকলে
Jarvis নিজে চালু করার চেষ্টা করে।)

## Retest
1. "Incognito khule ChatGPT te hello likhe send koro" — একবারে, repeat ছাড়া
2. "ChatGPT te I'm just exploring your capabilities likhe send koro"
3. "Trial ai profile e YouTube khule MrBeast er latest video chalao"
4. "Facebook kholo tarpor scroll koro"
5. "Nvidia share price koto" / "Dollar rate koto taka"
6. কঠিন: Ads Manager-এ campaign draft (Publish-এর আগে থামবে)

## সীমা (সৎ কথা)
- Mic echo-cancellation নেই — শোনা মাঝে মাঝে গরবড়ে হতে পারে।
- Live model-ই শেষে ঠিক করে কোন tool ডাকবে; prompt এখন সঠিক দিকে
  ঠেলে, guarantee নয়। Compound/fast কাজ deterministic পথে যায়।
- Canvas/video-ভিত্তিক page-এ DOM দুর্বল হলে vision fallback লাগে।
