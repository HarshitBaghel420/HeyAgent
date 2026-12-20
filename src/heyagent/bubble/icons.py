"""The line icons drawn inside the bubble, one per agent type. Original artwork, plain SVG.

`{ink}` is replaced with the icon color before rendering.
"""

from __future__ import annotations

_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'

ICONS = {
    # A rounded spark.
    "claude": '<path d="M12 4v16M4 12h16M6.3 6.3l11.4 11.4M17.7 6.3L6.3 17.7" fill="none" stroke="{ink}" '
              'stroke-width="2.4" stroke-linecap="round"/>',
    # A terminal prompt.
    "codex": '<path d="M5 7l5 5-5 5M12.5 17.5H19" fill="none" stroke="{ink}" stroke-width="2.4" '
             'stroke-linecap="round" stroke-linejoin="round"/>',
    # A four-point sparkle.
    "gemini": '<path d="M12 2.5c.7 5 4.5 8.8 9.5 9.5-5 .7-8.8 4.5-9.5 9.5-.7-5-4.5-8.8-9.5-9.5 5-.7 8.8-4.5 '
              '9.5-9.5z" fill="{ink}"/>',
    # Code brackets.
    "opencode": '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14" fill="none" stroke="{ink}" '
                'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>',
    # A small robot.
    "cline": '<rect x="4.5" y="8" width="15" height="11.5" rx="3.5" fill="none" stroke="{ink}" stroke-width="2.2"/>'
             '<path d="M12 4.5V8M9.5 16.2h5" fill="none" stroke="{ink}" stroke-width="2.2" stroke-linecap="round"/>'
             '<circle cx="9" cy="12.6" r="1.3" fill="{ink}"/><circle cx="15" cy="12.6" r="1.3" fill="{ink}"/>',
}


def svg(name: str, ink: str = "#ffffff") -> bytes:
    body = ICONS.get(name, ICONS["claude"])
    return (_HEAD + body.replace("{ink}", ink) + "</svg>").encode()
