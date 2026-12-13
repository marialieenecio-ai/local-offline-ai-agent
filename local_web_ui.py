from __future__ import annotations

from datetime import datetime
from email.parser import BytesParser
from email.policy import default as email_policy
import html
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import time
from urllib.parse import parse_qs

import local_doc_agent as agent

HOST = "127.0.0.1"
PORT = 8080
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB per request
ALLOWED_UPLOAD_EXTS = {
    ".pdf",
    ".docx",
    ".txt",
    ".md",
    ".csv",
    ".log",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".tif",
    ".tiff",
    ".bmp",
}


def esc(value: str) -> str:
    return html.escape(value or "", quote=True)


def format_elapsed(seconds: float | None) -> str:
    if seconds is None:
        return ""
    return f"{seconds:.1f}s"


def parse_multipart_files(
    content_type: str, body: bytes
) -> tuple[dict[str, str], list[tuple[str, bytes]]]:
    """
    Parses multipart/form-data using Python's stdlib email parser.
    Returns (form_fields, [(filename, file_bytes), ...]).
    """
    header_block = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode(
        "utf-8", errors="replace"
    )
    msg = BytesParser(policy=email_policy).parsebytes(header_block + body)

    fields: dict[str, str] = {}
    files: list[tuple[str, bytes]] = []

    if not msg.is_multipart():
        return fields, files

    for part in msg.iter_parts():
        disposition = part.get("Content-Disposition", "")
        if "form-data" not in disposition:
            continue
        field_name = part.get_param("name", header="content-disposition") or ""
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""

        if filename is not None:
            if filename.strip() and payload:
                files.append((filename, payload))
        elif field_name:
            fields[field_name] = payload.decode("utf-8", errors="replace")

    return fields, files


def save_uploaded_files(files: list[tuple[str, bytes]]) -> tuple[list[str], list[str]]:
    """
    Saves valid uploaded files into agent.INBOX_DIR.
    Returns (saved_names, skipped_messages).
    """
    agent.ensure_dirs()
    saved: list[str] = []
    skipped: list[str] = []

    for raw_name, data in files:
        ext = Path(raw_name).suffix.lower()
        if ext not in ALLOWED_UPLOAD_EXTS:
            skipped.append(f"{raw_name} (unsupported type '{ext or 'none'}')")
            continue

        safe_name = agent.sanitize_filename(raw_name, ext)
        dest_path = agent.INBOX_DIR / safe_name
        if dest_path.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            dest_path = agent.INBOX_DIR / f"{dest_path.stem}_{stamp}{dest_path.suffix}"

        dest_path.write_bytes(data)
        saved.append(dest_path.name)

    return saved, skipped


def run_inbox_sort_and_report() -> tuple[str, str, float]:
    """Runs OCR, sorting, and summary report generation; returns (status_msg, report_text, elapsed_s)."""
    start = time.perf_counter()
    agent.ensure_dirs()
    processed = agent.sort_inbox()
    report_path = agent.generate_summary_report(processed)
    elapsed = time.perf_counter() - start
    status_msg = f"Processed {len(processed)} file(s) (DRY_RUN={agent.DRY_RUN})."
    report_text = ""
    if report_path and Path(report_path).exists():
        status_msg += f" Report saved to {report_path}."
        report_text = Path(report_path).read_text(encoding="utf-8")
    return status_msg, report_text, elapsed


def render_page(
    *,
    active_tab: str = "grammar",
    grammar_input: str = "",
    grammar_output: str = "",
    grammar_changes: list[str] | None = None,
    grammar_elapsed: float | None = None,
    email_notes: str = "",
    email_recipient: str = "",
    email_goal: str = "",
    email_tone: str = "clear",
    email_sender: str = "",
    email_subject: str = "",
    email_body: str = "",
    email_elapsed: float | None = None,
    writeup_notes: str = "",
    writeup_format: str = "sop",
    writeup_context: str = "",
    writeup_output: str = "",
    writeup_elapsed: float | None = None,
    inbox_status: str = "",
    inbox_report_text: str = "",
    inbox_elapsed: float | None = None,
    error_message: str = "",
) -> str:
    agent.ensure_dirs()
    inbox_files = sorted(
        p.name
        for p in agent.INBOX_DIR.iterdir()
        if p.is_file() and not agent.is_ignored_inbox_file(p)
    )

    tabs = [
        ("grammar", "Grammar Check"),
        ("email", "Email Draft"),
        ("writeup", "SOP / Status Writeup"),
        ("inbox", f"Inbox Sort & Report ({len(inbox_files)})"),
    ]
    nav_html = "".join(
        f'<button type="button" class="tab-btn {"active" if active_tab == key else ""}" '
        f'onclick="showTab(\'{key}\', this)">{esc(label)}</button>'
        for key, label in tabs
    )

    error_html = (
        f'<div class="alert error">{esc(error_message)}</div>' if error_message else ""
    )

    changes_html = ""
    if grammar_changes:
        items = "".join(f"<li>{esc(c)}</li>" for c in grammar_changes)
        changes_html = f"<h4>Key Changes</h4><ul>{items}</ul>"

    grammar_result_html = ""
    if grammar_output:
        g_time = (
            f'<span class="timing-pill">Took {esc(format_elapsed(grammar_elapsed))}</span>'
            if grammar_elapsed is not None
            else ""
        )
        grammar_result_html = f"""
        <div class="result-box">
          <div class="result-header">
            <div class="result-title-group">
              <strong>Polished Text</strong>
              {g_time}
            </div>
            <button type="button" class="copy-btn" onclick="copyText('grammar-out')">Copy</button>
          </div>
          <textarea id="grammar-out" rows="7" readonly>{esc(grammar_output)}</textarea>
          {changes_html}
        </div>
        """

    email_result_html = ""
    if email_subject or email_body:
        e_time = (
            f'<span class="timing-pill">Took {esc(format_elapsed(email_elapsed))}</span>'
            if email_elapsed is not None
            else ""
        )
        email_result_html = f"""
        <div class="result-box">
          <div class="result-header">
            <div class="result-title-group">
              <strong>Drafted Email</strong>
              {e_time}
            </div>
            <button type="button" class="copy-btn" onclick="copyText('email-body-out')">Copy Body</button>
          </div>
          <label>Subject</label>
          <input type="text" value="{esc(email_subject)}" readonly />
          <label>Body</label>
          <textarea id="email-body-out" rows="10" readonly>{esc(email_body)}</textarea>
        </div>
        """

    writeup_result_html = ""
    if writeup_output:
        w_time = (
            f'<span class="timing-pill">Took {esc(format_elapsed(writeup_elapsed))}</span>'
            if writeup_elapsed is not None
            else ""
        )
        writeup_result_html = f"""
        <div class="result-box">
          <div class="result-header">
            <div class="result-title-group">
              <strong>Generated Markdown</strong>
              {w_time}
            </div>
            <button type="button" class="copy-btn" onclick="copyText('writeup-out')">Copy Markdown</button>
          </div>
          <textarea id="writeup-out" rows="12" readonly>{esc(writeup_output)}</textarea>
        </div>
        """

    inbox_list_html = (
        "".join(f"<li><code>{esc(name)}</code></li>" for name in inbox_files)
        if inbox_files
        else "<li><em>No files currently in Inbox.</em></li>"
    )
    inbox_result_html = ""
    if inbox_status or inbox_report_text or inbox_elapsed is not None:
        i_time = (
            f'<span class="timing-pill">Took {esc(format_elapsed(inbox_elapsed))}</span>'
            if inbox_elapsed is not None
            else ""
        )
        report_block = (
            f'<textarea rows="12" readonly>{esc(inbox_report_text)}</textarea>'
            if inbox_report_text
            else ""
        )
        inbox_result_html = f"""
        <div class="result-box">
          <div class="result-header">
            <div class="result-title-group">
              <strong>Run Output</strong>
              {i_time}
            </div>
          </div>
          <p><strong>Status:</strong> {esc(inbox_status)}</p>
          {report_block}
        </div>
        """

    accept_attr = ",".join(sorted(ALLOWED_UPLOAD_EXTS))

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Local Offline AI Agent</title>
  <style>
    :root {{
      --bg: #f6f7f9;
      --card: #ffffff;
      --text: #1f242d;
      --muted: #5a6475;
      --border: #d8dee8;
      --accent: #2563eb;
      --accent-hover: #1d4ed8;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    .container {{
      max-width: 880px;
      margin: 28px auto;
      padding: 0 16px;
    }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 16px;
    }}
    header h1 {{
      margin: 0;
      font-size: 1.45rem;
    }}
    .badge {{
      font-size: 0.82rem;
      color: var(--muted);
      background: #e9eef7;
      padding: 4px 10px;
      border-radius: 999px;
    }}
    .tabs {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-bottom: 16px;
    }}
    .tab-btn {{
      border: 1px solid var(--border);
      background: var(--card);
      color: var(--text);
      padding: 9px 14px;
      border-radius: 8px;
      cursor: pointer;
      font-weight: 600;
      font-size: 0.92rem;
    }}
    .tab-btn.active {{
      background: var(--accent);
      color: #fff;
      border-color: var(--accent);
    }}
    .panel {{
      display: none;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 20px;
    }}
    .panel.active {{ display: block; }}
    label {{
      display: block;
      font-weight: 600;
      margin: 12px 0 6px;
      font-size: 0.92rem;
    }}
    textarea, input[type="text"], select {{
      width: 100%;
      padding: 10px 12px;
      border: 1px solid var(--border);
      border-radius: 8px;
      font: inherit;
      font-size: 0.95rem;
      background: #fff;
    }}
    textarea {{ resize: vertical; }}
    .grid-2 {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 12px;
    }}
    .btn-row {{
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
      align-items: center;
      margin-top: 12px;
    }}
    .primary-btn {{
      margin-top: 14px;
      background: var(--accent);
      color: #fff;
      border: none;
      padding: 10px 18px;
      border-radius: 8px;
      font-weight: 600;
      font-size: 0.95rem;
      cursor: pointer;
    }}
    .primary-btn:hover:not(:disabled) {{ background: var(--accent-hover); }}
    .btn-row .primary-btn,
    .btn-row .secondary-btn {{
      margin-top: 0;
    }}
    .secondary-btn {{
      background: #eef2f8;
      color: var(--text);
      border: 1px solid var(--border);
      padding: 10px 14px;
      border-radius: 8px;
      font-weight: 600;
      font-size: 0.92rem;
      cursor: pointer;
    }}
    .secondary-btn:hover:not(:disabled) {{ background: #e2e8f2; }}
    button:disabled {{
      opacity: 0.65;
      cursor: not-allowed;
    }}
    .copy-btn {{
      background: #eef2f8;
      border: 1px solid var(--border);
      color: var(--text);
      padding: 4px 10px;
      border-radius: 6px;
      font-size: 0.84rem;
      cursor: pointer;
    }}
    .drop-zone {{
      border: 2px dashed var(--border);
      border-radius: 10px;
      padding: 16px;
      background: #fafbfd;
      margin-bottom: 14px;
    }}
    .drop-zone.dragover {{
      border-color: var(--accent);
      background: #eff6ff;
    }}
    .loading-banner {{
      display: none;
      align-items: center;
      gap: 12px;
      background: #eff6ff;
      border: 1px solid #bfdbfe;
      color: #1e3a8a;
      padding: 12px 16px;
      border-radius: 10px;
      margin-bottom: 14px;
      font-weight: 600;
      font-size: 0.92rem;
    }}
    .loading-banner.active {{
      display: flex;
    }}
    .spinner {{
      width: 18px;
      height: 18px;
      border: 3px solid #bfdbfe;
      border-top-color: var(--accent);
      border-radius: 50%;
      animation: spin 0.85s linear infinite;
      flex-shrink: 0;
    }}
    @keyframes spin {{
      to {{ transform: rotate(360deg); }}
    }}
    .result-box {{
      margin-top: 18px;
      padding-top: 16px;
      border-top: 1px solid var(--border);
    }}
    .result-header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      margin-bottom: 8px;
    }}
    .result-title-group {{
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }}
    .timing-pill {{
      font-size: 0.8rem;
      font-weight: 600;
      color: #1e3a8a;
      background: #eff6ff;
      border: 1px solid #bfdbfe;
      padding: 2px 8px;
      border-radius: 999px;
    }}
    .alert.error {{
      background: #fef2f2;
      border: 1px solid #fecaca;
      color: #991b1b;
      padding: 10px 14px;
      border-radius: 8px;
      margin-bottom: 14px;
    }}
    .meta {{
      font-size: 0.88rem;
      color: var(--muted);
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>Local Offline AI Agent</h1>
      <span class="badge">Model: {esc(agent.MODEL_NAME)} &bull; DRY_RUN={agent.DRY_RUN}</span>
    </header>

    <div id="loading-banner" class="loading-banner" role="status" aria-live="polite">
      <div class="spinner" aria-hidden="true"></div>
      <span id="loading-text">Working locally...</span>
    </div>

    {error_html}
    <nav class="tabs">{nav_html}</nav>

    <section id="tab-grammar" class="panel {'active' if active_tab == 'grammar' else ''}">
      <form method="post" action="/" data-loading-msg="Polishing text with local model...">
        <input type="hidden" name="action" value="grammar" />
        <label for="grammar-text">Text to Polish</label>
        <textarea id="grammar-text" name="text" rows="7" placeholder="Paste rough text here..." required>{esc(grammar_input)}</textarea>
        <button type="submit" class="primary-btn">Fix Grammar &amp; Clarity</button>
      </form>
      {grammar_result_html}
    </section>

    <section id="tab-email" class="panel {'active' if active_tab == 'email' else ''}">
      <form method="post" action="/" data-loading-msg="Drafting email with local model...">
        <input type="hidden" name="action" value="email" />
        <label for="email-notes">Rough Notes</label>
        <textarea id="email-notes" name="notes" rows="6" placeholder="Key points to cover in the email..." required>{esc(email_notes)}</textarea>
        <div class="grid-2">
          <div>
            <label for="email-recipient">Recipient / Context</label>
            <input id="email-recipient" type="text" name="recipient" value="{esc(email_recipient)}" placeholder="e.g., Client accounting contact" />
          </div>
          <div>
            <label for="email-goal">Primary Goal</label>
            <input id="email-goal" type="text" name="goal" value="{esc(email_goal)}" placeholder="e.g., Follow up on invoice" />
          </div>
          <div>
            <label for="email-tone">Tone</label>
            <select id="email-tone" name="tone">
              <option value="clear" {'selected' if email_tone == 'clear' else ''}>Clear (Direct &amp; Plain)</option>
              <option value="polite" {'selected' if email_tone == 'polite' else ''}>Polite (Courteous &amp; Warm)</option>
              <option value="firm" {'selected' if email_tone == 'firm' else ''}>Firm (Calm &amp; Unambiguous)</option>
            </select>
          </div>
          <div>
            <label for="email-sender">Sign-off Name</label>
            <input id="email-sender" type="text" name="sender" value="{esc(email_sender)}" placeholder="Optional" />
          </div>
        </div>
        <button type="submit" class="primary-btn">Draft Email</button>
      </form>
      {email_result_html}
    </section>

    <section id="tab-writeup" class="panel {'active' if active_tab == 'writeup' else ''}">
      <form method="post" action="/" data-loading-msg="Generating writeup with local model...">
        <input type="hidden" name="action" value="writeup" />
        <div class="grid-2">
          <div>
            <label for="writeup-format">Document Type</label>
            <select id="writeup-format" name="format">
              <option value="sop" {'selected' if writeup_format == 'sop' else ''}>Standard Operating Procedure (SOP)</option>
              <option value="status" {'selected' if writeup_format == 'status' else ''}>Status Update</option>
            </select>
          </div>
          <div>
            <label for="writeup-context">Audience / Context</label>
            <input id="writeup-context" type="text" name="context" value="{esc(writeup_context)}" placeholder="Optional team or workflow context" />
          </div>
        </div>
        <label for="writeup-notes">Rough Notes</label>
        <textarea id="writeup-notes" name="notes" rows="7" placeholder="Paste rough steps, bullets, or progress notes..." required>{esc(writeup_notes)}</textarea>
        <button type="submit" class="primary-btn">Generate Writeup</button>
      </form>
      {writeup_result_html}
    </section>

    <section id="tab-inbox" class="panel {'active' if active_tab == 'inbox' else ''}">
      <div id="drop-zone" class="drop-zone">
        <form method="post" action="/" enctype="multipart/form-data" data-loading-msg="Uploading files to Inbox...">
          <label for="inbox-files" style="margin-top:0;">Upload PDFs, Documents, or Receipt Images to Inbox</label>
          <p class="meta" style="margin:4px 0 10px;">Drag files onto this box or select multiple files (up to 25 MB total per upload).</p>
          <input id="inbox-files" type="file" name="files" accept="{esc(accept_attr)}" multiple required />
          <div class="btn-row">
            <button type="submit" name="action" value="upload_inbox" class="secondary-btn">Upload to Inbox</button>
            <button type="submit" name="action" value="upload_and_process" class="primary-btn" data-loading-msg="Uploading files, running local OCR, sorting, and generating report...">Upload and Process Now</button>
          </div>
        </form>
      </div>

      <p class="meta">Inbox folder: <code>{esc(str(agent.INBOX_DIR.resolve()))}</code></p>
      <ul>{inbox_list_html}</ul>
      <form method="post" action="/" data-loading-msg="Running local OCR, sorting Inbox files, and generating summary report...">
        <input type="hidden" name="action" value="inbox" />
        <button type="submit" class="primary-btn">Run Inbox OCR, Sort &amp; Summary Report</button>
      </form>
      {inbox_result_html}
    </section>
  </div>

  <script>
    const banner = document.getElementById('loading-banner');
    const loadingText = document.getElementById('loading-text');

    function resetLoadingState() {{
      if (banner) banner.classList.remove('active');
      document.querySelectorAll('button[type="submit"]').forEach(btn => {{
        btn.disabled = false;
      }});
    }}

    window.addEventListener('pageshow', resetLoadingState);

    document.querySelectorAll('form').forEach(form => {{
      form.addEventListener('submit', e => {{
        if (!form.checkValidity()) return;
        const submitter = e.submitter;
        const msg =
          (submitter && submitter.dataset.loadingMsg) ||
          form.dataset.loadingMsg ||
          'Working locally...';
        if (loadingText) loadingText.textContent = msg;
        if (banner) banner.classList.add('active');
        setTimeout(() => {{
          document.querySelectorAll('button[type="submit"]').forEach(btn => {{
            btn.disabled = true;
          }});
        }}, 0);
      }});
    }});

    function showTab(key, btn) {{
      document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
      document.getElementById('tab-' + key).classList.add('active');
      if (btn) btn.classList.add('active');
    }}
    function copyText(id) {{
      const el = document.getElementById(id);
      if (!el) return;
      el.select();
      navigator.clipboard.writeText(el.value);
    }}
    const dropZone = document.getElementById('drop-zone');
    const fileInput = document.getElementById('inbox-files');
    if (dropZone && fileInput) {{
      ['dragenter', 'dragover'].forEach(evt => {{
        dropZone.addEventListener(evt, e => {{
          e.preventDefault();
          dropZone.classList.add('dragover');
        }});
      }});
      ['dragleave', 'drop'].forEach(evt => {{
        dropZone.addEventListener(evt, e => {{
          e.preventDefault();
          dropZone.classList.remove('dragover');
        }});
      }});
      dropZone.addEventListener('drop', e => {{
        if (e.dataTransfer && e.dataTransfer.files.length) {{
          fileInput.files = e.dataTransfer.files;
        }}
      }});
    }}
  </script>
</body>
</html>
"""


class LocalAgentHandler(BaseHTTPRequestHandler):
    def send_html(self, body: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        if self.path != "/":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self.send_html(render_page())

    def do_POST(self) -> None:
        if self.path != "/":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        length = int(self.headers.get("Content-Length", "0"))
        if length > MAX_UPLOAD_BYTES:
            self.send_html(
                render_page(
                    active_tab="inbox",
                    error_message="Upload exceeds the 25 MB limit per request.",
                ),
                status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            )
            return

        raw_bytes = self.rfile.read(length)
        content_type = self.headers.get("Content-Type", "")
        uploaded_files: list[tuple[str, bytes]] = []

        if content_type.startswith("multipart/form-data"):
            form, uploaded_files = parse_multipart_files(content_type, raw_bytes)
        else:
            raw_body = raw_bytes.decode("utf-8", errors="replace")
            form = {k: v[0] for k, v in parse_qs(raw_body, keep_blank_values=True).items()}

        action = form.get("action", "grammar")

        try:
            if action == "grammar":
                text = form.get("text", "")
                t0 = time.perf_counter()
                res = agent.fix_grammar(text)
                elapsed = time.perf_counter() - t0
                self.send_html(
                    render_page(
                        active_tab="grammar",
                        grammar_input=text,
                        grammar_output=res.corrected_text,
                        grammar_changes=res.key_changes,
                        grammar_elapsed=elapsed,
                    )
                )
            elif action == "email":
                notes = form.get("notes", "")
                recipient = form.get("recipient", "")
                goal = form.get("goal", "")
                tone = form.get("tone", "clear")
                if tone not in ("clear", "polite", "firm"):
                    tone = "clear"
                sender = form.get("sender", "")
                t0 = time.perf_counter()
                draft = agent.draft_email(
                    notes,
                    recipient_context=recipient,
                    goal=goal,
                    tone=tone,  # type: ignore[arg-type]
                    sender_name=sender,
                )
                elapsed = time.perf_counter() - t0
                self.send_html(
                    render_page(
                        active_tab="email",
                        email_notes=notes,
                        email_recipient=recipient,
                        email_goal=goal,
                        email_tone=tone,
                        email_sender=sender,
                        email_subject=draft.subject,
                        email_body=draft.body,
                        email_elapsed=elapsed,
                    )
                )
            elif action == "writeup":
                notes = form.get("notes", "")
                fmt = form.get("format", "sop")
                if fmt not in ("sop", "status"):
                    fmt = "sop"
                context = form.get("context", "")
                t0 = time.perf_counter()
                writeup = agent.write_from_notes(
                    notes,
                    format_type=fmt,  # type: ignore[arg-type]
                    context=context,
                )
                md = agent.format_writeup_markdown(writeup)
                elapsed = time.perf_counter() - t0
                self.send_html(
                    render_page(
                        active_tab="writeup",
                        writeup_notes=notes,
                        writeup_format=fmt,
                        writeup_context=context,
                        writeup_output=md,
                        writeup_elapsed=elapsed,
                    )
                )
            elif action == "upload_inbox":
                saved, skipped = save_uploaded_files(uploaded_files)
                parts: list[str] = []
                if saved:
                    parts.append(f"Uploaded {len(saved)} file(s): {', '.join(saved)}.")
                if skipped:
                    parts.append(f"Skipped: {', '.join(skipped)}.")
                if not parts:
                    parts.append("No valid files were selected.")
                self.send_html(
                    render_page(
                        active_tab="inbox",
                        inbox_status=" ".join(parts),
                    )
                )
            elif action == "upload_and_process":
                saved, skipped = save_uploaded_files(uploaded_files)
                parts: list[str] = []
                if saved:
                    parts.append(f"Uploaded {len(saved)} file(s): {', '.join(saved)}.")
                if skipped:
                    parts.append(f"Skipped: {', '.join(skipped)}.")
                if not saved:
                    if not parts:
                        parts.append("No valid files were selected to process.")
                    self.send_html(
                        render_page(
                            active_tab="inbox",
                            inbox_status=" ".join(parts),
                        )
                    )
                    return

                run_msg, report_text, elapsed = run_inbox_sort_and_report()
                parts.append(run_msg)
                self.send_html(
                    render_page(
                        active_tab="inbox",
                        inbox_status=" ".join(parts),
                        inbox_report_text=report_text,
                        inbox_elapsed=elapsed,
                    )
                )
            elif action == "inbox":
                status_msg, report_text, elapsed = run_inbox_sort_and_report()
                self.send_html(
                    render_page(
                        active_tab="inbox",
                        inbox_status=status_msg,
                        inbox_report_text=report_text,
                        inbox_elapsed=elapsed,
                    )
                )
            else:
                self.send_html(render_page(error_message="Unknown action."))
        except Exception as exc:
            self.send_html(
                render_page(
                    active_tab=action if action in {"grammar", "email", "writeup", "inbox"} else "grammar",
                    error_message=f"Local agent error: {exc}",
                )
            )


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), LocalAgentHandler)
    print(f"Local AI Agent UI running at http://{HOST}:{PORT} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down local server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()