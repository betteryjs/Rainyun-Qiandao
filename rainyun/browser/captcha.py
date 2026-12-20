"""人机验证（雨云点击式 Cap 验证码）处理。

雨云改版后不再使用腾讯 tcaptcha 图形验证码，改为 cap.rainyun.cn 的
点击式人机验证：弹窗标题为“人机验证”，内部是 <cap-widget> 自定义元素，
可点击的“点击验证”按钮位于其 Shadow DOM 内的 .captcha-trigger 上。
点击后由浏览器完成工作量证明，通过后弹窗自动关闭并重发原请求。
"""

import logging
import time

from selenium.webdriver.remote.webdriver import WebDriver

from rainyun.browser.locators import CAP_DIALOG

logger = logging.getLogger(__name__)

_CLICK_TRIGGER_JS = """
const dialog = document.querySelector('div.cap-captcha-dialog');
if (!dialog) { return 'no-dialog'; }
const widget = dialog.querySelector('cap-widget');
if (!widget) { return 'no-widget'; }
const trigger = widget.shadowRoot && widget.shadowRoot.querySelector('.captcha-trigger');
if (!trigger) { return 'no-trigger'; }
if (trigger.getAttribute('disabled')) { return 'disabled'; }
trigger.click();
return 'clicked';
"""

# 组件尚未就绪时的重试间隔
_RETRY_DELAY = 1.0
# 已开始计算工作量证明后的等待时间，期间不再重复点击
_SOLVING_DELAY = 15.0


def is_cap_dialog_visible(driver: WebDriver) -> bool:
    """判断人机验证弹窗是否正在显示。"""

    try:
        elements = driver.find_elements(*CAP_DIALOG)
    except Exception:
        return False
    return any(element.is_displayed() for element in elements)


def click_cap_trigger(driver: WebDriver) -> str:
    """点击弹窗内的“点击验证”按钮，返回内部状态标记便于排查。"""

    try:
        return driver.execute_script(_CLICK_TRIGGER_JS)
    except Exception as exc:
        logger.warning("人机验证点击失败: %s", exc)
        return "error"


class CapCaptchaDriver:
    """在页面轮询中驱动人机验证弹窗完成点击验证。"""

    def __init__(self, driver: WebDriver, user_label: str, action: str) -> None:
        self._driver = driver
        self._user_label = user_label
        self._action = action
        self._next_click = 0.0
        self._logged = False

    def poll(self) -> None:
        """每次轮询调用一次：弹窗出现时自动点击“点击验证”。"""

        if not is_cap_dialog_visible(self._driver):
            # 弹窗消失（验证完成或被关闭），重置状态等待下一次触发
            self._logged = False
            self._next_click = 0.0
            return

        if not self._logged:
            logger.warning(f"用户 {self._user_label} {self._action}触发人机验证，开始自动点击验证")
            self._logged = True

        now = time.time()
        if now < self._next_click:
            return

        state = click_cap_trigger(self._driver)
        if state in ("disabled", "no-trigger", "no-widget", "no-dialog"):
            # 组件还在初始化，稍后重试
            self._next_click = now + _RETRY_DELAY
        elif state == "error":
            self._next_click = now + _RETRY_DELAY * 3
        else:
            self._next_click = now + _SOLVING_DELAY
