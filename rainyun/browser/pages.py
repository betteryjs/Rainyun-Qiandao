"""页面对象封装（适配雨云改版后的登录页与赚取积分页）。"""

import logging
import re
import time

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait

from rainyun.browser.captcha import CapCaptchaDriver, is_cap_dialog_visible
from rainyun.browser.cookies import save_cookies
from rainyun.browser.locators import (
    CAP_WIDGET,
    LOGIN_BTN,
    LOGIN_PASSWORD,
    LOGIN_USER,
    SIGN_IN_ENTRY,
    SIGN_IN_MODAL,
    SIGN_IN_REWARDS,
    SIGN_IN_REWARD_AMOUNT,
    SIGN_IN_STATUS,
    SIGN_IN_TITLE,
)
from rainyun.browser.session import RuntimeContext
from rainyun.browser.urls import build_app_url

logger = logging.getLogger(__name__)

# 人机验证整体等待上限（工作量证明在低配机器上可能较慢）
_CAPTCHA_SOLVE_TIMEOUT = 120


def _user_label(ctx: RuntimeContext) -> str:
    return ctx.config.display_name or ctx.config.rainyun_user


def _inner_text(driver, element) -> str:
    try:
        raw_text = element.get_attribute("innerText") or element.text or ""
    except Exception:
        return ""
    return re.sub(r"\s+", " ", raw_text).strip()


def _click(driver, element) -> None:
    try:
        element.click()
    except Exception:
        driver.execute_script("arguments[0].click();", element)


class LoginPage:
    _LOGIN_MAX_ATTEMPTS = 2

    def __init__(self, ctx: RuntimeContext) -> None:
        self.ctx = ctx

    def check_login_status(self) -> bool:
        """检查是否已登录。"""
        user_label = _user_label(self.ctx)
        self.ctx.driver.get(build_app_url(self.ctx.config, "/dashboard"))
        time.sleep(3)
        current_url = self.ctx.driver.current_url or ""
        # 如果跳转到登录页面，说明 cookie 失效
        if "login" in current_url:
            logger.info(f"用户 {user_label} Cookie 已失效，需要重新登录")
            return False
        # 检查是否成功加载 dashboard
        if "/dashboard" in current_url:
            logger.info(f"用户 {user_label} Cookie 有效，已登录")
            return True
        return False

    def _submit_login_form(self, user: str, pwd: str) -> bool:
        try:
            username = self.ctx.wait.until(EC.visibility_of_element_located(LOGIN_USER))
            password = self.ctx.wait.until(EC.visibility_of_element_located(LOGIN_PASSWORD))
            login_button = self.ctx.wait.until(EC.element_to_be_clickable(LOGIN_BTN))
        except TimeoutException:
            logger.error(
                f"用户 {_user_label(self.ctx)} 登录页加载超时，请尝试延长超时时间或切换到国内网络环境！"
            )
            return False

        username.clear()
        password.clear()
        username.send_keys(user)
        password.send_keys(pwd)
        _click(self.ctx.driver, login_button)
        return True

    def _wait_login_result(self) -> bool:
        """等待登录结果，期间自动完成人机验证。"""

        driver = self.ctx.driver
        user_label = _user_label(self.ctx)
        start = time.time()
        # 未触发人机验证时的等待上限，避免密码错误时长时间空等
        no_captcha_deadline = start + max(self.ctx.config.timeout, 20)
        deadline = start + max(self.ctx.config.timeout, _CAPTCHA_SOLVE_TIMEOUT)
        captcha = CapCaptchaDriver(driver, user_label, "登录")
        captcha_appeared = False

        while time.time() < deadline:
            if "dashboard" in (driver.current_url or ""):
                return True

            if is_cap_dialog_visible(driver):
                captcha_appeared = True
                captcha.poll()
            elif not captcha_appeared and time.time() > no_captcha_deadline:
                logger.warning(f"用户 {user_label} 未触发人机验证且未跳转，判定登录失败")
                return False

            time.sleep(0.5)

        return False

    def login(self, user: str, pwd: str) -> bool:
        """执行登录流程。"""
        driver = self.ctx.driver
        user_label = _user_label(self.ctx)
        logger.info(f"用户 {user_label} 发起登录请求")
        driver.get(build_app_url(self.ctx.config, "/auth/login"))

        for attempt in range(1, self._LOGIN_MAX_ATTEMPTS + 1):
            if not self._submit_login_form(user, pwd):
                return False

            if self._wait_login_result():
                logger.info(f"用户 {user_label} 登录成功！")
                save_cookies(driver, self.ctx.config)
                return True

            current_url = driver.current_url or ""
            if attempt < self._LOGIN_MAX_ATTEMPTS and "/auth/login" in current_url:
                logger.warning(
                    "用户 %s 第 %s 次登录后仍停留登录页，自动重试一次。当前 URL: %s",
                    user_label,
                    attempt,
                    current_url,
                )
                continue
            break

        logger.error(f"用户 {user_label} 登录超时或失败！当前 URL: {driver.current_url}")
        return False


class RewardPage:
    _REWARD_PAGE_PATH = "/account/reward/earn"
    _REWARD_PAGE_URL_WAIT_SECONDS = 8
    _REWARD_PAGE_MENU_XPATH = "//a[contains(@href, '/account/reward/earn')]"
    _SIGN_IN_READY_WAIT_SECONDS = 25
    _SIGN_IN_DONE_TEXTS = ("今日已签到",)
    _SIGN_IN_BOUND_TEXTS = ("需绑定", "签到前需完成绑定", "签到前请先绑定")

    def __init__(self, ctx: RuntimeContext) -> None:
        self.ctx = ctx

    def _wait_reward_page_url(self, timeout: int | None = None) -> bool:
        if timeout is None:
            timeout = self._REWARD_PAGE_URL_WAIT_SECONDS
        wait = WebDriverWait(self.ctx.driver, timeout, poll_frequency=0.5)
        try:
            return bool(wait.until(EC.url_contains(self._REWARD_PAGE_PATH)))
        except TimeoutException:
            return False

    def _click_reward_menu_link(self) -> bool:
        """优先通过站内菜单跳转奖励页，避免直接重载被守卫重定向。"""

        try:
            links = self.ctx.driver.find_elements(By.XPATH, self._REWARD_PAGE_MENU_XPATH)
        except Exception:
            return False
        if not links:
            return False

        visible_links: list = []
        hidden_links: list = []
        for link in links:
            try:
                if link.is_displayed() and link.is_enabled():
                    visible_links.append(link)
                else:
                    hidden_links.append(link)
            except Exception:
                hidden_links.append(link)

        for link in [*visible_links, *hidden_links]:
            try:
                link.click()
                return True
            except Exception:
                try:
                    self.ctx.driver.execute_script("arguments[0].click();", link)
                    return True
                except Exception:
                    continue
        return False

    def open(self) -> bool:
        """打开赚取积分页；按“菜单点击→直接 URL→JS 跳转”顺序尝试。"""

        target_url = build_app_url(self.ctx.config, self._REWARD_PAGE_PATH)
        user_label = _user_label(self.ctx)
        before_url = self.ctx.driver.current_url

        clicked = self._click_reward_menu_link()
        if clicked and self._wait_reward_page_url():
            logger.info("用户 %s 通过站内菜单进入赚取积分页", user_label)
            return True

        self.ctx.driver.get(target_url)
        if self._wait_reward_page_url():
            logger.info("用户 %s 通过直接 URL 进入赚取积分页", user_label)
            return True

        fallback_url = f"{target_url}?_ts={int(time.time() * 1000)}"
        try:
            self.ctx.driver.execute_script("window.location.assign(arguments[0]);", fallback_url)
        except Exception:
            self.ctx.driver.get(fallback_url)

        if self._wait_reward_page_url(timeout=max(self._REWARD_PAGE_URL_WAIT_SECONDS, 10)):
            logger.info("用户 %s 通过 JS 跳转进入赚取积分页", user_label)
            return True

        logger.warning(
            "用户 %s 赚取积分页导航未命中: from=%s, target=%s, current=%s, menu_clicked=%s",
            user_label,
            before_url,
            target_url,
            self.ctx.driver.current_url,
            clicked,
        )
        return False

    def _find_sign_in_entry(self):
        try:
            elements = self.ctx.driver.find_elements(*SIGN_IN_ENTRY)
        except Exception:
            return None
        for element in elements:
            try:
                if element.is_displayed():
                    return element
            except Exception:
                continue
        return elements[0] if elements else None

    def _wait_sign_in_entry(self, timeout: int | None = None) -> bool:
        """等待每日签到任务入口出现。"""

        if timeout is None:
            timeout = max(self._SIGN_IN_READY_WAIT_SECONDS, self.ctx.config.timeout)
        wait = WebDriverWait(self.ctx.driver, timeout, poll_frequency=0.5)
        try:
            return bool(wait.until(lambda _driver: self._find_sign_in_entry() is not None))
        except TimeoutException:
            return False

    def _sign_in_snapshot(self) -> dict[str, object]:
        """采集每日签到区域快照，用于失败诊断。"""

        driver = self.ctx.driver
        entry = self._find_sign_in_entry()
        snapshot: dict[str, object] = {
            "url": (driver.current_url or "").strip(),
            "title": (driver.title or "").strip()[:80],
            "entry_text": _inner_text(driver, entry)[:120] if entry else "",
            "modal_title": "",
            "modal_status": "",
            "reward_count": -1,
            "cap_visible": is_cap_dialog_visible(driver),
        }
        try:
            titles = driver.find_elements(*SIGN_IN_TITLE)
            snapshot["modal_title"] = _inner_text(driver, titles[0]) if titles else ""
        except Exception:
            pass
        try:
            statuses = driver.find_elements(*SIGN_IN_STATUS)
            snapshot["modal_status"] = _inner_text(driver, statuses[0]) if statuses else ""
        except Exception:
            pass
        try:
            snapshot["reward_count"] = len(driver.find_elements(*SIGN_IN_REWARDS))
        except Exception:
            pass
        if snapshot["cap_visible"]:
            try:
                snapshot["cap_widget"] = len(driver.find_elements(*CAP_WIDGET))
            except Exception:
                snapshot["cap_widget"] = -1
        return snapshot

    def _log_snapshot(self, user_label: str, stage: str) -> None:
        snapshot = self._sign_in_snapshot()
        logger.error(
            "用户 %s %s 诊断: url=%s, title=%s, entry_text=%s, modal_title=%s, modal_status=%s, reward_count=%s, cap_visible=%s, cap_widget=%s",
            user_label,
            stage,
            snapshot["url"],
            snapshot["title"],
            snapshot["entry_text"],
            snapshot["modal_title"],
            snapshot["modal_status"],
            snapshot["reward_count"],
            snapshot["cap_visible"],
            snapshot.get("cap_widget", "n/a"),
        )

    def _entry_is_done(self, entry_text: str) -> bool:
        return any(text in entry_text for text in self._SIGN_IN_DONE_TEXTS) or "已完成" in entry_text

    def _needs_binding(self, text: str) -> bool:
        return any(keyword in text for keyword in self._SIGN_IN_BOUND_TEXTS)

    def _is_sign_in_modal_visible(self) -> bool:
        try:
            return any(
                element.is_displayed() for element in self.ctx.driver.find_elements(*SIGN_IN_MODAL)
            )
        except Exception:
            return False

    def _open_sign_in_modal(self) -> bool:
        """点击“去签到”打开每日签到弹窗。"""

        entry = self._find_sign_in_entry()
        if entry is None:
            return False
        _click(self.ctx.driver, entry)

        wait = WebDriverWait(self.ctx.driver, self._SIGN_IN_READY_WAIT_SECONDS, poll_frequency=0.5)
        try:
            wait.until(lambda _driver: self._is_sign_in_modal_visible())
            return True
        except TimeoutException:
            return False

    def _modal_title_text(self) -> str:
        try:
            titles = self.ctx.driver.find_elements(*SIGN_IN_TITLE)
        except Exception:
            return ""
        return _inner_text(self.ctx.driver, titles[0]) if titles else ""

    def _modal_status_text(self) -> str:
        try:
            statuses = self.ctx.driver.find_elements(*SIGN_IN_STATUS)
        except Exception:
            return ""
        return _inner_text(self.ctx.driver, statuses[0]) if statuses else ""

    def _claim_reward(self, preferred_keyword: str) -> str | None:
        """在“选择今日奖励”中选择指定奖励并提交。"""

        try:
            rewards = self.ctx.driver.find_elements(*SIGN_IN_REWARDS)
        except Exception:
            return None
        if not rewards:
            return None

        target = None
        target_text = ""
        for reward in rewards:
            try:
                amount = reward.find_element(By.CSS_SELECTOR, SIGN_IN_REWARD_AMOUNT)
            except Exception:
                continue
            amount_text = _inner_text(self.ctx.driver, amount)
            if preferred_keyword and preferred_keyword in amount_text:
                target, target_text = reward, amount_text
                break
        if target is None:
            target = rewards[0]
            target_text = _inner_text(self.ctx.driver, target)

        try:
            enabled = target.is_enabled()
        except Exception:
            enabled = True
        if not enabled:
            return None

        _click(self.ctx.driver, target)
        return target_text

    def _wait_sign_in_finished(self) -> str | None:
        """等待签到完成，期间自动完成人机验证，返回完成提示文案。"""

        driver = self.ctx.driver
        user_label = _user_label(self.ctx)
        deadline = time.time() + _CAPTCHA_SOLVE_TIMEOUT
        captcha = CapCaptchaDriver(driver, user_label, "签到")

        while time.time() < deadline:
            title_text = self._modal_title_text()
            if any(text in title_text for text in self._SIGN_IN_DONE_TEXTS):
                return title_text

            status_text = self._modal_status_text()
            if "已领取" in status_text:
                return status_text

            entry = self._find_sign_in_entry()
            if entry is not None and self._entry_is_done(_inner_text(driver, entry)):
                return "已完成"

            captcha.poll()

            time.sleep(0.5)

        return None

    def handle_daily_reward(self, start_points: int) -> dict:
        user_label = _user_label(self.ctx)
        opened = self.open()
        if not opened:
            logger.warning(
                "用户 %s 赚取积分页 URL 未及时命中，当前 URL: %s",
                user_label,
                self.ctx.driver.current_url,
            )

        if not self._wait_sign_in_entry():
            self.ctx.driver.refresh()
            if not self._wait_sign_in_entry(timeout=max(self.ctx.config.timeout, 15)):
                self._log_snapshot(user_label, "奖励页加载超时")
                raise Exception("奖励页加载超时：未找到每日签到入口，可能页面结构已变更")

        entry = self._find_sign_in_entry()
        entry_text = _inner_text(self.ctx.driver, entry) if entry else ""
        if self._entry_is_done(entry_text):
            logger.info(f":down_arrow: 用户 {user_label} 今日已签到（任务状态：已完成），跳过签到流程")
            current_points, earned = self._log_points(start_points)
            return {"status": "already_signed", "current_points": current_points, "earned": earned}
        if self._needs_binding(entry_text):
            raise Exception("每日签到前需要先绑定手机号和微信，请先在雨云账号设置中完成绑定")

        if not self._open_sign_in_modal():
            self._log_snapshot(user_label, "签到弹窗未打开")
            raise Exception("未找到每日签到弹窗，可能页面结构已变更")

        modal_title = self._modal_title_text()
        if any(text in modal_title for text in self._SIGN_IN_DONE_TEXTS):
            logger.info(f":down_arrow: 用户 {user_label} 今日已签到（弹窗提示：{modal_title}），跳过签到流程")
            current_points, earned = self._log_points(start_points)
            return {"status": "already_signed", "current_points": current_points, "earned": earned}
        if self._needs_binding(modal_title):
            raise Exception("每日签到前需要先绑定手机号和微信，请先在雨云账号设置中完成绑定")

        reward_text = self._claim_reward("积分")
        if not reward_text:
            self._log_snapshot(user_label, "签到奖励不可点击")
            raise Exception("每日签到奖励按钮不可点击，可能需先绑定手机号/微信或任务状态异常")
        logger.info(f"用户 {user_label} 已选择今日奖励：{reward_text}")

        done_text = self._wait_sign_in_finished()
        if not done_text:
            self._log_snapshot(user_label, "签到未完成")
            raise Exception("签到后未检测到完成状态，可能人机验证未通过或页面结构已变更")

        current_points, earned = self._log_points(start_points)
        logger.info(f"用户 {user_label} 签到成功（{done_text}）")
        return {"status": "signed", "current_points": current_points, "earned": earned}

    def _log_points(self, start_points: int) -> tuple[int | None, int | None]:
        user_label = _user_label(self.ctx)
        try:
            current_points = self.ctx.api.get_user_points()
            earned = current_points - start_points
            logger.info(
                f"用户 {user_label} 当前剩余积分: {current_points} (本次获得 {earned} 分) | 约为 {current_points / self.ctx.config.points_to_cny_rate:.2f} 元"
            )
            return current_points, earned
        except Exception:
            logger.info(f"用户 {user_label} 无法通过 API 获取当前积分信息")
            return None, None
