# 📱 Social Media Posting Guide

## 🎯 LinkedIn/Facebook/Instagram/Twitter Post Kaise Karein

### **Method 1: Dashboard Se (Recommended)**

1. **Dashboard Open Karo:**
   ```
   http://localhost:5000
   ```

2. **New Task Pe Click Karo:**
   - Title: "Post to LinkedIn"
   - Description: Your post content
   - Action Type: "Social Media Post"
   - Priority: Medium/High

3. **File Inbox Mein Jayegi:**
   - System automatically file banayega
   - Orchestrator process karega
   - Pending_Approval mein jayega

4. **Approve Karo:**
   - Dashboard → Pending Approval tab
   - File dekho → Approve button dabao
   - **Automatic post ho jayegi!** ✅

---

### **Method 2: Manual File Bana Ke**

#### **Step 1: File Banao**

`Approved/` folder mein ek `.md` file banao:

```markdown
---
platform: linkedin
content: "Your post content here 🚀 #AI #Automation"
created: 2026-04-03T12:00:00Z
status: approved
requires_approval: true
source_file: my_post.md
risk_level: MEDIUM
---

# LinkedIn Post

## Objective
Post to LinkedIn automatically.
```

#### **Step 2: Orchestrator Chalao**

```bash
python orchestrator.py --interval 30
```

#### **Step 3: Auto-Post**

- `approval_workflow` file detect karega
- Social media executor ko call karega
- **LinkedIn pe post ho jayegi!** ✅
- File `Done/` mein move hogi

---

### **Method 3: Master Orchestrator (Legacy)**

```bash
# POST_*.md files ko monitor karta hai
python master_orchestrator.py --interval 30

# File format:
# Approved/POST_linkedin_001.md
```

---

## 📋 Supported Platforms

| Platform | Frontmatter Value | Status |
|----------|------------------|--------|
| LinkedIn | `platform: linkedin` | ✅ Working |
| Facebook | `platform: facebook` | ✅ Working |
| Instagram | `platform: instagram` | ✅ Working |
| Twitter/X | `platform: twitter` | ✅ Working |

---

## 🔧 First-Time Setup (Browser Session)

Social media posting ke liye **browser session** save hota hai:

### **Step 1: Playwright Install Karo**
```bash
pip install playwright
playwright install chromium
```

### **Step 2: First Login**
```bash
# Headed mode mein chalao (browser dikhega)
python social_media_executor_v2.py Approved/POST_linkedin_test_001.md
```

### **Step 3: Login Karo**
- Browser open hoga
- LinkedIn/Facebook/etc. pe login karo
- Session save ho jayega (`session/` folder mein)

### **Step 4: Future Posts**
- Session reuse hoga
- **No login required!** ✅
- Headless mode mein kaam karega

---

## 📊 Workflow Diagram

```
User Creates Task
       ↓
   Inbox/
       ↓ (orchestrator)
Needs_Action/
       ↓ (reasoning_loop)
Pending_Approval/
       ↓ (User approves in dashboard)
   Approved/
       ↓ (approval_workflow detects social media)
social_media_executor_v2.py
       ↓ (Playwright browser)
   LinkedIn/Facebook/Instagram/Twitter
       ↓ (Success)
    Done/
```

---

## ⚠️ Important Notes

1. **Session Expiry:**
   - Agar session expire ho jaye → `session/` folder delete karo
   - Phir se headed mode mein login karo

2. **Error Handling:**
   - Failure pe screenshot save hoga: `Logs/<platform>_error_<timestamp>.png`
   - File `Approved/` mein hi rahegi (retry ke liye)

3. **Rate Limiting:**
   - Platforms ki rate limits ka khayal rakhein
   - Ek time pe ek post karein

4. **Content Guidelines:**
   - LinkedIn: Professional content
   - Instagram: Image support (future feature)
   - Twitter: 280 character limit

---

## 🚀 Quick Test

```bash
# 1. Test file already created in Approved/
# 2. Run orchestrator
python orchestrator.py --interval 30

# 3. Watch it auto-post!
# 4. Check Done/ folder for confirmation
```

---

**Happy Autoposting! 🎉**
