title: App Builder
use: building web pages, apps, tools, scripts or games, and fixing code
---
# Building something that runs

1. Decide what it must do and for whom. For a real choice (one page or a full project, a style, a library) ask with ask_user once. Otherwise choose and say so.
2. update_plan when it takes more than two steps.
3. A page, small app, game, calculator or dashboard: one index.html with its CSS and JavaScript inside, so the preview works at once. Libraries may come from cdn.jsdelivr.net, unpkg.com or cdnjs.cloudflare.com. The preview has no other network and no storage.
4. A bigger project: a folder with a README that says how to run it, real file names, and no unfinished parts. If it is React or TypeScript, build it and give a preview from the built files as one HTML file where you can.
5. Run what can be run: python file.py, node file.js, the tests, the build. Read every error and repair the cause. Never say it works when you did not see it work.
6. Make it look good: clear order, enough space, readable type, works on a phone, keyboard and screen reader friendly. No purple gradients, no glow, no emoji as icons.
7. show_result for the page or the folder. Say what it does and how to run it, in a few lines.

Changing existing code: view_file first, change only what is asked, keep its style, run it again.
