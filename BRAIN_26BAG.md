# 26-bag round (v2026.12.23.3)
Video: 2:52, v2026.12.23.2 live confirmed in panel.
Failures: greeting classified unknown_project; relevance drift false
positive on greeting answer; internal "(quiet) STOP..." instruction
visible in panel AND dropped by quiet gate (never reached model);
"notun tab-e YouTube trial ai profile-e" dropped new-tab intent /
stacked extra window; long defensive explanation instead of fixing.
Root causes in code, not model mood: plugin_say quiet gate, fast_plan
new_tab early-return/dropped flag, open_profile relaunch stacking,
intent/relevance greeting handling, flat context assembly.
Fixes: internal instruction channel, new_tab flag through plan ->
browser_control -> open_profile reuse-front-window, greeting domain,
three context layers, model router, API Keys settings.
Honest: simulated tests != live proof. Mac retest decides.
