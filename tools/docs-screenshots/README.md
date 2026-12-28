# Documentation screenshots

The screenshots on the documentation site (`site/img/en`, `site/img/nl`) are taken from the real app
running in dev mode with demo data. To refresh them after a UI change:

```bash
python3 -m venv /tmp/venv && /tmp/venv/bin/pip install -r requirements.txt && /tmp/venv/bin/pip install pillow
/tmp/venv/bin/python tools/docs-screenshots/demo.py &      # app with demo data on 127.0.0.1:8099
node tools/docs-screenshots/shots.js en /tmp/shots/en      # needs Playwright + Chromium
/tmp/venv/bin/python -c "import sqlite3;c=sqlite3.connect('/tmp/pxedemo/data/app.db');c.execute(\"UPDATE users SET lang='nl'\");c.commit()"
node tools/docs-screenshots/shots.js nl /tmp/shots/nl
/tmp/venv/bin/python tools/docs-screenshots/to-webp.py /tmp/shots site/img
```

Demo login: `reinder` / `demo-demo-123` (only exists in the throwaway demo database).
