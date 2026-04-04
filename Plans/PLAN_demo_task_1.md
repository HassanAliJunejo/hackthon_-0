---
created: 2026-04-03T12:39:32Z
status: pending
source_file: demo_task.md
risk_level: LOW
requires_approval: false
---

## Objective
Demo Task - File Workflow Test

## Detailed Plan
**Objective**
Demonstrate the complete file-based workflow.

**Steps**
1. File dropped in Inbox/
2. filesystem_watcher copies to Needs_Action/
3. reasoning_loop creates PLAN_*.md
4. Plan moved to Pending_Approval/ (requires approval)
5. Human moves to Approved/
6. approval_workflow executes
7. Files moved to Done/

**Status**
This is a demonstration task. No actual action required.

## Risks
**Risk level:** LOW

This task carries LOW risk. It is a read-only or purely local operation with no external side effects anticipated.

**Approval required:** NO — action is local and non-sensitive

## Execution Steps
- [ ] Review source file and confirm objective is correctly understood
- [ ] Validate that all required inputs and resources are available
- [ ] Execute plan steps in order
- [ ] Log outcome to /Logs/reasoning_loop.log
- [ ] Move source file to /Done
- [ ] Update Dashboard.md
