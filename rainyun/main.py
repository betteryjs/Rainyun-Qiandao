import logging
import random
import shutil
import time
from collections import deque
from datetime import datetime
from threading import Lock

from .api.client import RainyunAPI

from .config import Config, get_default_config
from .data.store import DataStore
from .browser.cookies import load_cookies
from .browser.pages import LoginPage, RewardPage
from .browser.session import BrowserSession, RuntimeContext

# 用户日志前缀（用于多账号区分）
_LOG_USER_PREFIX = ""


def _set_log_user(user: str | None) -> None:
    global _LOG_USER_PREFIX
    if user:
        _LOG_USER_PREFIX = f"用户 {user} "
    else:
        _LOG_USER_PREFIX = ""


def _set_log_prefix(prefix: str) -> None:
    global _LOG_USER_PREFIX
    _LOG_USER_PREFIX = prefix


def _get_log_prefix() -> str:
    return _LOG_USER_PREFIX


try:
    from .notify import configure, send

    print("✅ 通知模块加载成功")
except Exception as e:
    print(f"⚠️ 通知模块加载失败：{e}")

    def configure(_config: Config) -> None:
        pass

    def send(title, content):
        pass

# 服务器管理模块（可选功能，需要配置 API_KEY）
ServerManager = None
_server_manager_error = None
try:
    from .server.manager import ServerManager

    print("✅ 服务器管理模块加载成功")
except Exception as e:
    print(f"⚠️ 服务器管理模块加载失败：{e}")
    _server_manager_error = str(e)
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
# 配置 logger
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

class _RingLogBuffer:
    """有上限的日志缓冲，避免内存无限增长。"""

    def __init__(self, max_lines: int = 600) -> None:
        self._buffer = deque(maxlen=max_lines)
        self._lock = Lock()

    def append(self, message: str) -> None:
        with self._lock:
            self._buffer.append(message)

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()

    def getvalue(self) -> str:
        with self._lock:
            return "\n".join(self._buffer)


class _RingLogHandler(logging.Handler):
    def __init__(self, buffer: _RingLogBuffer) -> None:
        super().__init__()
        self._buffer = buffer

    def emit(self, record: logging.LogRecord) -> None:
        message = self.format(record)
        self._buffer.append(message)


log_capture_buffer = _RingLogBuffer(max_lines=600)
ring_handler = _RingLogHandler(log_capture_buffer)
ring_handler.setFormatter(formatter)
logger.addHandler(ring_handler)


def run_with_config(config: Config) -> bool:
    ctx = None
    driver = None
    temp_dir = None
    debug = False
    session = None
    prefix = ""
    log_capture_buffer.clear()
    try:
        configure(config)
        timeout = config.timeout
        max_delay = config.max_delay
        user = config.rainyun_user
        pwd = config.rainyun_pwd
        debug = config.debug
        # 容器环境默认启用 Linux 模式
        linux = config.linux_mode
        display_name = config.display_name or user
        _set_log_user(display_name)
        prefix = _get_log_prefix()

        # 检查必要配置
        if not user or not pwd:
            logger.error(f"{prefix}请配置账号用户名和密码")
            return False

        api_key = config.rainyun_api_key
        api_client = RainyunAPI(api_key, config=config)

        logger.info(f"{prefix}━━━━━━ 雨云签到 v{config.app_version} ━━━━━━")

        # 初始积分记录
        start_points = 0
        if api_key:
            try:
                start_points = api_client.get_user_points()
                logger.info(f"{prefix}签到前初始积分: {start_points}")
            except Exception as e:
                logger.warning(f"{prefix}获取初始积分失败: {e}")

        delay = random.randint(0, max_delay)
        delay_sec = random.randint(0, 60)
        if not debug:
            logger.info(f"{prefix}随机延时等待 {delay} 分钟 {delay_sec} 秒")
            time.sleep(delay * 60 + delay_sec)
        logger.info(f"{prefix}初始化 Selenium")
        session = BrowserSession(config=config, debug=debug, linux=linux)
        driver, wait, temp_dir = session.start()
        ctx = RuntimeContext(
            driver=driver,
            wait=wait,
            temp_dir=temp_dir,
            api=api_client,
            config=config
        )

        login_page = LoginPage(ctx)
        reward_page = RewardPage(ctx)

        # 尝试使用 cookie 登录
        logged_in = False
        if load_cookies(ctx.driver, ctx.config):
            logged_in = login_page.check_login_status()

        # cookie 无效则进行正常登录
        if not logged_in:
            logged_in = login_page.login(user, pwd)

        if not logged_in:
            logger.error(f"{prefix}登录失败，任务终止")
            return False

        reward_page.handle_daily_reward(start_points)
        
        logger.info(f"{prefix}任务执行成功！")
        return True
    except Exception as e:
        logger.error(f"{prefix}脚本执行异常终止: {e}")
        return False

    finally:
        # === 核心逻辑：无论成功失败，这里都会执行 ===

        # 1. 关闭浏览器
        if session:
            session.close()

        # 2. 服务器到期检查和自动续费（需要配置 API_KEY）
        server_report = ""
        final_config = config or get_default_config()
        api_key = final_config.rainyun_api_key
        if api_key and ServerManager:
            logger.info(f"{prefix}━━━━━━ 开始检查服务器状态 ━━━━━━")
            try:
                manager = ServerManager(api_key, config=final_config)
                result = manager.check_and_renew()
                server_report = "\n\n" + manager.generate_report(result)
                logger.info(f"{prefix}服务器检查完成")
            except Exception as e:
                logger.error(f"{prefix}服务器检查失败: {e}")
                server_report = f"\n\n⚠️ 服务器检查失败: {e}"
        elif api_key and not ServerManager:
            # 修复：配置了 API_KEY 但模块加载失败时明确告警
            logger.error(f"{prefix}已配置 RAINYUN_API_KEY 但服务器管理模块加载失败: {_server_manager_error}")
            server_report = f"\n\n⚠️ 服务器管理模块加载失败: {_server_manager_error}"
        elif not api_key:
            logger.info(f"{prefix}未配置 RAINYUN_API_KEY，跳过服务器管理功能")

        # 3. 获取所有日志内容
        log_content = log_capture_buffer.getvalue()

        # 4. 发送通知（签到日志 + 服务器状态，一次性推送）
        logger.info("正在发送通知...")
        send("雨云签到", log_content + server_report)

        # 5. 释放内存
        if temp_dir and not debug:
            shutil.rmtree(temp_dir, ignore_errors=True)
        _set_log_user("")


def run() -> None:
    store = DataStore()
    data = store.load()
    if not data.accounts:
        logger.error("未配置任何账户，请先在 Web 面板中添加账户")
        return

    for account in data.accounts:
        if not account.enabled:
            continue
        config = Config.from_account(account, data.settings)
        success = run_with_config(config)
        account.last_checkin = datetime.now().isoformat()
        account.last_status = "success" if success else "failed"
        account_id = str(getattr(account, "id", "") or "").strip()
        account_name = str(getattr(account, "name", "") or "").strip()
        account_username = str(getattr(account, "username", "") or "").strip()
        user_label = account_name or account_username or account_id or "unknown"
        try:
            store.update_account(account)
        except Exception as exc:
            logger.error("用户 %s 回写账户状态失败: %s", user_label, exc)


if __name__ == "__main__":
    run()
