# 🚀 Quick Start Guide - Personal AI Employee

## Step 1: Dependencies Install Karein

```bash
cd C:\Users\pc\Desktop\autoposting\personal_ai_employee_hackthon_0

# Virtual environment banayein
python -m venv venv

# Activate karein
venv\Scripts\activate

# Dependencies install karein
pip install -r requirements.txt
```

---

## Step 2: System Test Karein (Bina Credentials Ke)

```bash
# Test script run karein - yeh bina real email/server ke kaam karega
python test_system.py
```

Yeh test karega:
- ✓ Directory structure
- ✓ Core modules import
- ✓ Logger system
- ✓ Reasoning loop
- ✓ Dashboard update
- ✓ File workflow

---

## Step 3: Basic Workflow Test (File-Based)

### Option A: Orchestrator (Recommended for Testing)

```bash
# Single cycle run karein
python orchestrator.py --once
```

### Option B: Ralph Loop (Autonomous Mode)

```bash
# Dry run mode (sirf scan karega, kuch execute nahi karega)
python ralph_loop.py --dry-run

# Full run mode
python ralph_loop.py --max-iter 10
```

---

## Step 4: Manual File Workflow Test

### 1. Test File Banayein

`Needs_Action/` folder mein ek file banayein, e.g., `test_001.md`:

```markdown
# Test Task - Local Operation

## Objective
Yeh ek test task hai. Koi email nahi bhejni hai.

## Details
- LOW risk task
- No external API calls
- Sirf file movement test
```

### 2. Reasoning Loop Run Karein

```bash
python skills/reasoning_loop.py
```

### 3. Check Karein

- `Plans/` folder mein `PLAN_test_001.md` bana hoga
- Agar task mein "email/send" keywords hain → `Pending_Approval/` mein jayega
- Agar LOW risk hai → source file `Done/` mein chali jayegi

### 4. Approval Test (Optional)

```bash
# File ko Pending_Approval se Approved mein move karein (manually)
# Windows Explorer mein drag-drop karein ya:

move Pending_Approval\PLAN_test_001.md Approved\

# Approval workflow run karein
python skills/approval_workflow.py
```

---

## Step 5: MCP Email Server (Optional - Real Email Ke Liye)

**Note:** Yeh step skip kar sakte hain testing ke liye. Agar real email bhejni hai toh:

### 1. Gmail App Password Banayein

1. Google Account: https://myaccount.google.com/security
2. 2-Step Verification ON karein
3. App Passwords: https://myaccount.google.com/apppasswords
4. "Mail" select karein → 16-digit password milega

### 2. `.env` File Update Karein

```env
EMAIL_ADDRESS=your-email@gmail.com
EMAIL_PASSWORD=16-digit-app-password
```

### 3. Email Server Start Karein

```bash
uvicorn mcp_email_server:app --host 0.0.0.0 --port 8000
```

### 4. Test Karein

Browser mein jayein: http://localhost:8000/health

---

## Step 6: Dashboard Check

```bash
# Dashboard.md file open karein
notepad Dashboard.md

# Ya manually update karein
python skills/update_dashboard.py
```

---

## Common Commands

```bash
# System test
python test_system.py

# Single orchestrator cycle
python orchestrator.py --once

# Continuous orchestrator (har 30 seconds)
python orchestrator.py --interval 30

# Ralph loop (autonomous)
python ralph_loop.py

# Ralph loop (dry run - safe testing)
python ralph_loop.py --dry-run

# Reasoning loop manually
python skills/reasoning_loop.py

# Approval workflow manually
python skills/approval_workflow.py

# Update dashboard
python skills/update_dashboard.py
```

---

## Folder Workflow Quick Reference

```
1. Inbox/ → (drop files here)
     ↓
2. Needs_Action/ → (reasoning_loop picks up)
     ↓
3. Plans/ ya Pending_Approval/
     ↓
4. Approved/ → (human moves here)
     ↓
5. Done/ → (after execution)
```

---

## Troubleshooting

### Error: "Module not found"
```bash
# Virtual environment activate karein
venv\Scripts\activate

# Dependencies reinstall karein
pip install -r requirements.txt
```

### Error: "EMAIL_ADDRESS must be set"
- `.env` file check karein
- Test mode mein bhi dummy values hone chahiye (already added hain)

### Error: "Port 8000 already in use"
```bash
# Dusri port use karein
uvicorn mcp_email_server:app --host 0.0.0.0 --port 8001
```

### Files process nahi ho rahi
```bash
# Logs check karein
type Logs\orchestrator.log
type Logs\reasoning_loop.log

# Dashboard check karein
type Dashboard.md
```

---

## Next Steps

1. ✅ Pehle `test_system.py` run karein
2. ✅ Phir `orchestrator.py --once` try karein
3. ✅ Manual file workflow test karein
4. ✅ Jab sab kaam kare, tab real credentials add karein

---

**Happy Testing! 🎉**
