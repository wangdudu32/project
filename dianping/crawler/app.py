import time
from collections.abc import Callable
from http.client import IncompleteRead
from typing import TypeVar

import uiautomator2 as u2
from adbutils import adb
from adbutils.errors import AdbConnectionError, AdbError, AdbTimeout
from loguru import logger
from uiautomator2.exceptions import ConnectError, HTTPError, UiAutomationNotConnectedError

import dianping_selectors as S


VERIFICATION_POLL_SECONDS = 2
DEVICE_POLL_SECONDS = 5
_VERIFICATION_MARKER = f'resource-id="{S.VERIFY_POPUP_ID}"'
_RETRY_DELAYS = (1, 2, 4, 8, 15)
# RemoteDisconnected inherits from ConnectionError. ADB can also report a short read as EOF.
_TRANSPORT_ERRORS = (
    ConnectionError, TimeoutError, IncompleteRead, EOFError,
    AdbError, ConnectError, HTTPError, UiAutomationNotConnectedError,
)
T = TypeVar("T")


class DeviceConnectionError(RuntimeError):
    """The device connection did not recover after retrying."""

    serial: str | None = None


def _device_state(serial: str) -> str:
    return next((dev.state for dev in adb.list() if dev.serial == serial), "missing")


def _reports_device_missing(error) -> bool:
    message = str(error).lower()
    return "device" in message and any(word in message for word in ("offline", "not found", "not online"))


def disconnected_device(error: Exception, serial: str | None) -> bool:
    """Check the ADB transport independently of a failed UI read or gesture."""
    if not serial or not isinstance(error, (DeviceConnectionError, *_TRANSPORT_ERRORS)):
        return False
    cause = error.__cause__ if isinstance(error, DeviceConnectionError) else error
    if isinstance(cause, AdbError) and not _adb_connection_failure(cause):
        return False
    if _reports_device_missing(cause):
        return True
    try:
        return _device_state(serial) in ("missing", "offline")
    except _TRANSPORT_ERRORS as probe_error:
        # Losing the ADB server also prevents an online-state query.
        return not isinstance(probe_error, AdbError) or _adb_connection_failure(probe_error)


def wait_for_same_device(serial: str) -> None:
    logger.warning("已暂停采集。请恢复手机 {} 的 ADB 连接，每 {} 秒检查一次。按 Ctrl+C 可保存进度。", serial, DEVICE_POLL_SECONDS)
    last_state = None
    while True:
        try:
            state = _device_state(serial)
        except _TRANSPORT_ERRORS as exc:
            if isinstance(exc, AdbError) and not _adb_connection_failure(exc):
                raise
            state = "missing"
        if state == "device":
            logger.info("原手机已上线，重新确认门店和评论分类。")
            return
        if state == "unauthorized" and state != last_state:
            logger.warning("请在手机上允许这台电脑进行 ADB 调试。")
        last_state = state
        time.sleep(DEVICE_POLL_SECONDS)


def _adb_connection_failure(error: AdbError) -> bool:
    if isinstance(error, (AdbConnectionError, AdbTimeout)):
        return True
    message = str(error).lower()
    return (
        message in {"closed", "connection closed", "connection is closed", "can't find any android device/emulator"}
        or ("device" in message and ("offline" in message or "not found" in message))
    )


def _retry_transport(call: Callable[[], T], operation: str, serial: str | None = None) -> T:
    retries = 0
    missing = None
    while True:
        try:
            result = call()
        except _TRANSPORT_ERRORS as exc:
            if isinstance(exc, AdbError) and not _adb_connection_failure(exc):
                raise
            if serial and _reports_device_missing(exc):
                missing = exc
            if retries == len(_RETRY_DELAYS):
                raise DeviceConnectionError(
                    f"连续 {retries + 1} 次{operation}失败。请用 adb devices -l 检查连接。"
                    f"最后一次错误为 {type(exc).__name__}（{exc}）。"
                ) from (missing or exc)
            delay = _RETRY_DELAYS[retries]
            retries += 1
            logger.warning(
                "{}时连接异常（{}），{} 秒后重试（{}/{}）。",
                operation, type(exc).__name__, delay, retries, len(_RETRY_DELAYS),
            )
            time.sleep(delay)
            continue
        if missing is not None:
            # The phone returned during a fast retry. The foreground page may have changed.
            raise DeviceConnectionError("手机恢复连接，需要重新确认当前门店。") from missing
        if retries:
            logger.info("{}已恢复，继续当前步骤。", operation)
        return result


def retry_device_read(read: Callable[[], T], device=None) -> T:
    """A lost gesture response is ambiguous. Retry only its subsequent read."""
    serial = getattr(device, "serial", None)
    return _retry_transport(read, "读取手机界面", serial if isinstance(serial, str) else None)


def _wait_for_manual_verification(d) -> str:
    logger.warning(
        "采集已暂停，请在手机上完成大众点评验证。程序每 {} 秒检查一次，返回大众点评后自动继续。"
        "按 Ctrl+C 可保存已有进度并退出。",
        VERIFICATION_POLL_SECONDS,
    )
    while True:
        time.sleep(VERIFICATION_POLL_SECONDS)
        xml = retry_device_read(d.dump_hierarchy, d)
        if _VERIFICATION_MARKER not in xml and f'package="{S.APP_PACKAGE}"' in xml:
            logger.info("验证窗口已关闭，继续采集。")
            return xml


def read_screen(d) -> str:
    xml = retry_device_read(d.dump_hierarchy, d)
    if _VERIFICATION_MARKER in xml:
        return _wait_for_manual_verification(d)
    return xml


def pause_if_verification_visible(d) -> bool:
    if not retry_device_read(lambda: bool(d(resourceId=S.VERIFY_POPUP_ID).exists), d):
        return False
    _wait_for_manual_verification(d)
    return True


def wait_for_control(d, control, timeout: float) -> bool:
    pause_if_verification_visible(d)
    while True:
        found = retry_device_read(lambda: control.wait(timeout=timeout), d)
        # A selector can still match the underlying page while the dialog covers it.
        if not pause_if_verification_visible(d):
            return found


def resolve_device(device: str | None) -> str:
    return device or _retry_transport(lambda: adb.device().serial, "查找 ADB 设备")


def connect(device=None):
    device = resolve_device(device)
    try:
        d = _retry_transport(lambda: u2.connect(device), "连接手机")
    except DeviceConnectionError as exc:
        exc.serial = device
        raise
    try:
        logger.debug("已连接设备 {}", d.serial)
    except Exception:
        logger.debug("已连接设备")
    return d


def launch_app(d) -> None:
    pause_if_verification_visible(d)
    d.app_stop(S.APP_PACKAGE)
    time.sleep(0.5)
    d.app_start(S.APP_PACKAGE)
    time.sleep(1.5)
    _dismiss_popups(d)


def close_update_dialog(d) -> bool:
    close = d(**S.POPUP_UPDATE)
    if not wait_for_control(d, close, timeout=1.5):
        return False
    close.click()
    logger.debug("已关闭大众点评更新提示")
    return True


def _dismiss_popups(d) -> None:
    close_update_dialog(d)
    try:
        permission = d(textContains="允许")
        if wait_for_control(d, permission, timeout=1.5):
            permission.click()
            time.sleep(0.5)
    except DeviceConnectionError:
        raise
    except Exception as e:
        logger.debug(f"permission prompt not shown: {e}")
