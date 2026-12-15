"""Local, scalable icons and shared view components for the investigation workspace."""


class Icons:
    paths = {
        "folder": "M2 5h7l3 3h10v12H2zM2 9h20",
        "flow": "M2 10h5v5H2zM16 3h6v6h-6zM16 15h6v6h-6zM7 12h4V6h5m-5 6v6h5",
        "report": "M5 2h9l6 6v14H5zM14 2v6h6M9 12h7m-7 4h5",
        "scan": "M3 8V3h5m8 0h5v5M3 16v5h5m8 0h5v-5M2 12h20",
        "upstream": "M20 4 4 20M4 7v13h13",
        "downstream": "M4 20 20 4M7 4h13v13",
        "complete": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M7 12l4 4 6-8",
        "partial": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v7m0 4v.1",
        "split": "M2 12h4q4 0 6-5t6-4h3m-3-2 3 2-3 3M6 12q4 0 6 5t6 4h3m-3-3 3 3-3 2",
        "merge": "M2 4h3q4 0 6 4t5 4h6m-4-4 4 4-4 4M2 20h3q4 0 6-4t5-4",
        "bank": "M2 8 12 2l10 6H2Zm4 3v8m6-8v8m6-8v8M2 22h20",
        "wallet": "M19 8V5a1 1 0 0 0-1-1H5a3 3 0 0 0 0 6h15a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H5a3 3 0 0 1-3-3V7M21 13h-4a2 2 0 0 0 0 4h4",
        "slides": "M2 4h20M4 4v12h16V4M12 16v5M8 22l4-3 4 3M8 12l3-3 2 2 3-3",
        "download": "M12 3v12m-5-5 5 5 5-5M3 15v4a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-4",
        "demo": "M9 7V5q0-2 2-2h2q2 0 2 2v2M4 7h16q2 0 2 2v9q0 2-2 2H4q-2 0-2-2V9q0-2 2-2M2 11q10 5 20 0M12 13v2",
        "history": "M3 4v5h5M3 9a9 9 0 1 1 .6 7M12 7v5l3 2",
        "live": "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M2.5 12h19M12 2.5q-8 9.5 0 19 8-9.5 0-19Z",
        "core": "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M8 8h6a2 2 0 1 1 0 4h-4 4a2 2 0 1 1 0 4H8M10 6v12M13 6v2M13 16v2",
        "search": "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5",
        "links": "M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2",
        "box": "M12 2 3 7v10l9 5 9-5V7zM3 7l9 5 9-5M12 12v10",
        "copy": "M11 9h8q2 0 2 2v8q0 2-2 2h-8q-2 0-2-2v-8q0-2 2-2M15 6V5q0-2-2-2H5Q3 3 3 5v8q0 2 2 2h1",
        "expand": "M3 9V3h6m6 0h6v6M3 15v6h6m6 0h6v-6",
        "close": "M5 5l14 14M5 19 19 5",
        "fit": "M3 8V4h4m10 0h4v4M3 16v4h4m10 0h4v-4M8 9h8v6H8z",
        "sun": "M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
        "moon": "M20.8 14A9 9 0 0 1 10 3.2 9 9 0 1 0 20.8 14Z",
        "print": "M6 9V3h12v6M6 17H3V9h18v8h-3M6 14h12v7H6z",
        "check": "M4 12l5 5L20 6",
    }

    @classmethod
    def draw(cls, name):
        return (f'<svg class="icon icon-{name}" aria-hidden="true" viewBox="0 0 24 24" fill="none" '
                f'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
                f'<path d="{cls.paths[name]}"/></svg>')

    logo = """<svg class="logo" aria-hidden="true" viewBox="0 0 36 36" fill="none" stroke="currentColor" stroke-width="4">
      <g transform="rotate(35 18 18)"><rect x="9" y="1.5" width="18" height="22" rx="9"/>
      <rect x="9" y="12.5" width="18" height="22" rx="9"/></g>
    </svg>"""


icon = Icons.draw
