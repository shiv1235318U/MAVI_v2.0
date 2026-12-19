# -*- coding: utf-8 -*-
"""Known websites and platform capabilities (single source of truth for the router, planner and tools)."""
from __future__ import annotations

KNOWN_SITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com",
    "gmail": "https://mail.google.com", "github": "https://github.com",
    "maps": "https://maps.google.com", "google maps": "https://maps.google.com",
    "wikipedia": "https://www.wikipedia.org", "stack overflow": "https://stackoverflow.com",
    "stackoverflow": "https://stackoverflow.com", "netflix": "https://www.netflix.com",
    "reddit": "https://www.reddit.com", "twitter": "https://twitter.com",
    "whatsapp web": "https://web.whatsapp.com", "whatsapp": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com",
    "linkedin": "https://www.linkedin.com", "amazon": "https://www.amazon.in",
    "telegram": "https://web.telegram.org",
}

# What MAVI can actually do on each platform, and how. Used for honest answers about limitations.
PLATFORMS = {
    "instagram": {
        "label": "Instagram", "home": "https://www.instagram.com/", "profile": "https://www.instagram.com/{u}/",
        "inbox": "https://www.instagram.com/direct/inbox/",
        "actions": ["open", "search", "open_profile", "follow_status", "follow", "unfollow", "open_messages", "message"],
        "login": "Log in once in the MAVI browser window; MAVI never sees or stores your password.",
        "api": "None for personal accounts (the official Instagram API covers business accounts only).",
        "limits": "Browser automation only. Instagram's terms restrict automated actions: MAVI performs single, "
                  "user-requested actions with confirmation and rate limits, never bulk actions.",
    },
    "whatsapp": {
        "label": "WhatsApp Web", "home": "https://web.whatsapp.com/", "profile": "",
        "inbox": "https://web.whatsapp.com/",
        "actions": ["open", "open_messages", "message"],
        "login": "Scan the QR code once in the MAVI browser window.",
        "api": "WhatsApp Business Cloud API exists for businesses; not used here.",
        "limits": "Messages go through WhatsApp Web's click-to-chat link; the recipient needs a phone number.",
    },
}
