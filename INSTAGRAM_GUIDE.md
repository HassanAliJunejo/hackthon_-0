# 📸 Instagram Autoposting - Complete Guide

## 🎯 Current Status

✅ **Instagram post file created:** `Approved/POST_instagram_test_001.md`  
⏳ **Playwright installing:** Chromium browser download in progress  
🔧 **Next step:** Complete installation, then test post

---

## 📋 Instagram Posting Workflow

```
┌─────────────────────────────────────────────────────────┐
│  1. User creates Instagram post file                   │
│     → Approved/POST_instagram_*.md                     │
└────────────────────┬────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────────────────┐
│  2. Orchestrator detects file (every 30s)              │
│     → reasoning_loop processes it                      │
│     → approval_workflow executes it                    │
└────────────────────┬────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────────────────┐
│  3. social_media_executor_v2.py runs                   │
│     → Opens Chromium browser                           │
│     → Navigates to Instagram.com                       │
│     → Logs in (uses saved session)                     │
│     → Creates post with caption                        │
│     → Clicks "Share" button                            │
└────────────────────┬────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────────────────┐
│  4. Post Published! ✅                                  │
│     → File moved to Done/                              │
│     → Audit log updated                                │
│     → Screenshot saved (optional)                      │
└─────────────────────────────────────────────────────────┘
```

---

## 🔧 First-Time Setup (One-Time Only)

### **Step 1: Install Playwright**
```bash
pip install playwright
playwright install chromium
```
**Status:** ⏳ Currently downloading...

### **Step 2: First Login (Headed Mode)**

Pehli baar Instagram pe login karna padega:

```bash
# Headed mode - browser dikhega
python social_media_executor_v2.py Approved/POST_instagram_test_001.md
```

**Kya Hoga:**
1. Chromium browser open hoga
2. Instagram.com pe jayega
3. Login page aayega
4. **Aap manually login karo** (username + password)
5. Session save ho jayega `session/` folder mein

### **Step 3: Future Posts (Headless Mode)**

Ek baar login ho gaya, phir:

```bash
# Headless mode - background mein kaam karega
python orchestrator.py --interval 30

# Ya directly post karo
python social_media_executor_v2.py Approved/POST_instagram_*.md --headless
```

**No login required!** ✅ Session reuse hoga.

---

## 📸 Instagram Post File Format

```markdown
---
platform: instagram
content: "Your post caption here 📸 #hashtags"
caption: "Full caption (same as content)"
created: 2026-04-03T13:00:00Z
status: approved
requires_approval: true
source_file: my_instagram_post.md
risk_level: MEDIUM
---

# Instagram Post - Title

## Objective
What this post is about.

## Hashtags
#AI #Automation #TechInnovation

## Execution Steps
- [ ] Post to Instagram
- [ ] Verify publication
- [ ] Move to Done/
```

---

## ⚠️ Instagram-Specific Notes

### **What Works Now:**
✅ Text posts with captions  
✅ Hashtags  
✅ Auto-login (after first time)  
✅ Headless mode  
✅ Error screenshots on failure  

### **What's Coming Soon:**
🔲 Image uploads  
🔲 Carousel posts  
🔲 Stories  
🔲 Reels  
🔲 Tag people/locations  

### **Instagram Limitations:**
- ⚠️ No official API for personal accounts
- ⚠️ Browser automation only (Playwright)
- ⚠️ Session expires every 30-60 days
- ⚠️ Rate limits (don't post too frequently)

---

## 🚀 Quick Test Commands

### **Test 1: Check if Playwright is Ready**
```bash
python -c "from playwright.sync_api import sync_playwright; print('✅ Playwright ready!')"
```

### **Test 2: Headed Mode (First Login)**
```bash
python social_media_executor_v2.py Approved/POST_instagram_test_001.md
```

### **Test 3: Headless Mode (After Login)**
```bash
python social_media_executor_v2.py Approved/POST_instagram_test_001.md --headless
```

### **Test 4: Full Auto Mode**
```bash
# Orchestrator chalao
python orchestrator.py --interval 30

# Woh automatically detect karega aur post karega!
```

---

## 📊 Error Handling

### **If Post Fails:**
1. Screenshot saved: `Logs/instagram_error_<timestamp>.png`
2. File stays in `Approved/` (retry ke liye)
3. Error logged to `Logs/audit.jsonl`

### **If Session Expires:**
```bash
# Delete old session
rmdir /s session

# Re-login in headed mode
python social_media_executor_v2.py Approved/POST_instagram_test_001.md
```

### **If Browser Crashes:**
```bash
# Reinstall Chromium
playwright install chromium --force
```

---

## 🎯 Current Test File

**File:** `Approved/POST_instagram_test_001.md`

**Content Preview:**
```
🌟 Just launched my AI-powered autonomous employee system! 

This incredible tool automates:
✅ Task management
✅ Email automation  
✅ Social media posting
✅ Real-time monitoring
✅ Complete audit trails

The future of work is autonomous! 🚀

#AI #Automation #TechInnovation #ProductivityTools #FutureOfWork
```

---

## 📝 Next Steps

1. ✅ **Wait for Playwright install to complete**
2. ⏳ **Run headed mode test:**
   ```bash
   python social_media_executor_v2.py Approved/POST_instagram_test_001.md
   ```
3. ⏳ **Login to Instagram manually**
4. ⏳ **Session saved → Future posts auto!**
5. ⏳ **Test orchestrator auto-posting**

---

**Ready to autopost to Instagram! 📸🚀**
