# 🤖 Personal AI Employee - Social Media Automation Suite

An autonomous, multi-platform social media orchestration engine designed to handle posting, monitoring, and content generation across major platforms. Built with a focus on modularity, security, and deterministic execution.

## 🚀 Key Features

- **Multi-Platform Posting**: Automated executors for **LinkedIn**, **Instagram**, **Facebook**, **Twitter/X**, and **WhatsApp**.
- **Autonomous Orchestration**: The `master_orchestrator.py` and `ralph_loop.py` continuously monitor for approved content and handle the publishing lifecycle.
- **Smart Inbox Monitoring**: `gmail_watcher.py` monitors your inbox for new tasks or requests, converting them into actionable markdown files.
- **Human-in-the-Loop**: A built-in approval workflow ensuring no content goes live without being reviewed in the `/Approved` directory.
- **Robust Error Handling**: Automatic retries with exponential backoff and detailed failure logging with screenshots.
- **Dashboard Interface**: A local web dashboard to monitor system status and task progress.

## 📁 Project Structure

- `/app`: Core application logic and web server.
- `/skills`: Specialized AI skills for reasoning, generating posts, and handling workflows.
- `/core`: Universal logging and shared utilities.
- `/templates`: HTML templates for the local dashboard.
- `master_orchestrator.py`: The heart of the system that picks up approved tasks.
- `social_media_executor_v3.py`: Deterministic posting engine for all platforms.

## 🛠️ Setup Instructions

### 1. Prerequisites
- Python 3.10+
- [Playwright](https://playwright.dev/) (for browser-based automation)
```bash
pip install -r requirements.txt
playwright install chromium
```

### 2. Configuration
Copy the `.env` template and fill in your details:
```env
# Social Media Credentials / API Keys
X_API_KEY=your_key
X_API_SECRET=your_secret

# Orchestrator Settings
ORCHESTRATOR_INTERVAL=30
ORCHESTRATOR_HEADLESS=false
```
*Note: Browser-based platforms (LinkedIn/FB/WhatsApp) use persistent sessions. On the first run, you will need to log in manually; the session will then be saved locally.*

### 3. Running the System
Start the main orchestrator to begin monitoring for tasks:
```bash
python master_orchestrator.py
```

To start the local dashboard:
```bash
python dashboard_server.py
```

## 🛡️ Security & Privacy
- **No Credentials in Repo**: All sensitive keys are managed via `.env` (ignored by git).
- **Local Sessions**: Browser cookies and session data are stored locally in your project folder and never pushed to GitHub.
- **Audit Logs**: Every action is logged in `/Logs` for transparency and debugging.

## 📜 License
This project is for educational/development purposes. Ensure compliance with social media platform Terms of Service when using automation.
