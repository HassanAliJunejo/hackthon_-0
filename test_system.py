"""
test_system.py - Personal AI Employee System Test
---------------------------------------------------
Yeh script system ko test karti hai bina real credentials ke.
Sirf file-based workflow test hota hai (no email/Odoo).

Usage:
    python test_system.py
"""

import sys
import time
from pathlib import Path
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Setup paths
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_BASE_DIR))

# ---------------------------------------------------------------------------
# Colors for Windows terminal
# ---------------------------------------------------------------------------
try:
    import colorama
    colorama.init()
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    CYAN = '\033[96m'
    RESET = '\033[0m'
except:
    GREEN = YELLOW = RED = CYAN = RESET = ''

def print_header(text):
    print(f"\n{CYAN}{'='*60}{RESET}")
    print(f"{CYAN}  {text}{RESET}")
    print(f"{CYAN}{'='*60}{RESET}\n")

def print_success(text):
    print(f"{GREEN}[✓] {text}{RESET}")

def print_warn(text):
    print(f"{YELLOW}[!] {text}{RESET}")

def print_error(text):
    print(f"{RED}[✗] {text}{RESET}")

def print_info(text):
    print(f"  {text}")

# ---------------------------------------------------------------------------
# Test 1: Directory Structure
# ---------------------------------------------------------------------------
def test_directories():
    print_header("TEST 1: Directory Structure")
    
    required_dirs = [
        "Inbox", "Needs_Action", "Plans", "Pending_Approval",
        "Approved", "Done", "Logs", "Reports", "skills", "core",
        "scripts", "mcp_servers"
    ]
    
    all_ok = True
    for dir_name in required_dirs:
        dir_path = _BASE_DIR / dir_name
        if dir_path.exists() and dir_path.is_dir():
            print_success(f"{dir_name}/ exists")
        else:
            print_error(f"{dir_name}/ missing - creating...")
            dir_path.mkdir(parents=True, exist_ok=True)
            all_ok = False
    
    return all_ok

# ---------------------------------------------------------------------------
# Test 2: Core Modules Import
# ---------------------------------------------------------------------------
def test_imports():
    print_header("TEST 2: Core Module Imports")
    
    modules = [
        ("core.logger", "Universal Audit Logger"),
        ("skills.reasoning_loop", "Reasoning Loop Skill"),
        ("skills.approval_workflow", "Approval Workflow Skill"),
        ("skills.update_dashboard", "Update Dashboard Skill"),
        ("orchestrator", "Main Orchestrator"),
        ("ralph_loop", "Ralph Loop Engine"),
    ]
    
    all_ok = True
    for module_name, description in modules:
        try:
            __import__(module_name)
            print_success(f"{description} ({module_name})")
        except ImportError as e:
            print_error(f"{description} ({module_name}) - {e}")
            all_ok = False
    
    return all_ok

# ---------------------------------------------------------------------------
# Test 3: Logger System
# ---------------------------------------------------------------------------
def test_logger():
    print_header("TEST 3: Audit Logger")
    
    try:
        from core.logger import get_logger
        
        logger = get_logger("test_system")
        logger.info("SYSTEM_TEST", detail="Testing logger system")
        logger.success("SYSTEM_TEST", detail="Logger working correctly")
        
        # Check if log files were created
        logs_dir = _BASE_DIR / "Logs"
        log_files = ["audit.jsonl", "audit.md", "audit.log"]
        
        for log_file in log_files:
            log_path = logs_dir / log_file
            if log_path.exists():
                print_success(f"Logs/{log_file} created")
            else:
                print_error(f"Logs/{log_file} not created")
                return False
        
        return True
        
    except Exception as e:
        print_error(f"Logger test failed: {e}")
        return False

# ---------------------------------------------------------------------------
# Test 4: Reasoning Loop (File-based)
# ---------------------------------------------------------------------------
def test_reasoning_loop():
    print_header("TEST 4: Reasoning Loop (File-based Test)")
    
    try:
        # Create a test file in Needs_Action
        needs_action_dir = _BASE_DIR / "Needs_Action"
        test_file = needs_action_dir / "test_task_001.md"
        
        test_content = """# Test Task - Local Operation

This is a test task to verify the reasoning loop is working.

## Objective
Test the file-based workflow without external integrations.

## Details
- This is a LOW risk task
- No email sending required
- No external API calls
- Purely local operation

## Action Items
- [ ] Verify reasoning loop works
- [ ] Check plan generation
- [ ] Confirm file movement
"""
        
        test_file.write_text(test_content, encoding="utf-8")
        print_success(f"Created test file: {test_file.name}")
        
        # Run reasoning loop
        from skills.reasoning_loop import run as reasoning_run
        result = reasoning_run()
        
        print_info("Reasoning Loop Output:")
        for line in result.split("\n"):
            print_info(f"  {line}")
        
        # Check if plan was created
        plans_dir = _BASE_DIR / "Plans"
        pending_dir = _BASE_DIR / "Pending_Approval"
        
        plan_files = list(plans_dir.glob("PLAN_test_task*.md")) + \
                     list(pending_dir.glob("PLAN_test_task*.md"))
        
        if plan_files:
            print_success(f"Plan created: {plan_files[0].name}")
            return True
        else:
            print_warn("No plan file found - checking logs...")
            return False
        
    except Exception as e:
        print_error(f"Reasoning loop test failed: {e}")
        import traceback
        traceback.print_exc()
        return False

# ---------------------------------------------------------------------------
# Test 5: Dashboard Update
# ---------------------------------------------------------------------------
def test_dashboard():
    print_header("TEST 5: Dashboard Update")
    
    try:
        from skills.update_dashboard import run as dashboard_run
        result = dashboard_run()
        
        dashboard_path = _BASE_DIR / "Dashboard.md"
        if dashboard_path.exists():
            print_success("Dashboard.md updated")
            print_info("Recent entries:")
            content = dashboard_path.read_text(encoding="utf-8")
            lines = content.split("\n")[-10:]
            for line in lines:
                print_info(f"  {line}")
            return True
        else:
            print_error("Dashboard.md not found")
            return False
        
    except Exception as e:
        print_error(f"Dashboard test failed: {e}")
        return False

# ---------------------------------------------------------------------------
# Test 6: Orchestrator (Single Cycle)
# ---------------------------------------------------------------------------
def test_orchestrator():
    print_header("TEST 6: Orchestrator (Single Cycle)")
    
    try:
        # Create another test file
        needs_action_dir = _BASE_DIR / "Needs_Action"
        test_file = needs_action_dir / "test_orchestrator_002.md"
        
        test_content = """# Orchestrator Test Task

## Objective
Test the full orchestrator pipeline.

This task will be processed by:
1. reasoning_loop → creates plan
2. approval_workflow → executes (if approved)
"""
        
        test_file.write_text(test_content, encoding="utf-8")
        print_success(f"Created test file: {test_file.name}")
        
        # Import and run orchestrator components
        import orchestrator as orch
        
        log_path = _BASE_DIR / "Logs" / "orchestrator.log"
        print_info("Running single orchestrator cycle...")
        orch._run_cycle(log_path, cycle_num=1)
        
        print_success("Orchestrator cycle completed")
        return True
        
    except Exception as e:
        print_error(f"Orchestrator test failed: {e}")
        import traceback
        traceback.print_exc()
        return False

# ---------------------------------------------------------------------------
# Test 7: File Workflow Demo
# ---------------------------------------------------------------------------
def test_file_workflow():
    print_header("TEST 7: Complete File Workflow Demo")
    
    try:
        # Step 1: Create file in Inbox
        inbox_dir = _BASE_DIR / "Inbox"
        test_file = inbox_dir / "demo_task.md"
        
        test_content = """# Demo Task - File Workflow Test

## Objective
Demonstrate the complete file-based workflow.

## Steps
1. File dropped in Inbox/
2. filesystem_watcher copies to Needs_Action/
3. reasoning_loop creates PLAN_*.md
4. Plan moved to Pending_Approval/ (requires approval)
5. Human moves to Approved/
6. approval_workflow executes
7. Files moved to Done/

## Status
This is a demonstration task. No actual action required.
"""
        
        test_file.write_text(test_content, encoding="utf-8")
        print_success(f"Step 1: Created file in Inbox/")
        
        # Step 2: Manually copy to Needs_Action (simulating filesystem_watcher)
        needs_action_dir = _BASE_DIR / "Needs_Action"
        import shutil
        dest = needs_action_dir / test_file.name
        shutil.copy(str(test_file), str(dest))
        print_success(f"Step 2: Copied to Needs_Action/")
        
        # Step 3: Run reasoning loop
        from skills.reasoning_loop import run as reasoning_run
        result = reasoning_run()
        print_success(f"Step 3: Reasoning loop processed")
        
        # Show where the plan went
        pending_dir = _BASE_DIR / "Pending_Approval"
        pending_files = list(pending_dir.glob("PLAN_demo_task*.md"))
        
        if pending_files:
            print_success(f"Step 4: Plan created in Pending_Approval/")
            print_info(f"  → {pending_files[0].name}")
            print_info("\nNext manual steps:")
            print_info("  5. Move file from Pending_Approval/ to Approved/")
            print_info("  6. Run: python skills/approval_workflow.py")
            print_info("  7. Check Done/ folder")
        
        return True
        
    except Exception as e:
        print_error(f"File workflow test failed: {e}")
        import traceback
        traceback.print_exc()
        return False

# ---------------------------------------------------------------------------
# Main Test Runner
# ---------------------------------------------------------------------------
def main():
    print_header("PERSONAL AI EMPLOYEE - SYSTEM TEST")
    print_info("Testing system without real credentials...")
    print_info("This will test file-based workflows only (no email/Odoo)\n")
    
    results = {}
    
    # Run all tests
    results["Directories"] = test_directories()
    results["Imports"] = test_imports()
    results["Logger"] = test_logger()
    results["Reasoning Loop"] = test_reasoning_loop()
    results["Dashboard"] = test_dashboard()
    results["Orchestrator"] = test_orchestrator()
    results["File Workflow"] = test_file_workflow()
    
    # Summary
    print_header("TEST SUMMARY")
    
    passed = sum(1 for v in results.values() if v)
    total = len(results)
    
    for test_name, result in results.items():
        if result:
            print_success(f"{test_name}")
        else:
            print_warn(f"{test_name}")
    
    print(f"\n{CYAN}Results: {passed}/{total} tests passed{RESET}\n")
    
    if passed == total:
        print_success("All tests passed! System is ready to run.")
        print_info("\nNext steps:")
        print_info("  1. Start MCP Email Server:")
        print_info("     uvicorn mcp_email_server:app --host 0.0.0.0 --port 8000")
        print_info("\n  2. Run Orchestrator:")
        print_info("     python orchestrator.py --interval 30")
        print_info("\n  3. Or run Ralph Loop:")
        print_info("     python ralph_loop.py")
        print_info("\n  4. Drop .md files in Inbox/ to test workflow")
    else:
        print_warn(f"{total - passed} test(s) need attention.")
        print_info("Check errors above and fix dependencies.")
    
    print()

if __name__ == "__main__":
    main()
