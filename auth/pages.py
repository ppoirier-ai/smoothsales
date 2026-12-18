"""Sign-in pages. Inline CSS so the auth service does not depend on the dashboard files."""

_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <meta name="color-scheme" content="light">
  <title>{{TITLE}}</title>
  <style>
    :root {
      --primary: #2563EB; --ink: #111827; --paper: #fff; --bg: #F5F5F4;
      --muted: #6B7280; --line: #E7E5E4;
      --font: Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 24px;
      background: var(--bg); color: var(--ink); font-family: var(--font);
      -webkit-font-smoothing: antialiased;
    }
    .card {
      width: min(420px, 100%); background: var(--paper); border-radius: 18px;
      border: 1px solid var(--line); box-shadow: 0 1px 2px rgba(0,0,0,.05), 0 8px 24px rgba(0,0,0,.06);
      padding: 28px 28px 24px; position: relative; overflow: hidden;
    }
    .card::before { content: ""; position: absolute; left: 0; right: 0; top: 0; height: 3px; background: var(--primary); }
    h1 { margin: 8px 0 6px; font-size: 22px; letter-spacing: -.02em; }
    p { margin: 0; color: var(--muted); font-size: 14px; line-height: 1.45; }
    form { display: flex; flex-direction: column; gap: 12px; margin-top: 18px; }
    label { display: flex; flex-direction: column; gap: 6px; font-size: 13px; font-weight: 600; color: var(--ink); }
    input {
      height: 42px; border: 1px solid var(--line); border-radius: 10px; padding: 0 12px;
      font: inherit; font-weight: 450; color: var(--ink); background: var(--paper);
    }
    input:focus { outline: 2px solid color-mix(in srgb, var(--primary) 55%, transparent); border-color: var(--primary); }
    button {
      height: 42px; border: 0; border-radius: 10px; background: var(--primary); color: #fff;
      font: inherit; font-weight: 650; cursor: pointer;
    }
    button:hover { filter: brightness(1.05); }
    button:focus-visible { outline: 2px solid var(--ink); outline-offset: 2px; }
    .banner { margin-top: 16px; padding: 10px 12px; border-radius: 10px; font-size: 14px; line-height: 1.4; }
    .banner.ok { background: #ECFDF5; color: #065F46; }
    .banner.err { background: #FEF2F2; color: #991B1B; }
    .hint { margin-top: 14px; }
  </style>
</head>
<body>
  <main class="card">
    <h1>{{TITLE}}</h1>
    {{BODY}}
  </main>
</body>
</html>
"""


def _esc(value):
    return ("" if value is None else str(value)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _render(title, body):
    return _PAGE.replace("{{TITLE}}", _esc(title)).replace("{{BODY}}", body)


def login_page(*, title, next_path, banner, banner_kind, minutes):
    banner_html = ""
    if banner:
        banner_html = '<p class="banner %s" role="status">%s</p>' % (
            "ok" if banner_kind == "ok" else "err", _esc(banner))
    body = (
        "<p>We'll email you a one-time link. It expires in %s minutes.</p>"
        "%s"
        '<form method="post" action="/auth/login">'
        '<input type="hidden" name="next" value="%s">'
        "<label>Email"
        '<input name="email" type="email" autocomplete="email" inputmode="email" maxlength="254" required autofocus>'
        "</label>"
        "<button type=\"submit\">Email me a sign-in link</button>"
        "</form>"
        '<p class="hint">Anyone on this dashboard can be invited later. The address does not have to be on a particular domain.</p>'
    ) % (int(minutes), banner_html, _esc(next_path))
    return _render(title, body)


def message_page(*, title, message, kind):
    body = '<p class="banner %s" role="status">%s</p>' % (
        "ok" if kind == "ok" else "err", _esc(message))
    return _render(title, body)
