Here is the full, clean `README.md` content so you can copy it directly or save it to `~/portfolio_offline_ai_agent/README.md`.

```markdown
# Local Offline AI Agent (Documents, Reports & Writing Assistant)

A private, local AI workflow that runs directly on your computer using **Ollama** (`llama3.1:8b`), **Tesseract OCR**, and a lightweight **Python** web interface (`http://127.0.0.1:8080`).

## What This Agent Does
- **Grammar Check:** Cleans up rough paragraphs for grammar and clarity.
- **Email Draft:** Turns rough bullet points into polished emails with your chosen recipient context, goal, tone, and sign-off.
- **SOP / Status Writeup:** Formats rough notes into structured Standard Operating Procedures (SOPs) or status updates.
- **Inbox Sort & Report:** Reads PDFs, Word files (`.docx`), text/CSV files, and scanned images/receipts (via OCR), classifies them, generates a Markdown summary report, and logs actions safely before moving files.

## Why the 4.9 GB Model File Is Not Included Here
The `llama3.1:8b` AI model is approximately **4.9 GB**, which is too large for a code repository. Instead of uploading the model file, this repository contains the lightweight Python scripts (`local_doc_agent.py` and `local_web_ui.py`), `requirements.txt`, and step-by-step instructions so your computer downloads the model locally once via Ollama.

---

## Step 1: Download & Install the Required Tools

Install these tools first on your computer:

1. **Python 3** (runs the agent scripts and local web interface)
   - Download page: https://www.python.org/downloads/
   - During installation on Windows, check **Add Python to PATH**.
2. **Ollama** (runs the `llama3.1:8b` AI model locally on your machine)
   - Download page: https://ollama.com/download
   - Documentation & quickstart: https://docs.ollama.com/quickstart
3. **Tesseract OCR** (reads text from scanned receipts, screenshots, and image-based PDFs)
   - Official documentation & installation guide: https://tesseract-ocr.github.io/tessdoc/Installation.html
   - Source & releases: https://github.com/tesseract-ocr/tesseract
   - **macOS (via Homebrew in Terminal):** `brew install tesseract`
   - **Windows installer (UB Mannheim builds):** https://github.com/UB-Mannheim/tesseract/wiki
4. **Homebrew (Optional for macOS users to install Tesseract easily)**
   - Official site: https://brew.sh/

---

## Step 2: How to Open Terminal and Background Apps

- **Open Terminal (macOS):** Press `Command + Space`, type `Terminal`, and press `Return` (or go to `Finder` > `Applications` > `Utilities` > `Terminal`).
- **Open Command Prompt (Windows):** Press the `Windows` key, type `Command Prompt`, and press `Return`.
- **Open Ollama (macOS):** Press `Command + Space`, type `Ollama`, and press `Return`. Look for the Ollama icon in your top menu bar.
- **Open Your Browser:** Press `Command + Space` (or `Windows` key), type `Safari`, `Chrome`, or `Edge`, and press `Return`.

---

## Step 3: One-Time Project Setup in Terminal

### 1. Download or Clone This Repository
- Click the green **Code** button on this GitHub page and choose **Download ZIP**
- Then, unzip it.
- Alternative: Run `git clone <repository-url>` in Terminal.

### 2. Create the local-offline-ai-agent Folder
- Run this command in Terminal to create the folder inside your home directory (~): mkdir -p ~/local-offline-ai-agent
- Terminal returns to your normal prompt with no error message.

### 3. Move Unzipped GitHub Files From Downloads Into local-offline-ai-agent Folder
- Run this command in Terminal to move everything from inside that unzipped folder into ~/local-offline-ai-agent: mv ~/Downloads/local-offline-ai-agent-*/* ~/local-offline-ai-agent/
- All files from the unzipped GitHub folder move into ~/local-offline-ai-agent/. You can check them with ls -la ~/local-offline-ai-agent.

### 4. 3. Create a Python Virtual Environment (.venv) and Install Packages
- Run these commands in Terminal:
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
 - Windows Command Prompt users: replace source .venv/bin/activate with .venv\Scripts\activate.)

### 5. Download the Local AI Model (llama3.1:8b)
- Make sure Ollama is open and running, then run in Terminal: ollama pull llama3.1:8b
- This downloads the ~4.9 GB model once to your computer. Verify it is ready by running: ollama list

### 6. Run a Quick Verification Check (Optional)
- Confirm that the scripts load properly before starting the web server:
python -m py_compile local_doc_agent.py local_web_ui.py
python -c "import local_doc_agent, local_web_ui; print('Imports OK! Model:', local_doc_agent.MODEL_NAME, 'DRY_RUN:', local_doc_agent.DRY_RUN)"


## Step 4: How to Run the AI Agent Every Time

Follow this checklist whenever you want to use the agent offline:

### 1. Start Ollama:
- Open Ollama (Command + Space, type Ollama, press Return) so the background model engine is active.

### 2. Open Terminal & Activate .venv:
cd /path/to/local-offline-ai-agent
source .venv/bin/activate

### 3: Start the Local Web UI:
python local_web_ui.py

- Terminal will display:
`Local AI Agent UI running at http://127.0.0.1:8080 (Ctrl+C to stop)`
- Leave this Terminal window open while you use the agent.

### 4. **Open the App in Your Browser:**
* Go to: `http://127.0.0.1:8080`
* Pick any tab (**Grammar Check**, **Email Draft**, **SOP / Status Writeup**, or **Inbox Sort & Report**).


### 5. **Stop the Server When Finished:**
* Click back into the Terminal window running `local_web_ui.py` and press `Control + C`.


---

## Safe Testing & Workspace Folders (`DRY_RUN = True`)

* **Safe Preview Mode:** `DRY_RUN = True` is enabled by default in `local_doc_agent.py`. While `DRY_RUN = True`, running **Inbox Sort & Report** analyzes your files, creates a Markdown summary report, and logs planned actions to `workspace_agent/Logs/file_actions.csv` without moving your files out of `Inbox`.

* **Workspace Subfolders:** The agent automatically creates and manages `workspace_agent/Inbox`, `workspace_agent/Sorted`, `workspace_agent/Staging_Review`, `workspace_agent/Reports`, and `workspace_agent/Logs`. Clearing old test files inside `Inbox` or `Reports` will not break the scripts—missing folders are recreated automatically on the next run.

---

## Quick Troubleshooting

* **Terminal shows `>`, `dquote>`, or `heredoc>` and looks stuck:** Press `Control + C` to cancel the incomplete command and get your normal prompt back.
* **Browser says "This site can't be reached":** Make sure `python local_web_ui.py` is still running in Terminal and was not closed.
* **Browser shows a model/connection error:** Open the **Ollama** app and run `ollama list` in Terminal to verify `llama3.1:8b` is available.
* **Port 8080 already in use:** Another copy of `local_web_ui.py` is already running—open `http://127.0.0.1:8080` directly or close the previous Terminal window.

- Marialie Enecio