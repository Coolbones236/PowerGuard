import json
import os
import queue
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import requests

import config
from gui import (
    GuardGUI,
    STATE_STYLE,
    append_history,
    classify,
    clear_history,
    hash_pin,
    hour_buckets,
    is_evidence_file,
    list_evidence_files,
    load_history,
    parse_alarm,
    valid_geometry,
    verify_pin,
    write_env_keys_atomically,
)
from gui.dashboard import DashboardMixin
from gui.vault import VaultMixin
from main import GuardSentinel


@pytest.fixture
def isolated_sentinel(tmp_path, monkeypatch):
    """Create a GuardSentinel with isolated temp paths for evidence and alert queue."""
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    monkeypatch.setattr(config, "EVIDENCE_DIR", str(evidence_dir))
    monkeypatch.setattr(config, "ALERT_QUEUE_FILE", str(tmp_path / "alert_queue.json"))
    monkeypatch.setattr(config, "HISTORY_FILE", str(tmp_path / "events.jsonl"))
    s = GuardSentinel()
    yield s
    s.shutdown()


# -----------------------------------------------------------------
# 1. Config & PIN Security Tests
# -----------------------------------------------------------------
class TestConfigAndPin:
    def test_config_exposes_all_required_runtime_settings(self):
        required = [
            "BASE_DIR",
            "ENV_PATH",
            "EVIDENCE_DIR",
            "HISTORY_FILE",
            "UI_STATE_FILE",
            "ALERT_QUEUE_FILE",
            "SIREN_SOUND_PATH",
            "DISARM_PIN",
            "ARM_GRACE_SEC",
            "BURST_FRAMES",
            "POLLING_RATE",
            "ALARM_COOLDOWN",
            "SIREN_DURATION_SEC",
            "RESTORE_VOLUME_AFTER_SIREN",
            "MAX_EVIDENCE_FILES",
            "ENABLE_POWER_MONITOR",
            "ENABLE_NETWORK_MONITOR",
            "ENABLE_INPUT_MONITOR",
            "ENABLE_USB_MONITOR",
            "ENABLE_SAFEZONE_MONITOR",
            "ENABLE_WAKE_MONITOR",
            "ENABLE_SIREN",
            "ENABLE_SCREENSHOTS",
            "PUSHOVER_API_TOKEN",
            "PUSHOVER_USER_KEY",
        ]
        for attr in required:
            assert hasattr(config, attr), f"config.{attr} is missing"

    def test_hash_and_verify_salted_pin(self, monkeypatch):
        hashed = hash_pin("987654")
        assert ":" in hashed
        monkeypatch.setattr(config, "DISARM_PIN", hashed)
        assert verify_pin("987654") is True
        assert verify_pin("987655") is False
        assert verify_pin("1234") is False
        assert verify_pin("") is False

    def test_verify_legacy_plaintext_pin(self, monkeypatch):
        monkeypatch.setattr(config, "DISARM_PIN", "4321")
        assert verify_pin("4321") is True
        assert verify_pin("1234") is False

    @pytest.mark.parametrize("malformed", ["", ":", "salt_only:", ":hash_only", "   "])
    def test_verify_pin_resists_malformed_env_values(self, monkeypatch, malformed):
        monkeypatch.setattr(config, "DISARM_PIN", malformed)
        assert verify_pin("1234") is False

    def test_atomic_env_write_does_not_leave_env_bak(self, tmp_path):
        env_file = tmp_path / ".env"
        env_file.write_text("DISARM_PIN=1234\n", encoding="utf-8")
        write_env_keys_atomically(str(env_file), {"POLLING_RATE": "2.5"})
        assert "POLLING_RATE" in env_file.read_text(encoding="utf-8")
        assert not (tmp_path / ".env.bak").exists()


# -----------------------------------------------------------------
# 2. GUI Helpers, Persistent Clear Log, Arming Delay & Fault State
# -----------------------------------------------------------------
class TestGuiHelpersAndWorkflows:
    def test_valid_geometry_clamps_and_rejects_offscreen(self):
        assert valid_geometry("1200x800+100+100", 1920, 1080) == "1200x800+100+100"
        assert valid_geometry("400x300", 1920, 1080) == "1000x640"
        assert valid_geometry("1100x720+5000+5000", 1920, 1080) == "1100x720"
        assert valid_geometry("invalid", 1920, 1080) is None
        assert valid_geometry(None, 1920, 1080) is None

    def test_parse_alarm_classify_and_hour_buckets(self):
        now = time.time()
        parsed = parse_alarm("ALARM TRIGGERED [Priority 2]: Rogue USB Inserted", now)
        assert parsed is not None
        _dt, prio, desc = parsed
        assert prio == "CRITICAL"
        assert desc == "Rogue USB Inserted"
        assert classify("WARNING", "ALARM TRIGGERED [Priority 1]: AC Power Disconnected") == "alarm"
        assert classify("CRITICAL", "Hardware monitor thread crashed") == "fail"

        events = [
            (datetime.now() - timedelta(minutes=10), "CRITICAL", "Event 1"),
            (datetime.now() - timedelta(minutes=30), "HIGH", "Event 2"),
            (datetime.now() - timedelta(hours=5), "NORMAL", "Event 3"),
            (datetime.now() - timedelta(hours=30), "NORMAL", "Expired Event"),
        ]
        buckets = hour_buckets(events, hours=24)
        assert len(buckets) == 24
        assert buckets[-1] == 2
        assert buckets[-6] == 1
        assert sum(buckets) == 3

    def test_clear_log_persists_across_restart(self, tmp_path, monkeypatch):
        history_path = tmp_path / "sentinel_events.jsonl"
        monkeypatch.setattr(config, "HISTORY_FILE", str(history_path))

        now = time.time()
        append_history([(now, "WARNING", "ALARM TRIGGERED [Priority 1]: AC Power Disconnected")])
        assert len(load_history()) == 1
        assert clear_history() is True
        assert load_history() == []

        append_history([(now, "WARNING", "ALARM TRIGGERED [Priority 1]: AC Power Disconnected")])
        assert len(load_history()) == 1

        # Exercise DashboardMixin._clear_log without requiring a real Tk display
        fake_gui = SimpleNamespace(
            sentinel=SimpleNamespace(armed=False),
            log_queue=queue.Queue(),
            log_entries=deque([(now, "alarm", "AC Power Disconnected")]),
            alarm_events=[(datetime.now(), "HIGH", "AC Power Disconnected")],
            alarm_count=1,
            _authorize=MagicMock(return_value=True),
            _dismiss_issues=MagicMock(),
            _refresh_alarm_stats=MagicMock(),
            _rerender_log=MagicMock(),
        )
        DashboardMixin._clear_log(fake_gui)

        assert len(fake_gui.log_entries) == 0
        assert len(fake_gui.alarm_events) == 0
        assert load_history() == []

    def test_vault_list_and_delete_only_touch_evidence_jpg(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "EVIDENCE_DIR", str(tmp_path))
        ev_file = tmp_path / "evidence_20261105_120000.jpg"
        user_photo = tmp_path / "family_vacation.jpg"
        other_img = tmp_path / "owner.jpg"
        ev_file.write_bytes(b"evidence")
        user_photo.write_bytes(b"personal")
        other_img.write_bytes(b"selfie")

        listed = list_evidence_files(str(tmp_path))
        assert listed == [str(ev_file)]
        assert is_evidence_file(str(ev_file)) is True
        assert is_evidence_file(str(user_photo)) is False

        fake_vault = SimpleNamespace(
            _authorize=MagicMock(return_value=True),
            _thumbs={},
            _refresh_evidence=MagicMock(),
        )
        # Attempt to delete both a personal photo and an evidence file
        deleted = VaultMixin._delete_paths(fake_vault, [str(user_photo), str(ev_file)])
        assert deleted is True
        assert not ev_file.exists()
        assert user_photo.exists()
        assert other_img.exists()

    def test_arming_countdown_and_cancel(self, monkeypatch):
        monkeypatch.setattr(config, "ARM_GRACE_SEC", 3)
        scheduled = []
        cancelled = []

        fake_sentinel = SimpleNamespace(armed=False, arm=MagicMock(), disarm=MagicMock())
        fake_gui = SimpleNamespace(
            sentinel=fake_sentinel,
            _arm_job=None,
            _arm_countdown=0,
            _tick=MagicMock(),
            _is_sentinel_faulted=lambda: False,
            after=lambda _ms, fn: scheduled.append(fn) or f"job-{len(scheduled)}",
            after_cancel=lambda job: cancelled.append(job),
        )
        fake_gui._arm_tick = lambda: GuardGUI._arm_tick(fake_gui)
        fake_gui._cancel_arming = lambda: GuardGUI._cancel_arming(fake_gui)
        fake_gui._cmd_arm = lambda: GuardGUI._cmd_arm(fake_gui)
        fake_gui._cmd_disarm = MagicMock()

        # Start countdown via toggle
        GuardGUI._cmd_toggle(fake_gui)
        assert fake_gui._arm_job == "job-1"
        assert fake_gui._arm_countdown == 3
        assert not fake_sentinel.arm.called

        # Cancel mid-countdown via toggle (no PIN required)
        GuardGUI._cmd_toggle(fake_gui)
        assert cancelled == ["job-1"]
        assert fake_gui._arm_job is None
        assert not fake_sentinel.arm.called

        # Start again and let all 3 ticks expire
        GuardGUI._cmd_toggle(fake_gui)
        for _ in range(3):
            scheduled[-1]()
        assert fake_gui._arm_job is None
        assert fake_sentinel.arm.call_count == 1

    def test_gui_shows_monitor_fault_instead_of_armed_when_thread_dies(self):
        dead_thread = threading.Thread(target=lambda: None)
        dead_thread.start()
        dead_thread.join()

        fake_sentinel = SimpleNamespace(
            armed=True,
            triggered=False,
            running=True,
            is_monitor_faulted=True,
            monitor_fault="Monitor crashed: AttributeError",
            _monitor_thread=dead_thread,
            power_status=True,
            network_status=True,
            _get_power_status=lambda: True,
        )

        card_state = MagicMock()
        sub_state = MagicMock()
        side_state = MagicMock()
        side_sub = MagicMock()
        side_pill = MagicMock()
        title_mock = MagicMock()
        sync_tray = MagicMock()

        fake_gui = SimpleNamespace(
            sentinel=fake_sentinel,
            _arm_job=None,
            _arm_countdown=0,
            _armed_since=None,
            _current_settings_state="normal",
            _set_settings_state=MagicMock(),
            alarm_events=[],
            card_state=card_state,
            sub_state=sub_state,
            side_pill=side_pill,
            side_state=side_state,
            side_sub=side_sub,
            led_state=(MagicMock(), 1),
            side_led=(MagicMock(), 1),
            led_power=(MagicMock(), 1),
            led_net=(MagicMock(), 1),
            card_power=MagicMock(),
            sub_power=MagicMock(),
            card_net=MagicMock(),
            sub_net=MagicMock(),
            _pulse=False,
            _title="Guard Sentinel",
            title=title_mock,
            _set_led=MagicMock(),
            _update_sensors=MagicMock(),
            _sync_toggle_button=MagicMock(),
            _sync_tray=sync_tray,
            _drain_log_queue=MagicMock(),
            _refresh_alarm_stats=MagicMock(),
            _refresh_stats=MagicMock(),
            _tick_n=1,
            _is_sentinel_faulted=lambda: GuardGUI._is_sentinel_faulted(fake_gui),
        )

        GuardGUI._tick(fake_gui)

        card_state.configure.assert_called_with(
            text=STATE_STYLE["fault"][0],
            text_color=STATE_STYLE["fault"][1],
        )
        side_state.configure.assert_called_with(
            text=" FAULT",
            text_color=STATE_STYLE["fault"][1],
        )
        title_mock.assert_called_with("⚠ FAULT · Guard Sentinel")
        sync_tray.assert_called_with("fault")


# -----------------------------------------------------------------
# 3. GuardSentinel Core & Regression Tests
# -----------------------------------------------------------------
class TestGuardSentinel:
    def test_arm_and_tick_monitor_thread_stays_alive(self, isolated_sentinel, monkeypatch):
        """Arm-and-tick smoke test that would have caught the broken config.py crash."""
        monkeypatch.setattr(config, "POLLING_RATE", 0.05)

        with patch.object(isolated_sentinel, "_get_power_status", return_value=True), \
             patch.object(isolated_sentinel, "_get_network_status", return_value=True), \
             patch.object(isolated_sentinel, "_get_current_ssid", return_value="HomeWiFi"), \
             patch("psutil.disk_partitions", return_value=[]):
            t = isolated_sentinel.start_monitor()
            isolated_sentinel.arm()
            time.sleep(0.2)

            assert t.is_alive()
            assert isolated_sentinel.armed is True
            assert isolated_sentinel.monitor_fault is None
            assert isolated_sentinel.is_monitor_faulted is False

            isolated_sentinel.shutdown()
            t.join(timeout=2.0)

    def test_monitor_tick_exception_does_not_kill_thread(self, isolated_sentinel, monkeypatch):
        monkeypatch.setattr(config, "ENABLE_POWER_MONITOR", True)
        monkeypatch.setattr(config, "ENABLE_USB_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_NETWORK_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_SAFEZONE_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_WAKE_MONITOR", False)
        monkeypatch.setattr(config, "POLLING_RATE", 0.02)

        # Initial baseline=True, tick 1 raises RuntimeError, tick 2 drops AC power -> alarm!
        power_calls = [True, RuntimeError("transient sensor glitch"), False]

        def fake_power():
            val = power_calls.pop(0) if power_calls else False
            if isinstance(val, Exception):
                raise val
            return val

        with patch.object(isolated_sentinel, "_get_power_status", side_effect=fake_power), \
             patch.object(isolated_sentinel, "_get_network_status", return_value=True), \
             patch.object(isolated_sentinel, "trigger_alarm") as mock_trigger:
            isolated_sentinel.arm()

            def stop_after_trigger(*_args, **_kwargs):
                isolated_sentinel.running = False

            mock_trigger.side_effect = stop_after_trigger
            isolated_sentinel.hardware_monitor_loop()

            assert mock_trigger.called
            reason, = mock_trigger.call_args[0]
            priority = mock_trigger.call_args[1]["priority"]
            assert "AC Power Disconnected" in reason
            assert priority >= 1

    @pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
    def test_monitor_fault_flag_set_if_thread_dies_unexpectedly(self, isolated_sentinel):
        with patch.object(
            isolated_sentinel,
            "_get_power_status",
            side_effect=BaseException("fatal init crash"),
        ):
            t = isolated_sentinel.start_monitor()
            t.join(timeout=2.0)

        assert not t.is_alive()
        assert isolated_sentinel.is_monitor_faulted is True
        assert isolated_sentinel.monitor_fault is not None

    def test_ac_power_unplug_sends_high_priority_alert(self, isolated_sentinel, monkeypatch):
        monkeypatch.setattr(config, "ENABLE_POWER_MONITOR", True)
        monkeypatch.setattr(config, "ENABLE_USB_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_NETWORK_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_SAFEZONE_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_WAKE_MONITOR", False)
        monkeypatch.setattr(config, "POLLING_RATE", 0.02)

        with patch.object(isolated_sentinel, "_get_power_status", side_effect=[True, False]), \
             patch.object(isolated_sentinel, "_get_network_status", return_value=True), \
             patch.object(isolated_sentinel, "trigger_alarm") as mock_trigger:
            isolated_sentinel.arm()

            def stop_after_trigger(*_args, **_kwargs):
                isolated_sentinel.running = False

            mock_trigger.side_effect = stop_after_trigger
            isolated_sentinel.hardware_monitor_loop()

            assert mock_trigger.called
            reason, = mock_trigger.call_args[0]
            priority = mock_trigger.call_args[1]["priority"]
            assert reason == "AC Power Disconnected"
            assert priority in (1, 2)

    def test_multi_sensor_simultaneous_breach_escalates_priority(self, isolated_sentinel, monkeypatch):
        monkeypatch.setattr(config, "ENABLE_POWER_MONITOR", True)
        monkeypatch.setattr(config, "ENABLE_USB_MONITOR", True)
        monkeypatch.setattr(config, "ENABLE_NETWORK_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_SAFEZONE_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_WAKE_MONITOR", False)
        monkeypatch.setattr(config, "POLLING_RATE", 0.02)

        part_c = MagicMock(device="C:\\")
        part_usb = MagicMock(device="E:\\")

        with patch.object(isolated_sentinel, "_get_power_status", side_effect=[True, False]), \
             patch.object(isolated_sentinel, "_get_network_status", return_value=True), \
             patch("psutil.disk_partitions", side_effect=[[part_c], [part_c, part_usb]]), \
             patch.object(isolated_sentinel, "trigger_alarm") as mock_trigger:
            isolated_sentinel.arm()

            def stop_after_trigger(*_args, **_kwargs):
                isolated_sentinel.running = False

            mock_trigger.side_effect = stop_after_trigger
            isolated_sentinel.hardware_monitor_loop()

            assert mock_trigger.called
            reason, = mock_trigger.call_args[0]
            priority = mock_trigger.call_args[1]["priority"]
            assert "AC Power Disconnected" in reason
            assert "Rogue USB/Storage Inserted: E:\\" in reason
            assert priority == 2

    def test_retention_only_deletes_evidence_jpg_files(self, isolated_sentinel, tmp_path, monkeypatch):
        evidence_dir = tmp_path / "pictures"
        evidence_dir.mkdir()
        monkeypatch.setattr(config, "EVIDENCE_DIR", str(evidence_dir))
        monkeypatch.setattr(config, "MAX_EVIDENCE_FILES", 2)

        # User's own photos (older mtimes than evidence files)
        user_photos = []
        for idx in range(3):
            p = evidence_dir / f"IMG_000{idx}.jpg"
            p.write_bytes(b"personal photo")
            os.utime(p, (1000 + idx, 1000 + idx))
            user_photos.append(p)

        # Guard Sentinel evidence captures
        evidence_files = []
        for idx in range(4):
            p = evidence_dir / f"evidence_20261105_12000{idx}.jpg"
            p.write_bytes(b"evidence capture")
            os.utime(p, (2000 + idx, 2000 + idx))
            evidence_files.append(p)

        isolated_sentinel._enforce_evidence_retention()

        # All personal photos must survive untouched
        for p in user_photos:
            assert p.exists(), f"Personal photo {p.name} was deleted!"

        # Only the 2 newest evidence_*.jpg files remain
        assert not evidence_files[0].exists()
        assert not evidence_files[1].exists()
        assert evidence_files[2].exists()
        assert evidence_files[3].exists()

    def test_siren_starts_before_camera_capture_completes(self, isolated_sentinel, monkeypatch):
        monkeypatch.setattr(config, "ENABLE_SIREN", True)
        monkeypatch.setattr(config, "ALARM_COOLDOWN", 0)

        siren_started = threading.Event()
        capture_saw_siren_already_started = []

        def fake_siren():
            siren_started.set()

        def slow_capture():
            capture_saw_siren_already_started.append(siren_started.wait(timeout=1.0))
            return None

        isolated_sentinel.armed = True
        with patch.object(isolated_sentinel, "play_local_siren", side_effect=fake_siren), \
             patch.object(isolated_sentinel, "capture_evidence", side_effect=slow_capture), \
             patch.object(isolated_sentinel, "send_pushover_alert"):
            isolated_sentinel._process_alarm_payload("AC Power Disconnected", 1, 0)

        assert capture_saw_siren_already_started == [True]

    @pytest.mark.parametrize(
        "platform_name,expected_bin",
        [
            ("darwin", "afplay"),
            ("linux", "paplay"),
        ],
    )
    def test_mac_and_linux_siren_plays_real_sound_file(
        self, isolated_sentinel, monkeypatch, platform_name, expected_bin
    ):
        monkeypatch.setattr(os, "name", "posix")
        monkeypatch.setattr(sys, "platform", platform_name)
        isolated_sentinel.armed = True

        fake_proc = MagicMock()
        fake_proc.poll.return_value = 0

        def fake_which(name):
            return f"/usr/bin/{name}" if name == expected_bin else None

        with patch("main.shutil.which", side_effect=fake_which), \
             patch("main.subprocess.run"), \
             patch("main.subprocess.Popen", return_value=fake_proc) as mock_popen:
            # Stop after first cycle
            def disarm_after_launch(*_args, **_kwargs):
                isolated_sentinel.armed = False
                return fake_proc

            mock_popen.side_effect = disarm_after_launch
            isolated_sentinel.play_local_siren()

            assert mock_popen.called
            cmd = mock_popen.call_args[0][0]
            assert cmd[0] == expected_bin
            assert cmd[-1].endswith(".wav")
            assert os.path.isfile(cmd[-1])

    def test_offline_alert_queue_persists_to_disk_without_secrets(
        self, isolated_sentinel, tmp_path, monkeypatch
    ):
        queue_file = tmp_path / "persisted_alerts.json"
        monkeypatch.setattr(config, "ALERT_QUEUE_FILE", str(queue_file))
        monkeypatch.setattr(config, "PUSHOVER_API_TOKEN", "secret-token-xyz")
        monkeypatch.setattr(config, "PUSHOVER_USER_KEY", "secret-user-abc")

        isolated_sentinel.network_status = False
        isolated_sentinel.send_pushover_alert("AC Power Disconnected", None, priority=1)

        assert queue_file.exists()
        raw_text = queue_file.read_text(encoding="utf-8")
        assert "secret-token-xyz" not in raw_text
        assert "secret-user-abc" not in raw_text
        saved = json.loads(raw_text)
        assert len(saved) == 1
        assert "AC Power Disconnected" in saved[0]["data"]["message"]

        # Simulate process restart: new GuardSentinel loads the queued alert from disk
        restarted = GuardSentinel()
        try:
            assert restarted.alert_queue.qsize() == 1
            reloaded = restarted.alert_queue.get_nowait()
            restarted.alert_queue.task_done()
            assert "AC Power Disconnected" in reloaded["data"]["message"]

            # Verify dispatch injects credentials at send time
            mock_resp = MagicMock()
            with patch.object(restarted.http_session, "post", return_value=mock_resp) as mock_post:
                restarted._dispatch_network_request(reloaded)
                sent_data = mock_post.call_args.kwargs["data"]
                assert sent_data["token"] == "secret-token-xyz"
                assert sent_data["user"] == "secret-user-abc"
        finally:
            restarted.shutdown()

    def test_camera_detection_does_not_cache_zero_on_failure(self, isolated_sentinel):
        broken_cap = MagicMock()
        broken_cap.isOpened.return_value = False

        with patch("main.cv2.VideoCapture", return_value=broken_cap):
            idx = isolated_sentinel.find_real_camera()
            assert idx == 0
            assert isolated_sentinel.working_cam_index is None

        # Next attempt: camera index 2 becomes available with changing frames
        frame_a = np.zeros((16, 16, 3), dtype=np.uint8)
        frame_b = np.full((16, 16, 3), 255, dtype=np.uint8)

        def make_cap(index, *_args):
            cap = MagicMock()
            if index == 2:
                cap.isOpened.return_value = True
                cap.read.side_effect = [
                    (True, frame_a),
                    (True, frame_a),
                    (True, frame_a),
                    (True, frame_a),
                    (True, frame_b),
                ]
            else:
                cap.isOpened.return_value = False
            return cap

        with patch("main.cv2.VideoCapture", side_effect=make_cap):
            idx = isolated_sentinel.find_real_camera()
            assert idx == 2
            assert isolated_sentinel.working_cam_index == 2

    def test_network_loss_sends_high_priority_alert(self, isolated_sentinel, monkeypatch):
        monkeypatch.setattr(config, "ENABLE_POWER_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_USB_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_NETWORK_MONITOR", True)
        monkeypatch.setattr(config, "ENABLE_SAFEZONE_MONITOR", False)
        monkeypatch.setattr(config, "ENABLE_WAKE_MONITOR", False)
        monkeypatch.setattr(config, "POLLING_RATE", 0.02)

        with patch.object(isolated_sentinel, "_get_power_status", return_value=True), \
             patch.object(isolated_sentinel, "_get_network_status", side_effect=[True, False]), \
             patch.object(isolated_sentinel, "trigger_alarm") as mock_trigger:
            isolated_sentinel.arm()

            def stop_after_trigger(*_args, **_kwargs):
                isolated_sentinel.running = False

            mock_trigger.side_effect = stop_after_trigger
            isolated_sentinel.hardware_monitor_loop()

            assert mock_trigger.called
            reason, = mock_trigger.call_args[0]
            priority = mock_trigger.call_args[1]["priority"]
            assert reason == "Network Disconnected (Air-gapped)"
            assert priority == 1

    def test_restart_monitor_recovers_after_fault(self, isolated_sentinel, monkeypatch):
        monkeypatch.setattr(config, "POLLING_RATE", 0.05)
        dead_thread = threading.Thread(target=lambda: None)
        dead_thread.start()
        dead_thread.join()

        isolated_sentinel._monitor_thread = dead_thread
        isolated_sentinel._monitor_started = True
        isolated_sentinel.monitor_fault = "Simulated crash"
        assert isolated_sentinel.is_monitor_faulted is True

        with patch.object(isolated_sentinel, "_get_power_status", return_value=True), \
             patch.object(isolated_sentinel, "_get_network_status", return_value=True):
            assert isolated_sentinel.restart_monitor() is True
            time.sleep(0.1)
            assert isolated_sentinel._monitor_thread.is_alive()
            assert isolated_sentinel.is_monitor_faulted is False

    def test_siren_test_runs_when_disarmed_and_restores_volume(
        self, isolated_sentinel, monkeypatch
    ):
        monkeypatch.setattr(os, "name", "posix")
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(config, "RESTORE_VOLUME_AFTER_SIREN", True)
        isolated_sentinel.armed = False

        fake_proc = MagicMock()
        fake_proc.poll.return_value = 0
        snapshot = ("pactl", "45%", "0")

        with patch.object(
            isolated_sentinel, "_override_volume_and_snapshot", return_value=snapshot
        ) as mock_snap, patch.object(
            isolated_sentinel, "_restore_volume_snapshot"
        ) as mock_restore, patch(
            "main.shutil.which", side_effect=lambda name: "/usr/bin/paplay" if name == "paplay" else None
        ), patch("main.subprocess.Popen", return_value=fake_proc) as mock_popen:
            # Make loop stop after 1 playback by stopping sentinel
            def stop_once(*_args, **_kwargs):
                isolated_sentinel._stop_event.set()
                return fake_proc

            mock_popen.side_effect = stop_once
            isolated_sentinel.test_siren(duration_sec=1)

            mock_snap.assert_called_once()
            mock_restore.assert_called_once_with(snapshot)
            assert mock_popen.called

    def test_send_test_alert_validates_and_dispatches(self, isolated_sentinel, monkeypatch):
        monkeypatch.setattr(config, "PUSHOVER_API_TOKEN", "")
        monkeypatch.setattr(config, "PUSHOVER_USER_KEY", "")

        ok, msg = isolated_sentinel.send_test_alert()
        assert ok is False
        assert "Missing" in msg

        mock_resp = MagicMock()
        with patch.object(isolated_sentinel.http_session, "post", return_value=mock_resp) as mock_post:
            ok, _msg = isolated_sentinel.send_test_alert(token="tok123", user="usr456")
            assert ok is True
            assert mock_post.called
            sent = mock_post.call_args.kwargs["data"]
            assert sent["token"] == "tok123"
            assert sent["user"] == "usr456"

    def test_transient_network_error_queues_and_missing_attachment_still_dispatches(
        self, isolated_sentinel, tmp_path, monkeypatch
    ):
        queue_file = tmp_path / "retry_queue.json"
        monkeypatch.setattr(config, "ALERT_QUEUE_FILE", str(queue_file))
        monkeypatch.setattr(config, "PUSHOVER_API_TOKEN", "tok")
        monkeypatch.setattr(config, "PUSHOVER_USER_KEY", "usr")
        isolated_sentinel.network_status = True

        # Transient ConnectionError must persist payload to disk
        with patch.object(
            isolated_sentinel.http_session,
            "post",
            side_effect=requests.exceptions.ConnectionError("net down"),
        ):
            isolated_sentinel.send_pushover_alert("AC Power Disconnected", None, priority=1)

        assert isolated_sentinel.alert_queue.qsize() == 1
        assert queue_file.exists()

        # In-flight payload must be preserved when saving during shutdown
        in_flight = isolated_sentinel.alert_queue.get_nowait()
        isolated_sentinel.alert_queue.task_done()
        isolated_sentinel._in_flight_alert = in_flight
        isolated_sentinel._save_alert_queue_to_disk()
        saved = json.loads(queue_file.read_text(encoding="utf-8"))
        assert len(saved) == 1

        # Attachment that fails to open should fall back to text-only alert
        missing_img = tmp_path / "evidence_20261105_120000.jpg"
        missing_img.write_bytes(b"img")
        in_flight["image_path"] = str(missing_img)
        mock_resp = MagicMock()
        with patch("builtins.open", side_effect=OSError("locked")), \
             patch.object(isolated_sentinel.http_session, "post", return_value=mock_resp) as mock_post:
            isolated_sentinel._dispatch_network_request(in_flight)
            assert mock_post.call_args.kwargs["files"] == {}

    def test_icon_asset_exists_and_is_optimized(self):
        icon_path = os.path.join(config.BASE_DIR, "assets", "icon.png")
        assert os.path.isfile(icon_path)
        assert os.path.getsize(icon_path) < 150_000
