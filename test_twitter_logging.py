"""
test_twitter_logging.py
-----------------------
Test script to verify the Twitter logging and status tracking system.

Usage:
    python test_twitter_logging.py
"""

import json
from pathlib import Path
from twitter_logger import (
    TwitterStatusTracker,
    PostStatus,
    TwitterErrorCode,
    get_tracker,
    create_status,
    update_status,
    mark_success,
    mark_failure,
    get_recent_statuses,
    get_status_summary
)


def test_tracker_initialization():
    """Test 1: Tracker initialization and database creation."""
    print("\n" + "="*60)
    print("TEST 1: Tracker Initialization")
    print("="*60)
    
    tracker = get_tracker()
    db_path = tracker.db_path
    
    print(f"✓ Tracker initialized")
    print(f"  Database path: {db_path}")
    print(f"  Database exists: {db_path.exists()}")
    
    assert db_path.exists(), "Database file should be created"
    
    # Verify structure
    data = json.loads(db_path.read_text(encoding="utf-8"))
    assert "statuses" in data, "Database should have 'statuses' key"
    assert "metadata" in data, "Database should have 'metadata' key"
    
    print(f"  Statuses count: {len(data['statuses'])}")
    print(f"  Database version: {data['metadata']['version']}")
    
    return True


def test_create_status():
    """Test 2: Create a new status entry."""
    print("\n" + "="*60)
    print("TEST 2: Create Status Entry")
    print("="*60)
    
    tracker = get_tracker()
    
    status_id = tracker.create_status(
        post_file="POST_twitter_test_2026-04-07.md",
        content="This is a test tweet for logging system verification #Test",
        platform="twitter",
        source="test_script"
    )
    
    print(f"✓ Status created: {status_id}")
    
    # Verify it was saved
    status = tracker.get_status(status_id)
    assert status is not None, "Status should be retrievable"
    assert status["status"] == PostStatus.PENDING.value, "Initial status should be 'pending'"
    assert status["post_file"] == "POST_twitter_test_2026-04-07.md"
    assert "test tweet" in status["content"].lower()
    
    print(f"  Status: {status['status']}")
    print(f"  Post file: {status['post_file']}")
    print(f"  Content: {status['content'][:50]}...")
    print(f"  Created at: {status['created_at']}")
    
    return status_id


def test_update_status(status_id: str):
    """Test 3: Update status through lifecycle."""
    print("\n" + "="*60)
    print("TEST 3: Update Status Lifecycle")
    print("="*60)
    
    tracker = get_tracker()
    
    # Update to posting
    success = tracker.update_status(status_id, "posting", step="navigate")
    assert success, "Update should succeed"
    
    status = tracker.get_status(status_id)
    assert status["status"] == "posting"
    assert status["metadata"]["current_step"] == "navigate"
    
    print(f"✓ Status updated to 'posting'")
    print(f"  Current step: {status['metadata']['current_step']}")
    
    # Update to retrying
    success = tracker.update_status(status_id, "retrying", attempts=2, step="click_post")
    assert success, "Update should succeed"
    
    status = tracker.get_status(status_id)
    assert status["status"] == "retrying"
    assert status["attempts"] == 2
    
    print(f"✓ Status updated to 'retrying'")
    print(f"  Attempts: {status['attempts']}")
    
    return True


def test_mark_success(status_id: str):
    """Test 4: Mark a status as successful."""
    print("\n" + "="*60)
    print("TEST 4: Mark Success")
    print("="*60)
    
    tracker = get_tracker()
    
    tweet_id = "1234567890123456789"
    tweet_url = f"https://x.com/testuser/status/{tweet_id}"
    
    success = tracker.mark_success(
        status_id,
        tweet_id=tweet_id,
        tweet_url=tweet_url,
        response_data={"id": tweet_id, "text": "Test tweet"}
    )
    
    assert success, "Mark success should succeed"
    
    status = tracker.get_status(status_id)
    assert status["status"] == PostStatus.SUCCESS.value
    assert status["tweet_id"] == tweet_id
    assert status["tweet_url"] == tweet_url
    assert status["response_data"]["id"] == tweet_id
    
    print(f"✓ Status marked as success")
    print(f"  Tweet ID: {status['tweet_id']}")
    print(f"  Tweet URL: {status['tweet_url']}")
    print(f"  Response data: {status['response_data']}")
    
    return True


def test_mark_failure():
    """Test 5: Mark a status as failed."""
    print("\n" + "="*60)
    print("TEST 5: Mark Failure")
    print("="*60)
    
    tracker = get_tracker()
    
    # Create a new status for failure test
    status_id = tracker.create_status(
        post_file="POST_twitter_fail_test.md",
        content="This tweet will fail #Test",
        platform="twitter",
        source="test_script"
    )
    
    # Mark as failed
    success = tracker.mark_failure(
        status_id,
        error_code=TwitterErrorCode.DUPLICATE_TWEET.value,
        error_message="Status is a duplicate",
        error_details={"api_code": 187},
        step_failed="tweet_creation"
    )
    
    assert success, "Mark failure should succeed"
    
    status = tracker.get_status(status_id)
    assert status["status"] == PostStatus.FAILED.value
    assert status["error_code"] == TwitterErrorCode.DUPLICATE_TWEET.value
    assert status["error_message"] == "Status is a duplicate"
    assert status["step_failed"] == "tweet_creation"
    
    print(f"✓ Status marked as failed")
    print(f"  Error code: {status['error_code']}")
    print(f"  Error message: {status['error_message']}")
    print(f"  Step failed: {status['step_failed']}")
    print(f"  Error details: {status['error_details']}")
    
    return True


def test_get_recent_statuses():
    """Test 6: Retrieve recent statuses."""
    print("\n" + "="*60)
    print("TEST 6: Get Recent Statuses")
    print("="*60)
    
    tracker = get_tracker()
    
    # Get all recent statuses
    all_statuses = tracker.get_recent_statuses(limit=10)
    print(f"✓ Retrieved {len(all_statuses)} recent statuses")
    
    # Get only successful statuses
    success_statuses = tracker.get_recent_statuses(limit=10, status_filter="success")
    print(f"✓ Retrieved {len(success_statuses)} successful statuses")
    
    # Get only failed statuses
    failed_statuses = tracker.get_recent_statuses(limit=10, status_filter="failed")
    print(f"✓ Retrieved {len(failed_statuses)} failed statuses")
    
    # Show most recent
    if all_statuses:
        latest = all_statuses[0]
        print(f"\n  Most recent status:")
        print(f"    ID: {latest['id']}")
        print(f"    Status: {latest['status']}")
        print(f"    Content: {latest['content'][:50]}...")
    
    return True


def test_get_status_summary():
    """Test 7: Get status summary."""
    print("\n" + "="*60)
    print("TEST 7: Status Summary")
    print("="*60)
    
    summary = get_status_summary()
    
    print(f"✓ Summary retrieved")
    print(f"  Total: {summary['total']}")
    print(f"  Success: {summary['success']}")
    print(f"  Failed: {summary['failed']}")
    print(f"  Pending: {summary['pending']}")
    print(f"  Posting: {summary['posting']}")
    print(f"  Retrying: {summary['retrying']}")
    
    assert "total" in summary
    assert "success" in summary
    assert "failed" in summary
    
    return True


def test_error_classification():
    """Test 8: Error classification."""
    print("\n" + "="*60)
    print("TEST 8: Error Classification")
    print("="*60)
    
    tracker = get_tracker()
    
    # Test Tweepy error classification
    class MockTweepyException(Exception):
        def __init__(self):
            self.api_code = 187
    
    tweepy_error = MockTweepyException()
    error_code, error_msg, error_details = tracker.classify_tweepy_error(tweepy_error)
    
    print(f"✓ Tweepy error classified")
    print(f"  Error code: {error_code}")
    print(f"  Expected: {TwitterErrorCode.DUPLICATE_TWEET.value}")
    assert error_code == TwitterErrorCode.DUPLICATE_TWEET.value
    
    # Test Playwright error classification
    class MockPlaywrightException(Exception):
        pass
    
    playwright_error = MockPlaywrightException("Selector '[data-testid=\"test\"]' not found")
    error_code, error_msg, error_details = tracker.classify_playwright_error("click_post", playwright_error)
    
    print(f"✓ Playwright error classified")
    print(f"  Error code: {error_code}")
    print(f"  Expected: {TwitterErrorCode.SELECTOR_NOT_FOUND.value}")
    assert error_code == TwitterErrorCode.SELECTOR_NOT_FOUND.value
    
    return True


def test_convenience_functions():
    """Test 9: Module-level convenience functions."""
    print("\n" + "="*60)
    print("TEST 9: Convenience Functions")
    print("="*60)
    
    # Test create_status
    status_id = create_status(
        post_file="POST_twitter_convenience_test.md",
        content="Testing convenience functions #Test",
        platform="twitter",
        source="test_script"
    )
    print(f"✓ create_status: {status_id}")
    
    # Test update_status
    success = update_status(status_id, "posting")
    print(f"✓ update_status: {success}")
    
    # Test mark_success
    success = mark_success(
        status_id,
        tweet_id="9876543210",
        tweet_url="https://x.com/test/status/9876543210"
    )
    print(f"✓ mark_success: {success}")
    
    # Test get_recent_statuses
    statuses = get_recent_statuses(limit=5)
    print(f"✓ get_recent_statuses: {len(statuses)} statuses")
    
    # Test get_status_summary
    summary = get_status_summary()
    print(f"✓ get_status_summary: {summary['total']} total")
    
    return True


def test_database_integrity():
    """Test 10: Database integrity and structure."""
    print("\n" + "="*60)
    print("TEST 10: Database Integrity")
    print("="*60)
    
    tracker = get_tracker()
    db_path = tracker.db_path
    
    # Read and validate structure
    data = json.loads(db_path.read_text(encoding="utf-8"))
    
    assert isinstance(data["statuses"], list), "'statuses' should be a list"
    assert isinstance(data["metadata"], dict), "'metadata' should be a dict"
    
    # Validate each status entry
    for status in data["statuses"]:
        assert "id" in status, "Status should have 'id'"
        assert "status" in status, "Status should have 'status'"
        assert status["status"] in ["pending", "posting", "success", "failed", "retrying"]
        assert "created_at" in status, "Status should have 'created_at'"
        assert "post_file" in status, "Status should have 'post_file'"
        assert "content" in status, "Status should have 'content'"
    
    print(f"✓ Database integrity verified")
    print(f"  Total entries: {len(data['statuses'])}")
    print(f"  All entries valid: Yes")
    
    # Show database file size
    file_size = db_path.stat().st_size
    print(f"  Database size: {file_size / 1024:.2f} KB")
    
    return True


def main():
    """Run all tests."""
    print("\n" + "="*60)
    print("  TWITTER LOGGING SYSTEM - TEST SUITE")
    print("="*60)
    
    tests = [
        ("Tracker Initialization", test_tracker_initialization),
        ("Create Status", test_create_status),
        ("Update Status Lifecycle", lambda: test_update_status("tw_test")),
        ("Mark Success", lambda: test_mark_success("tw_test")),
        ("Mark Failure", test_mark_failure),
        ("Get Recent Statuses", test_get_recent_statuses),
        ("Get Status Summary", test_get_status_summary),
        ("Error Classification", test_error_classification),
        ("Convenience Functions", test_convenience_functions),
        ("Database Integrity", test_database_integrity),
    ]
    
    results = []
    
    # Run tests that don't depend on previous results
    try:
        results.append(("Tracker Initialization", test_tracker_initialization(), None))
    except Exception as e:
        results.append(("Tracker Initialization", False, str(e)))
    
    try:
        results.append(("Create Status", test_create_status(), None))
    except Exception as e:
        results.append(("Create Status", False, str(e)))
    
    # Get the status_id from test_create_status for dependent tests
    tracker = get_tracker()
    db = tracker._read_db()
    test_status_id = db["statuses"][-1]["id"] if db["statuses"] else None
    
    if test_status_id:
        try:
            results.append(("Update Status Lifecycle", test_update_status(test_status_id), None))
        except Exception as e:
            results.append(("Update Status Lifecycle", False, str(e)))
        
        try:
            results.append(("Mark Success", test_mark_success(test_status_id), None))
        except Exception as e:
            results.append(("Mark Success", False, str(e)))
    
    try:
        results.append(("Mark Failure", test_mark_failure(), None))
    except Exception as e:
        results.append(("Mark Failure", False, str(e)))
    
    try:
        results.append(("Get Recent Statuses", test_get_recent_statuses(), None))
    except Exception as e:
        results.append(("Get Recent Statuses", False, str(e)))
    
    try:
        results.append(("Get Status Summary", test_get_status_summary(), None))
    except Exception as e:
        results.append(("Get Status Summary", False, str(e)))
    
    try:
        results.append(("Error Classification", test_error_classification(), None))
    except Exception as e:
        results.append(("Error Classification", False, str(e)))
    
    try:
        results.append(("Convenience Functions", test_convenience_functions(), None))
    except Exception as e:
        results.append(("Convenience Functions", False, str(e)))
    
    try:
        results.append(("Database Integrity", test_database_integrity(), None))
    except Exception as e:
        results.append(("Database Integrity", False, str(e)))
    
    # Print summary
    print("\n" + "="*60)
    print("  TEST SUMMARY")
    print("="*60)
    
    passed = sum(1 for _, result, _ in results if result)
    failed = sum(1 for _, result, _ in results if not result)
    
    for test_name, result, error in results:
        status = "✅ PASS" if result else "❌ FAIL"
        print(f"{status} - {test_name}")
        if error:
            print(f"         Error: {error}")
    
    print("\n" + "-"*60)
    print(f"Total: {len(results)} | Passed: {passed} | Failed: {failed}")
    print("="*60)
    
    if failed == 0:
        print("\n🎉 All tests passed! Twitter logging system is working correctly.")
        print("\nNext steps:")
        print("  1. Check Logs/twitter_status.json for the database")
        print("  2. Start dashboard: python dashboard_server.py")
        print("  3. Visit http://localhost:5000")
        print("  4. API endpoints available at:")
        print("     - GET /api/twitter/status")
        print("     - GET /api/twitter/summary")
        print("     - GET /api/twitter/errors")
    else:
        print(f"\n⚠️  {failed} test(s) failed. Please check the errors above.")
    
    return failed == 0


if __name__ == "__main__":
    success = main()
    exit(0 if success else 1)
