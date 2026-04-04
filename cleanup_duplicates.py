"""
cleanup_duplicates.py
----------------------
Removes duplicate plan files from Pending_Approval/
Keeps only the latest version of each plan.

Usage:
    python cleanup_duplicates.py
"""

import re
from pathlib import Path
from datetime import datetime

_BASE_DIR = Path(__file__).resolve().parent
PENDING_DIR = _BASE_DIR / "Pending_Approval"

def cleanup():
    print("=" * 60)
    print("  PENDING APPROVAL - DUPLICATE CLEANER")
    print("=" * 60)
    
    if not PENDING_DIR.exists():
        print("Pending_Approval/ folder not found.")
        return
    
    # Group files by base name (without timestamp suffix)
    files = list(PENDING_DIR.glob("PLAN_*.md"))
    print(f"\nFound {len(files)} total plan files\n")
    
    groups = {}
    for f in files:
        # Extract base name: PLAN_email_19ab4bd4_... or PLAN_test_task_001
        # Remove timestamp suffix: _2026-04-03T12-38-27Z.md
        name = f.stem
        # Remove timestamp pattern
        base = re.sub(r'_\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z$', '', name)
        
        if base not in groups:
            groups[base] = []
        groups[base].append(f)
    
    # Process each group
    removed_count = 0
    kept_count = 0
    
    for base_name, group_files in sorted(groups.items()):
        if len(group_files) == 1:
            kept_count += 1
            continue
        
        # Sort by modification time (newest first)
        group_files.sort(key=lambda x: x.stat().st_mtime, reverse=True)
        
        print(f"\n{base_name}:")
        print(f"  ✓ KEEP: {group_files[0].name} (newest)")
        
        # Remove older versions
        for old_file in group_files[1:]:
            try:
                old_file.unlink()
                print(f"  ✗ DEL : {old_file.name}")
                removed_count += 1
            except Exception as e:
                print(f"  ✗ ERR : {old_file.name} - {e}")
        
        kept_count += 1
    
    print(f"\n{'=' * 60}")
    print(f"  SUMMARY")
    print(f"{'=' * 60}")
    print(f"  Total files scanned : {len(files)}")
    print(f"  Unique plans kept   : {kept_count}")
    print(f"  Duplicates removed  : {removed_count}")
    print(f"  Remaining files     : {len(list(PENDING_DIR.glob('*.md')))}")
    print(f"{'=' * 60}\n")

if __name__ == "__main__":
    cleanup()
